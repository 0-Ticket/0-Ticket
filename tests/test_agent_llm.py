"""LLM 연결·429 재시도·입력 예산(#210). 모두 네트워크 없이 돈다."""

import json
from typing import Any

import httpx2
import pytest
from agents import OpenAIChatCompletionsModel
from fake_model import FakeModel, load_scenario
from llm_support import public_resolve
from test_agent_core import CONFIG, REGISTRY, make_task, no_sleep

from soc.agent import llm_store, run_agent
from soc.agent.agent_log import MemoryLogSink
from soc.agent.llm import PLACEHOLDER_API_KEY, build_model, input_chars, tool_definition_chars
from soc.agent.llm_store import LLMConfigError, LLMConnection
from soc.agent.runner import _NoRecorder, run_task
from soc.contracts import validate_contract

FAKE_KEY = "fake-llm-key-5555"
FOUNDRY_URL = "https://fake-resource.openai.azure.com/openai/v1/"

PROVIDERS = {
    "foundry": LLMConnection(FOUNDRY_URL, "gpt-oss-120b-deploy", FAKE_KEY),
    "groq": LLMConnection("https://api.groq.com/openai/v1", "openai/gpt-oss-120b", FAKE_KEY),
    "ollama": LLMConnection("http://localhost:11434/v1", "gpt-oss:20b", None),
}


def llm_config(**llm: Any) -> dict[str, Any]:
    return {**CONFIG, "llm": {**CONFIG["llm"], "allowed_local_hosts": ["localhost:11434"], **llm}}


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_store, "_resolve", public_resolve)


def stage_config(**l1: Any) -> dict[str, Any]:
    return {**CONFIG, "agent": {**CONFIG["agent"], "l1": {**CONFIG["agent"]["l1"], **l1}}}


class SleepSpy:
    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


def run(scenario: str, *, config: dict[str, Any] = CONFIG, sleep: Any = no_sleep):
    model = FakeModel(scenario)
    sink = MemoryLogSink()
    result = run_task(
        make_task(),
        model=model,
        model_name="fake-model",
        log_sink=sink,
        config=config,
        registry=REGISTRY,
        sleep=sleep,
    )
    return result, model, sink


# 연결: DB에서 읽은 base_url·model·키를 그대로 쓴다


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_client_uses_connection_values(provider: str) -> None:
    connection = PROVIDERS[provider]
    model, name = build_model(llm_config(), connection)
    assert isinstance(model, OpenAIChatCompletionsModel)
    assert name == connection.model
    assert model.model == connection.model
    client = model._client
    assert str(client.base_url).rstrip("/") == connection.base_url.rstrip("/")
    assert client.max_retries == 0  # 재시도는 우리 래퍼 하나만 한다
    assert client.timeout == 60
    assert client.api_key == (connection.api_key or PLACEHOLDER_API_KEY)


def test_timeout_comes_from_config() -> None:
    model, _ = build_model(llm_config(timeout_seconds=15), PROVIDERS["groq"])
    assert model._client.timeout == 15


@pytest.mark.parametrize(
    "connection",
    [LLMConnection("", "gpt-oss-120b", FAKE_KEY), LLMConnection(FOUNDRY_URL, "", FAKE_KEY)],
)
def test_empty_connection_settings_are_rejected(connection: LLMConnection) -> None:
    with pytest.raises(LLMConfigError):
        build_model(llm_config(), connection)


def test_run_agent_broken_key_is_provider_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # run_agent는 DATABASE_URL을 먼저 읽는다(#278). 기록기는 메모리로 바꾼다
    monkeypatch.setenv("DATABASE_URL", "postgresql://soc@127.0.0.1:1/soc")
    monkeypatch.setattr("soc.agent.runner.PostgresLogSink", lambda *a, **k: MemoryLogSink())
    monkeypatch.setattr("soc.agent.runner.load_config", llm_config)

    def broken(url: str, task: str) -> None:
        raise llm_store.MasterKeyError("LLM_MASTER_KEY로 저장한 키를 풀지 못했다")

    monkeypatch.setattr(llm_store, "load_connection", broken)
    result = run_agent(make_task())
    assert result.ok is False
    assert result.failure == "provider_error"


def test_reasoning_effort_per_stage() -> None:
    _, model, _ = run("verdict_ok")
    assert model.calls[0]["model_settings"].reasoning.effort == "low"
    _, model, _ = run("verdict_ok", config=stage_config(reasoning_effort="medium"))
    assert model.calls[0]["model_settings"].reasoning.effort == "medium"


