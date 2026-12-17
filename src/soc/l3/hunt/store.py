"""헌팅이 읽고 쓰는 SQL. Hunt·Ticket은 계약 모양(시각은 epoch ms)으로 주고받는다.

쓰는 쪽(가설 생성·검증)이 validate_contract()를 먼저 거치고, 트랜잭션도 쓰는 쪽이 연다.
Hunt 상태 규칙은 DB가 막지 않는다(0002 헤더).
"""

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from soc.case_index.source import LATEST_ARTIFACT_SQL
from soc.contracts import to_datetime, to_epoch_ms

# verify.py와 테스트가 store.record_entities로 부른다. 읽는 함수는 L2와 같이 쓴다(#486)
from soc.evidence.records import record_entities as record_entities

_HUNT_COLUMNS = (
    "id",
    "hunt_run_id",
    "status",
    "hypothesis",
    "attack_techniques",
    "confidence",
    "reason",
    "evidence_ids",
    "entities",
    "attempts",
    "verified_at",
    "created_at",
    "updated_at",
    "details",
)
_HUNT_TIMES = ("verified_at", "created_at", "updated_at")
_HUNT_JSONB = ("entities", "details")

_TICKET_COLUMNS = (
    "id",
    "title",
    "origin",
    "status",
    "alert_ids",
    "hunt_id",
    "entities",
    "verdict",
    "created_at",
    "updated_at",
    "details",
)


def _db_value(column: str, value: Any, times: Sequence[str], jsonb: Sequence[str]) -> Any:
    if value is None:
        return None  # null이 될 수 있는 jsonb 칸(verdict)은 SQL NULL로 넣는다(0001 헤더)
    if column in times:
        return to_datetime(value)
    if column in jsonb:
        return Jsonb(value)
    return value


def attack_names(conn: psycopg.Connection, version: str) -> dict[str, str]:
    """설정 버전의 ATT&CK 기법 ID → 이름."""
    rows = conn.execute(
        "SELECT technique_id, name FROM attack_techniques WHERE attack_version = %s", (version,)
    ).fetchall()
    return dict(rows)


def recent_news(conn: psycopg.Connection, *, since: datetime, limit: int) -> list[dict[str, Any]]:
    """발행 시각(없으면 처음 받은 시각)이 since 이후인 뉴스. 최근 것부터."""
    rows = conn.execute(
        "SELECT id, source, title, summary, published_at FROM threat_news"
        " WHERE COALESCE(published_at, fetched_at) >= %s"
        " ORDER BY COALESCE(published_at, fetched_at) DESC, id DESC LIMIT %s",
        (since, limit),
    ).fetchall()
    return [
        {
            "id": row[0],
            "source": row[1],
            "title": row[2],
            "summary": row[3],
            "published_at": None if row[4] is None else to_epoch_ms(row[4]),
        }
        for row in rows
    ]


def recent_cases(conn: psycopg.Connection, *, since: datetime, limit: int) -> list[dict[str, Any]]:
    """confirmed_at이 최근인 Case. Case는 정의상 사람이 확정한 것이라 상태는 보지 않는다."""
    rows = conn.execute(
        "SELECT id, title, summary, severity, entities FROM cases"
        " WHERE confirmed_at >= %s ORDER BY confirmed_at DESC, id DESC LIMIT %s",
        (since, limit),
    ).fetchall()
    keys = ("id", "title", "summary", "severity", "entities")
    return [dict(zip(keys, row, strict=True)) for row in rows]


def cases_by_ids(
    conn: psycopg.Connection, case_ids: Sequence[str], *, limit: int
) -> list[dict[str, Any]]:
    """case_ids 순서대로 DB에 있는 Case 최대 limit건. 없는 ID는 건너뛴다(#462)."""
    keys = ("id", "title", "summary", "entities", "confirmed_at")
    rows = conn.execute(
        "SELECT id, title, summary, entities, confirmed_at FROM cases WHERE id = ANY(%s)",
        (list(case_ids),),
    ).fetchall()
    found = {row[0]: dict(zip(keys, row, strict=True)) for row in rows}
    return [found[i] for i in case_ids if i in found][:limit]


def insert_hunts(conn: psycopg.Connection, hunts: Iterable[dict[str, Any]]) -> None:
    query = (
        f"INSERT INTO hunts ({', '.join(_HUNT_COLUMNS)})"  # 컬럼 이름은 상수다
        f" VALUES ({', '.join(['%s'] * len(_HUNT_COLUMNS))})"
    )
    with conn.cursor() as cur:
        cur.executemany(
            query,
            [[_db_value(c, h[c], _HUNT_TIMES, _HUNT_JSONB) for c in _HUNT_COLUMNS] for h in hunts],
        )


