"""룰이 못 다룬 이벤트의 LLM 정규화 워커와 사람이 쓰는 명령(#424, D-101).

대상은 정규화가 끝났지만 Base Event로 남은 이벤트 원본(`outcome = fallback`이고 사유가
unsupported_event_mapping·class_validation_failed)이다. 발급분(source = issued)과 failed 행은
넣지 않는다.
한 건의 흐름:

1. 같은 소스의 활성 매핑이 있으면 모델 없이 그것으로 같은 evt_를 다시 쓴다.
2. 없으면 `run_agent`(단계 norm, 태스크 norm_event)로 매핑을 받아 코드가 원문에 적용·검증한다.
   통과하면
   매핑을 저장(활성, 미확인)하고 그 원본을 다시 쓴다. 통과하지 못하면 오류(경로와 코드)를 다음 run의
   입력으로 넘겨 다시 시도한다. 원본당 최대 max_attempts번이고, 끝내 못 하면 gave_up이다.
3. 같은 서명이 연속으로 block_after_failures번 실패하면 blocked로 두고 사람이 unblock으로 푼다.

모델이 정규화한 결과는 같은 evt_를 class 0에서 다른 클래스로만 다시 쓴다(reprocess_event, D-073).
시도 상태와 임대는 event_llm_status에 있어 두 프로세스(python -m soc.agent, soc.pipeline)가
같은 원본을 동시에 집지 않는다. 일시 오류(rate limit·제공자 오류·취소)는 시도로 세지 않고 다시 한다.

명령(읽기 전용 목록 외에는 사람이 실행한다. 출력은 건수와 ID뿐이다):
    uv run python -m soc.normalize.llm list
    uv run python -m soc.normalize.llm review <매핑 ID> <이름>   # 사람이 확인했다고 표시한다
    uv run python -m soc.normalize.llm retire <매핑 ID>
    uv run python -m soc.normalize.llm reapply <매핑 ID>   # 그 매핑이 만든 행을 다시 정규화한다
    uv run python -m soc.normalize.llm retry --gave-up
    uv run python -m soc.normalize.llm unblock <서명>
"""

import argparse
import json
import logging
import os
import sys
import uuid
from collections.abc import Callable, Sequence
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from soc.agent.runner import run_agent
from soc.agent.types import AgentResult, AgentTask, TaskPrompt
from soc.api.db import DATABASE_URL_ENV
from soc.contracts import to_epoch_ms
from soc.normalize.config import LlmSettings, Settings, load_llm_settings, load_settings
from soc.normalize.llm_mapping import LlmMappings, Signature, evaluate, signature
from soc.normalize.mapping import RawRow, normalize
from soc.normalize.mask import mask_headers
from soc.normalize.ocsf_schema import Violation
from soc.normalize.reprocess import _read_raw, reprocess_event
from soc.normalize.store import load_active_mappings

logger = logging.getLogger("soc.normalize.llm")

STAGE = "norm"
TASK = "norm_event"
PROMPT_VERSION = "norm-event-v1"
PROMPT_TEXT = (
    "이 이벤트 원문은 룰이 정규화하지 못했다. 입력 데이터의 document를 OCSF 1.9.0으로 옮기는 "
    "매핑(event_mapping)을 만든다. 클래스와 속성은 도구로 확인한 정의만 쓴다."
)
# 모델이 고칠 수 없는 일시 오류는 시도로 세지 않는다
TRANSIENT = frozenset({"rate_limited", "provider_error", "cancelled", "log_error"})
# 모델에게 돌려줄 오류 목록의 최대 길이
MAX_ERRORS = 20
SCAN_LIMIT = 200
# ECS event.category → OCSF 카테고리(코드가 먼저 좁힌다, 계획 424 "방법" 6). 2(Findings)는 뺀다
CATEGORY_HINTS = {
    "network": (4,),
    "web": (4, 6),
    "email": (4, 6),
    "intrusion_detection": (4,),
    "threat": (4,),
    "authentication": (3,),
    "iam": (3,),
    "session": (3,),
    "file": (1,),
    "process": (1,),
    "registry": (1,),
    "driver": (1,),
    "malware": (1,),
    "host": (1, 5),
    "package": (1, 5),
    "configuration": (5,),
    "vulnerability": (5,),
    "api": (6,),
    "database": (6,),
}

