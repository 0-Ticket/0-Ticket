"""LLM 설정(#446)의 DB 없는 부분: 암호화, base URL, 연결 확인, 가림, 실행기 대기, 권한."""

import json
import logging
from typing import Any

import httpx2
import pytest
from auth_support import make_client, make_user
from cryptography.fernet import Fernet
from llm_support import SAMPLE, public_resolve

from soc.agent import llm_store
from soc.agent.check import check_connection
from soc.agent.executor import Executor
from soc.agent.llm import build_client
from soc.agent.redact import build_redactor
from soc.agent.types import TASK_NAMES
from soc.pipeline.workers import NormalizeWorker, TicketingWorker

KEY = SAMPLE["api_key"]
LLM = {"strict_mode": False, "timeout_seconds": 5, "rate_limit_retries": 0}
CONFIG = {"llm": LLM, "agent": {s: {"reasoning_effort": "low"} for s in ("l1", "l2", "l3")}}
CONNECTION = llm_store.LLMConnection(SAMPLE["base_url"], SAMPLE["model"], KEY)


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_store, "_resolve", public_resolve)


# 키


def test_key_is_encrypted_and_round_trips() -> None:
    env = {"LLM_MASTER_KEY": Fernet.generate_key().decode()}
    stored = llm_store.encrypt(KEY, env)
    assert KEY not in stored
    assert llm_store.decrypt(stored, env) == KEY


@pytest.mark.parametrize("value", [None, "", "not-a-fernet-key"])
def test_missing_or_bad_master_key_is_refused_without_values(value: str | None) -> None:
    env = {} if value is None else {"LLM_MASTER_KEY": value}
    with pytest.raises(llm_store.MasterKeyError) as info:
        llm_store.encrypt(KEY, env)
    assert KEY not in str(info.value)
    assert not value or value not in str(info.value)


def test_key_hint_shows_only_the_end_of_a_long_key() -> None:
    assert llm_store.key_hint(KEY) == "abcd"
    assert llm_store.key_hint("short-key") is None
    assert llm_store.key_hint(None) is None


def test_redactor_masks_the_run_key_and_the_master_key() -> None:
    master = Fernet.generate_key().decode()
    redact = build_redactor(CONFIG, {"LLM_MASTER_KEY": master}, extra=(KEY,))
    assert KEY not in redact(f"a {KEY} b") and master not in redact(f"a {master} b")


# base URL


@pytest.mark.parametrize(
    "url",
    [
        "http://llm.example.com/v1",
        "ftp://llm.example.com",
        "https://user:pw@llm.example.com/v1",
        "https://llm.example.com/v1?x=1",
        "https:///v1",
        "https://llm.example.com:99999/v1",
    ],
)
def test_bad_url_shapes_are_rejected(url: str) -> None:
    with pytest.raises(llm_store.UrlNotAllowed):
        llm_store.check_base_url(url, ())


@pytest.mark.parametrize(
    "address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "::ffff:127.0.0.1", "224.0.0.1"]
)
def test_non_public_addresses_are_rejected(address: str) -> None:
    with pytest.raises(llm_store.UrlNotAllowed):
        llm_store.check_base_url(SAMPLE["base_url"], (), resolve=lambda h, p: [address])


def test_one_private_answer_rejects_the_host() -> None:
    answers = [SAMPLE["public_ip"], "10.0.0.1"]
    with pytest.raises(llm_store.UrlNotAllowed):
        llm_store.check_base_url(SAMPLE["base_url"], (), resolve=lambda h, p: answers)


def test_allowed_local_host_passes_without_resolving() -> None:
    def never(host: str, port: int) -> list[str]:
        raise AssertionError

    url = "http://localhost:11434/v1"
    assert llm_store.check_base_url(url, ("localhost:11434",), resolve=never) is True
    with pytest.raises(llm_store.UrlNotAllowed):
        llm_store.check_base_url(url, ("localhost:1",), resolve=lambda h, p: ["127.0.0.1"])


def test_client_does_not_follow_redirects() -> None:
    client, _ = build_client(CONFIG, CONNECTION)
    assert client._client.follow_redirects is False


# 연결 확인(가짜 전송 계층)


def completion(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "c",
        "object": "chat.completion",
        "created": 0,
        "model": SAMPLE["model"],
        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
    }


def call(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    function = {"name": name, "arguments": json.dumps(arguments)}
    return completion(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": call_id, "type": "function", "function": function}],
        }
    )


def good(request: httpx2.Request) -> httpx2.Response:
    results = [m for m in json.loads(request.content)["messages"] if m["role"] == "tool"]
    if not results:
        body = call("1", "get_check_code", {})
    elif len(results) == 1:
        body = call("2", "confirm_check_code", {"code": results[0]["content"]})
    else:
        body = completion({"role": "assistant", "content": "done"})
    return httpx2.Response(200, json=body)