def read_hunt(conn: psycopg.Connection, hunt_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {', '.join(_HUNT_COLUMNS)} FROM hunts WHERE id = %s",  # 컬럼 이름은 상수다
        (hunt_id,),
    ).fetchone()
    if row is None:
        return None
    hunt = dict(zip(_HUNT_COLUMNS, row, strict=True))
    for column in _HUNT_TIMES:
        if hunt[column] is not None:
            hunt[column] = to_epoch_ms(hunt[column])
    return hunt


def pending_hunt_ids(conn: psycopg.Connection, limit: int | None) -> list[str]:
    """pending Hunt ID. 오래된 것부터. limit이 None이면 전부(LIMIT NULL)."""
    rows = conn.execute(
        "SELECT id FROM hunts WHERE status = 'pending' ORDER BY created_at, id LIMIT %s", (limit,)
    ).fetchall()
    return [row[0] for row in rows]


def update_hunt(conn: psycopg.Connection, hunt: dict[str, Any], *, read_attempts: int) -> bool:
    """읽은 뒤 다른 실행이 바꾸지 않았을 때만(pending, 같은 attempts) 갱신한다. 갱신했으면 True."""
    columns = [c for c in _HUNT_COLUMNS if c not in ("id", "hunt_run_id", "created_at")]
    assignments = ", ".join(f"{c} = %s" for c in columns)  # 컬럼 이름은 상수다
    row = conn.execute(
        f"UPDATE hunts SET {assignments}"
        " WHERE id = %s AND status = 'pending' AND attempts = %s RETURNING id",
        [
            *(_db_value(c, hunt[c], _HUNT_TIMES, _HUNT_JSONB) for c in columns),
            hunt["id"],
            read_attempts,
        ],
    ).fetchone()
    return row is not None


def insert_ticket(conn: psycopg.Connection, ticket: dict[str, Any]) -> bool:
    """savepoint 안에서 넣는다. 같은 Hunt의 Ticket이 이미 있으면(tickets_hunt_id_key) False.

    호출하는 쪽의 트랜잭션 안에서 부른다. UniqueViolation을 savepoint로 되돌려 바깥 트랜잭션
    (Hunt 갱신)은 그대로 둔다.
    """
    query = (
        f"INSERT INTO tickets ({', '.join(_TICKET_COLUMNS)})"  # 컬럼 이름은 상수다
        f" VALUES ({', '.join(['%s'] * len(_TICKET_COLUMNS))})"
    )
    values = [
        _db_value(c, ticket[c], ("created_at", "updated_at"), ("entities", "verdict", "details"))
        for c in _TICKET_COLUMNS
    ]
    try:
        with conn.transaction():
            conn.execute(query, values)
    except psycopg.errors.UniqueViolation as exc:
        if exc.diag.constraint_name != "tickets_hunt_id_key":
            raise
        return False
    return True


def last_attempt_started_at(conn: psycopg.Connection, task: str) -> datetime | None:
    """L3 작업(task)의 마지막 시도 시각: 그 작업 Agent Log 줄의 가장 늦은 started_at.

    같은 run에 failure = cancelled인 줄이 있는 run은 뺀다(종료로 끊긴 run은 시도로 세지 않는다,
    #245). 끝났다는 표시(details.validation 또는 details.failure가 있는 model 줄)가 없는 run도
    뺀다. 강제 종료된 run이다(D-036, #278). 모델을 부르기 전에 실패한 run은 failure가 있어 센다.
    task는 칼럼이 아니라 details에 있고 인덱스가 없어 표 전체를 읽는다.
    """
    row = conn.execute(
        "SELECT max(l.started_at) FROM agent_logs l"
        " WHERE l.stage = 'l3' AND l.details->>'task' = %s"
        " AND NOT EXISTS (SELECT 1 FROM agent_logs c"
        " WHERE c.run_id = l.run_id AND c.details->>'failure' = 'cancelled')"
        " AND EXISTS (SELECT 1 FROM agent_logs m"
        " WHERE m.run_id = l.run_id AND m.kind = 'model'"
        " AND (m.details->>'failure' IS NOT NULL OR m.details->>'validation' IS NOT NULL))",
        (task,),
    ).fetchone()
    return None if row is None else row[0]