_TARGETS = """
SELECT r.id, r.original_text, r.fetched_at
FROM raw_records r
JOIN normalize_status s ON s.raw_id = r.id
LEFT JOIN event_llm_status l ON l.raw_id = r.id
WHERE r.kind = 'event' AND s.status = 'succeeded' AND s.outcome = 'fallback'
  AND s.error_code IN ('unsupported_event_mapping', 'class_validation_failed')
  AND s.source IS DISTINCT FROM 'issued'
  AND (l.raw_id IS NULL OR (l.status = 'retry'
       AND (l.next_try_at IS NULL OR l.next_try_at <= now())))
  AND (l.lease_expires_at IS NULL OR l.lease_expires_at < now())
ORDER BY r.id
LIMIT %s
"""

_CLAIM = """
INSERT INTO event_llm_status (raw_id, signature, lease_owner, lease_expires_at)
VALUES (%(raw)s, %(sig)s, %(owner)s, now() + make_interval(secs => %(lease)s))
ON CONFLICT (raw_id) DO UPDATE
SET lease_owner = EXCLUDED.lease_owner, lease_expires_at = EXCLUDED.lease_expires_at,
    signature = EXCLUDED.signature
WHERE event_llm_status.status = 'retry'
  AND (event_llm_status.next_try_at IS NULL OR event_llm_status.next_try_at <= now())
  AND (event_llm_status.lease_expires_at IS NULL OR event_llm_status.lease_expires_at < now())
RETURNING attempts, last_errors
"""

_FINISH = """
UPDATE event_llm_status
SET status = %(status)s, attempts = attempts + %(counted)s,
    last_run_id = COALESCE(%(run)s, last_run_id),
    last_errors = %(errors)s, last_attempt_at = now(),
    next_try_at = CASE WHEN %(delay)s::int IS NULL THEN NULL
                       ELSE now() + make_interval(secs => %(delay)s::int) END,
    lease_owner = NULL, lease_expires_at = NULL
WHERE raw_id = %(raw)s AND lease_owner = %(owner)s
"""

_RUNS_TODAY = """
SELECT count(DISTINCT run_id) FROM agent_logs
WHERE stage = 'norm' AND started_at >= now() - interval '1 day'
"""

_SIGNATURE_FAILED = """
INSERT INTO event_llm_signatures (signature, consecutive_failures) VALUES (%s, 1)
ON CONFLICT (signature) DO UPDATE
SET consecutive_failures = event_llm_signatures.consecutive_failures + 1
RETURNING consecutive_failures
"""

_STORE_MAPPING = """
INSERT INTO event_llm_mappings (signature, variant, class_uid, mapping, run_id, sample_raw_id)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (signature, variant) WHERE status = 'active' DO NOTHING
RETURNING id
"""


