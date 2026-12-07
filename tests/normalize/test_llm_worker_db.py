"""이벤트 LLM 정규화 워커의 대상 선택, 재사용, 재시도, 상한, 임대, 명령을 확인한다(db, #424).

모델은 부르지 않는다. run_agent 자리에 가짜 함수를 넣고 미리 정한 AgentResult를 돌려준다.
원본은 tests/fixtures/normalize/llm_events.json의 손으로 만든 샘플이다.
"""

import copy
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from conftest import HiddenUrl

from soc.agent.types import AgentResult, AgentTask
from soc.contracts import to_datetime
from soc.db.migrate import migrate
from soc.ids import new_id, siem_ref_key
from soc.normalize import llm as llm_module
from soc.normalize.config import LlmSettings, Settings
from soc.normalize.llm import EventLlmWorker
from soc.normalize.llm_mapping import signature
from soc.normalize.run import run

pytestmark = pytest.mark.db

DATA = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "normalize" / "llm_events.json").read_text(
        encoding="utf-8"
    )
)
HITS, MAPPINGS = DATA["hits"], DATA["mappings"]
SETTINGS = Settings(
    batch_size=200, lease_seconds=600, connect_timeout_seconds=5, asset_statement_timeout_ms=5000
)
LLM = LlmSettings(
    max_attempts=3,
    block_after_failures=3,
    retire_after_failures=5,
    max_runs_per_day=500,
    sample_max_chars=6000,
    retry_delay_seconds=300,
    lease_seconds=600,
)
SECRET = "SECRET-SESSION-VALUE"
NGINX = {
    "_index": "logs-nginx.access-default-2026.12.01",
    "_id": "n1",
    "_source": {
        "@timestamp": "2026-12-01T01:02:03.000Z",
        "event": {"dataset": "nginx.access"},
        "source": {"ip": "192.0.2.10"},
        "http": {"request": {"method": "GET"}, "response": {"status_code": 200}},
        "url": {"path": "/"},
    },
}
BROKEN_TIME = {"_index": "filebeat-9.0.0-2026.12.01", "_id": "b1", "_source": {"@timestamp": "x"}}


class Script:
    """run_agent 자리에 넣는 가짜. 미리 정한 결과를 차례로 돌려주고 받은 작업을 남긴다."""

    def __init__(self, *results: AgentResult) -> None:
        self.results = list(results)
        self.tasks: list[AgentTask] = []

    def __call__(self, task: AgentTask) -> AgentResult:
        self.tasks.append(task)
        if not self.results:
            raise AssertionError("모델을 부르면 안 된다")
        return self.results.pop(0)


def ok(mapping: dict[str, Any]) -> AgentResult:
    return AgentResult(True, copy.deepcopy(mapping), None, None, new_id("run"))


def failed(kind: str) -> AgentResult:
    return AgentResult(False, None, kind, "detail", new_id("run"))  # type: ignore[arg-type]


def broken(*changes: Any) -> dict[str, Any]:
    value = copy.deepcopy(MAPPINGS["flow_4001"])
    value["entries"].append({"target": "bogus.field", "from": ["source.ip"]})
    for change in changes:
        change(value)
    return value


@pytest.fixture
def url(temp_database: HiddenUrl) -> str:
    migrate(temp_database)
    return str(temp_database)