def actor_tool_calls(
    conn: psycopg.Connection, run_id: str, tool: str
) -> tuple[int, dict[str, list[str]]]:
    """한 run의 행위자 조회 도구 호출 수와, 성공한 호출의 결과에 실린 기법 → 근거 행위자 ID(#389).

    Agent Log의 tool 줄 output은 모델에게 보인 결과다.
    오류 줄과 found가 아닌 결과는 호출 수에만 센다.
    """
    rows = conn.execute(
        "SELECT outcome, output FROM agent_logs"
        " WHERE run_id = %s AND kind = 'tool' AND name = %s ORDER BY seq",
        (run_id, tool),
    ).fetchall()
    found: dict[str, set[str]] = {}
    for outcome, output in rows:
        if outcome == "error" or not isinstance(output, dict) or output.get("status") != "found":
            continue
        for item in output.get("techniques", []):
            if isinstance(item, dict) and isinstance(item.get("technique_id"), str):
                actors = item.get("actors", [])
                found.setdefault(item["technique_id"], set()).update(
                    a for a in actors if isinstance(a, str)
                )
    return len(rows), {t: sorted(a) for t, a in found.items()}


# Case 검색 도구(#392). 도구 결과에 실린 Case ID만 인용할 수 있다(D-088)
CASE_SEARCH_TOOL = "search_confirmed_cases"


def case_ids_in(output: Any) -> list[str]:
    """Agent Log tool 줄 하나의 output에서 인용할 수 있는 Case ID(#393).

    status가 ok인 결과의 results[].case.id만이다. no_data·오류 줄(고정 문구)과 call_id는 읽지
    않는다. 결과 모양은 #392가 테스트로 고정한 약속이다.
    """
    if not isinstance(output, dict) or output.get("status") != "ok":
        return []
    results = output.get("results")
    if not isinstance(results, list):
        return []
    ids = []
    for item in results:
        case = item.get("case") if isinstance(item, dict) else None
        case_id = case.get("id") if isinstance(case, dict) else None
        if isinstance(case_id, str):
            ids.append(case_id)
    return ids


def case_search_ids(conn: psycopg.Connection, run_id: str, tool: str) -> tuple[int, list[str]]:
    """한 run의 Case 검색 호출 수와, 성공한 호출의 결과에 실린 Case ID(중복 없이 호출 순서대로).

    다른 run의 호출은 읽지 않는다. 오류 줄은 호출 수에만 센다(#393).
    """
    rows = conn.execute(
        "SELECT outcome, output FROM agent_logs"
        " WHERE run_id = %s AND kind = 'tool' AND name = %s ORDER BY seq",
        (run_id, tool),
    ).fetchall()
    ids: dict[str, None] = {}
    for outcome, output in rows:
        if outcome != "error":
            ids.update(dict.fromkeys(case_ids_in(output)))
    return len(rows), list(ids)


def status_counts(conn: psycopg.Connection, hunt_ids: Sequence[str]) -> dict[str, int]:
    rows = conn.execute(
        "SELECT status, count(*) FROM hunts WHERE id = ANY(%s) GROUP BY status", (list(hunt_ids),)
    ).fetchall()
    return dict(rows)


# sha256("soc.l3.hunt.generate")의 앞 8바이트, signed big-endian.
# 생성 CLI와 워커가 같은 트랜잭션 잠금을 쓴다. 모델 호출은 잠금 밖이다.
GENERATE_LOCK_KEY = -1538278205668577514


def lock_generation(conn: psycopg.Connection) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (GENERATE_LOCK_KEY,))


def recent_hunts(
    conn: psycopg.Connection, *, since: datetime, limit: int | None = None
) -> list[dict[str, Any]]:
    """원본 기법과 출처. 저장 비교는 LIMIT NULL, 모델 입력은 최대 5건이다."""
    rows = conn.execute(
        "SELECT id, status, hypothesis, attack_techniques, details FROM hunts"
        " WHERE created_at >= %s AND status <> 'failed'"
        " ORDER BY created_at DESC, id DESC LIMIT %s",
        (since, limit),
    ).fetchall()
    keys = ("id", "status", "hypothesis", "attack_techniques", "details")
    return [dict(zip(keys, row, strict=True)) for row in rows]


def case_evidence(conn: psycopg.Connection, case_ids: Sequence[str]) -> tuple[set[str], list[str]]:
    """입력에 실린 Case → Incident → 최신 analysis_round 원본 ID. 누락은 별도로 반환한다."""
    evidence: set[str] = set()
    missing = []
    for case_id in dict.fromkeys(case_ids):
        case = conn.execute("SELECT incident_id FROM cases WHERE id = %s", (case_id,)).fetchone()
        row = (
            None
            if case is None
            else conn.execute(
                LATEST_ARTIFACT_SQL.format(columns="evidence_ids"), (case[0],)
            ).fetchone()
        )
        if row is None:
            missing.append(case_id)
        else:
            evidence.update(row[0])
    return evidence, missing