class EventLlmWorker:
    """AgentWorker(soc.agent.types). poll이 대상 원본 ID를 내고 handle이 한 건을 처리한다."""

    stage = STAGE
    name = "event_llm"

    def __init__(
        self,
        database_url: str,
        settings: Settings,
        llm: LlmSettings,
        run: Callable[[AgentTask], AgentResult] = run_agent,
    ) -> None:
        self._url = database_url
        self._settings = settings
        self._llm = llm
        self._run = run
        self._owner = uuid.uuid4().hex

    # --- 대상 고르기 ---

    def poll(self, limit: int) -> Sequence[str]:
        """처리할 원본 ID. 모델이 필요한 것은 서명마다 하나만 내고, 하루 상한이 차면 내지 않는다.

        같은 서명의 나머지는 그 대표가 매핑을 저장한 뒤 모델 없이 다시 쓰이므로 지금은 내지 않는다.
        이미 활성 매핑이 있는 서명의 원본은 모델 없이 처리되므로 남는 자리에 채운다.
        """
        with self._connect() as conn:
            full = self._runs_today(conn) >= self._llm.max_runs_per_day
            mappings = load_active_mappings(conn)
            needs_model: dict[str, str] = {}
            cheap: list[str] = []
            for row in conn.execute(_TARGETS, (SCAN_LIMIT,)).fetchall():
                raw = _row(row)
                found = self._signature(raw)
                if found is None or self._blocked(conn, found.base, raw.id):
                    continue
                if mappings.find(found) is not None:
                    cheap.append(raw.id)
                elif not full:
                    needs_model.setdefault(found.base, raw.id)
        return [*needs_model.values(), *cheap][:limit]

    # --- 한 건 ---

    def handle(self, subject_id: str) -> None:
        with self._connect() as conn:
            raw = _read_raw(conn, subject_id)
            if raw is None or not self._still_a_target(conn, raw.id):
                return
            found = self._signature(raw)
            if found is None or self._blocked(conn, found.base, raw.id):
                return
            claimed = conn.execute(
                _CLAIM,
                {
                    "raw": raw.id,
                    "sig": found.base,
                    "owner": self._owner,
                    "lease": self._llm.lease_seconds,
                },
            ).fetchone()
            if claimed is None:
                return  # 다른 프로세스가 맡았거나 아직 다음 시도 시각 전이다
            try:
                self._process(conn, raw, found, claimed[0], list(claimed[1]))
            finally:  # 예외가 나도 임대를 풀어 다음 라운드가 다시 집게 한다
                conn.execute(
                    "UPDATE event_llm_status SET lease_owner = NULL, lease_expires_at = NULL"
                    " WHERE raw_id = %s AND lease_owner = %s",
                    (raw.id, self._owner),
                )

    def _process(
        self,
        conn: psycopg.Connection,
        raw: RawRow,
        found: Signature,
        attempts: int,
        errors: list[str],
    ) -> None:
        mappings = load_active_mappings(conn)
        stored = mappings.find(found)
        if stored is not None:
            reprocess_event(self._settings, conn, raw.id, mappings)
            if self._mapped(conn, raw.id):
                self._finish(conn, raw.id, "done", 0, None, [], None)
                return
            if stored.variant != "":  # 이 문서 모양의 매핑이 이미 있는데도 맞지 않는다
                self._finish(conn, raw.id, "gave_up", 0, None, [], None)
                return
        if self._runs_today(conn) >= self._llm.max_runs_per_day:
            self._finish(conn, raw.id, "retry", 0, None, errors, self._llm.retry_delay_seconds)
            return
        result = self._run(self._task(raw, attempts, errors))
        if not result.ok:
            self._after_failed_run(conn, raw, found, result, attempts, errors)
            return
        evaluated = evaluate(raw, result.output)
        if evaluated.result is None:
            self._counted_failure(
                conn, raw, found, result.run_id, attempts, _errors(evaluated.violations)
            )
            return
        variant = "" if mappings.find(Signature(found.base, "")) is None else found.variant
        stored_id = conn.execute(
            _STORE_MAPPING,
            (
                found.base,
                variant,
                result.output["class_uid"],
                Jsonb(result.output),
                result.run_id,
                raw.id,
            ),
        ).fetchone()
        mappings = load_active_mappings(conn)
        reprocess_event(self._settings, conn, raw.id, mappings)
        if stored_id is None or not self._mapped(conn, raw.id):
            # 저장한 뒤 다시 쓰지 못했다(하락 방지·검증). 시도로 센다
            self._counted_failure(
                conn, raw, found, result.run_id, attempts, ["document checked_failed"]
            )
            return
        conn.execute("DELETE FROM event_llm_signatures WHERE signature = %s", (found.base,))
        self._finish(conn, raw.id, "done", 1, result.run_id, [], None)

    def _after_failed_run(
        self,
        conn: psycopg.Connection,
        raw: RawRow,
        found: Signature,
        result: AgentResult,
        attempts: int,
        errors: list[str],
    ) -> None:
        failure = result.failure or "provider_error"
        if failure in TRANSIENT:
            delay = 0 if failure == "cancelled" else self._llm.retry_delay_seconds
            self._finish(conn, raw.id, "retry", 0, result.run_id, errors, delay)
            return
        self._counted_failure(conn, raw, found, result.run_id, attempts, [f"(run) {failure}"])

    def _counted_failure(
        self,
        conn: psycopg.Connection,
        raw: RawRow,
        found: Signature,
        run_id: str | None,
        attempts: int,
        errors: list[str],
    ) -> None:
        """시도 하나를 세고 서명의 연속 실패를 올린다. 한도를 넘으면 gave_up·blocked다."""
        failures = conn.execute(_SIGNATURE_FAILED, (found.base,)).fetchone()[0]
        blocked = failures >= self._llm.block_after_failures
        if blocked:
            conn.execute(
                "UPDATE event_llm_signatures SET blocked_at = now()"
                " WHERE signature = %s AND blocked_at IS NULL",
                (found.base,),
            )
        # 이 원본의 시도가 다 찼으면 gave_up이 먼저다. 서명 차단은 다른 원본에도 적용된다
        if attempts + 1 >= self._llm.max_attempts:
            status = "gave_up"
        else:
            status = "blocked" if blocked else "retry"
        self._finish(conn, raw.id, status, 1, run_id, errors, None)

    def _finish(
        self,
        conn: psycopg.Connection,
        raw_id: str,
        status: str,
        counted: int,
        run_id: str | None,
        errors: list[str],
        delay: int | None,
    ) -> None:
        conn.execute(
            _FINISH,
            {
                "status": status,
                "counted": counted,
                "run": run_id,
                "errors": errors[:MAX_ERRORS],
                "delay": delay,
                "raw": raw_id,
                "owner": self._owner,
            },
        )

    # --- 모델 입력 ---

    def _task(self, raw: RawRow, attempts: int, errors: list[str]) -> AgentTask:
        return AgentTask(
            stage=STAGE,  # type: ignore[arg-type]
            task=TASK,
            prompt=TaskPrompt(PROMPT_TEXT, PROMPT_VERSION),
            data=self._data(raw, attempts, errors),
            output_contract="event_mapping",
            cited_ids=lambda output: [],
            subject_type="raw",
            subject_id=raw.id,
            attempt=attempts + 1,
        )

    def _data(self, raw: RawRow, attempts: int, errors: list[str]) -> dict[str, Any]:
        """모델 입력. 원문은 민감 헤더를 가린 사본이고 길면 잘라 표시한다. 오류는 경로와 코드다."""
        source = raw.original.get("_source")
        document = mask_headers(source if isinstance(source, dict) else {})
        text = json.dumps(document, ensure_ascii=False)
        data: dict[str, Any] = {"index": _index(raw), "attempt": attempts + 1}
        if len(text) <= self._llm.sample_max_chars:
            data["document"] = document
        else:
            data["document_text"] = text[: self._llm.sample_max_chars]
            data["document_truncated"] = True
            data["document_chars"] = len(text)
        data["hints"] = _hints(document)
        if errors:
            data["previous_errors"] = errors[:MAX_ERRORS]
        return data

    # --- 도우미 ---

    def _signature(self, raw: RawRow) -> Signature | None:
        try:
            rule = normalize(raw).source or "unknown"  # 룰만으로 본 이름. 매핑은 보지 않는다
        except Exception:  # Base Event도 못 만드는 문서는 대상이 아니다
            return None
        return signature(raw.original, rule)

    def _blocked(self, conn: psycopg.Connection, base: str, raw_id: str) -> bool:
        row = conn.execute(
            "SELECT blocked_at IS NOT NULL FROM event_llm_signatures WHERE signature = %s", (base,)
        ).fetchone()
        if row is None or not row[0]:
            return False
        conn.execute(
            "INSERT INTO event_llm_status (raw_id, status, signature) VALUES (%s, 'blocked', %s)"
            " ON CONFLICT (raw_id) DO UPDATE SET status = 'blocked', signature = EXCLUDED.signature"
            " WHERE event_llm_status.status = 'retry'",
            (raw_id, base),
        )
        return True

    def _still_a_target(self, conn: psycopg.Connection, raw_id: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM normalize_status WHERE raw_id = %s AND status = 'succeeded'"
            " AND outcome = 'fallback'"
            " AND error_code IN ('unsupported_event_mapping', 'class_validation_failed')"
            " AND source IS DISTINCT FROM 'issued'",
            (raw_id,),
        ).fetchone()
        return row is not None

    def _mapped(self, conn: psycopg.Connection, raw_id: str) -> bool:
        row = conn.execute(
            "SELECT mapping_id FROM normalize_status WHERE raw_id = %s", (raw_id,)
        ).fetchone()
        return row is not None and row[0] is not None

    def _runs_today(self, conn: psycopg.Connection) -> int:
        return conn.execute(_RUNS_TODAY).fetchone()[0]

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(
            self._url, autocommit=True, connect_timeout=self._settings.connect_timeout_seconds
        )


