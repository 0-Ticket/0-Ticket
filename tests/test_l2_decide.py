"""L2 그래프 후보와 에이전트 분류 결과를 확인한다."""

import json
from pathlib import Path
from typing import Any

import pytest
from fake_model import FakeModel
from test_agent_core import CONFIG, REGISTRY

from soc.agent import AgentResult, first_call_size
from soc.agent.agent_log import MemoryLogSink
from soc.agent.runner import run_task
from soc.agent.types import contains_forbidden
from soc.l2.branch.context import BranchContext
from soc.l2.branch.decide import Candidate, make_task, resolve_decision

INCIDENT = "inc_01a19f93-1150-7000-8000-000000000102"
PEER = "tkt_01a19f93-1150-7000-8000-000000000203"


def candidates() -> tuple[Candidate, ...]:
    path = {
        "incident_id": INCIDENT,
        "ticket_id": PEER,
        "nodes": [
            {"id": "tkt_01a19f93-1150-7000-8000-000000000301", "kind": "ticket"},
            {"id": "alt_01a19f93-1150-7000-8000-000000000301", "kind": "alert"},
            {"id": "host:ws-07", "kind": "entity", "type": "host", "value": "ws-07"},
            {"id": "alt_01a19f93-1150-7000-8000-000000000203", "kind": "alert"},
            {"id": PEER, "kind": "ticket"},
            {"id": INCIDENT, "kind": "incident"},
        ],
        "edges": [],
    }
    incident = {
        "id": INCIDENT,
        "title": "연결된 Incident",
        "ticket_ids": [PEER],
        "created_at": 1793764000000,
        "updated_at": 1793764600000,
    }
    return (Candidate(incident, (path,)),)


def candidate_context() -> BranchContext:
    return BranchContext(
        ticket={"id": "tkt_01a19f93-1150-7000-8000-000000000301", "verdict": None},
        alerts=(),
        events=(),
        hunt=None,
        evidence_ids=(),
        missing_evidence_count=0,
    )


def result(output: dict[str, Any] | None = None, failure: str | None = None) -> AgentResult:
    return AgentResult(
        ok=failure is None,
        output=output,
        failure=failure,  # type: ignore[arg-type]
        detail=None,
        run_id="run_01a19f93-1150-7000-8000-000000000001",
    )


def test_task_passes_graph_paths_and_candidate_summary() -> None:
    found = candidates()
    graph = {"coverage": "complete", "reason": "paths_found", "phase": "initial"}

    task = make_task(candidate_context(), found, graph)

    assert task.output_contract == "branch_decision"
    assert task.data["graph"] == graph
    assert task.data["candidates"][0]["paths"] == list(found[0].paths)
    assert task.data["candidates"][0]["duration_ms"] == 600_000
    assert not contains_forbidden(task.prompt.text)


def test_candidate_source_ips_are_sent_only_when_there_are_values() -> None:
    base = candidates()[0]
    with_sources = Candidate(base.incident, base.paths, source_ips=("198.51.100.7", "2001:db8::1"))

    task = make_task(
        candidate_context(),
        (with_sources, base),
        {"coverage": "complete", "reason": "paths_found", "phase": "initial"},
    )

    first, second = task.data["candidates"]
    assert first["source_ips"] == ["198.51.100.7", "2001:db8::1"]
    # 값이 없으면 빈 목록 대신 키를 뺀다
    assert "source_ips" not in second


def test_result_accepts_ticket_shown_in_graph_path() -> None:
    found = candidates()

    decision = resolve_decision(
        result(
            {
                "decision": "existing",
                "incident_id": INCIDENT,
                "confidence": 0.9,
                "reason": "엔티티 경로가 이어진다",
                "similar_ticket_ids": [PEER],
            }
        ),
        found,
    )

    assert decision.incident_id == INCIDENT
    assert decision.source == "agent"
    assert decision.fallback is None


def test_vector_only_representative_is_valid_evidence() -> None:
    found = (Candidate(candidates()[0].incident, (), ticket_id=PEER, score=0.82),)
    task = make_task(candidate_context(), found, {"coverage": "complete", "paths": []})
    assert task.data["candidates"][0]["representative_ticket_id"] == PEER
    assert task.data["candidates"][0]["similarity_score"] == 0.82
    decision = resolve_decision(
        result({"decision": "existing", "incident_id": INCIDENT, "similar_ticket_ids": [PEER]}),
        found,
    )
    assert decision.incident_id == INCIDENT


def test_new_ignores_reference_tickets() -> None:
    decision = resolve_decision(
        result({"decision": "new", "incident_id": None, "similar_ticket_ids": [PEER]}), candidates()
    )
    assert (decision.incident_id, decision.source, decision.fallback) == (None, "agent", None)
    assert decision.similar_ticket_ids == ()