@pytest.fixture
def conn(url: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(url, autocommit=True) as connection:
        yield connection


def add_raw(conn: psycopg.Connection, original: dict[str, Any]) -> str:
    raw_id = new_id("raw")
    conn.execute(
        "INSERT INTO raw_records (id, kind, siem_profile, siem_ref, fetched_at, original_text)"
        " VALUES (%s, 'event', 'elk-test', %s, %s, %s)",
        (
            raw_id,
            siem_ref_key(f"{original['_index']}/{original['_id']}-{raw_id}"),
            to_datetime(1793754000000),
            json.dumps(original, ensure_ascii=True),
        ),
    )
    return raw_id


def stored(conn: psycopg.Connection, *originals: dict[str, Any] | str) -> list[str]:
    """원본을 넣고 규칙 정규화까지 한다. 이름이면 샘플, 객체면 그대로 쓴다."""
    ids = [add_raw(conn, HITS[o] if isinstance(o, str) else o) for o in originals]
    run(SETTINGS, conn, "owner-1")
    return ids


def worker(url: str, script: Script, **changes: int) -> EventLlmWorker:
    values = {**LLM.__dict__, **changes}
    return EventLlmWorker(url, SETTINGS, LlmSettings(**values), run=script)


def llm_status(conn: psycopg.Connection, raw_id: str) -> tuple[Any, ...] | None:
    return conn.execute(
        "SELECT status, attempts, last_errors, next_try_at IS NOT NULL, lease_owner"
        " FROM event_llm_status WHERE raw_id = %s",
        (raw_id,),
    ).fetchone()


def event(conn: psycopg.Connection, raw_id: str) -> tuple[Any, ...]:
    return conn.execute(
        "SELECT id, ocsf_class, ocsf FROM events WHERE raw_id = %s", (raw_id,)
    ).fetchone()


def norm_status(conn: psycopg.Connection, raw_id: str) -> tuple[Any, ...]:
    return conn.execute(
        "SELECT outcome, error_code, source, mapping_id FROM normalize_status WHERE raw_id = %s",
        (raw_id,),
    ).fetchone()


def handle_all(w: EventLlmWorker, conn: psycopg.Connection, raw_ids: list[str]) -> None:
    for raw_id in raw_ids:
        w.handle(raw_id)


# --- 대상 고르기 ---


def test_poll_picks_only_fallback_events_the_rules_could_not_handle(
    url: str, conn: psycopg.Connection
) -> None:
    dns, cloud, nginx, bad_time, issued, tried = stored(
        conn,
        "suricata_dns",
        "cloudtrail_delete",
        NGINX,
        BROKEN_TIME,
        "suricata_flow",
        "suricata_flow_second",
    )
    conn.execute(
        "UPDATE normalize_status SET source = 'issued', outcome = NULL WHERE raw_id = %s", (issued,)
    )
    conn.execute("INSERT INTO event_llm_status (raw_id, status) VALUES (%s, 'gave_up')", (tried,))

    assert norm_status(conn, cloud)[:3] == ("fallback", "class_validation_failed", "class_6003")
    assert norm_status(conn, nginx)[0] == "ok"
    assert conn.execute(
        "SELECT status FROM normalize_status WHERE raw_id = %s", (bad_time,)
    ).fetchone() == ("failed",)

    assert worker(url, Script()).poll(10) == [dns, cloud]


def test_a_retry_waits_for_its_time_and_a_lease_keeps_other_workers_away(
    url: str, conn: psycopg.Connection
) -> None:
    dns, cloud = stored(conn, "suricata_dns", "cloudtrail_delete")
    conn.execute(
        "INSERT INTO event_llm_status (raw_id, status, next_try_at)"
        " VALUES (%s, 'retry', now() + interval '1 hour')",
        (dns,),
    )
    conn.execute(
        "INSERT INTO event_llm_status (raw_id, status, lease_owner, lease_expires_at)"
        " VALUES (%s, 'retry', 'other', now() + interval '1 hour')",
        (cloud,),
    )
    w = worker(url, Script())
    assert w.poll(10) == []

    conn.execute("UPDATE event_llm_status SET next_try_at = now() - interval '1 second'")
    conn.execute("UPDATE event_llm_status SET lease_expires_at = now() - interval '1 second'")
    assert w.poll(10) == [dns, cloud]


def test_only_one_original_per_signature_is_sent_to_the_model_until_a_mapping_exists(
    url: str, conn: psycopg.Connection
) -> None:
    flow, second, dns = stored(conn, "suricata_flow", "suricata_flow_second", "suricata_dns")
    w = worker(url, Script())
    assert w.poll(10) == [flow, dns]  # 같은 서명의 두 번째는 대표가 매핑을 저장한 뒤에 한다

    sig = signature(HITS["suricata_flow"], "unknown")
    assert sig is not None
    conn.execute(
        "INSERT INTO event_llm_mappings (signature, class_uid, mapping) VALUES (%s, 4001, %s)",
        (sig.base, json.dumps(MAPPINGS["flow_4001"])),
    )
    assert w.poll(10) == [dns, flow, second]  # 모델이 필요한 것을 먼저, 모델 없이 되는 것은 뒤에
    assert w.poll(2) == [dns, flow]


# --- 한 건의 처리 ---


def test_the_first_event_costs_one_run_and_the_second_none(
    url: str, conn: psycopg.Connection
) -> None:
    first, second = stored(conn, "suricata_flow", "suricata_flow_second")
    ids = {r: event(conn, r)[0] for r in (first, second)}
    script = Script(ok(MAPPINGS["flow_4001"]))
    w = worker(url, script)

    w.handle(first)
    w.handle(second)

    assert len(script.tasks) == 1  # 두 번째는 저장한 매핑으로 모델 없이 처리됐다
    task = script.tasks[0]
    assert (task.stage, task.task, task.subject_type, task.subject_id, task.attempt) == (
        "norm",
        "norm_event",
        "raw",
        first,
        1,
    )
    assert task.output_contract == "event_mapping" and task.cited_ids({}) == []
    mapping = conn.execute(
        "SELECT id, variant, class_uid, status, run_id, sample_raw_id, reviewed_by"
        " FROM event_llm_mappings"
    ).fetchall()
    assert len(mapping) == 1
    mapping_id, variant, class_uid, state, run_id, sample, reviewed = mapping[0]
    assert (variant, class_uid, state, sample, reviewed) == ("", 4001, "active", first, None)
    assert run_id.startswith("run_")
    for raw_id in (first, second):
        row = event(conn, raw_id)
        assert (row[0], row[1]) == (ids[raw_id], 4001)  # 같은 evt_가 class 4001로 바뀌었다
        assert norm_status(conn, raw_id) == ("ok", None, "llm", mapping_id)
    assert llm_status(conn, first)[:2] == ("done", 1)
    assert llm_status(conn, second)[:2] == ("done", 0)
    assert conn.execute("SELECT count(*) FROM events").fetchone() == (2,)


def test_validation_errors_go_back_to_the_next_run_as_paths_and_codes(
    url: str, conn: psycopg.Connection
) -> None:
    (flow,) = stored(conn, "suricata_flow")

    def wrong_type_and_missing_path(m: dict[str, Any]) -> None:
        m["entries"] = [e for e in m["entries"] if e["target"] != "bogus.field"]
        m["entries"].append({"target": "src_endpoint.port", "from": ["source.ip"]})
        m["entries"].append({"target": "src_endpoint.hostname", "from": ["no.such"]})

    script = Script(ok(broken(wrong_type_and_missing_path)), ok(MAPPINGS["flow_4001"]))
    w = worker(url, script)

    w.handle(flow)

    state = llm_status(conn, flow)
    assert state[:2] == ("retry", 1) and state[3] is False  # 바로 다음 라운드에 다시 집는다
    assert "src_endpoint.port type_mismatch" in state[2]
    assert state[2][-1] == "src_endpoint.hostname from_missing"  # 검증 오류가 앞, 알림이 뒤
    assert event(conn, flow)[1] == 0  # 저장하지 않았다
    assert w.poll(5) == [flow]

    w.handle(flow)

    second = script.tasks[1]
    assert second.attempt == 2 and second.data["previous_errors"] == state[2]
    assert "192.0.2.10" not in json.dumps(second.data["previous_errors"])
    assert event(conn, flow)[1] == 4001 and llm_status(conn, flow)[:2] == ("done", 2)


def test_three_failed_runs_leave_the_base_event_and_a_person_can_try_again(
    url: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    (flow,) = stored(conn, "suricata_flow")
    w = worker(url, Script(*[ok(broken()) for _ in range(3)]))

    handle_all(w, conn, [flow, flow, flow])

    assert llm_status(conn, flow)[:2] == ("gave_up", 3)
    assert event(conn, flow)[1] == 0
    assert norm_status(conn, flow)[:3] == ("fallback", "unsupported_event_mapping", "unknown")
    assert w.poll(5) == []
    assert conn.execute("SELECT count(*) FROM event_llm_mappings").fetchone() == (0,)

    monkeypatch.setenv("DATABASE_URL", url)
    assert llm_module.main(["retry", "--gave-up"]) == 0
    assert llm_status(conn, flow)[:2] == ("retry", 0)
    assert w.poll(5) == [flow]


@pytest.mark.parametrize("failure", ["rate_limited", "provider_error"])
def test_a_failed_call_is_not_counted_and_waits(
    url: str, conn: psycopg.Connection, failure: str
) -> None:
    (flow,) = stored(conn, "suricata_flow")
    w = worker(url, Script(failed(failure)))

    w.handle(flow)

    assert llm_status(conn, flow)[:4] == ("retry", 0, [], True)  # 시도로 세지 않고 기다린다
    assert w.poll(5) == []
    assert event(conn, flow)[1] == 0


def test_a_worker_without_a_connected_llm_never_counts_or_gives_up(
    url: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """norm_event 슬롯에 LLM이 없으면 진짜 run_agent가 provider_error로 끝난다(#446). 몇 번이든
    시도로 세지 않고 gave_up·차단도 만들지 않으며, 슬롯이 연결되면 그대로 이어서 처리한다."""
    monkeypatch.setenv("DATABASE_URL", url)
    flows = stored(conn, "suricata_flow", "suricata_flow")
    w = EventLlmWorker(url, SETTINGS, LlmSettings(**{**LLM.__dict__, "retry_delay_seconds": 0}))
    for _ in range(LLM.max_attempts + LLM.block_after_failures):
        for flow in flows:
            w.handle(flow)

    for flow in flows:
        assert llm_status(conn, flow)[:3] == ("retry", 0, [])
        assert event(conn, flow)[1] == 0
    assert conn.execute("SELECT count(*) FROM event_llm_signatures").fetchone()[0] == 0
    assert (
        conn.execute("SELECT count(*) FROM event_llm_status WHERE status <> 'retry'").fetchone()[0]
        == 0
    )
    assert w.poll(5)  # 연결되면 다시 집을 수 있다


def test_a_cancelled_run_is_retried_at_once(url: str, conn: psycopg.Connection) -> None:
    (flow,) = stored(conn, "suricata_flow")
    worker(url, Script(failed("cancelled"))).handle(flow)
    assert llm_status(conn, flow)[:2] == ("retry", 0)
    assert worker(url, Script()).poll(5) == [flow]


@pytest.mark.parametrize("failure", ["budget_exceeded", "format_error"])
def test_a_run_that_overran_or_broke_the_format_is_counted(
    url: str, conn: psycopg.Connection, failure: str
) -> None:
    (flow,) = stored(conn, "suricata_flow")

    worker(url, Script(failed(failure))).handle(flow)

    assert llm_status(conn, flow)[:3] == ("retry", 1, [f"(run) {failure}"])


def test_the_daily_cap_counts_runs_from_the_agent_log(url: str, conn: psycopg.Connection) -> None:
    (flow,) = stored(conn, "suricata_flow")
    for run_id in ("run_a", "run_b"):
        conn.execute(
            "INSERT INTO agent_logs (id, run_id, stage, subject_type, subject_id, seq, kind, name,"
            " input, outcome, started_at, duration_ms, details)"
            " VALUES (%s, %s, 'norm', 'raw', %s, 1, 'model', 'm', '{}', 'ok', now(), 5, '{}')",
            (new_id("agl"), run_id, flow),
        )
    script = Script()
    w = worker(url, script, max_runs_per_day=2)

    assert w.poll(5) == []
    w.handle(flow)

    assert script.tasks == []  # 모델을 부르지 않았다
    assert llm_status(conn, flow)[:4] == ("retry", 0, [], True)


def test_a_signature_that_keeps_failing_is_blocked_until_a_person_unblocks_it(
    url: str, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    extra = copy.deepcopy(HITS["suricata_flow"])
    extra["_id"] = "s9"
    one, two, three, four = stored(
        conn, "suricata_flow", "suricata_flow_second", extra, "suricata_flow_second"
    )
    script = Script(ok(broken()), ok(broken()), ok(broken()))
    w = worker(url, script, max_attempts=5)

    handle_all(w, conn, [one, two, three])

    assert [llm_status(conn, r)[0] for r in (one, two, three)] == ["retry", "retry", "blocked"]
    sig = signature(HITS["suricata_flow"], "unknown")
    assert sig is not None
    w.handle(four)  # 차단된 서명은 모델을 부르지 않는다(가짜는 결과가 없어 부르면 실패한다)
    assert llm_status(conn, four)[0] == "blocked"
    assert w.poll(10) == []

    monkeypatch.setenv("DATABASE_URL", url)
    assert llm_module.main(["unblock", sig.base]) == 0
    assert llm_status(conn, three)[:2] == ("retry", 0) and llm_status(conn, four)[0] == "retry"
    assert conn.execute("SELECT count(*) FROM event_llm_signatures").fetchone() == (0,)


def test_two_workers_never_take_the_same_original(url: str, conn: psycopg.Connection) -> None:
    (flow,) = stored(conn, "suricata_flow")
    other = Script()
    second = worker(url, other)

    def during_the_run(task: AgentTask) -> AgentResult:
        second.handle(task.subject_id)  # 첫 워커가 임대를 쥔 사이에 둘째가 같은 원본을 집으려 한다
        return ok(MAPPINGS["flow_4001"])

    first = EventLlmWorker(url, SETTINGS, LLM, run=during_the_run)
    first.handle(flow)

    assert other.tasks == []
    assert llm_status(conn, flow)[:2] == ("done", 1)
    assert llm_status(conn, flow)[4] is None  # 임대는 풀렸다


def test_a_document_that_is_no_longer_a_target_is_skipped(
    url: str, conn: psycopg.Connection
) -> None:
    (flow,) = stored(conn, "suricata_flow")
    conn.execute(
        "UPDATE normalize_status SET source = 'issued', outcome = NULL WHERE raw_id = %s", (flow,)
    )
    script = Script()

    worker(url, script).handle(flow)

    assert script.tasks == [] and llm_status(conn, flow) is None


# --- 모델 입력 ---


def test_the_model_sees_a_masked_and_capped_sample_with_ocsf_hints(
    url: str, conn: psycopg.Connection
) -> None:
    (modsec,) = stored(conn, "modsecurity_with_cookie")
    script = Script(failed("cancelled"))
    worker(url, script).handle(modsec)
    data = script.tasks[0].data
    text = json.dumps(data, ensure_ascii=False)
    assert SECRET not in text and "[REDACTED]" in text
    assert data["document"]["event"]["dataset"] == "modsecurity"
    assert data["index"] == "filebeat-9.0.0-2026.12.01" and data["attempt"] == 1
    assert "previous_errors" not in data and "document_truncated" not in data
    assert data["hints"] == {"ecs_category": ["web"], "ecs_type": [], "ocsf_categories": [4, 6]}

    big = copy.deepcopy(HITS["modsecurity_with_cookie"])
    big["_id"] = "m2"
    big["_source"]["message"] = "x" * 3000
    (cut,) = stored(conn, big)
    script = Script(failed("cancelled"))
    worker(url, script, sample_max_chars=500).handle(cut)
    data = script.tasks[0].data
    assert "document" not in data and data["document_truncated"] is True
    assert len(data["document_text"]) == 500 and data["document_chars"] > 3000
    assert SECRET not in json.dumps(data)


# --- 명령 ---


def test_review_retire_list_and_reapply_commands(
    url: str,
    conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first, second = stored(conn, "suricata_flow", "suricata_flow_second")
    handle_all(worker(url, Script(ok(MAPPINGS["flow_4001"]))), conn, [first, second])
    mapping_id = norm_status(conn, first)[3]
    monkeypatch.setenv("DATABASE_URL", url)

    assert llm_module.main(["list"]) == 0
    listing = capsys.readouterr().out
    assert f"매핑 {mapping_id} active class=4001 uses=2 failures=0 확인=아니오" in listing
    assert "done=2" in listing

    assert llm_module.main(["review", str(mapping_id), "reviewer"]) == 0
    assert conn.execute("SELECT reviewed_by FROM event_llm_mappings").fetchone() == ("reviewer",)

    fixed = copy.deepcopy(MAPPINGS["flow_4001"])
    fixed["entries"][1]["const"] = 1  # activity_id 6 → 1
    conn.execute("UPDATE event_llm_mappings SET mapping = %s", (json.dumps(fixed),))
    capsys.readouterr()
    assert llm_module.main(["reapply", str(mapping_id)]) == 0
    assert "대상 2건 다시 쓴 것 2" in capsys.readouterr().out
    assert event(conn, first)[2]["activity_id"] == 1 and event(conn, second)[2]["activity_id"] == 1

    assert llm_module.main(["retire", str(mapping_id)]) == 0
    assert conn.execute("SELECT status, retired_reason FROM event_llm_mappings").fetchone() == (
        "retired",
        "manual",
    )
    assert event(conn, first)[1] == 4001  # 폐기해도 이미 쓴 행은 Base Event로 낮추지 않는다


def test_commands_need_the_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert llm_module.main(["list"]) == 2


def test_the_stage_is_a_separate_executor_stage_from_alert_normalize() -> None:
    assert EventLlmWorker.stage == "norm" and EventLlmWorker.name == "event_llm"
    assert threading.current_thread() is not None
