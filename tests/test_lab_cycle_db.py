"""랩 ELK 모양으로 파이프 한 바퀴를 확인한다(#264, db 마커).

서버(Azure 랩) 시험 전에 단계 사이의 어긋남을 잡는 것이 목적이다. 판정 품질은 보지 않는다.

- 샘플: tests/fixtures/lab_cycle/의 손으로 만든 ELK 검색 응답. 랩에서 확인한 사실로 만들었다
  (Filebeat가 filebeat-*로 보냄, nginx ECS 필드 4개, Elastic Security 룰 query 9 + threshold 3,
  MITRE는 tags에만). event.dataset 값, 데이터 스트림 _index 모양, threshold 알럿 문서 모양은
  가정이다(docs/notes/264-lab-cycle.md).
- 흐름: 가짜 ELK → 수집 → 정규화 → Ticket(auto) → L1(가짜 모델로 run_agent, get_alert 도구) →
  L2 분류(가짜 임베더·메모리 벡터 저장소, recent) → L2 분석(가짜 실행) → Incident Artifact.
- 시각은 모두 고정한 NOW로 준다(시간 창 비교가 실행 날짜에 따라 달라지지 않게).
"""

import json
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from conftest import HiddenUrl
from fake_elk import FakeElk, make_settings, respond
from fake_embedder import FakeEmbedder
from fake_model import FakeModel
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from test_agent_core import CONFIG, no_sleep
from tool_helpers import parse

from soc.agent import AgentResult, AgentTask
from soc.agent.agent_log import PostgresLogSink
from soc.agent.runner import run_task
from soc.contracts import to_datetime, validate_contract
from soc.db.migrate import migrate
from soc.ids import new_id
from soc.ingest.config import Source
from soc.ingest.run import run as ingest_run
from soc.l1.judge import L1Worker
from soc.l1.ticketing import run as ticketing_run
from soc.l2.analyze.worker import L2AnalyzeWorker
from soc.l2.branch.index import L2IndexWorker
from soc.l2.branch.runtime import BranchService
from soc.l2.branch.worker import L2BranchWorker
from soc.l2.config import AnalyzeSettings, BranchSettings
from soc.l3.config import load_config as load_l3_config
from soc.l3.hunt import store as hunt_store
from soc.l3.hunt.settings import read_hunt_settings
from soc.l3.hunt.verify import HuntVerifier
from soc.normalize.config import Settings as NormalizeSettings
from soc.normalize.run import run as normalize_run
from soc.ticketing import TicketingPolicy
from soc.tools import default_registry

pytestmark = pytest.mark.db

FIXTURES = Path(__file__).parent / "fixtures" / "lab_cycle"
LOOKUP = json.loads(
    (Path(__file__).parent / "fixtures" / "l2" / "lookup.json").read_text(encoding="utf-8")
)["zero"]
NOW_MS = 1_793_847_600_000  # 2026-11-05T03:00:00Z. 샘플 알럿·이벤트보다 1시간쯤 뒤
NOW = to_datetime(NOW_MS)
ATTACK_MS = 1_793_844_000_000  # 2026-11-05T02:00:00Z. 샘플의 첫 공격 요청 시각

ALERT_SOURCE = Source(kind="alert", key=".alerts-security.alerts-default", time_field="@timestamp")
EVENT_SOURCE = Source(kind="event", key="filebeat-*", time_field="@timestamp")
NORMALIZE = NormalizeSettings(
    batch_size=200, lease_seconds=600, connect_timeout_seconds=5, asset_statement_timeout_ms=5000
)
DEFAULT_POLICY = TicketingPolicy(mode="default", scenarios=())
BRANCH = BranchSettings(candidate_window_ms=86_400_000, max_candidates=5, max_incident_tickets=10)
ANALYZE = AnalyzeSettings(
    lookback_ms=86_400_000,
    max_failures=3,
    failure_retry_cooldown_ms=3_600_000,
)
L1_CONFIG = {**CONFIG, "tools": {**CONFIG["tools"], "allowed": {"l1": ["get_alert"]}}}
READER = "soc_agent_reader"

QUERY_RULE = "Lab web SQL injection attempt"
LOGIN_RULE = "Lab login brute force"
WAF_RULE = "Lab WAF repeated block"