def check(handler: Any, caplog: pytest.LogCaptureFixture | None = None) -> Any:
    return check_connection(
        CONFIG,
        CONNECTION,
        ["l1_alert_triage"],
        http_client=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )


def test_two_chained_tool_calls_and_an_answer_pass() -> None:
    assert check(good).failure is None


def test_answer_without_tool_calls_is_tool_call_failed() -> None:
    answer = completion({"role": "assistant", "content": "hi"})
    assert check(lambda r: httpx2.Response(200, json=answer)).failure == "tool_call_failed"


BODY = "secret-response-body"


@pytest.mark.parametrize(
    ("status", "failure"),
    [
        (401, "auth_failed"),
        (403, "auth_failed"),
        (429, "rate_limited"),
        (404, "http_error"),
        (302, "http_error"),
        (500, "http_error"),
    ],
)
def test_http_failures_are_told_apart_with_the_body_only_in_message(
    status: int, failure: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="soc")
    text = f"{BODY} {KEY} " + "y" * 300
    result = check(lambda r: httpx2.Response(status, text=text, headers={"location": "http://x"}))
    assert (result.failure, result.status) == (failure, status)
    assert result.message.startswith(f"{BODY} [REDACTED] ") and len(result.message) == 200
    assert BODY not in repr(result) and BODY not in caplog.text and KEY not in caplog.text


def test_timeout_is_told_apart() -> None:
    def slow(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("t", request=request)

    assert check(slow).failure == "timeout"


# 실행기 대기


class Worker:
    stage = "l2"

    def __init__(self, name: str) -> None:
        self.name = name
        self.polls = 0

    def poll(self, limit: int) -> list[str]:
        self.polls += 1
        return []

    def handle(self, subject_id: str) -> None:
        raise AssertionError


def test_workers_wait_for_their_slots_and_log_only_on_change(
    caplog: pytest.LogCaptureFixture,
) -> None:
    workers = {name: Worker(name) for name in ("l2_ticket_index", "l2_branch", "l2_analyze")}
    ready: set[str] = {"l2_investigate"}
    config = {
        "executor": {
            "shutdown_timeout_seconds": 1,
            "l2": {
                "interval_seconds": 1,
                "poll_limit": 1,
                "workers": [f"soc.t:{n}" for n in workers],
            },
        }
    }
    executor = Executor(
        config,
        resolve=lambda path: lambda cfg: workers[path.split(":")[1]],
        ready_slots=lambda: set(ready),
    )
    caplog.set_level(logging.INFO, logger="soc.agent.executor")
    stage = executor._threads[0]
    stage._round()
    stage._round()
    assert [w.polls for w in workers.values()] == [2, 0, 0]
    assert caplog.text.count("LLM 미설정") == 2
    assert "l2_classify" in caplog.text and "l2_report" in caplog.text
    ready.update({"l2_classify", "l2_report"})
    stage._round()
    assert [w.polls for w in workers.values()] == [3, 1, 1]


def test_worker_table_covers_every_task() -> None:
    assert {s for _, slots in llm_store.WORKERS.values() for s in slots} == set(TASK_NAMES)
    assert len(llm_store.WORKERS) == 10  # 파이프 코드 워커 2개(#447)와 이벤트 LLM 정규화(#424) 포함
    # 파이프의 코드 워커는 순서도에 나오지만 LLM과 관계없이 돈다
    for name in (NormalizeWorker.name, TicketingWorker.name):
        assert llm_store.WORKERS[name][1] == ()
    # 선은 표에 있는 워커만 잇는다
    assert {n for edge in llm_store.EDGES for n in edge[:2]} == set(llm_store.WORKERS)


# API 권한

ROUTES = [
    ("GET", "/api/llm/status"),
    ("GET", "/api/llm/connections"),
    ("POST", "/api/llm/connections"),
    ("PUT", "/api/llm/connections/x"),
    ("DELETE", "/api/llm/connections/x"),
    ("POST", "/api/llm/check"),
]


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_llm_routes_are_admin_only(method: str, path: str) -> None:
    body = {"name": "n", "base_url": SAMPLE["base_url"], "model": "m", "api_key": KEY}
    assert make_client().request(method, path, json=body).status_code == 401
    analyst = make_client(make_user("analyst", frozenset()))
    assert analyst.request(method, path, json=body).status_code == 403


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_llm_routes_refuse_without_master_key(
    method: str, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LLM_MASTER_KEY", raising=False)
    body = {"name": "n", "base_url": SAMPLE["base_url"], "model": "m", "api_key": KEY}
    response = make_client(make_user("admin")).request(method, path, json=body)
    assert response.status_code == 503
    assert response.json() == {"error": "llm_master_key_missing"}


def test_invalid_body_never_echoes_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MASTER_KEY", Fernet.generate_key().decode())
    response = make_client(make_user("admin")).post("/api/llm/connections", json={"api_key": KEY})
    assert response.status_code == 422 and KEY not in response.text