def test_sdk_retry_is_not_enabled() -> None:
    _, model, _ = run("verdict_ok")
    assert model.calls[0]["model_settings"].retry is None


def test_request_goes_to_base_url_with_model_effort_and_key() -> None:
    """실제 openai 클라이언트가 만든 요청을 가짜 전송 계층에서 받아 본다(네트워크 없음)."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=_completion('{"decision": "undetermined"}'))

    model, _ = build_model(
        llm_config(),
        PROVIDERS["foundry"],
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    result = run_task(
        make_task(),
        model=model,
        model_name="gpt-oss-120b-deploy",
        log_sink=MemoryLogSink(),
        config=llm_config(),
        registry=REGISTRY,
        sleep=no_sleep,
    )
    assert result.failure == "format_error"  # 답 모양은 관심 밖이다. 요청만 본다
    request = seen[0]
    assert str(request.url) == FOUNDRY_URL + "chat/completions"
    assert request.headers["authorization"] == f"Bearer {FAKE_KEY}"
    body = json.loads(request.content)
    assert body["model"] == "gpt-oss-120b-deploy"
    assert body["reasoning_effort"] == "low"


def _completion(content: str) -> dict[str, Any]:
    return {
        "id": "chatcmpl-fake",
        "object": "chat.completion",
        "created": 0,
        "model": "gpt-oss-120b-deploy",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content},
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def test_closing_turn_sends_tool_history_without_tool_definitions() -> None:
    seen: list[dict[str, Any]] = []
    lookup, answer = load_scenario("verdict_ok")["steps"]

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        if len(seen) == 1:
            response = _completion("")
            response["choices"][0].update(
                finish_reason="tool_calls",
                message={
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call_fixture",
                            "type": "function",
                            "function": {
                                "name": lookup["tool_call"]["name"],
                                "arguments": json.dumps(lookup["tool_call"]["arguments"]),
                            },
                        }
                    ],
                },
            )
        else:
            response = _completion(json.dumps(answer["final"]))
        return httpx2.Response(200, json=response)

    config = stage_config(max_turns=2)
    model, name = build_model(
        config,
        PROVIDERS["foundry"],
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    result = run_task(
        make_task(),
        model=model,
        model_name=name,
        log_sink=MemoryLogSink(),
        config=config,
        registry=REGISTRY,
        sleep=no_sleep,
    )
    assert result.ok
    first, closing = seen
    assert first["tools"][0]["function"]["name"] == "lookup_alert"
    assert first["parallel_tool_calls"] is False
    assert "tools" not in closing
    assert "parallel_tool_calls" not in closing
    initial = first["messages"]
    assert closing["messages"][: len(initial)] == initial
    call, output, notice = closing["messages"][len(initial) :]
    assert call["tool_calls"][0]["id"] == output["tool_call_id"] == "call_fixture"
    assert output["role"] == "tool"
    assert "마지막" in notice["content"]


# 429 재시도


def test_rate_limited_then_ok_retries_with_backoff() -> None:
    sleep = SleepSpy()
    result, model, sink = run("rate_limited_then_ok", sleep=sleep)
    assert result.ok is True
    assert len(model.calls) == 4
    assert sleep.waits == [1, 2, 4]
    models = [r for r in sink.rows if r["kind"] == "model"]
    assert len(models) == 1  # 한 호출에 한 줄
    assert models[0]["details"]["retries"] == 3
    assert models[0]["outcome"] == "ok"


def test_rate_limited_after_configured_retries() -> None:
    sleep = SleepSpy()
    result, model, sink = run("rate_limited", sleep=sleep)
    assert result.failure == "rate_limited"
    assert len(model.calls) == 4  # 처음 1회 + 재시도 3회
    assert len(sleep.waits) == 3
    last = sink.rows[-1]
    assert last["kind"] == "model"
    assert last["outcome"] == "error"
    assert last["details"]["retries"] == 3
    assert last["details"]["failure"] == "rate_limited"
    validate_contract("agent_log", last)


def test_retry_count_comes_from_config() -> None:
    sleep = SleepSpy()
    result, model, _ = run("rate_limited", config=llm_config(rate_limit_retries=1), sleep=sleep)
    assert result.failure == "rate_limited"
    assert len(model.calls) == 2
    assert sleep.waits == [1]


def test_retry_after_is_used_and_capped() -> None:
    sleep = SleepSpy()
    result, _, _ = run("rate_limited_retry_after", sleep=sleep)
    assert result.ok is True
    assert sleep.waits == [2.5, 60, 4]  # 2.5초, 120초는 60초로, 읽을 수 없으면 1·2·4초 차례


def test_ok_run_has_zero_retries() -> None:
    _, _, sink = run("verdict_ok")
    for row in sink.rows:
        if row["kind"] == "model":
            assert row["details"]["retries"] == 0


@pytest.mark.parametrize("scenario", ["timeout", "auth_error", "provider_error"])
def test_non_429_errors_are_provider_error_without_retry(scenario: str) -> None:
    sleep = SleepSpy()
    result, _, _ = run(scenario, sleep=sleep)
    assert result.failure == "provider_error"
    assert sleep.waits == []


@pytest.mark.parametrize("scenario", ["timeout", "auth_error", "provider_error", "rate_limited"])
def test_failure_detail_has_no_key_or_address(
    scenario: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, _, _ = run(scenario, config=llm_config())
    detail = result.detail or ""
    assert result.failure in ("provider_error", "rate_limited")
    for secret in (FAKE_KEY, "llm.example.com", FOUNDRY_URL, "fake-resource", "invalid api key"):
        assert secret not in detail


def test_real_client_429_is_retried_then_rate_limited() -> None:
    """openai 클라이언트가 받은 실제 429 응답(Retry-After 포함)을 래퍼가 다시 부른다."""
    calls: list[int] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(1)
        return httpx2.Response(429, headers={"retry-after": "3"}, json={"error": {}})

    config = llm_config(rate_limit_retries=2)
    model, _ = build_model(
        config,
        PROVIDERS["foundry"],
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    sleep = SleepSpy()
    result = run_task(
        make_task(),
        model=model,
        model_name="gpt-oss-120b-deploy",
        log_sink=MemoryLogSink(),
        config=config,
        registry=REGISTRY,
        sleep=sleep,
    )
    assert result.failure == "rate_limited"
    assert len(calls) == 3  # openai 자체 재시도는 꺼져 있다
    assert sleep.waits == [3, 3]
    assert FOUNDRY_URL not in (result.detail or "")


# 입력 예산


def _sizes() -> list[int]:
    """예산이 넉넉할 때 호출마다 보낸 글자 수. 도구 정의도 더한다(#472)."""
    _, model, _ = run("verdict_ok")
    session = REGISTRY.session(stage="l1", task="l1_triage", config=CONFIG, recorder=_NoRecorder())
    tool_chars = tool_definition_chars(session.function_tools())
    return [input_chars(c["system"], c["input"], tool_chars) for c in model.calls]


def test_input_chars_counts_instructions_and_json_without_ascii_escape() -> None:
    items = [{"role": "user", "content": "한글"}]
    expected = len("지시") + len(json.dumps(items, ensure_ascii=False))
    assert input_chars("지시", items) == expected
    assert input_chars(None, []) == len("[]")


def test_first_call_over_budget_is_not_sent() -> None:
    first = _sizes()[0]
    result, model, sink = run("verdict_ok", config=stage_config(max_input_chars=first - 1))
    assert result.ok is False
    assert result.failure == "budget_exceeded"
    assert model.calls == []  # 보내지 않았다
    assert len(sink.rows) == 1
    row = sink.rows[0]
    validate_contract("agent_log", row)
    assert row["kind"] == "model"
    assert row["outcome"] == "error"
    assert row["details"]["failure"] == "budget_exceeded"
    assert row["input"] == {"chars": first, "max_input_chars": first - 1}
    assert row["output"] is None
    assert row["tokens_in"] is None and row["tokens_out"] is None


def test_input_at_budget_is_sent() -> None:
    sizes = _sizes()
    result, _, _ = run("verdict_ok", config=stage_config(max_input_chars=max(sizes)))
    assert result.ok is True


def test_middle_call_over_budget_keeps_earlier_rows_ok() -> None:
    first, second = _sizes()
    assert second > first
    result, model, sink = run("verdict_ok", config=stage_config(max_input_chars=first))
    assert result.failure == "budget_exceeded"
    assert len(model.calls) == 1
    assert [r["kind"] for r in sink.rows] == ["model", "tool", "model"]
    sent, tool, budget = sink.rows
    for row in sink.rows:
        validate_contract("agent_log", row)
    assert sent["outcome"] == "ok"
    assert "failure" not in sent["details"]
    assert tool["outcome"] == "ok"
    assert budget["outcome"] == "error"
    assert budget["details"]["failure"] == "budget_exceeded"
    assert budget["input"] == {"chars": second, "max_input_chars": first}
    assert budget["output"] is None
    assert budget["tokens_in"] is None and budget["tokens_out"] is None
    assert [r["seq"] for r in sink.rows] == [1, 2, 3]