def search_response(name: str) -> httpx.Response:
    """tests/fixtures/lab_cycle/의 검색 응답 하나. 인자 name은 파일 이름이다."""
    return respond(200, json.loads((FIXTURES / name).read_text(encoding="utf-8")))


def ok(output: dict[str, Any]) -> AgentResult:
    """가짜 실행이 돌려줄 성공 결과. 인자 output은 계약 모양의 출력이다."""
    return AgentResult(
        ok=True,
        output=output,
        failure=None,
        detail=None,
        run_id=new_id("run"),
        cited_evidence_ids=list(output.get("evidence_ids", [])),
    )


@pytest.fixture
def db(temp_database: HiddenUrl) -> HiddenUrl:
    migrate(temp_database)
    return temp_database


@pytest.fixture
def conn(db: HiddenUrl) -> Iterator[psycopg.Connection]:
    # 단계 코드에 넘기는 연결이라 기본(튜플) 행으로 둔다. 확인 쿼리는 q()로 dict 행을 읽는다.
    with psycopg.connect(db, autocommit=True) as connection:
        yield connection


@pytest.fixture
def reader_url(db: HiddenUrl, monkeypatch: pytest.MonkeyPatch) -> Iterator[HiddenUrl]:
    """L1 도구(get_alert)가 접속할 soc_agent_reader 멤버 임시 LOGIN 역할. 끝나면 지운다."""
    name = f"soc_test_reader_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(16)
    with psycopg.connect(db, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE {}").format(
                sql.Identifier(name), sql.Literal(password), sql.Identifier(READER)
            )
        )
    url = HiddenUrl(make_conninfo(db, user=name, password=password))
    monkeypatch.setenv("AGENT_DATABASE_URL", url)
    try:
        yield url
    finally:
        with psycopg.connect(db, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name)))


def q(conn: psycopg.Connection, query: str, params: tuple[Any, ...] = ()) -> psycopg.Cursor:
    """확인용 쿼리를 dict 행 커서로 실행한다. query는 이 파일의 상수 문장이다."""
    return conn.cursor(row_factory=dict_row).execute(query, params)


# 단계


def ingest_once(conn: psycopg.Connection) -> list[Any]:
    """가짜 ELK로 수집을 한 번 돌린다. 두 번째 실행에도 같은 문서를 다시 돌려준다(겹침 재현)."""
    fake = FakeElk(
        {
            ALERT_SOURCE.key: [search_response("alerts.json")],
            EVENT_SOURCE.key: [search_response("events.json")],
        }
    )
    settings = make_settings(ALERT_SOURCE, EVENT_SOURCE, page_size=500)
    with fake.client() as client:
        return ingest_run(settings, conn, client)


def l1_run(db: str) -> Any:
    """L1 실행 함수. 작업마다 가짜 모델이 get_alert로 첫 Alert를 읽고 malicious로 판정한다."""

    def run(task: AgentTask) -> AgentResult:
        alert_id = task.allowed_evidence_ids[0]

        def cite(outputs: list[str]) -> dict[str, Any]:
            return {
                "decision": "malicious",
                "confidence": 0.9,
                "reason": "도구로 읽은 Alert가 웹 공격 룰과 맞다",
                "evidence_ids": [alert_id, parse(outputs[0])["call_id"]],
                # 모델 출력에는 siem_refs가 있다(#382). 코드가 저장 전에 뗀다
                "siem_refs": [],
                "decided_at": NOW_MS,
            }

        model = FakeModel(
            {
                "steps": [
                    {"tool_call": {"name": "get_alert", "arguments": {"id": alert_id}}},
                    {"final_fn": cite},
                ]
            }
        )
        return run_task(
            task,
            model=model,
            model_name="fake-model",
            log_sink=PostgresLogSink(db),
            config=L1_CONFIG,
            registry=default_registry(),
            sleep=no_sleep,
        )

    return run


def branch_run(task: AgentTask) -> AgentResult:
    """L2 분류 실행 함수. 후보가 있으면 첫 후보 Incident를 고른다."""
    return ok(
        {
            "decision": "existing",
            "incident_id": task.data["candidates"][0]["incident_id"],
            "confidence": 0.9,
            "reason": "같은 웹 서버를 노린 공격이다",
            "similar_ticket_ids": [],
        }
    )


