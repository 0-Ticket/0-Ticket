"""L3 가설 헌팅의 저장 규칙과 상태 전이를 실제 PostgreSQL로 확인한다(#223, db 마커).

실행 함수는 두 가지를 넣는다. 가짜 실행 결과(AgentResult를 바로 돌려줌)는 상태 전이·Ticket을,
run_task + 가짜 모델 + 가짜 도구(레지스트리, #211)는 Agent Log·data 주입·근거 장부를 거친
종단 흐름을 확인한다.
"""

import copy
import functools
import json
import secrets
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from case_search_helpers import NAME as CASE_TOOL
from case_search_helpers import QUERY as CASE_QUERY
from case_search_helpers import SERVICE as CASE_SERVICE
from case_search_helpers import FakeDb, VectorEmbedder, cid, make_service
from fake_model import FakeModel, tool_outputs
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
from tool_helpers import parse

from soc.agent import AgentResult, AgentTask
from soc.agent.agent_log import MemoryLogSink, PostgresLogSink
from soc.agent.config import load_config as load_agent_config
from soc.agent.config import load_full_config
from soc.agent.runner import run_task
from soc.contracts import to_datetime, validate_contract
from soc.db.migrate import migrate
from soc.evidence import issue
from soc.ids import new_id, siem_ref_key
from soc.l3.config import load_config
from soc.l3.hunt import store
from soc.l3.hunt import verify as verify_module
from soc.l3.hunt.command import run_hunt
from soc.l3.hunt.hypothesize import hypothesize
from soc.l3.hunt.prompts import load_prompt
from soc.l3.hunt.settings import HuntSettings, read_hunt_settings
from soc.l3.hunt.verify import HuntVerifier, build_worker
from soc.normalize.config import Settings as NormalizeSettings
from soc.normalize.mapping import with_derived_columns, with_derived_event_columns
from soc.normalize.run import run as normalize_run
from soc.store import StoreError
from soc.tools import Arg, ToolRegistry, ToolSpec, default_registry
from soc.tools import confirmed_cases as case_module
from soc.tools import services as tool_services

pytestmark = pytest.mark.db

FIXTURES = Path(__file__).parent / "fixtures" / "l3_hunt"
SEED = json.loads((FIXTURES / "seed.json").read_text(encoding="utf-8"))
SEED["alerts"] = [
    with_derived_columns(row) for row in SEED["alerts"]
]  # 파생 컬럼은 ocsf에서(D-065)
SEED["events"] = [
    with_derived_event_columns(row) for row in SEED["events"]
]  # 파생 컬럼은 ocsf에서(D-068)
NOW_MS = SEED["now"]
NOW = to_datetime(NOW_MS)
DAY_MS = 86_400_000

ALT_1 = SEED["alerts"][0]["id"]
EVT_1 = SEED["events"][0]["id"]
CAS_1, CAS_2 = (c["id"] for c in SEED["cases"])
ALERT_ENTITIES = SEED["alerts"][0]["entities"]
EVENT_ENTITIES = SEED["events"][0]["entities"]
IP_SRC = {"type": "ip", "value": "203.0.113.10", "role": "src"}
IP_DST = {"type": "ip", "value": "203.0.113.10", "role": "dst"}

TIMES = {"fetched_at", "time", "created_at", "updated_at", "confirmed_at", "resolved_at"}
TIMES |= {"published_at"}
JSONB = {"entities", "assets", "triage", "ocsf", "details"}
SEED_TABLES = (
    "raw_records",
    "alerts",
    "events",
    "incidents",
    "cases",
    "threat_news",
    "attack_techniques",
)


def insert_row(conn: psycopg.Connection, table: str, row: dict[str, Any]) -> None:
    values = []
    for key, value in row.items():
        if value is not None and key in TIMES:
            value = to_datetime(value)
        elif value is not None and key in JSONB:
            value = Jsonb(value)
        values.append(value)
    # threat_news.id는 GENERATED ALWAYS라 샘플의 고정 id를 넣으려면 OVERRIDING이 필요하다
    overriding = sql.SQL("OVERRIDING SYSTEM VALUE" if table == "threat_news" else "")
    conn.execute(
        sql.SQL("INSERT INTO {} ({}) {} VALUES ({})").format(
            sql.Identifier(table),
            sql.SQL(", ").join(map(sql.Identifier, row)),
            overriding,
            sql.SQL(", ").join(sql.Placeholder() * len(row)),
        ),
        values,
    )


@pytest.fixture
def db(temp_database: str) -> str:
    migrate(temp_database)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        for table in SEED_TABLES:
            for row in SEED[table]:
                insert_row(conn, table, row)
    return temp_database


