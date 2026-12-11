"""모델이 인용한 siem_ref 검증(#382). 가짜 모델과 가짜 도구로 돈다(ELK·DB 없음).

siem_ref는 밖에서 온 문자열이고 그 값이 ELK 요청 경로를 만든다(`docs/security.md` "밖에서 온
문자열"). 그래서 그 run의 도구 결과에 실제로 보인 ref만 받고, 없는 값을 인용하면 run을 멈춘다.
워커는 통과한 ref의 (_index, _id)를 AgentResult에서 받아 원문을 가져온다.
"""

from typing import Any

from fake_model import FakeModel
from test_agent_core import ALERT_ID, CONFIG, make_task, no_sleep
from test_tools_registry import spec, tool_call, verdict

from soc.agent.agent_log import MemoryLogSink
from soc.agent.runner import run_task
from soc.contracts import validate_contract
from soc.ids import siem_ref_key
from soc.tools import ToolRegistry

INDEX = ".ds-logs-nginx.access-default-2026.11.04-000001"
DOC_A, DOC_B = "aaa1", "bbb2"
REF_A = siem_ref_key(f"{INDEX}/{DOC_A}")
REF_B = siem_ref_key(f"{INDEX}/{DOC_B}")
UNSEEN = siem_ref_key(f"{INDEX}/never-shown")


def fake_search(args: dict[str, Any], ctx: Any) -> dict[str, Any]:
    """query_siem처럼 히트를 보이고 (_index, _id)를 ctx에 적는 가짜 도구."""
    ctx.siem_docs.update({REF_A: (INDEX, DOC_A), REF_B: (INDEX, DOC_B)})
    return {"hits": [{"siem_ref": REF_A}, {"siem_ref": REF_B}]}


REGISTRY = ToolRegistry([spec("fake_search", fake_search, result_kind="aggregate")])


def config(chars: int = 6_000) -> dict[str, Any]:
    agent = {**CONFIG["agent"], "l1": {**CONFIG["agent"]["l1"], "max_tool_result_chars": chars}}
    agent["l1"]["max_turns"] = 6
    tools = {**CONFIG["tools"], "allowed": {**CONFIG["tools"]["allowed"], "l1": ["fake_search"]}}
    return {**CONFIG, "agent": agent, "tools": tools}


def verdict_with_refs(*refs: str) -> dict[str, Any]:
    return {**verdict(ALERT_ID), "siem_refs": list(refs)}


def run(
    steps: list[dict[str, Any]], *, cited_refs: Any = None, model: Any = None, sink: Any = None
):
    # L1 판정 모델의 출력 계약은 저장하는 Verdict에 siem_refs를 더한 l1_verdict다(#382).
    values: dict[str, Any] = {"output_contract": "l1_verdict"}
    if cited_refs is not None:
        values["cited_refs"] = cited_refs
    task = make_task(**values)
    return run_task(
        task,
        model=model or FakeModel({"steps": steps}),
        model_name="fake-model",
        log_sink=sink if sink is not None else MemoryLogSink(),
        config=config(),
        registry=REGISTRY,
        sleep=no_sleep,
    )


def refs_from(output: Any) -> list[str]:
    return output.get("siem_refs", [])


def test_a_shown_ref_passes_and_carries_its_index_and_id() -> None:
    steps = [tool_call("fake_search", {}), {"final": verdict_with_refs(REF_A)}]
    result = run(steps, cited_refs=refs_from)

    assert result.ok, result.detail
    assert result.cited_siem_refs == {REF_A: (INDEX, DOC_A)}


def test_two_shown_refs_both_come_back() -> None:
    steps = [tool_call("fake_search", {}), {"final": verdict_with_refs(REF_A, REF_B)}]
    result = run(steps, cited_refs=refs_from)

    assert result.cited_siem_refs == {REF_A: (INDEX, DOC_A), REF_B: (INDEX, DOC_B)}


def test_a_ref_the_tools_never_showed_stops_the_run() -> None:
    # 재요청 뒤에도 같은 위반이 남으면 멈춘다(#465)
    steps = [
        tool_call("fake_search", {}),
        {"final": verdict_with_refs(UNSEEN)},
        {"final": verdict_with_refs(UNSEEN)},
    ]
    result = run(steps, cited_refs=refs_from)

    assert not result.ok
    assert result.failure == "evidence_id_error"
    assert result.cited_siem_refs == {}


def test_a_ref_cited_without_calling_any_tool_stops_the_run() -> None:
    steps = [{"final": verdict_with_refs(REF_A)}, {"final": verdict_with_refs(REF_A)}]
    result = run(steps, cited_refs=refs_from)

    assert result.failure == "evidence_id_error"


def test_a_task_without_cited_refs_is_not_checked_and_gets_an_empty_map() -> None:
    # l2_report처럼 발급하지 않는 태스크는 siem_refs를 쓰지 않는다.
    steps = [tool_call("fake_search", {}), {"final": verdict_with_refs(UNSEEN)}]
    result = run(steps)

    assert result.ok, result.detail
    assert result.cited_siem_refs == {}