def analyze_run(task: AgentTask, db: str) -> AgentResult:
    """L2 분석 실행 함수. 조사와 보고서 모두 허용된 Alert 하나를 근거로 든다."""
    alert_id = next(i for i in task.allowed_evidence_ids if i.startswith("alt_"))
    if task.task == "l2_investigate":
        timeline = [
            {
                "time": ATTACK_MS,
                "summary": "게시판에 SQL 주입 요청이 들어왔다",
                "evidence_ids": [alert_id],
            }
        ]
        result = ok(
            {
                "timeline": timeline,
                "entities": [],
                "evidence_ids": [alert_id],
                "siem_refs": [],
            }
        )
        window = task.data["window"]
        PostgresLogSink(db).write(
            [
                {
                    **LOOKUP,
                    "id": new_id("agl"),
                    "run_id": result.run_id,
                    "stage": "l2",
                    "subject_type": "incident",
                    "subject_id": task.subject_id,
                    "seq": 1,
                    "kind": "tool",
                    "input": {
                        "target": "evidence",
                        "start_ms": window["from"],
                        "end_ms": window["to"],
                    },
                    "tokens_in": None,
                    "tokens_out": None,
                    "started_at": NOW_MS,
                    "duration_ms": 1,
                    "details": {},
                }
            ]
        )
        return result
    return ok(
        {
            "verdict": "attempted",
            "title": "웹 게시판 대상 SQL 인젝션 시도",
            "summary": "웹 게시판을 노린 공격 시도가 있었다",
            "assessed_severity": 4,
            "techniques": [],
            "impact": "확인된 피해 없음",
            "cause": "공개 웹 게시판",
            "further_risk": "같은 출발지의 반복 시도",
            "recommendations": [
                {
                    "kind": "detection",
                    "priority": "medium",
                    "title": "반복 차단 탐지",
                    "detail": "같은 출발지의 반복 차단을 탐지한다",
                    "rationale": "같은 출발지가 반복해서 차단됐다",
                },
                {
                    "kind": "response",
                    "priority": "low",
                    "title": "출발지 차단 검토",
                    "detail": "담당자가 출발지 차단 여부를 검토한다",
                    "rationale": "공격 시도가 반복됐다",
                },
            ],
            "evidence_ids": [alert_id],
        }
    )


class NoMatchStore:
    """색인 쓰기는 보존하고 이 랩 사례에는 유사 Ticket을 반환하지 않는다."""

    def __init__(self) -> None:
        self.points: dict[str, dict[str, Any]] = {}

    def exists(self) -> bool:
        return True

    def count(self, filters: dict[str, Any] | None = None) -> int:
        # 필터가 있으면 payload가 모든 조건과 같은 point만 센다. 비연결 point도 담겨 있다.
        return sum(
            all(point.get(key) == value for key, value in (filters or {}).items())
            for point in self.points.values()
        )

    def upsert(self, point_id: str, _vector: list[float], payload: dict[str, Any]) -> None:
        self.points[point_id] = payload

    def search(self, *_args: Any, **_kwargs: Any) -> tuple[()]:
        return ()


def branch_service() -> BranchService:
    return BranchService(FakeEmbedder(), NoMatchStore())


def branch_worker(db: str, service: BranchService) -> L2BranchWorker:
    return L2BranchWorker(db, BRANCH, run=branch_run, clock=lambda: NOW, service=service)


def drain_branch(db: str, service: BranchService) -> int:
    """색인 워커와 분류 워커를 순서대로 실행한다."""
    index = L2IndexWorker(db, None, service=service)
    branch = branch_worker(db, service)
    ids = branch.poll(100)
    for ticket_id in ids:
        drain(index)
        branch.handle(ticket_id)
    return len(ids)


def drain(worker: Any) -> int:
    """worker가 poll로 받은 대상을 모두 handle한다. 처리한 수를 돌려준다."""
    ids = worker.poll(100)
    for subject_id in ids:
        worker.handle(subject_id)
    return len(ids)