def test_existing_keeps_only_shown_reference_tickets_in_first_seen_order() -> None:
    unshown = "tkt_01a19f93-1150-7000-8000-000000000299"
    shown_first = "tkt_01a19f93-1150-7000-8000-000000000301"
    decision = resolve_decision(
        result(
            {
                "decision": "existing",
                "incident_id": INCIDENT,
                "similar_ticket_ids": [PEER, unshown, shown_first, PEER, shown_first],
            }
        ),
        candidates(),
    )

    assert decision.incident_id == INCIDENT
    assert decision.similar_ticket_ids == (PEER, shown_first)


def test_reference_ticket_beyond_the_five_shown_paths_is_dropped() -> None:
    base = candidates()[0]
    paths = tuple(
        {
            "incident_id": INCIDENT,
            "ticket_id": f"tkt_01a19f93-1150-7000-8000-{n:012d}",
            "nodes": [{"id": f"tkt_01a19f93-1150-7000-8000-{n:012d}", "kind": "ticket"}],
            "edges": [],
        }
        for n in range(10, 17)
    )
    found = (Candidate(base.incident, paths),)
    decision = resolve_decision(
        result(
            {
                "decision": "existing",
                "incident_id": INCIDENT,
                "similar_ticket_ids": [
                    "tkt_01a19f93-1150-7000-8000-000000000010",
                    "tkt_01a19f93-1150-7000-8000-000000000016",
                ],
            }
        ),
        found,
    )

    assert decision.similar_ticket_ids == ("tkt_01a19f93-1150-7000-8000-000000000010",)


@pytest.mark.parametrize(
    "output",
    [
        {"decision": "new", "incident_id": None, "similar_ticket_ids": [PEER, PEER]},
        {
            "decision": "existing",
            "incident_id": INCIDENT,
            "similar_ticket_ids": [PEER, PEER, "tkt_01a19f93-1150-7000-8000-000000000299"],
        },
    ],
)
def test_valid_decision_with_loose_reference_tickets_survives_the_real_run(
    output: dict[str, Any],
) -> None:
    """공통 실행기의 계약 검증을 거쳐도 중복·미표시·new의 참고 ID가 판정을 버리지 않는다."""
    found = candidates()
    task = make_task(
        candidate_context(), found, {"coverage": "complete", "reason": "paths_found", "phase": "x"}
    )
    full = {"confidence": 0.8, "reason": "참고 ID 검사", **output}
    agent_result = run_task(
        task,
        model=FakeModel({"steps": [{"final": full}]}),
        model_name="fake-model",
        log_sink=MemoryLogSink(),
        config=CONFIG,
        registry=REGISTRY,
    )

    assert agent_result.ok, agent_result.failure
    decision = resolve_decision(agent_result, found)
    assert decision.source == "agent"
    assert decision.incident_id == output["incident_id"]


def test_real_run_still_rejects_bad_combination_and_bad_ticket_format() -> None:
    found = candidates()
    task = make_task(candidate_context(), found, {"coverage": "complete"})
    for output in (
        {"decision": "new", "incident_id": INCIDENT, "similar_ticket_ids": []},
        {"decision": "existing", "incident_id": None, "similar_ticket_ids": []},
        {"decision": "existing", "incident_id": INCIDENT, "similar_ticket_ids": ["tkt_bad"]},
    ):
        agent_result = run_task(
            task,
            model=FakeModel({"steps": [{"final": {"confidence": 0.8, "reason": "x", **output}}]}),
            model_name="fake-model",
            log_sink=MemoryLogSink(),
            config=CONFIG,
            registry=REGISTRY,
        )
        assert not agent_result.ok


def test_candidate_outside_the_input_is_still_rejected_after_real_run() -> None:
    found = candidates()
    task = make_task(candidate_context(), found, {"coverage": "complete"})
    output = {
        "decision": "existing",
        "incident_id": "inc_01a19f93-1150-7000-8000-000000000199",
        "confidence": 0.8,
        "reason": "후보 밖",
        "similar_ticket_ids": [],
    }
    agent_result = run_task(
        task,
        model=FakeModel({"steps": [{"final": output}]}),
        model_name="fake-model",
        log_sink=MemoryLogSink(),
        config=CONFIG,
        registry=REGISTRY,
    )

    assert agent_result.ok
    assert resolve_decision(agent_result, found).fallback == "not_in_candidates"


def test_fake_model_output_passes_contract_and_candidate_checks() -> None:
    found = candidates()
    task = make_task(
        candidate_context(),
        found,
        {"coverage": "complete", "reason": "paths_found", "phase": "initial"},
    )
    agent_result = run_task(
        task,
        model=FakeModel("l2_classify_existing"),
        model_name="fake-model",
        log_sink=MemoryLogSink(),
        config=CONFIG,
        registry=REGISTRY,
    )

    assert resolve_decision(agent_result, found).incident_id == INCIDENT