def _row(row: tuple[Any, ...]) -> RawRow:
    return RawRow(
        id=row[0], kind="event", original=json.loads(row[1]), fetched_at=to_epoch_ms(row[2])
    )


def _index(raw: RawRow) -> str:
    index = raw.original.get("_index")
    return index if isinstance(index, str) else ""


def _hints(document: dict[str, Any]) -> dict[str, Any]:
    """ECS event.category·event.type에서 좁힌 OCSF 카테고리. 모델은 목록 도구의 category로 쓴다."""
    event = document.get("event") if isinstance(document.get("event"), dict) else {}
    category = _strings(document.get("event.category", event.get("category")))
    kind = _strings(document.get("event.type", event.get("type")))
    categories = sorted({c for name in category for c in CATEGORY_HINTS.get(name, ())})
    return {"ecs_category": category, "ecs_type": kind, "ocsf_categories": categories}


def _strings(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value]
    return [item[:40] for item in items if isinstance(item, str)][:5]


def _errors(violations: list[Violation]) -> list[str]:
    """모델에게 돌려줄 오류. 경로와 코드만 담는다(원문 값은 밖에서 온 문자열이다).

    검증 오류를 앞에 두고, 원문에 없어 떨어진 항목(from_missing)은 뒤에 둔다.
    """
    ordered = sorted(violations, key=lambda v: v.code == "from_missing")
    return [f"{v.path or '(root)'} {v.code}" for v in ordered][:MAX_ERRORS]