def counts(conn: psycopg.Connection) -> dict[str, int]:
    tables = ("raw_records", "alerts", "events", "tickets", "incidents", "incident_artifacts")
    return {t: q(conn, f"SELECT count(*) AS n FROM {t}").fetchone()["n"] for t in tables}


def alert_by_title(conn: psycopg.Connection, title: str) -> dict[str, Any]:
    return q(conn, "SELECT * FROM alerts WHERE title = %s", (title,)).fetchone()


# 테스트


def test_lab_shaped_alert_flows_to_incident_artifact_and_rerun_adds_nothing(
    db: HiddenUrl, conn: psycopg.Connection, reader_url: HiddenUrl
) -> None:
    # 1 수집: 알럿 alias와 filebeat-*
    results = ingest_once(conn)
    assert [(r.name, r.inserted, r.failure) for r in results] == [
        ("alert:.alerts-security.alerts-default", 4, None),
        ("event:filebeat-*", 5, None),
    ]
    outcomes = q(conn, "SELECT outcome FROM ingest_runs ORDER BY id").fetchall()
    assert [row["outcome"] for row in outcomes] == ["ok", "ok"]

    # 2 정규화: 알럿 4건만. 이벤트는 정규화하지 않는다(#382, D-085)
    normalized = normalize_run(NORMALIZE, conn, "lab-cycle")
    assert (normalized.succeeded, normalized.failed) == (4, 5)
    assert normalized.failures == {"validation_failed": 5}
    # 이벤트 원본은 남아 있고 Event 행은 생기지 않는다. 근거가 필요하면 조사 중 심에서
    # 찾아 발급한다(soc.evidence.issue). 수리카타처럼 매핑표가 없던 소스도 그 경로로 쓴다
    assert q(conn, "SELECT count(*) AS n FROM events").fetchone()["n"] == 0
    rejected = q(
        conn,
        "SELECT r.original_text::jsonb ->> '_id' AS source_id FROM raw_records r"
        " JOIN normalize_status s ON s.raw_id = r.id WHERE s.status = 'failed'"
        " ORDER BY source_id",
    ).fetchall()
    assert [row["source_id"] for row in rejected] == [
        "lab-modsec-0001",
        "lab-nginx-0001",
        "lab-nginx-0002",
        "lab-nginx-0003",
        "lab-suricata-0001",
    ]

    query_alert = alert_by_title(conn, QUERY_RULE)
    assert query_alert["rule_id"] == "lab-rule-web-sqli"
    assert {"type": "ip", "value": "203.0.113.10", "role": "src"} in query_alert["entities"]
    # threshold 알럿에 original_time이 없으면 @timestamp(02:03)를 쓴다
    login_alert = alert_by_title(conn, LOGIN_RULE)
    assert login_alert["time"] == to_datetime(1_793_844_180_000)
    # WAF 반복차단: 묶음 필드가 transaction.client_ip뿐이라 ip Entity가 없다(발견한 문제)
    waf_alert = alert_by_title(conn, WAF_RULE)
    assert [e for e in waf_alert["entities"] if e["type"] == "ip"] == []

    # 3 Ticket(auto): Alert 4건 → Ticket(new) 4건
    ticketed = ticketing_run(conn, DEFAULT_POLICY, clock=lambda: NOW_MS)
    assert (ticketed.candidates, ticketed.created, ticketed.failed) == (4, 4, 0)

    # 4 L1: 가짜 모델이 get_alert로 읽고 판정 → escalated
    l1 = L1Worker(db, 0.8, run=l1_run(db), clock=lambda: NOW)
    assert drain(l1) == 4
    statuses = q(conn, "SELECT status, count(*) AS n FROM tickets GROUP BY status").fetchall()
    assert {row["status"]: row["n"] for row in statuses} == {"escalated": 4}
    tool_rows = q(
        conn,
        "SELECT count(*) AS n FROM agent_logs WHERE kind = 'tool' AND stage = 'l1'"
        " AND name = 'get_alert' AND outcome = 'ok'",
    ).fetchone()
    assert tool_rows["n"] == 4

    # 5 L2 분류: 공유 엔티티 경로가 없으므로 Ticket별로 Incident를 만든다
    service = branch_service()
    assert drain_branch(db, service) == 4
    incidents = q(conn, "SELECT * FROM incidents").fetchall()
    assert len(incidents) == 4
    assert all(len(incident["ticket_ids"]) == 1 for incident in incidents)
    assert all(incident["status"] == "analyzing" for incident in incidents)

    # 6 L2 분석: Incident별로 Artifact 하나씩 생성한다
    analyzer = L2AnalyzeWorker(
        db,
        ANALYZE,
        max_range_days=7,
        asset_statement_timeout_ms=5000,
        attack_version="20.0",
        run=lambda task: analyze_run(task, str(db)),
        clock=lambda: NOW,
    )
    assert drain(analyzer) == 4
    lookup_rows = q(
        conn,
        "SELECT count(*) AS n FROM agent_logs WHERE stage = 'l2' AND kind = 'tool'"
        " AND name = 'query_siem' AND outcome = 'ok'",
    ).fetchone()
    assert lookup_rows["n"] == 4
    reviewed = q(conn, "SELECT status FROM incidents").fetchall()
    assert all(incident["status"] == "awaiting_review" for incident in reviewed)
    artifacts = q(conn, "SELECT * FROM incident_artifacts").fetchall()
    assert len(artifacts) == 4 and all(row["verdict"] == "attempted" for row in artifacts)

    first = counts(conn)
    assert first == {
        "raw_records": 9,
        "alerts": 4,
        "events": 0,  # 이벤트는 정규화하지 않는다(#382)
        "tickets": 4,
        "incidents": 4,
        "incident_artifacts": 4,
    }

    # 2회차: 같은 명령을 다시 돌려도 늘지 않는다
    again = ingest_once(conn)
    assert [(r.inserted, r.failure) for r in again] == [(0, None), (0, None)]
    assert normalize_run(NORMALIZE, conn, "lab-cycle").claimed == 0
    assert ticketing_run(conn, DEFAULT_POLICY, clock=lambda: NOW_MS).created == 0
    assert drain(L1Worker(db, 0.8, run=l1_run(db), clock=lambda: NOW)) == 0
    assert drain(branch_worker(db, service)) == 0
    assert drain(analyzer) == 0
    assert counts(conn) == first