@pytest.mark.parametrize(
    ("output", "failure", "expected"),
    [
        (
            {
                "decision": "existing",
                "incident_id": "inc_01a19f93-1150-7000-8000-000000000199",
                "similar_ticket_ids": [],
            },
            None,
            "not_in_candidates",
        ),
        (
            {"decision": "new", "incident_id": "inc_bad", "similar_ticket_ids": []},
            None,
            "decision_mismatch",
        ),
        (None, "provider_error", "provider_error"),
    ],
)
def test_bad_result_is_an_error_not_a_new_decision(
    output: dict[str, Any] | None, failure: str | None, expected: str
) -> None:
    decision = resolve_decision(result(output, failure), candidates())

    assert decision.incident_id is None
    assert decision.source == "error"
    assert decision.fallback == expected


INPUT_SAMPLE = json.loads(
    (Path(__file__).parent / "fixtures" / "l2" / "classify_input.json").read_text(encoding="utf-8")
)


def full_candidates() -> tuple[Candidate, ...]:
    """후보 5개, 후보당 경로 7개(전달은 5개), 새 목록은 상한까지."""
    template = INPUT_SAMPLE["path_template"]
    lists = INPUT_SAMPLE["lists"]
    found = []
    for number in range(5):
        incident_id = f"inc_01a19f93-1150-7000-8000-{100 + number:012d}"
        paths = tuple(
            {
                "incident_id": incident_id,
                "ticket_id": f"tkt_01a19f93-1150-7000-8000-{number * 10 + index:012d}",
                "nodes": [
                    {"id": f"tkt_01a19f93-1150-7000-8000-{900 + number:012d}", "kind": "ticket"},
                    {"id": f"alt_01a19f93-1150-7000-8000-{900 + number:012d}", "kind": "alert"},
                    {
                        "id": f"ip:{template['shared']['value']}",
                        "kind": "entity",
                        "type": "ip",
                        "value": template["shared"]["value"],
                    },
                    {"id": f"alt_01a19f93-1150-7000-8000-{index:012d}", "kind": "alert"},
                    {
                        "id": f"tkt_01a19f93-1150-7000-8000-{number * 10 + index:012d}",
                        "kind": "ticket",
                    },
                    {"id": incident_id, "kind": "incident", "label": template["marker"]},
                ],
                "edges": [],
            }
            for index in range(7)
        )
        incident = {
            "id": incident_id,
            "title": f"후보 {number}",
            "summary": None,
            "ticket_ids": [f"tkt_01a19f93-1150-7000-8000-{number * 10:012d}"],
            "created_at": 1_793_764_000_000,
            "updated_at": 1_793_764_600_000,
        }
        found.append(
            Candidate(
                incident,
                paths,
                ("host-a", "host-b"),
                f"tkt_01a19f93-1150-7000-8000-{number * 10:012d}",
                0.9,
                1_793_764_000_000,
                1_793_764_600_000,
                tuple(lists["destinations"]),
                tuple(lists["attack_types"]),
                tuple(lists["detection_names"]),
                tuple(lists["source_ips"]),
            )
        )
    return tuple(found)


def sample_context() -> BranchContext:
    return BranchContext(
        ticket=INPUT_SAMPLE["ticket"],
        alerts=(),
        events=(),
        hunt=None,
        evidence_ids=(),
        missing_evidence_count=0,
    )


def test_paths_are_sent_once_and_ticket_details_are_not() -> None:
    found = full_candidates()
    graph = {"coverage": "complete", "reason": "paths_found", "phase": "initial"}

    task = make_task(sample_context(), found, graph)

    assert task.data["graph"] == graph
    assert "details" not in task.data["context"]["ticket"]
    assert task.data["context"]["ticket"]["id"] == INPUT_SAMPLE["ticket"]["id"]
    text = json.dumps(task.data, ensure_ascii=False)
    for leaked in ("L1 시나리오 메모", "l2_branch", "50개의 경로"):
        assert leaked not in text
    # 후보마다 경로 5개만, 같은 경로가 graph에 또 실리지 않는다
    assert all(len(item["paths"]) == 5 for item in task.data["candidates"])
    assert text.count(INPUT_SAMPLE["path_template"]["marker"]) == 25
    # 입력 문맥의 Ticket 원본은 바뀌지 않는다
    assert "details" in INPUT_SAMPLE["ticket"]


def test_full_candidate_input_fits_the_first_call_budget() -> None:
    task = make_task(
        sample_context(),
        full_candidates(),
        {"coverage": "complete", "reason": "paths_found", "phase": "final"},
    )
    summary = task.data["candidates"][0]
    assert len(summary["destinations"]) == len(summary["attack_types"]) == 5
    assert len(summary["detection_names"]) == len(summary["source_ips"]) == 5

    size, limit = first_call_size(task, CONFIG)

    assert limit == 64_000
    assert size <= 64_000