@pytest.fixture
def conn(db: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(db, autocommit=True) as connection:
        yield connection


def settings(**hunt: Any) -> HuntSettings:
    l3 = load_config()["l3"]
    return read_hunt_settings({**l3, "hunt": {**l3["hunt"], **hunt}})


class FakeRun:
    """실행 함수 대신 넣는다. 받은 작업을 tasks에 남기고 results를 앞에서부터 돌려준다."""

    def __init__(self, *results: AgentResult | Callable[[AgentTask], AgentResult]) -> None:
        self.results = list(results)
        self.tasks: list[AgentTask] = []

    def __call__(self, task: AgentTask) -> AgentResult:
        self.tasks.append(task)
        if not self.results:
            raise AssertionError("준비한 실행 결과를 다 썼는데 또 불렸다")
        result = self.results.pop(0)
        return result(task) if callable(result) else result


def ok(output: dict[str, Any]) -> AgentResult:
    return AgentResult(
        ok=True,
        output=output,
        failure=None,
        detail=None,
        run_id=new_id("run"),
        cited_evidence_ids=list(output.get("evidence_ids", [])),
    )


def failed(failure: str) -> AgentResult:
    return AgentResult(ok=False, output=None, failure=failure, detail="실패", run_id=new_id("run"))  # type: ignore[arg-type]


def scenario(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def hypotheses_output() -> dict[str, Any]:
    return scenario("hypothesize_ok")["steps"][0]["final"]


def verification(result: str, confidence: float, evidence: list[str], **extra: Any) -> dict:
    return {
        "result": result,
        "confidence": confidence,
        "reason": "근거를 확인했다",
        "evidence_ids": evidence,
        "entities": [],
        # 모델 출력에는 siem_refs가 있다(#382). 코드가 발급하고 Hunt에 남기지 않는다
        "siem_refs": [],
        **extra,
    }


def _query_events(args: dict[str, Any], ctx: Any) -> list[dict[str, Any]]:
    return [{"id": ALT_1, "title": "Web Shell Upload"}]


# 테스트용 가짜 도구. records 결과의 id(alt_)와 호출 기록(agl_)이 근거 장부에 들어간다(#211)
QUERY_EVENTS = ToolSpec(
    name="query_events",
    description="엔티티로 Alert·Event를 찾는다(테스트용).",
    handler=_query_events,
    bundle="test",
    result_kind="records",
    id_fields=("id",),
    args=(Arg("entity", "string", required=True),),
)
CALL_ID = "<call_id>"  # 시나리오 파일의 자리표시. 실행 중 도구 결과의 call_id(agl_)로 바꾼다


def with_call_ids(data: dict[str, Any]) -> dict[str, Any]:
    """final의 evidence_ids에 든 자리표시를 첫 도구 결과의 call_id로 바꾸는 final_fn step으로."""
    steps = []
    for step in data["steps"]:
        final = step.get("final")
        if final is None or CALL_ID not in final.get("evidence_ids", []):
            steps.append(step)
            continue

        def cite(outputs: list[str], final: dict[str, Any] = final) -> dict[str, Any]:
            call_id = parse(outputs[0])["call_id"]
            evidence = [call_id if i == CALL_ID else i for i in final["evidence_ids"]]
            return {**final, "evidence_ids": evidence}

        steps.append({"final_fn": cite})
    return {**data, "steps": steps}


def via_run_task(name: str, sink: MemoryLogSink) -> tuple[Callable[[AgentTask], Any], FakeModel]:
    model = FakeModel(with_call_ids(scenario(name)))
    config = copy.deepcopy(load_agent_config())
    # 허용 목록은 태스크별이다(#382, D-086). 단계 키를 덮어써도 태스크 키가 있으면 무시된다
    for task_name in ("l3_hypothesize", "l3_verify"):
        config["tools"]["allowed"][task_name] = [QUERY_EVENTS.name]

    def run(task: AgentTask) -> AgentResult:
        return run_task(
            task,
            model=model,
            model_name="fake-model",
            log_sink=sink,
            config=config,
            registry=ToolRegistry([QUERY_EVENTS]),
        )

    return run, model


def add_hunt(
    conn: psycopg.Connection,
    *,
    techniques: list[str] | None = None,
    created_at: int = NOW_MS - DAY_MS,
    attempts: int = 0,
) -> str:
    hunt = {
        "id": new_id("hnt"),
        "hunt_run_id": new_id("hrn"),
        "status": "pending",
        "hypothesis": "공개 웹 서버의 업로드 기능으로 웹셸이 올라왔다",
        "attack_techniques": techniques if techniques is not None else ["T1190"],
        "confidence": None,
        "reason": None,
        "evidence_ids": [],
        "entities": [],
        "attempts": attempts,
        "verified_at": None,
        "created_at": created_at,
        "updated_at": created_at,
        "details": {},
    }
    validate_contract("hunt", hunt)
    with conn.transaction():
        store.insert_hunts(conn, [hunt])
    return hunt["id"]


def verifier(db: str, run: Callable[[AgentTask], AgentResult], **hunt: Any) -> HuntVerifier:
    return HuntVerifier(db, settings(**hunt), run=run, clock=lambda: NOW)


def tickets_of(conn: psycopg.Connection, hunt_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, title, origin, status, alert_ids, hunt_id, entities, verdict, details"
        " FROM tickets WHERE hunt_id = %s",
        (hunt_id,),
    ).fetchall()
    keys = (
        "id",
        "title",
        "origin",
        "status",
        "alert_ids",
        "hunt_id",
        "entities",
        "verdict",
        "details",
    )
    return [dict(zip(keys, row, strict=True)) for row in rows]


# 가설 생성


def test_hypothesize_saves_pending_hunts_with_news_snapshot(conn: psycopg.Connection) -> None:
    run = FakeRun(ok(hypotheses_output()))

    result = hypothesize(conn, settings(max_hypotheses=2), run=run, now=NOW)

    assert result.failure is None
    assert (len(result.saved), result.unknown_technique, result.over_limit) == (2, 1, 0)
    assert result.dropped_refs == 2  # 입력에 없던 뉴스 99, Case cas_…999
    hunt = store.read_hunt(conn, result.saved[0])
    assert hunt is not None
    validate_contract("hunt", hunt)
    assert hunt["status"] == "pending"
    assert hunt["attempts"] == 0
    assert hunt["hunt_run_id"] == result.hunt_run_id
    assert hunt["attack_techniques"] == ["T1190", "T1505.003"]
    assert (hunt["evidence_ids"], hunt["entities"]) == ([], [])
    news = SEED["threat_news"][0]
    assert hunt["details"]["sources"] == {
        "news": [
            {
                "id": 1,
                "source": news["source"],
                "title": news["title"],
                "summary": news["summary"],
                "published_at": news["published_at"],
            }
        ],
        "case_ids": [CAS_1],
    }


def test_hypothesize_task_reads_recent_news_and_cases(conn: psycopg.Connection) -> None:
    run = FakeRun(ok({"hypotheses": []}))

    result = hypothesize(conn, settings(max_hypotheses=2), run=run, now=NOW)

    (task,) = run.tasks
    assert task.stage == "l3"
    assert task.task == "l3_hypothesize"
    assert task.output_contract == "hunt_hypotheses"
    assert task.subject_type == "hunt"
    assert task.subject_id == result.hunt_run_id
    assert task.subject_id.startswith("hrn_")
    assert task.allowed_evidence_ids == ()
    assert list(task.cited_ids(hypotheses_output())) == []
    # 기간 안의 뉴스만, COALESCE(published_at, fetched_at) 내림차순. 3번은 published_at이 null이다
    assert [n["id"] for n in task.data["news"]] == [1, 3, 2]
    assert task.data["news"][1]["published_at"] is None
    assert [c["id"] for c in task.data["cases"]] == [CAS_1]  # 7일 밖 Case 제외
    assert set(task.data["cases"][0]) == {"id", "title", "summary", "severity", "entities"}
    assert task.data["max_hypotheses"] == 2
    # 조회 도구가 없으므로 조회 구간을 주지 않는다(#462, D-104)
    assert "window" not in task.data
    assert result.saved == []


def test_hypothesize_respects_news_and_case_limits(conn: psycopg.Connection) -> None:
    run = FakeRun(ok({"hypotheses": []}))

    hypothesize(conn, settings(news_limit=2, case_limit=1), run=run, now=NOW)

    assert [n["id"] for n in run.tasks[0].data["news"]] == [1, 3]
    assert [c["id"] for c in run.tasks[0].data["cases"]] == [CAS_1]


def test_unknown_technique_hypothesis_is_not_saved(conn: psycopg.Connection) -> None:
    run = FakeRun(ok(hypotheses_output()))

    result = hypothesize(conn, settings(max_hypotheses=3), run=run, now=NOW)

    assert (len(result.saved), result.unknown_technique, result.over_limit) == (2, 1, 0)
    saved = [store.read_hunt(conn, i) for i in result.saved]
    assert [h["attack_techniques"] for h in saved if h] == [["T1190", "T1505.003"], ["T1059.004"]]
    count = conn.execute("SELECT count(*) FROM hunts WHERE 'T9999' = ANY(attack_techniques)")
    assert count.fetchone() == (0,)


def test_hypothesize_is_skipped_without_attack_version(conn: psycopg.Connection) -> None:
    conn.execute("DELETE FROM attack_techniques")
    run = FakeRun()

    result = hypothesize(conn, settings(), run=run, now=NOW)

    assert result.skipped == "no_attack_version"
    assert run.tasks == []


def test_failed_hypothesize_saves_no_hunt(conn: psycopg.Connection) -> None:
    result = hypothesize(conn, settings(), run=FakeRun(failed("format_error")), now=NOW)

    assert result.failure == "format_error"
    assert result.saved == []
    assert conn.execute("SELECT count(*) FROM hunts").fetchone() == (0,)


def test_hypothesize_via_run_task_keeps_news_in_data_and_logs_hunt_run(
    conn: psycopg.Connection,
) -> None:
    sink = MemoryLogSink()
    run, model = via_run_task("hypothesize_ok", sink)

    result = hypothesize(conn, settings(max_hypotheses=2), run=run, now=NOW)

    assert result.failure is None
    assert len(result.saved) == 2
    (call,) = model.calls
    assert "INJECTED-INSTRUCTION" not in call["system"]
    (message,) = call["input"]
    assert message["content"].startswith("<data>\n")
    assert "INJECTED-INSTRUCTION" in message["content"]
    assert sink.rows
    assert {(r["subject_type"], r["subject_id"]) for r in sink.rows} == {
        ("hunt", result.hunt_run_id)
    }


# 가설 생성의 행위자 조회 도구(#389)

ACTOR_TOOL = "get_attack_actor"
ACTOR_RESULT = {
    "status": "found",
    "actors": [{"actor_id": "G0001", "kind": "group", "name": "Alpha Group"}],
    "techniques": [
        {"technique_id": "T1190", "name": "x", "log_components": [], "actors": ["G0001"]}
    ],
}


def _actor_handler(args: dict[str, Any], ctx: Any) -> dict[str, Any]:
    if args["name"] == "Nobody":
        return {"status": "not_found"}
    return ACTOR_RESULT


FAKE_ACTOR = ToolSpec(
    name=ACTOR_TOOL,
    description="행위자 조회(테스트용).",
    handler=_actor_handler,
    bundle="test",
    result_kind="aggregate",
    args=(Arg("name", "string", required=True),),
)


def actor_call(name: str = "Alpha Group") -> dict[str, Any]:
    return {"tool_call": {"name": ACTOR_TOOL, "arguments": json.dumps({"name": name})}}


def final(techniques: list[str]) -> dict[str, Any]:
    hypothesis = {
        "hypothesis": "웹 서버가 공격받았다",
        "attack_techniques": techniques,
        "news_ids": [1],
        "case_ids": [],
    }
    return {"final": {"hypotheses": [hypothesis]}}


def run_with_actor_tool(db: str, steps: list[dict[str, Any]]) -> tuple[Any, FakeModel]:
    """가짜 모델과 가짜 행위자 도구로 run_task를 돌리고 Agent Log를 DB에 쓴다."""
    model = FakeModel({"steps": steps})
    config = copy.deepcopy(load_agent_config())
    # 배포 설정에는 태스크 키가 있어 단계 키(l3)로 덮으면 무시된다(#382). 쓰는 두 태스크 모두 덮는다
    for task_name in ("l3_hypothesize", "l3_verify"):
        config["tools"]["allowed"][task_name] = [ACTOR_TOOL]
    sink = PostgresLogSink(db)

    def run(task: AgentTask) -> AgentResult:
        return run_task(
            task,
            model=model,
            model_name="fake-model",
            log_sink=sink,
            config=config,
            registry=ToolRegistry([FAKE_ACTOR]),
        )

    return run, model


def basis_of(conn: psycopg.Connection, result: Any) -> dict[str, Any] | None:
    hunt = store.read_hunt(conn, result.saved[0])
    assert hunt is not None
    return hunt["details"]["sources"].get("attack_basis")


def test_attack_basis_separates_techniques_in_the_tool_result_from_the_rest(
    db: str, conn: psycopg.Connection
) -> None:
    run, model = run_with_actor_tool(db, [actor_call(), final(["T1190", "T1505.003"])])

    result = hypothesize(conn, settings(), run=run, now=NOW)

    assert result.failure is None
    assert basis_of(conn, result) == {
        "tool_calls": 1,
        "grounded": [{"technique_id": "T1190", "actors": ["G0001"]}],
        "model_only": ["T1505.003"],
    }
    # 도구가 모델에게 보이고 프롬프트가 쓰는 법을 안내한다
    assert model.calls[0]["tools"] == [ACTOR_TOOL]
    assert ACTOR_TOOL in model.calls[0]["system"]


def test_attack_basis_counts_a_call_that_found_nothing(db: str, conn: psycopg.Connection) -> None:
    run, _ = run_with_actor_tool(db, [actor_call("Nobody"), final(["T1190"])])

    result = hypothesize(conn, settings(), run=run, now=NOW)

    assert basis_of(conn, result) == {"tool_calls": 1, "grounded": [], "model_only": ["T1190"]}


def test_without_a_tool_call_the_saved_hunt_is_the_same_as_before(
    db: str, conn: psycopg.Connection
) -> None:
    run, _ = run_with_actor_tool(db, [final(["T1190"])])

    result = hypothesize(conn, settings(), run=run, now=NOW)

    assert len(result.saved) == 1
    assert basis_of(conn, result) is None  # 도구를 안 불렀으면 details.sources는 예전과 같다


def test_attack_basis_ignores_tool_calls_of_other_runs(db: str, conn: psycopg.Connection) -> None:
    # 다른 run(예: 검증 run)이 이 도구를 불러 T1505.003을 받았다
    other, _ = run_with_actor_tool(
        db,
        [
            {"tool_call": {"name": ACTOR_TOOL, "arguments": json.dumps({"name": "Alpha Group"})}},
            {"final": ACTOR_RESULT},
        ],
    )
    other(
        AgentTask(
            stage="l3",
            task="l3_verify",
            prompt=load_prompt("l3_verify"),
            data={},
            output_contract="hunt_verification",
            cited_ids=lambda output: (),
            subject_type="hunt",
            subject_id=new_id("hnt"),
        )
    )
    run, _ = run_with_actor_tool(db, [actor_call("Nobody"), final(["T1190"])])

    result = hypothesize(conn, settings(), run=run, now=NOW)

    # 이 run의 호출 1번만 센다. 다른 run이 받은 T1190은 근거가 아니다
    assert basis_of(conn, result) == {"tool_calls": 1, "grounded": [], "model_only": ["T1190"]}


def test_unreadable_agent_log_keeps_the_hunt_and_marks_the_basis(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any) -> Any:
        raise psycopg.OperationalError("down")

    monkeypatch.setattr(store, "actor_tool_calls", broken)
    run, _ = run_with_actor_tool(db, [actor_call(), final(["T1190"])])

    result = hypothesize(conn, settings(), run=run, now=NOW)

    assert len(result.saved) == 1
    assert basis_of(conn, result) == {"unavailable": True}


def test_too_many_tool_calls_end_the_run_without_saving_hunts(
    db: str, conn: psycopg.Connection
) -> None:
    # 호출 12번에 최종 답이 못 들어가는 턴 수(max_turns 12, #393)보다 더 부른다
    run, _ = run_with_actor_tool(db, [actor_call(f"Name {n}") for n in range(14)])

    result = hypothesize(conn, settings(), run=run, now=NOW)

    assert result.failure == "budget_exceeded"
    assert result.saved == []


# 가설 생성의 확정 Case 검색 도구(#393, D-088). 실제 search_confirmed_cases 핸들러를 가짜
# 임베더·FakeDb로 돌린다. Case ID(cid)는 DB의 Case(CAS_1)와 달라서 어디서 왔는지 구분된다

UNKNOWN_CASE = "cas_01a19f93-1392-7000-8000-000000000777"


def install_case_service(monkeypatch: pytest.MonkeyPatch, service: Any = None) -> None:
    monkeypatch.setattr(case_module, "read_many", FakeDb())
    monkeypatch.setattr(tool_services, "_services", {CASE_SERVICE: service or make_service()})


def run_with_case_tool(
    db: str, steps: list[dict[str, Any]], extra: tuple[ToolSpec, ...] = ()
) -> Callable[[AgentTask], AgentResult]:
    """두 L3 태스크가 Case 검색 도구(와 extra)를 받고 Agent Log를 DB에 쓰는 run_task."""
    model = FakeModel({"steps": steps})
    config = copy.deepcopy(load_agent_config())
    for task_name in ("l3_hypothesize", "l3_verify"):
        config["tools"]["allowed"][task_name] = [CASE_TOOL, *(s.name for s in extra)]
    sink = PostgresLogSink(db)
    registry = ToolRegistry([case_module.SEARCH_CONFIRMED_CASES, *extra])

    def run(task: AgentTask) -> AgentResult:
        return run_task(
            task,
            model=model,
            model_name="fake-model",
            log_sink=sink,
            config=config,
            registry=registry,
        )

    return run


def search_call(limit: int = 2) -> dict[str, Any]:
    arguments = json.dumps({"query": CASE_QUERY, "limit": limit})
    return {"tool_call": {"name": CASE_TOOL, "arguments": arguments}}


def final_cases(case_ids: list[str], techniques: list[str] | None = None) -> dict[str, Any]:
    hypothesis = {
        "hypothesis": "웹 서버가 공격받았다",
        "attack_techniques": techniques or ["T1190"],
        "news_ids": [1],
        "case_ids": case_ids,
    }
    return {"final": {"hypotheses": [hypothesis]}}


def sources_of(conn: psycopg.Connection, result: Any) -> dict[str, Any]:
    hunt = store.read_hunt(conn, result.saved[0])
    assert hunt is not None
    return hunt["details"]["sources"]


def test_case_ids_from_the_search_result_are_kept_next_to_the_recent_cases(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_case_service(monkeypatch)
    run = run_with_case_tool(db, [search_call(), final_cases([CAS_1, cid(1), UNKNOWN_CASE])])

    result = hypothesize(conn, settings(), run=run, now=NOW)

    assert result.failure is None
    sources = sources_of(conn, result)
    assert sources["case_ids"] == [CAS_1, cid(1)]  # 입력(cases)의 것과 이 run이 찾은 것
    assert result.dropped_refs == 1  # 둘 어디에도 없던 ID
    assert "case_search" not in sources  # 읽기에 성공하면 새 키는 없다


def test_a_case_seen_only_in_the_search_result_is_dropped_when_the_run_did_not_search(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_case_service(monkeypatch)
    run = run_with_case_tool(db, [final_cases([CAS_1, cid(1)])])

    result = hypothesize(conn, settings(), run=run, now=NOW)

    sources = sources_of(conn, result)
    assert sources["case_ids"] == [CAS_1]  # 도구를 안 부르면 예전과 같다
    assert result.dropped_refs == 1
    assert "case_search" not in sources and "attack_basis" not in sources


def test_no_data_and_error_lines_do_not_allow_a_case_id(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Broken:
        def search(self, *_: object, **__: object) -> None:
            raise StoreError("down")

    empty = make_service(points={})
    empty.store.drop_collection()
    for service in (empty, make_service(store=Broken())):
        install_case_service(monkeypatch, service)
        run = run_with_case_tool(db, [search_call(), final_cases([cid(1)])])

        result = hypothesize(conn, settings(), run=run, now=NOW)

        assert sources_of(conn, result)["case_ids"] == []
        assert result.dropped_refs == 1
        # 각 도구 실패 사례를 독립 실행한다. 이전 후보의 반복 필터는 별도 테스트한다.
        conn.execute("UPDATE hunts SET status = 'failed'")


def test_case_ids_found_by_another_run_are_not_allowed(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_case_service(monkeypatch)
    other = run_with_case_tool(
        db,
        [search_call(), {"final": verification("inconclusive", 0.5, [])}],
    )
    other(
        AgentTask(
            stage="l3",
            task="l3_verify",
            prompt=load_prompt("l3_verify"),
            data={},
            output_contract="hunt_verification",
            cited_ids=lambda output: (),
            subject_type="hunt",
            subject_id=new_id("hnt"),
        )
    )
    run = run_with_case_tool(db, [final_cases([cid(1)])])

    result = hypothesize(conn, settings(), run=run, now=NOW)

    assert sources_of(conn, result)["case_ids"] == []  # 다른 run(검증)이 찾은 Case다
    assert result.dropped_refs == 1


def test_an_unreadable_agent_log_allows_only_the_recent_cases_and_says_so(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any) -> Any:
        raise psycopg.OperationalError("down")

    install_case_service(monkeypatch)
    monkeypatch.setattr(store, "case_search_ids", broken)
    run = run_with_case_tool(db, [search_call(), final_cases([CAS_1, cid(1)])])

    result = hypothesize(conn, settings(), run=run, now=NOW)

    assert len(result.saved) == 1  # Hunt는 저장한다
    sources = sources_of(conn, result)
    assert sources["case_ids"] == [CAS_1]
    assert sources["case_search"] == {"unavailable": True}
    assert result.dropped_refs == 1


def test_attack_basis_and_case_search_work_in_the_same_run(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_case_service(monkeypatch)
    run = run_with_case_tool(
        db,
        [actor_call(), search_call(), final_cases([cid(1)], ["T1190", "T1505.003"])],
        extra=(FAKE_ACTOR,),
    )

    result = hypothesize(conn, settings(), run=run, now=NOW)

    sources = sources_of(conn, result)
    assert sources["case_ids"] == [cid(1)]
    assert sources["attack_basis"] == {
        "tool_calls": 1,
        "grounded": [{"technique_id": "T1190", "actors": ["G0001"]}],
        "model_only": ["T1505.003"],
    }


# 검증


def test_confirmed_hunt_creates_l3_ticket(db: str, conn: psycopg.Connection) -> None:
    hunt_id = add_hunt(conn, techniques=["T1190", "T1505.003"])
    output = verification("confirmed", 0.9, [EVT_1, ALT_1], entities=[IP_SRC, IP_DST])
    run = FakeRun(ok(output))

    verifier(db, run).handle(hunt_id)

    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    validate_contract("hunt", hunt)
    assert hunt["status"] == "confirmed"
    assert hunt["attempts"] == 1
    assert (hunt["confidence"], hunt["reason"]) == (0.9, "근거를 확인했다")
    assert hunt["evidence_ids"] == [EVT_1, ALT_1]
    assert hunt["verified_at"] == NOW_MS
    assert hunt["entities"] == [*EVENT_ENTITIES, *ALERT_ENTITIES[1:], IP_DST]
    assert hunt["details"]["model_only_entities"] == [IP_DST]
    assert hunt["details"]["missing_evidence_rows"] == 0
    (ticket,) = tickets_of(conn, hunt_id)
    assert ticket["title"] == "공개 웹 서버의 업로드 기능으로 웹셸이 올라왔다"  # 가설 문장
    assert ticket["origin"] == "l3"
    assert ticket["status"] == "escalated"
    assert ticket["alert_ids"] == []
    assert ticket["verdict"] is None
    assert ticket["entities"] == hunt["entities"]
    assert ticket["id"].startswith("tkt_")


def test_verify_task_has_hypothesis_techniques_and_window(
    db: str, conn: psycopg.Connection
) -> None:
    hunt_id = add_hunt(conn, techniques=["T1190", "T1505.003"])
    run = FakeRun(ok(verification("inconclusive", 0.3, [])))

    verifier(db, run).handle(hunt_id)

    (task,) = run.tasks
    assert task.stage == "l3"
    assert task.task == "l3_verify"
    assert task.output_contract == "hunt_verification"
    assert (task.subject_type, task.subject_id) == ("hunt", hunt_id)
    assert task.attempt == 1
    assert task.data == {
        "hypothesis": "공개 웹 서버의 업로드 기능으로 웹셸이 올라왔다",
        "attack_techniques": [
            {"id": "T1190", "name": "Exploit Public-Facing Application"},
            {"id": "T1505.003", "name": "Web Shell"},
        ],
        "window": {"from": NOW_MS - 7 * DAY_MS, "to": NOW_MS},
        "cases": [],  # details.sources가 없는 Hunt(개발용 시드)
    }
    assert list(task.cited_ids(verification("rejected", 0.8, [ALT_1]))) == [ALT_1]


def cite_cases(conn: psycopg.Connection, hunt_id: str, case_ids: list[str]) -> None:
    conn.execute(
        "UPDATE hunts SET details = %s WHERE id = %s",
        (Jsonb({"sources": {"news": [], "case_ids": case_ids}}), hunt_id),
    )


def test_verify_input_has_the_cited_cases_in_cited_order(db: str, conn: psycopg.Connection) -> None:
    hunt_id = add_hunt(conn)
    missing = "cas_01a19f93-1150-7000-8000-0000000000ff"
    cite_cases(conn, hunt_id, [CAS_2, missing, CAS_1])
    run = FakeRun(ok(verification("inconclusive", 0.3, [])))

    verifier(db, run).handle(hunt_id)

    cases = run.tasks[0].data["cases"]
    assert [c["id"] for c in cases] == [CAS_2, CAS_1]  # 없는 ID는 건너뛴다
    seed = SEED["cases"][0]
    assert cases[1] == {
        "id": CAS_1,
        "title": seed["title"],
        "summary": seed["summary"],
        "entities": seed["entities"],
        "confirmed_at": seed["confirmed_at"],
    }
    assert cases[0]["summary"] is None


def test_verify_input_keeps_at_most_five_cited_cases(db: str, conn: psycopg.Connection) -> None:
    extra = [f"cas_01a19f93-1150-7000-8000-00000000010{n}" for n in range(5)]
    for n, case_id in enumerate(extra):
        conn.execute(
            "INSERT INTO incidents SELECT (jsonb_populate_record(i, %s)).* FROM incidents i"
            " LIMIT 1",
            (Jsonb({"id": f"inc_01a19f93-1150-7000-8000-00000000010{n}"}),),
        )
        conn.execute(
            "INSERT INTO cases SELECT (jsonb_populate_record(c, %s)).* FROM cases c"
            " WHERE c.id = %s",
            (
                Jsonb(
                    {"id": case_id, "incident_id": f"inc_01a19f93-1150-7000-8000-00000000010{n}"}
                ),
                CAS_1,
            ),
        )
    hunt_id = add_hunt(conn)
    cite_cases(conn, hunt_id, [*extra, CAS_1])
    run = FakeRun(ok(verification("inconclusive", 0.3, [])))

    verifier(db, run).handle(hunt_id)

    assert [c["id"] for c in run.tasks[0].data["cases"]] == extra


@pytest.mark.parametrize(
    "output",
    [verification("rejected", 0.8, [EVT_1]), verification("inconclusive", 0.4, [])],
    ids=["rejected", "inconclusive"],
)
def test_rejected_and_inconclusive_make_no_ticket(
    db: str, conn: psycopg.Connection, output: dict[str, Any]
) -> None:
    hunt_id = add_hunt(conn)

    verifier(db, FakeRun(ok(output))).handle(hunt_id)

    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    assert hunt["status"] == output["result"]
    assert "downgraded" not in hunt["details"]
    assert tickets_of(conn, hunt_id) == []


@pytest.mark.parametrize(
    ("output", "rules"),
    [
        (verification("confirmed", 0.5, [ALT_1]), ["threshold"]),
        (verification("confirmed", 0.9, ["agl_01a19f93-1150-7000-8000-000000000001"]), None),
        (verification("rejected", 0.8, []), ["no_evidence"]),
    ],
    ids=["below_threshold", "no_record_evidence", "rejected_without_evidence"],
)
def test_ungrounded_results_are_saved_as_inconclusive(
    db: str, conn: psycopg.Connection, output: dict[str, Any], rules: list[str] | None
) -> None:
    hunt_id = add_hunt(conn)

    verifier(db, FakeRun(ok(output))).handle(hunt_id)

    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    validate_contract("hunt", hunt)
    assert hunt["status"] == "inconclusive"
    assert hunt["details"]["downgraded"] == {
        "from": output["result"],
        "rules": rules or ["no_record_evidence"],
    }
    assert tickets_of(conn, hunt_id) == []


def test_missing_evidence_rows_are_counted(db: str, conn: psycopg.Connection) -> None:
    hunt_id = add_hunt(conn)
    unknown = "alt_01a19f93-1150-7000-8000-0000000000ff"
    run = FakeRun(ok(verification("confirmed", 0.9, [unknown, EVT_1])))

    verifier(db, run).handle(hunt_id)

    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    assert hunt["entities"] == EVENT_ENTITIES
    assert hunt["details"]["missing_evidence_rows"] == 1


def test_failed_runs_retry_then_fail(db: str, conn: psycopg.Connection) -> None:
    hunt_id = add_hunt(conn)
    run = FakeRun(failed("provider_error"), failed("log_error"))
    worker = verifier(db, run)

    worker.handle(hunt_id)
    first = store.read_hunt(conn, hunt_id)
    worker.handle(hunt_id)
    second = store.read_hunt(conn, hunt_id)
    worker.handle(hunt_id)  # failed는 다시 실행하지 않는다

    assert first is not None and second is not None
    assert (first["status"], first["attempts"]) == ("pending", 1)
    assert [f["failure"] for f in first["details"]["verify_failures"]] == ["provider_error"]
    assert (second["status"], second["attempts"]) == ("failed", 2)
    validate_contract("hunt", second)
    assert (second["confidence"], second["reason"], second["verified_at"]) == (None, None, None)
    failures = second["details"]["verify_failures"]
    assert [(f["attempt"], f["failure"]) for f in failures] == [
        (1, "provider_error"),
        (2, "log_error"),
    ]
    assert all(f["run_id"].startswith("run_") for f in failures)
    assert [t.attempt for t in run.tasks] == [1, 2]


def test_handle_twice_makes_one_ticket(db: str, conn: psycopg.Connection) -> None:
    hunt_id = add_hunt(conn)
    run = FakeRun(ok(verification("confirmed", 0.9, [ALT_1])))
    worker = verifier(db, run)

    worker.handle(hunt_id)
    worker.handle(hunt_id)

    assert len(tickets_of(conn, hunt_id)) == 1
    assert len(run.tasks) == 1


def test_existing_ticket_for_hunt_is_kept(db: str, conn: psycopg.Connection) -> None:
    """다른 실행이 이미 Ticket을 만든 경우: UniqueViolation을 savepoint로 넘기고 Hunt는 저장한다."""
    hunt_id = add_hunt(conn)
    existing = {
        "id": new_id("tkt"),
        "title": "fixture title",
        "origin": "l3",
        "status": "escalated",
        "alert_ids": [],
        "hunt_id": hunt_id,
        "entities": [],
        "verdict": None,
        "created_at": NOW_MS,
        "updated_at": NOW_MS,
        "details": {},
    }
    validate_contract("ticket", existing)
    with conn.transaction():
        assert store.insert_ticket(conn, existing) is True

    verifier(db, FakeRun(ok(verification("confirmed", 0.9, [ALT_1])))).handle(hunt_id)

    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    assert hunt["status"] == "confirmed"
    assert [t["id"] for t in tickets_of(conn, hunt_id)] == [existing["id"]]


def test_hunt_changed_during_run_is_not_overwritten(db: str, conn: psycopg.Connection) -> None:
    hunt_id = add_hunt(conn)

    def other_process_finishes_first(task: AgentTask) -> AgentResult:
        conn.execute(
            "UPDATE hunts SET status = 'rejected', attempts = 1, confidence = 0.8, reason = 'x',"
            " evidence_ids = %s, verified_at = now() WHERE id = %s",
            ([EVT_1], hunt_id),
        )
        return ok(verification("confirmed", 0.9, [ALT_1]))

    verifier(db, FakeRun(other_process_finishes_first)).handle(hunt_id)

    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    assert hunt["status"] == "rejected"
    assert tickets_of(conn, hunt_id) == []


def test_poll_returns_pending_hunts_in_creation_order(db: str, conn: psycopg.Connection) -> None:
    later = add_hunt(conn, created_at=NOW_MS - 1000)
    earlier = add_hunt(conn, created_at=NOW_MS - 5000)
    done = add_hunt(conn, created_at=NOW_MS - 9000)
    verifier(db, FakeRun(ok(verification("rejected", 0.8, [EVT_1])))).handle(done)
    worker = verifier(db, FakeRun())

    assert worker.stage == "l3"
    assert worker.name
    assert worker.poll(10) == [earlier, later]
    assert worker.poll(1) == [earlier]
    assert worker.poll(None) == [earlier, later]


# run_task 경로(가짜 모델·가짜 도구)


def test_verify_via_run_task_logs_hunt_and_accepts_tool_log_evidence(
    db: str, conn: psycopg.Connection
) -> None:
    hunt_id = add_hunt(conn)
    sink = MemoryLogSink()
    run, _ = via_run_task("verify_rejected_tool", sink)

    verifier(db, run).handle(hunt_id)

    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    assert hunt["status"] == "rejected"
    assert [r["kind"] for r in sink.rows] == ["model", "tool", "model"]
    assert hunt["evidence_ids"] == [sink.rows[1]["id"]]  # 도구 줄 agl_ = 도구 결과의 call_id
    assert {(r["subject_type"], r["subject_id"]) for r in sink.rows} == {("hunt", hunt_id)}


def test_confirmed_with_tool_log_only_via_run_task_is_inconclusive(
    db: str, conn: psycopg.Connection
) -> None:
    hunt_id = add_hunt(conn)
    run, _ = via_run_task("verify_confirmed_tool_only", MemoryLogSink())

    verifier(db, run).handle(hunt_id)

    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    assert hunt["status"] == "inconclusive"
    assert hunt["details"]["downgraded"] == {"from": "confirmed", "rules": ["no_record_evidence"]}
    assert hunt["entities"] == [IP_SRC]
    assert hunt["details"]["model_only_entities"] == [IP_SRC]
    assert tickets_of(conn, hunt_id) == []


def test_confirmed_with_tool_record_via_run_task_creates_l3_ticket(
    db: str, conn: psycopg.Connection
) -> None:
    """종단: 도구 결과의 alt_가 근거 장부에 들어가(#211) confirmed가 되고 L3 Ticket이 생긴다."""
    hunt_id = add_hunt(conn)
    sink = MemoryLogSink()
    run, _ = via_run_task("verify_confirmed_tool_record", sink)

    verifier(db, run).handle(hunt_id)

    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    validate_contract("hunt", hunt)
    assert (hunt["status"], hunt["attempts"]) == ("confirmed", 1)
    assert hunt["evidence_ids"] == [ALT_1, sink.rows[1]["id"]]
    assert hunt["entities"] == ALERT_ENTITIES
    (ticket,) = tickets_of(conn, hunt_id)
    assert (ticket["origin"], ticket["status"], ticket["alert_ids"]) == ("l3", "escalated", [])
    assert ticket["entities"] == ALERT_ENTITIES


def test_citing_unseen_alert_via_run_task_is_a_failed_attempt(
    db: str, conn: psycopg.Connection
) -> None:
    """도구 결과에 없던 Alert ID를 인용하면 evidence_id_error이고, 시도 1회로 센다."""
    hunt_id = add_hunt(conn)
    run, _ = via_run_task("verify_cites_unseen_alert", MemoryLogSink())

    verifier(db, run).handle(hunt_id)

    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    assert (hunt["status"], hunt["attempts"]) == ("pending", 1)
    assert hunt["details"]["verify_failures"][0]["failure"] == "evidence_id_error"
    assert tickets_of(conn, hunt_id) == []


# 명령


class Output:
    def __init__(self) -> None:
        self.out: list[str] = []
        self.err: list[str] = []

    def text(self) -> str:
        return "\n".join(self.out + self.err)


def no_client(*_: Any) -> httpx.Client:
    raise AssertionError("collect_before = false인데 수집을 했다")


def hunt_config(**hunt: Any) -> dict[str, Any]:
    """수동 명령이 받는 전체 설정(#466)."""
    config = load_full_config()
    config["l3"]["hunt"] = {**config["l3"]["hunt"], **hunt}
    return config


def command(db: str | None, run: FakeRun, output: Output, **hunt: Any) -> int:
    return run_hunt(
        hunt_config(**{"collect_before": False, **hunt}),
        db,
        run=run,
        client_factory=no_client,
        clock=lambda: NOW,
        out=output.out.append,
        err=output.err.append,
    )


def one_hypothesis() -> dict[str, Any]:
    return {"hypotheses": hypotheses_output()["hypotheses"][:1]}


def test_command_hypothesizes_verifies_and_prints_counts_only(db: str) -> None:
    run = FakeRun(ok(one_hypothesis()), ok(verification("confirmed", 0.9, [ALT_1])))
    output = Output()

    code = command(db, run, output)

    assert code == 0
    assert [t.task for t in run.tasks] == ["l3_hypothesize", "l3_verify"]
    text = output.text()
    assert "confirmed 1" in text
    assert "웹셸" not in text  # 가설 문장
    assert "근거를 확인했다" not in text  # 이유
    assert "INJECTED" not in text  # 뉴스 제목
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM tickets WHERE origin = 'l3'").fetchone() == (1,)


def test_command_verifies_waiting_hunts_even_when_hypothesize_fails(db: str) -> None:
    with psycopg.connect(db, autocommit=True) as conn:
        waiting = add_hunt(conn, attempts=1)
    run = FakeRun(failed("provider_error"), ok(verification("rejected", 0.8, [EVT_1])))
    output = Output()

    code = command(db, run, output)

    assert code == 1
    assert "provider_error" in output.text()
    assert run.tasks[1].subject_id == waiting
    assert run.tasks[1].attempt == 2
    assert "rejected 1" in output.text()


def test_command_collects_first_and_survives_collect_failure(db: str) -> None:
    run = FakeRun(ok({"hypotheses": []}))
    output = Output()
    requested: list[str] = []

    def failing_web(_: Any) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            requested.append(str(request.url))
            return httpx.Response(500)

        return httpx.Client(transport=httpx.MockTransport(handler))

    code = run_hunt(
        hunt_config(collect_before=True),
        db,
        run=run,
        client_factory=failing_web,
        clock=lambda: NOW,
        out=output.out.append,
        err=output.err.append,
    )

    assert code == 0
    assert requested  # 출처를 가져오려 했다(ATT&CK 20.0은 이미 있어 건너뜀)
    assert "실패 http_status" in output.text()
    assert [t.task for t in run.tasks] == ["l3_hypothesize"]


def test_command_reports_skipped_hypothesize_without_attack(db: str) -> None:
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("DELETE FROM attack_techniques")
    output = Output()

    code = command(db, FakeRun(), output)

    assert code == 0
    assert "ATT&CK" in output.text()


def test_command_config_errors_exit_2(db: str) -> None:
    output = Output()

    assert command(db, FakeRun(), output, max_attempts=0) == 2
    assert command(None, FakeRun(), Output()) == 2


def test_command_db_error_exits_1_without_address(db: str) -> None:
    output = Output()
    bad = "postgresql://nobody:s3cret-value@127.0.0.1:1/none"

    code = command(bad, FakeRun(), output)

    assert code == 1
    assert "s3cret-value" not in output.text()
    assert "127.0.0.1" not in output.text()


# SIEM 근거 발급과 run 뒤 예외(#466)

SECRET = "공격자가 쓴 문장일 수 있는 메시지"


def broken(exc_type: type[Exception]) -> Callable[..., Any]:
    def raise_it(*_: Any, **__: Any) -> Any:
        raise exc_type(SECRET)

    return raise_it


def built_verifier(db: str, run: Callable[[AgentTask], AgentResult]) -> HuntVerifier:
    """실행기와 수동 명령이 쓰는 build_worker로 만든 검증기."""
    return build_worker(load_full_config(), database_url=db, run=run, clock=lambda: NOW)


def confirmed() -> AgentResult:
    return ok(verification("confirmed", 0.9, [ALT_1]))


def read(conn: psycopg.Connection, hunt_id: str) -> dict[str, Any]:
    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    return hunt


def test_command_issues_cited_siem_documents_and_finishes(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = scenario("siem_document")
    index, doc_id = document["_index"], document["_id"]
    key = siem_ref_key(f"{index}/{doc_id}")

    def fetch(_siem: Any, got_index: str, got_id: str) -> dict[str, Any]:
        assert (got_index, got_id) == (index, doc_id)
        return document

    # issue()의 fetch 기본값은 함수를 정의할 때 묶여서, 검증기가 부르는 이름을 감싼다
    monkeypatch.setattr(verify_module, "issue", functools.partial(issue, fetch=fetch))
    hunt_id = add_hunt(conn)
    cited = ok(verification("confirmed", 0.9, [], siem_refs=[key]))
    cited.cited_siem_refs = {key: (index, doc_id)}

    code = command(db, FakeRun(ok({"hypotheses": []}), cited), Output())

    assert code == 0
    hunt = read(conn, hunt_id)
    validate_contract("hunt", hunt)
    assert hunt["status"] == "confirmed"
    (event_id,) = hunt["evidence_ids"]
    assert event_id.startswith("evt_")
    row = conn.execute(
        "SELECT r.siem_profile FROM events e JOIN raw_records r ON r.id = e.raw_id WHERE e.id = %s",
        (event_id,),
    ).fetchone()
    assert row == ("elk-evidence",)


@pytest.mark.parametrize("exc_type", [RuntimeError, psycopg.OperationalError])
def test_a_post_run_error_counts_as_an_attempt_without_the_message(
    db: str,
    conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    exc_type: type[Exception],
) -> None:
    monkeypatch.setattr(store, "record_entities", broken(exc_type))
    hunt_id = add_hunt(conn)
    run = FakeRun(confirmed(), confirmed())
    worker = built_verifier(db, run)

    for _ in range(2):
        with pytest.raises(exc_type):
            worker.handle(hunt_id)
    worker.handle(hunt_id)  # failed는 다시 실행하지 않는다

    hunt = read(conn, hunt_id)
    validate_contract("hunt", hunt)
    assert (hunt["status"], hunt["attempts"]) == ("failed", 2)
    failures = hunt["details"]["verify_failures"]
    assert [(f["attempt"], f["failure"], f["error"]) for f in failures] == [
        (1, "post_run_error", exc_type.__name__),
        (2, "post_run_error", exc_type.__name__),
    ]
    assert all(set(f) == {"attempt", "failure", "error", "run_id"} for f in failures)
    assert all(f["run_id"].startswith("run_") for f in failures)
    assert SECRET not in json.dumps(hunt["details"], ensure_ascii=False)
    assert (hunt["confidence"], hunt["reason"], hunt["evidence_ids"]) == (None, None, [])
    assert len(run.tasks) == 2
    assert tickets_of(conn, hunt_id) == []


def test_a_failed_ticket_insert_rolls_back_the_result_and_counts(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "insert_ticket", broken(RuntimeError))
    hunt_id = add_hunt(conn)

    with pytest.raises(RuntimeError):
        built_verifier(db, FakeRun(confirmed())).handle(hunt_id)

    hunt = read(conn, hunt_id)
    assert (hunt["status"], hunt["attempts"], hunt["confidence"]) == ("pending", 1, None)
    assert hunt["details"]["verify_failures"][0]["failure"] == "post_run_error"
    assert tickets_of(conn, hunt_id) == []


def test_when_the_failure_record_fails_too_nothing_is_counted(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "record_entities", broken(RuntimeError))
    monkeypatch.setattr(store, "update_hunt", broken(psycopg.OperationalError))
    hunt_id = add_hunt(conn)
    before = read(conn, hunt_id)

    with pytest.raises(RuntimeError):  # 원래 예외
        built_verifier(db, FakeRun(confirmed())).handle(hunt_id)

    assert read(conn, hunt_id) == before


def test_a_post_run_error_does_not_overwrite_another_runs_result(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "record_entities", broken(RuntimeError))
    hunt_id = add_hunt(conn)

    def other_process_finishes_first(task: AgentTask) -> AgentResult:
        conn.execute(
            "UPDATE hunts SET status = 'rejected', attempts = 1, confidence = 0.8, reason = 'x',"
            " evidence_ids = %s, verified_at = now() WHERE id = %s",
            ([EVT_1], hunt_id),
        )
        return confirmed()

    with pytest.raises(RuntimeError):
        built_verifier(db, FakeRun(other_process_finishes_first)).handle(hunt_id)

    hunt = read(conn, hunt_id)
    assert (hunt["status"], hunt["attempts"]) == ("rejected", 1)
    assert "verify_failures" not in hunt["details"]


@pytest.mark.parametrize("exc_type", [RuntimeError, psycopg.OperationalError])
def test_command_goes_on_to_the_next_hunt_after_an_error(
    db: str,
    conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    exc_type: type[Exception],
) -> None:
    real = store.record_entities
    calls: list[int] = []

    def fail_once(*args: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise exc_type(SECRET)
        return real(*args)

    monkeypatch.setattr(store, "record_entities", fail_once)
    first = add_hunt(conn, created_at=NOW_MS - 5000)
    second = add_hunt(conn, created_at=NOW_MS - 1000)
    run = FakeRun(ok({"hypotheses": []}), confirmed(), ok(verification("rejected", 0.8, [EVT_1])))
    output = Output()

    code = command(db, run, output)

    assert code == 1
    assert [t.subject_id for t in run.tasks[1:]] == [first, second]
    assert f"검증 오류: 1건({exc_type.__name__} 1)" in output.err
    assert (
        "검증: Hunt 2건 / confirmed 0, rejected 1, inconclusive 0, pending 1, failed 0"
        in output.out
    )
    text = output.text()
    for hidden in (SECRET, "웹셸", "postgresql://", first):
        assert hidden not in text


def test_command_ordinary_verify_failure_keeps_exit_0(db: str, conn: psycopg.Connection) -> None:
    add_hunt(conn)
    output = Output()

    code = command(db, FakeRun(ok({"hypotheses": []}), failed("provider_error")), output)

    assert code == 0
    assert "검증 오류" not in output.text()


# 검증 run이 읽은 Case의 기록(#393, D-088)


def verify_details(
    db: str, run: Callable[[AgentTask], AgentResult], hunt_id: str
) -> dict[str, Any]:
    verifier(db, run).handle(hunt_id)
    with psycopg.connect(db, autocommit=True) as conn:
        hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    return hunt["details"]


def test_verify_records_the_cases_the_run_read(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_case_service(monkeypatch)
    hunt_id = add_hunt(conn)
    run = run_with_case_tool(db, [search_call(), {"final": verification("inconclusive", 0.5, [])}])

    details = verify_details(db, run, hunt_id)

    assert details["verify_cases"] == {"tool_calls": 1, "case_ids": [cid(1), cid(2)]}
    assert "sources" not in details  # 가설 생성 쪽 sources.case_ids와 섞지 않는다


def test_verify_counts_a_search_that_found_nothing(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = make_service(embedder=VectorEmbedder({CASE_QUERY: [0.0, 0.0, -1.0]}))
    install_case_service(monkeypatch, service)
    hunt_id = add_hunt(conn)
    run = run_with_case_tool(db, [search_call(), {"final": verification("inconclusive", 0.5, [])}])

    details = verify_details(db, run, hunt_id)

    assert details["verify_cases"] == {"tool_calls": 1, "case_ids": []}


def test_verify_without_a_search_has_no_verify_cases_key(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_case_service(monkeypatch)
    hunt_id = add_hunt(conn)
    run = run_with_case_tool(db, [{"final": verification("inconclusive", 0.5, [])}])

    details = verify_details(db, run, hunt_id)

    assert "verify_cases" not in details


def test_a_failed_verify_leaves_no_verify_cases(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_case_service(monkeypatch)
    hunt_id = add_hunt(conn)
    # 도구는 불렀지만 최종 답이 없어 실패한다(턴을 다 쓴다)
    run = run_with_case_tool(db, [search_call() for _ in range(14)])

    details = verify_details(db, run, hunt_id)

    assert "verify_failures" in details
    assert "verify_cases" not in details


def test_verify_marks_cases_unavailable_when_the_agent_log_cannot_be_read(
    db: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any) -> Any:
        raise psycopg.OperationalError("down")

    install_case_service(monkeypatch)
    monkeypatch.setattr(store, "case_search_ids", broken)
    hunt_id = add_hunt(conn)
    run = run_with_case_tool(db, [search_call(), {"final": verification("inconclusive", 0.5, [])}])

    details = verify_details(db, run, hunt_id)

    assert details["verify_cases"] == {"unavailable": True}
    assert hunt_status(conn, hunt_id) == "inconclusive"  # 검증 결과는 저장한다


def hunt_status(conn: psycopg.Connection, hunt_id: str) -> str:
    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None
    return hunt["status"]


# 수집·정규화한 Event를 도구로 읽어 인용한다(#423)


@pytest.fixture
def agent_reader(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """에이전트 도구가 접속하는 soc_agent_reader 멤버 임시 LOGIN 역할. 끝나면 지운다."""
    name = f"soc_test_reader_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(16)
    with psycopg.connect(db, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE soc_agent_reader").format(
                sql.Identifier(name), sql.Literal(password)
            )
        )
    monkeypatch.setenv("AGENT_DATABASE_URL", make_conninfo(db, user=name, password=password))
    try:
        yield
    finally:
        with psycopg.connect(db, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name)))


def test_verify_reads_a_normalized_event_with_tools_and_cites_its_id(
    db: str, conn: psycopg.Connection, agent_reader: None
) -> None:
    # 시드 원본은 정규화 대상에서 뺀다. 아래에서 넣는 원본 하나만 정규화한다
    conn.execute(
        "INSERT INTO normalize_status (raw_id, status) SELECT id, 'failed' FROM raw_records"
    )
    original = {
        "_index": ".ds-filebeat-9.5.0-2026.12.01-000001",
        "_id": "hand-l3-event",
        "_source": {
            "@timestamp": datetime.fromtimestamp((NOW_MS - 3_600_000) / 1000, UTC).isoformat(),
            "event": {"module": "nginx", "dataset": "nginx.access"},
            "source": {"ip": "192.0.2.77"},
            "http": {"request": {"method": "POST"}, "response": {"status_code": 200}},
            "url": {"original": "/upload"},
        },
    }
    raw_id = new_id("raw")
    conn.execute(
        "INSERT INTO raw_records (id, kind, siem_profile, siem_ref, fetched_at, original_text)"
        " VALUES (%s, 'event', 'elk-test', 'hand-l3-event', %s, %s)",
        (raw_id, NOW, json.dumps(original)),
    )
    normalize_run(NormalizeSettings(10, 60, 5, 5000), conn, "l3-test")
    event_id, ocsf_class, entities = conn.execute(
        "SELECT id, ocsf_class, entities FROM events WHERE raw_id = %s", (raw_id,)
    ).fetchone()

    def verdict(items: Any) -> dict[str, Any]:
        listed, read = (parse(output)["records"] for output in tool_outputs(items))
        assert [record["id"] for record in listed] == [event_id]
        assert read[0]["details"]["id"] == event_id and read[0]["class_uid"] == 4002
        return verification("confirmed", 0.9, [listed[0]["id"]], siem_refs=[])

    window = {"start_ms": NOW_MS - 7 * DAY_MS, "end_ms": NOW_MS}
    model = FakeModel(
        {
            "steps": [
                {
                    "tool_call": {
                        "name": "query_records",
                        "arguments": {
                            "kind": "event",
                            **window,
                            "entity_type": "ip",
                            "entity_value": "192.0.2.77",
                        },
                    }
                },
                {"tool_call": {"name": "get_event", "arguments": {"id": event_id}}},
                {"final_from_input": verdict},
            ]
        }
    )
    config = copy.deepcopy(load_agent_config())
    config["tools"]["allowed"]["l3_verify"] = ["query_records", "get_event"]
    sink = MemoryLogSink()

    def run(task: AgentTask) -> AgentResult:
        return run_task(
            task,
            model=model,
            model_name="fake-model",
            log_sink=sink,
            config=config,
            registry=default_registry(),
        )

    hunt_id = add_hunt(conn)
    verifier(db, run).handle(hunt_id)

    hunt = store.read_hunt(conn, hunt_id)
    assert hunt is not None and ocsf_class == 4002
    assert (hunt["status"], hunt["evidence_ids"]) == ("confirmed", [event_id])
    assert hunt["entities"] == entities
    assert [r["name"] for r in sink.rows if r["kind"] == "tool"] == ["query_records", "get_event"]