def test_l3_ticket_from_lab_records_enters_l2_branch(
    db: HiddenUrl, conn: psycopg.Connection, default_config_dir: Path
) -> None:
    ingest_once(conn)
    normalize_run(NORMALIZE, conn, "lab-cycle")
    query_alert = alert_by_title(conn, QUERY_RULE)

    hunt = {
        "id": new_id("hnt"),
        "hunt_run_id": new_id("hrn"),
        "status": "pending",
        "hypothesis": "공개 웹 게시판의 입력 값으로 SQL 주입을 시도했다",
        "attack_techniques": ["T1190"],
        "confidence": None,
        "reason": None,
        "evidence_ids": [],
        "entities": [],
        "attempts": 0,
        "verified_at": None,
        "created_at": NOW_MS - 3_600_000,
        "updated_at": NOW_MS - 3_600_000,
        "details": {},
    }
    validate_contract("hunt", hunt)
    with conn.transaction():
        hunt_store.insert_hunts(conn, [hunt])

    verification = {
        "result": "confirmed",
        "confidence": 0.9,
        "reason": "같은 출발지의 SQL 주입 알럿이 있다",
        "evidence_ids": [query_alert["id"]],
        "entities": [],
    }
    settings = read_hunt_settings(load_l3_config(default_config_dir)["l3"])
    HuntVerifier(db, settings, run=lambda task: ok(verification), clock=lambda: NOW).handle(
        hunt["id"]
    )
    ticket = q(conn, "SELECT * FROM tickets WHERE hunt_id = %s", (hunt["id"],)).fetchone()
    assert (ticket["origin"], ticket["status"]) == ("l3", "escalated")

    assert drain_branch(db, branch_service()) == 1
    ticket = q(conn, "SELECT * FROM tickets WHERE id = %s", (ticket["id"],)).fetchone()
    assert ticket["status"] == "linked"
    incident = q(conn, "SELECT * FROM incidents").fetchone()
    assert incident["ticket_ids"] == [ticket["id"]]
    assert incident["status"] == "analyzing"