def build_worker(config: dict[str, Any]) -> EventLlmWorker:
    """실행기가 부르는 등록 함수. 환경변수 DATABASE_URL이 필요하다."""
    url = os.environ.get(DATABASE_URL_ENV)
    if not url:
        raise ValueError(f"{DATABASE_URL_ENV}가 필요하다")
    return EventLlmWorker(url, load_settings(), load_llm_settings())


# --- 사람이 쓰는 명령 ---


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m soc.normalize.llm")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    review = sub.add_parser("review")
    review.add_argument("mapping_id", type=int)
    review.add_argument("name")
    sub.add_parser("retire").add_argument("mapping_id", type=int)
    sub.add_parser("reapply").add_argument("mapping_id", type=int)
    retry = sub.add_parser("retry")
    retry.add_argument("--gave-up", action="store_true", required=True)
    sub.add_parser("unblock").add_argument("signature")
    args = parser.parse_args(argv)
    url = os.environ.get(DATABASE_URL_ENV)
    if not url:
        print(f"환경변수 {DATABASE_URL_ENV}가 필요하다", file=sys.stderr)
        return 2
    try:
        settings = load_settings()
        with psycopg.connect(url, autocommit=True, connect_timeout=5) as conn:
            for line in _command(conn, settings, args):
                print(line)
    except (psycopg.Error, ValueError) as exc:
        print(f"실패({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


def _command(conn: psycopg.Connection, settings: Settings, args: argparse.Namespace) -> list[str]:
    if args.command == "list":
        return _list(conn)
    if args.command == "review":
        changed = conn.execute(
            "UPDATE event_llm_mappings SET reviewed_by = %s WHERE id = %s",
            (args.name, args.mapping_id),
        ).rowcount
        return [f"확인 표시 {changed}건"]
    if args.command == "retire":
        changed = conn.execute(
            "UPDATE event_llm_mappings SET status = 'retired', retired_at = now(),"
            " retired_reason = 'manual' WHERE id = %s AND status = 'active'",
            (args.mapping_id,),
        ).rowcount
        return [f"폐기 {changed}건"]
    if args.command == "reapply":
        return _reapply(conn, settings, args.mapping_id)
    if args.command == "retry":
        # 그 서명의 차단·연속 실패도 함께 풀어야 다시 집힌다
        conn.execute(
            "DELETE FROM event_llm_signatures WHERE signature IN"
            " (SELECT signature FROM event_llm_status WHERE status = 'gave_up')"
        )
        changed = conn.execute(
            "UPDATE event_llm_status SET status = 'retry', attempts = 0, last_errors = '{}',"
            " next_try_at = NULL WHERE status = 'gave_up'"
        ).rowcount
        return [f"gave_up 원본 {changed}건을 다시 시도 대상으로 돌렸다"]
    conn.execute("DELETE FROM event_llm_signatures WHERE signature = %s", (args.signature,))
    changed = conn.execute(
        "UPDATE event_llm_status SET status = 'retry', attempts = 0, last_errors = '{}',"
        " next_try_at = NULL WHERE status = 'blocked' AND signature = %s",
        (args.signature,),
    ).rowcount
    return [f"차단을 풀고 원본 {changed}건을 다시 시도 대상으로 돌렸다"]


def _list(conn: psycopg.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT id, status, class_uid, uses, consecutive_failures, reviewed_by IS NOT NULL,"
        " signature"
        " FROM event_llm_mappings ORDER BY id"
    ).fetchall()
    lines = [
        f"매핑 {r[0]} {r[1]} class={r[2]} uses={r[3]} failures={r[4]} "
        f"확인={'예' if r[5] else '아니오'} {r[6]}"
        for r in rows
    ]
    states = conn.execute(
        "SELECT status, count(*) FROM event_llm_status GROUP BY status ORDER BY status"
    ).fetchall()
    blocked = conn.execute(
        "SELECT signature FROM event_llm_signatures WHERE blocked_at IS NOT NULL ORDER BY signature"
    ).fetchall()
    return [
        *lines,
        "원본 상태 " + " ".join(f"{s}={n}" for s, n in states),
        *(f"차단 {b[0]}" for b in blocked),
    ]


def _reapply(conn: psycopg.Connection, settings: Settings, mapping_id: int) -> list[str]:
    """그 매핑이 만든 행을 지금의 룰과 활성 매핑으로 다시 정규화한다(하락·발급분은 건너뛴다)."""
    raw_ids = [
        r[0]
        for r in conn.execute(
            "SELECT raw_id FROM normalize_status WHERE mapping_id = %s ORDER BY raw_id",
            (mapping_id,),
        ).fetchall()
    ]
    mappings: LlmMappings = load_active_mappings(conn)
    changed = skipped = 0
    for raw_id in raw_ids:
        result = reprocess_event(settings, conn, raw_id, mappings)
        changed += result.changed
        skipped += sum(result.skipped.values())
    return [f"대상 {len(raw_ids)}건 다시 쓴 것 {changed} 건너뛴 것 {skipped}"]


if __name__ == "__main__":
    sys.exit(main())