def test_citing_no_ref_is_fine() -> None:
    steps = [tool_call("fake_search", {}), {"final": verdict_with_refs()}]
    result = run(steps, cited_refs=refs_from)

    assert result.ok, result.detail
    assert result.cited_siem_refs == {}


# 근거 재요청(#465)

SIEM_SENTENCE = (
    "근거 오류(siem_refs): 도구 결과에 없는 siem_ref가 있다. "
    "도구 결과에 보인 siem_ref 값을 앞뒤 공백 없이 그대로 복사해 다시 답하라."
)
EVIDENCE_SENTENCE = (
    "근거 오류(evidence_ids): 근거 장부에 없는 ID가 있다. "
    "입력과 도구 결과에 나온 alt_·evt_·agl_ ID만 정확히 복사해 다시 답하라."
)
BAD_ALERT = "alt_01a19f93-1150-7000-8000-0000000000ff"


def last_user(model: FakeModel, call: int = 1) -> str:
    item = model.calls[call]["input"][-1]
    assert item["role"] == "user"
    return item["content"]


def test_a_ref_with_a_leading_space_is_fixed_by_one_retry() -> None:
    steps = [
        tool_call("fake_search", {}),
        {"final": verdict_with_refs(f" {REF_A}")},
        {"final": verdict_with_refs(REF_A)},
    ]
    model, sink = FakeModel({"steps": steps}), MemoryLogSink()
    result = run([], cited_refs=refs_from, model=model, sink=sink)

    assert result.ok, result.detail
    assert result.cited_siem_refs == {REF_A: (INDEX, DOC_A)}
    assert len(model.calls) == 3
    assert last_user(model, 2) == f"{SIEM_SENTENCE} 위치: siem_refs[0]"
    last_model = [r for r in sink.rows if r["kind"] == "model"][-1]
    assert last_model["details"]["validation"] == "ok"
    for row in sink.rows:
        validate_contract("agent_log", row)


def test_retry_message_does_not_contain_the_ref_text() -> None:
    steps = [
        tool_call("fake_search", {}),
        {"final": verdict_with_refs(UNSEEN, REF_A)},
        {"final": verdict_with_refs(REF_A)},
    ]
    model = FakeModel({"steps": steps})
    result = run([], cited_refs=refs_from, model=model)

    assert result.ok, result.detail
    text = last_user(model, 2)
    assert text == f"{SIEM_SENTENCE} 위치: siem_refs[0]"
    assert UNSEEN not in text and REF_A not in text and INDEX not in text


def test_both_violations_come_in_one_retry_message() -> None:
    both = {**verdict(BAD_ALERT), "siem_refs": [f" {REF_A}"]}
    fixed = verdict_with_refs(REF_A)
    model = FakeModel({"steps": [tool_call("fake_search", {}), {"final": both}, {"final": fixed}]})
    result = run([], cited_refs=refs_from, model=model)

    assert result.ok, result.detail
    assert len(model.calls) == 3  # 재요청은 한 번이다
    assert last_user(model, 2) == (
        f"{EVIDENCE_SENTENCE} 위치: evidence_ids[0]\n{SIEM_SENTENCE} 위치: siem_refs[0]"
    )


def test_siem_violation_after_retry_clears_the_citations() -> None:
    steps = [
        tool_call("fake_search", {}),
        {"final": verdict_with_refs(f" {REF_A}")},
        {"final": verdict_with_refs(f" {REF_A}")},
    ]
    model = FakeModel({"steps": steps})
    result = run([], cited_refs=refs_from, model=model)

    assert (result.ok, result.failure, result.output) == (False, "evidence_id_error", None)
    assert result.cited_siem_refs == {}
    assert len(model.calls) == 3


def test_siem_retry_without_turns_is_budget_exceeded() -> None:
    # max_turns 6 중 도구 호출 5턴을 쓰면 최종 답이 마지막 턴이다
    steps = [tool_call("fake_search", {}) for _ in range(5)]
    steps.append({"final": verdict_with_refs(f" {REF_A}")})
    model, sink = FakeModel({"steps": steps}), MemoryLogSink()
    result = run([], cited_refs=refs_from, model=model, sink=sink)

    assert result.failure == "budget_exceeded"
    assert len(model.calls) == 6
    last_model = [r for r in sink.rows if r["kind"] == "model"][-1]
    assert last_model["details"]["validation"] == "evidence_id_error"


def test_cited_refs_extraction_failure_is_not_retried() -> None:
    def broken(output: Any) -> list[str]:
        raise KeyError("siem_refs")

    model = FakeModel({"steps": [{"final": verdict_with_refs(REF_A)}]})
    result = run([], cited_refs=broken, model=model)

    assert result.failure == "evidence_id_error"
    assert len(model.calls) == 1


def test_refs_found_during_the_retry_count_for_the_check() -> None:
    # 재요청 중 도구를 불러 본 ref는 그 시점의 장부에 들어간다
    steps = [
        {"final": verdict_with_refs(REF_A)},
        tool_call("fake_search", {}),
        {"final": verdict_with_refs(REF_A)},
    ]
    result = run([], cited_refs=refs_from, model=FakeModel({"steps": steps}))

    assert result.ok, result.detail
    assert result.cited_siem_refs == {REF_A: (INDEX, DOC_A)}
