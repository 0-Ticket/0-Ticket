"""LLM 설정 저장(#446): 실제 DB로 연결 제약, 암호화, 키 규칙, 연결 확인 조건, 변경 기록."""

import logging
from typing import Any

import httpx2
import psycopg
import pytest
from auth_support import make_client, make_user
from conftest import HiddenUrl
from cryptography.fernet import Fernet
from llm_support import SAMPLE, public_resolve
from test_agent_core import make_task

from soc.agent import llm, llm_store, run_agent, runner
from soc.agent.check import CheckResult
from soc.api.routes import llm as routes
from soc.db.migrate import migrate
from soc.l3.__main__ import main as l3_main
from soc.pipeline.check import Skip, probe_llm

pytestmark = pytest.mark.db

KEY = SAMPLE["api_key"]
USER_ID = "00000000-0000-4000-8000-000000000001"  # auth_support.make_user의 id


class Checks:
    def __init__(self) -> None:
        self.calls: list[llm_store.LLMConnection] = []
        self.result = CheckResult(None)

    def __call__(self, config: Any, connection: Any, slots: Any) -> CheckResult:
        self.calls.append(connection)
        return self.result


@pytest.fixture
def db(temp_database: HiddenUrl, monkeypatch: pytest.MonkeyPatch) -> HiddenUrl:
    migrate(temp_database)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO users (id, username, display_name, password_hash, role, status)"
            " VALUES (%s, 'tester', 'Tester', 'x', 'admin', 'active')",
            (USER_ID,),
        )
    monkeypatch.setenv("DATABASE_URL", temp_database)
    monkeypatch.setenv("LLM_MASTER_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(llm_store, "_resolve", public_resolve)
    return temp_database


@pytest.fixture
def checks(monkeypatch: pytest.MonkeyPatch) -> Checks:
    fake = Checks()
    monkeypatch.setattr(routes, "check_connection", fake)
    return fake


@pytest.fixture
def client():
    return make_client(make_user("admin"))


def body(**over: Any) -> dict[str, Any]:
    return {
        "name": "a",
        "base_url": SAMPLE["base_url"],
        "model": "m",
        "api_key": KEY,
        "slots": ["l1_alert_triage", "l2_classify"],
        **over,
    }


def one(db: str, query: str) -> Any:
    with psycopg.connect(db) as conn:
        return conn.execute(query).fetchone()[0]


def test_create_stores_ciphertext_and_never_returns_the_key(
    db, checks, client, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    response = client.post("/api/llm/connections", json=body())
    assert response.status_code == 201, response.status_code
    assert response.json()["key_hint"] == "abcd"
    listed = client.get("/api/llm/connections")
    assert KEY not in response.text + listed.text + caplog.text
    assert KEY not in one(db, "SELECT api_key_encrypted FROM llm_connections")
    assert KEY not in one(db, "SELECT json_agg(c)::text FROM llm_changes c")
    assert one(db, "SELECT count(*) FROM llm_changes") == 3  # create + assign 2
    assert llm_store.ready_slots(db) == {"l1_alert_triage", "l2_classify"}
    assert llm_store.load_connection(db, "l2_classify").api_key == KEY
    status = client.get("/api/llm/status").json()
    assert len(status["slots"]) == 8 and len(status["workers"]) == 10
    assert len(status["missing"]) == 6
    assert {x["key"] for x in status["slots"] if x["ready"]} == {"l1_alert_triage", "l2_classify"}
    assert {"from": "l2_analyze", "to": "case_index", "label": "사람 승인"} in status["edges"]


def test_db_refuses_a_second_llm_for_a_slot(db, checks, client) -> None:
    client.post("/api/llm/connections", json=body())
    response = client.post("/api/llm/connections", json=body(name="b"))
    assert response.status_code == 409
    assert response.json() == {
        "error": "llm_slot_taken",
        "slots": ["l1_alert_triage", "l2_classify"],
    }
    assert one(db, "SELECT count(*) FROM llm_connections") == 1
    with (
        psycopg.connect(db, autocommit=True) as conn,
        pytest.raises(psycopg.errors.UniqueViolation),
    ):
        conn.execute("INSERT INTO llm_slots SELECT slot, llm_id FROM llm_slots")


def test_changing_url_needs_the_key_again(db, checks, client) -> None:
    llm_id = client.post("/api/llm/connections", json=body()).json()["id"]
    checks.calls.clear()
    moved = body(base_url="https://other.example.com/v1", api_key=None)
    for response in (
        client.put(f"/api/llm/connections/{llm_id}", json=moved),
        client.post(
            "/api/llm/check",
            json={**{k: v for k, v in moved.items() if k != "name"}, "llm_id": llm_id},
        ),
    ):
        assert response.status_code == 422
        assert response.json() == {"error": "llm_key_required"}
    assert checks.calls == []  # 저장한 키가 새 주소로 가지 않는다
    kept = client.put(f"/api/llm/connections/{llm_id}", json=body(api_key=None, model="m2"))
    assert kept.status_code == 200 and checks.calls[-1].api_key == KEY


def test_check_runs_only_when_needed_and_blocks_the_save(db, checks, client) -> None:
    llm_id = client.post("/api/llm/connections", json=body()).json()["id"]
    url = f"/api/llm/connections/{llm_id}"
    checks.calls.clear()
    checks.result = CheckResult("auth_failed", 401, "sample provider message")
    renamed = client.put(url, json=body(name="renamed", api_key=None, slots=["l2_classify"]))
    assert renamed.status_code == 200 and checks.calls == []
    for change in ({"model": "m2"}, {"slots": ["l2_classify", "l3_verify"]}):
        response = client.put(
            url, json=body(**{"api_key": None, "slots": ["l2_classify"], **change})
        )
        assert response.status_code == 422
        assert response.json() == {
            "error": "llm_check_failed",
            "failure": "auth_failed",
            "status": 401,
            "message": "sample provider message",
        }
    assert one(db, "SELECT model FROM llm_connections") == "m"
    assert one(db, "SELECT count(*) FROM llm_slots") == 1


def test_delete_is_refused_while_connected(db, checks, client) -> None:
    llm_id = client.post("/api/llm/connections", json=body()).json()["id"]
    url = f"/api/llm/connections/{llm_id}"
    assert client.delete(url).json() == {"error": "llm_in_use"}
    client.put(url, json=body(api_key=None, slots=[]))
    assert client.delete(url).status_code == 204
    assert one(db, "SELECT count(*) FROM llm_changes WHERE action = 'delete'") == 1
    assert client.delete(url).status_code == 404


def test_next_run_reads_the_new_settings(db, checks, client) -> None:
    llm_id = client.post("/api/llm/connections", json=body()).json()["id"]
    before = llm_store.load_connection(db, "l2_classify")
    client.put(f"/api/llm/connections/{llm_id}", json=body(api_key=None, model="m2"))
    assert before.model == "m"
    assert llm_store.load_connection(db, "l2_classify").model == "m2"


def test_wrong_master_key_makes_the_slot_not_ready(db, checks, client, monkeypatch) -> None:
    client.post("/api/llm/connections", json=body())
    monkeypatch.setenv("LLM_MASTER_KEY", Fernet.generate_key().decode())
    assert llm_store.ready_slots(db) == set()
    assert client.get("/api/llm/connections").json()["items"][0]["key_hint"] is None


def test_status_marks_an_undecryptable_key_not_ready_without_calling_the_model(
    db, checks, client, monkeypatch
) -> None:
    client.post("/api/llm/connections", json=body())
    checks.calls.clear()
    monkeypatch.setenv("LLM_MASTER_KEY", Fernet.generate_key().decode())
    slots = client.get("/api/llm/status").json()["slots"]
    assert not any(x["ready"] for x in slots)
    assert sum(x["llm_id"] is not None for x in slots) == 2
    assert checks.calls == []


def test_agent_reader_cannot_read_llm_tables(db) -> None:
    with psycopg.connect(db, autocommit=True) as conn:
        for table in ("llm_connections", "llm_slots", "llm_changes"):
            row = conn.execute(
                "SELECT has_table_privilege('soc_agent_reader', %s, 'SELECT')", (table,)
            ).fetchone()
            assert row[0] is False


def test_dev_seed_registers_and_connects(db, monkeypatch, capsys) -> None:
    from soc.agent import dev_llm_seed

    monkeypatch.setenv("LLM_DEV_API_KEY", KEY)
    monkeypatch.setattr(dev_llm_seed, "check_connection", lambda *a: CheckResult(None))
    args = ["--base-url", SAMPLE["base_url"], "--model", "m"]
    assert dev_llm_seed.main(args) == 0
    assert dev_llm_seed.main(args) == 0  # 다시 돌려도 된다
    assert len(llm_store.ready_slots(db)) == 8
    out = capsys.readouterr()
    assert KEY not in out.out + out.err


def test_run_agent_uses_the_db_llm_and_keeps_the_key_out_of_agent_log(
    db, checks, client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.post("/api/llm/connections", json=body(slots=["l1_alert_triage"]))
    sent: list[httpx2.Request] = []

    def echo(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        message = {"role": "assistant", "content": f"my key is {KEY}"}
        return httpx2.Response(
            200,
            json={
                "id": "c",
                "object": "chat.completion",
                "created": 0,
                "model": "m",
                "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            },
        )

    def build(config: Any, connection: Any) -> Any:
        transport = httpx2.AsyncClient(transport=httpx2.MockTransport(echo))
        return llm.build_client(config, connection, transport)

    monkeypatch.setattr(runner, "build_client", build)
    result = run_agent(make_task(task="l1_alert_triage"))
    assert result.failure == "format_error"
    assert sent[0].headers["authorization"] == f"Bearer {KEY}"
    logs = one(db, "SELECT json_agg(a)::text FROM agent_logs a")
    assert logs and KEY not in logs and KEY not in (result.detail or "")


def test_unconfigured_llm_skips_the_pipeline_check_and_stops_l3_hunt(
    db, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(Skip):
        probe_llm({})
    assert l3_main(["hunt"]) == 2
    assert "l3_hypothesize, l3_verify" in capsys.readouterr().err
