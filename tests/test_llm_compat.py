"""제공자 호환(#459): Gemini 서명 되돌리기, 블록 배열 content, 연결 확인 오류 문구."""

import json
import logging
from pathlib import Path
from typing import Any

import httpx2
import pytest
from llm_support import SAMPLE, public_resolve
from test_agent_core import CONFIG as RUN_CONFIG
from test_agent_core import REGISTRY, make_task
from test_llm_settings import CONFIG, KEY, check, completion

from soc.agent import llm_store
from soc.agent.agent_log import MemoryLogSink
from soc.agent.llm import build_model
from soc.agent.runner import run_task

COMPAT = json.loads(
    (Path(__file__).parent / "fixtures" / "llm_settings" / "compat.json").read_text("utf-8")
)
GEMINI = COMPAT["signature_model"]
# 형식 재요청까지 호출이 네 번이다
FOUR_TURNS = {**RUN_CONFIG["agent"]["l1"], "max_turns": 5}
LONG_RUN = {**RUN_CONFIG, "agent": {**RUN_CONFIG["agent"], "l1": FOUR_TURNS}}


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_store, "_resolve", public_resolve)


class Provider:
    """차례대로 답하는 가짜 제공자. 받은 요청 본문을 sent에 남긴다."""

    def __init__(self, *steps: Any) -> None:
        self.steps = list(steps)
        self.sent: list[dict[str, Any]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.sent.append(json.loads(request.content))
        step = self.steps.pop(0)
        message = step(self.sent[-1]) if callable(step) else step
        return httpx2.Response(200, json=completion({"role": "assistant", **message}))

    def tool_calls(self, index: int) -> list[dict[str, Any]]:
        return [c for m in self.sent[index]["messages"] for c in m.get("tool_calls", [])]


def tool(call_id: str, name: str, arguments: Any, sig: str | None = None, content: Any = None):
    call = {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }
    if sig:
        call["extra_content"] = {"google": {"thought_signature": sig}}
    return {"content": content, "tool_calls": [call]}


def check_steps(sig: bool, content: Any = None, final: Any = "done") -> Provider:
    def confirm(body: dict[str, Any]) -> dict[str, Any]:
        code = [m for m in body["messages"] if m["role"] == "tool"][0]["content"]
        return tool("2", "confirm_check_code", {"code": code}, "SIG2" if sig else None, content)

    first = tool("1", "get_check_code", {}, "SIG1" if sig else None, content)
    return Provider(first, confirm, {"content": final})


def signatures(provider: Provider, index: int) -> list[str | None]:
    return [
        c.get("extra_content", {}).get("google", {}).get("thought_signature")
        for c in provider.tool_calls(index)
    ]


def run(provider: Provider, model_name: str = GEMINI):
    model, _ = build_model(
        CONFIG,
        llm_store.LLMConnection(SAMPLE["base_url"], model_name, KEY),
        httpx2.AsyncClient(transport=httpx2.MockTransport(provider)),
    )
    return run_task(
        make_task(),
        model=model,
        model_name=model_name,
        log_sink=MemoryLogSink(),
        config=LONG_RUN,
        registry=REGISTRY,
        secrets=(KEY,),
    )


def lookup(call_id: str, sig: str | None = None, content: Any = None) -> dict[str, Any]:
    alert = COMPAT["verdict"]["evidence_ids"][0]
    return tool(call_id, "lookup_alert", {"alert_id": alert}, sig, content)


# 서명


def test_check_sends_the_signature_back_on_the_same_call(monkeypatch) -> None:
    provider = check_steps(sig=True)
    monkeypatch.setattr(
        "test_llm_settings.CONNECTION", llm_store.LLMConnection(SAMPLE["base_url"], GEMINI, KEY)
    )
    assert check(provider).failure is None
    assert signatures(provider, 2) == ["SIG1", "SIG2"]


def test_run_keeps_signatures_through_redaction_and_the_format_retry() -> None:
    provider = Provider(
        lookup("a", "SIG1"),
        lookup("b", "SIG2"),
        {"content": "not json"},
        {"content": json.dumps(COMPAT["verdict"])},
    )
    assert run(provider).ok
    assert signatures(provider, 2) == signatures(provider, 3) == ["SIG1", "SIG2"]


def test_no_signature_means_no_extra_content() -> None:
    provider = Provider(lookup("a"), lookup("b"), {"content": json.dumps(COMPAT["verdict"])})
    assert run(provider, SAMPLE["model"]).ok
    assert all("extra_content" not in c for c in provider.tool_calls(2))


# 블록 배열 content


def test_check_passes_with_block_content_on_every_response() -> None:
    provider = check_steps(sig=False, content=COMPAT["thinking_only"], final=COMPAT["blocks"])
    assert check(provider).failure is None
    assert "hidden-thought" not in json.dumps(provider.sent)


def test_run_reads_only_top_level_text_blocks() -> None:
    verdict = {"type": "text", "text": json.dumps(COMPAT["verdict"])}
    final = [*COMPAT["thinking_only"], verdict]
    provider = Provider(
        lookup("a", content=COMPAT["blocks"]),
        {"content": COMPAT["blocks"]},  # 계약 위반이라 형식 재요청이 간다
        {"content": final},
    )
    result = run(provider, SAMPLE["model"])
    assert result.ok and result.output["decision"] == "benign"
    sent = json.dumps(provider.sent)
    assert "visible-answer" in sent and "hidden-thought" not in sent


# 연결 확인 오류 문구


def error(status: int = 400, **response: Any):
    return check(lambda r: httpx2.Response(status, **response))


@pytest.mark.parametrize("shape", ["object", "list", "flat"])
def test_provider_message_is_read_from_each_error_shape(shape: str) -> None:
    result = error(json=COMPAT["errors"][shape])
    assert (result.status, result.message) == (400, "sample provider message")


def test_key_is_masked_before_the_message_is_cut(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="soc")
    text = "x" * 190 + KEY + " tail" * 20  # 키가 200자 경계에 걸친다
    result = error(401, json={"error": {"message": text}})
    assert len(result.message) == 200
    assert KEY[:4] not in result.message and result.message.startswith("x" * 190 + "[REDACTED]")
    assert result.message not in caplog.text and result.message not in repr(result)


def test_no_http_response_means_no_message() -> None:
    def slow(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("t", request=request)

    assert check(slow).message is None
