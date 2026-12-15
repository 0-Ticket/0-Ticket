"""입력 예산에 도구 정의 글자 수가 들어가는지 확인한다(#472)."""

import copy
import json
import socket
from typing import Any

import pytest
from agents import FunctionTool
from fake_model import FakeModel, load_scenario
from test_agent_core import CONFIG, LOOKUP_ALERT, REGISTRY, config_with_turns, make_task, no_sleep

from soc.agent import runner
from soc.agent.agent_log import MemoryLogSink
from soc.agent.config import load_full_config
from soc.agent.llm import input_chars, tool_definition_chars
from soc.agent.runner import first_call_size, run_task
from soc.tools import ToolRegistry, default_registry
from soc.tools import services as tool_services


def _fn(name: str, description: str, schema: dict[str, Any], strict: bool) -> FunctionTool:
    async def invoke(ctx: Any, arguments: str) -> str:
        return ""

    return FunctionTool(
        name=name,
        description=description,
        params_json_schema=schema,
        on_invoke_tool=invoke,
        strict_json_schema=strict,
    )


def test_tool_definition_chars_is_zero_without_tools() -> None:
    assert tool_definition_chars([]) == 0


def test_tool_definition_chars_is_the_json_length_of_the_sent_definitions() -> None:
    schema = {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}
    tools = [_fn("lookup", "한글 설명", schema, True), _fn("other", "desc", schema, False)]
    expected = [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.params_json_schema,
                "strict": t.strict_json_schema,
            },
        }
        for t in tools
    ]
    assert tool_definition_chars(tools) == len(json.dumps(expected, ensure_ascii=False))


def test_input_chars_adds_tool_chars() -> None:
    items = [{"role": "user", "content": "x"}]
    assert input_chars("지시", items, 7) == input_chars("지시", items) + 7


def _config(max_input_chars: int) -> dict[str, Any]:
    config = copy.deepcopy(CONFIG)
    config["agent"]["l1"]["max_input_chars"] = max_input_chars
    return config


def _run(config: dict[str, Any], scenario: str | dict[str, Any] = "verdict_ok"):
    model = FakeModel(scenario)
    sink = MemoryLogSink()
    result = run_task(
        make_task(),
        model=model,
        model_name="fake-model",
        log_sink=sink,
        config=config,
        registry=REGISTRY,
        sleep=no_sleep,
    )
    return result, model, sink


def _lookup_tool_chars() -> int:
    session = REGISTRY.session(
        stage="l1", task="l1_triage", config=CONFIG, recorder=runner._NoRecorder()
    )
    return tool_definition_chars(session.function_tools())


def test_budget_includes_tool_definitions() -> None:
    result, model, _ = _run(_config(10**6))
    assert result.ok is True, result.detail
    model_calls = model.calls
    call = model_calls[0]
    without_tools = input_chars(call["system"], call["input"])
    tool_chars = _lookup_tool_chars()
    assert tool_chars > 0

    # 지시 + 입력만이면 들어가고 도구 정의까지 더하면 넘는 한도
    result, model, sink = _run(_config(without_tools + tool_chars - 1))
    assert result.failure == "budget_exceeded"
    assert model.calls == []  # 보내지 않았다
    assert sink.rows[0]["input"] == {
        "chars": without_tools + tool_chars,
        "max_input_chars": without_tools + tool_chars - 1,
    }

    # 모든 호출이 도구 정의까지 더해 딱 들어가는 한도는 통과한다
    largest = max(input_chars(c["system"], c["input"], tool_chars) for c in model_calls)
    result, _, _ = _run(_config(largest))
    assert result.ok is True, result.detail


def test_first_call_size_matches_what_the_run_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "default_registry", lambda: REGISTRY)
    task = make_task()
    size, limit = first_call_size(task, CONFIG)
    assert limit == CONFIG["agent"]["l1"]["max_input_chars"]
    result, model, sink = _run(_config(size - 1))
    assert result.failure == "budget_exceeded"
    assert sink.rows[0]["input"] == {"chars": size, "max_input_chars": size - 1}
    result, model, _ = _run(_config(10**6))
    call = model.calls[0]  # 첫 호출은 도구 결과가 없어 first_call_size와 같다
    assert size == input_chars(call["system"], call["input"], _lookup_tool_chars())


@pytest.mark.parametrize("has_tools", [True, False])
def test_one_turn_first_call_budget_matches_the_sent_input(
    monkeypatch: pytest.MonkeyPatch, has_tools: bool
) -> None:
    monkeypatch.setattr(runner, "default_registry", lambda: REGISTRY)
    config = copy.deepcopy(config_with_turns(1))
    if not has_tools:
        config["tools"]["allowed"]["l1"] = []
    scenario = {"steps": [load_scenario("verdict_ok")["steps"][-1]]}
    size, _ = first_call_size(make_task(), config)

    config["agent"]["l1"]["max_input_chars"] = size
    result, model, _ = _run(config, scenario)
    assert result.ok
    (call,) = model.calls
    assert call["tools"] == []
    assert size == input_chars(call["system"], call["input"])
    assert len(call["input"]) == (2 if has_tools else 1)
    if has_tools:
        assert call["input"][-1]["content"].startswith("마지막 턴이다.")

    config["agent"]["l1"]["max_input_chars"] = size - 1
    result, model, sink = _run(config, scenario)
    assert result.failure == "budget_exceeded"
    assert model.calls == []
    assert sink.rows[0]["input"] == {"chars": size, "max_input_chars": size - 1}


def test_first_call_size_adds_tool_chars_from_the_same_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runner, "default_registry", lambda: REGISTRY)
    without_tools = copy.deepcopy(CONFIG)
    without_tools["tools"]["allowed"]["l1"] = []
    task = make_task()
    assert first_call_size(task, CONFIG)[0] - first_call_size(task, without_tools)[0] == (
        _lookup_tool_chars()
    )


def test_first_call_size_with_default_config_uses_the_default_registry() -> None:
    config = load_full_config()
    task = make_task(stage="l1", task="l1_triage")
    session = default_registry().session(
        stage=task.stage,
        task=task.task,
        config=config,
        recorder=runner._NoRecorder(),
        services=tool_services.snapshot(),
    )
    tool_chars = tool_definition_chars(session.function_tools())
    no_tools = copy.deepcopy(config)
    no_tools["tools"]["allowed"] = {}
    assert first_call_size(task, config)[0] - first_call_size(task, no_tools)[0] == tool_chars


def test_first_call_size_with_broken_tool_config_counts_zero_tool_chars() -> None:
    broken = copy.deepcopy(CONFIG)
    broken["tools"]["allowed"]["l1"] = ["no_such_tool"]  # 기본 레지스트리에 없는 이름
    empty = copy.deepcopy(CONFIG)
    empty["tools"]["allowed"]["l1"] = []
    task = make_task()
    assert first_call_size(task, broken) == first_call_size(task, empty)


def test_first_call_size_makes_no_network_or_db_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("first_call_size가 외부에 접속했다")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    import psycopg

    monkeypatch.setattr(psycopg, "connect", forbidden)
    first_call_size(make_task(), load_full_config())
    monkeypatch.setattr(runner, "default_registry", lambda: ToolRegistry([LOOKUP_ALERT]))
    first_call_size(make_task(), CONFIG)
