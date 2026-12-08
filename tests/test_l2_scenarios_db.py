"""손제작 시나리오의 공격자 측 엔티티 경로를 L2 후보 조회로 검증한다(db 마커).

후보 분류 전체(진행·재시도·저장 직전 검증)는 test_l2_branch_db.py에서 검증한다.
"""

from typing import Any

import psycopg
import pytest
from conftest import HiddenUrl
from scenario_support import CASES, NOW, Built, build_case

from soc.agent import AgentResult
from soc.contracts import to_datetime
from soc.db.migrate import migrate
from soc.l2.branch import build_branch
from soc.l2.branch.decide import Candidate, make_task
from soc.l2.branch.graph import read_graph
from soc.l2.branch.worker import L2BranchWorker, _sources
from soc.l2.config import BranchSettings

pytestmark = pytest.mark.db


def params() -> list[Any]:
    return [pytest.param(case, id=case["case"]) for case in CASES]


def graph_for(conn: psycopg.Connection, built: Built):
    context = build_branch(conn, built.current_ticket_id)
    return read_graph(conn, built.current_ticket_id, _sources(context), max_candidates=5)


def strongest(candidate) -> str:
    """후보의 가장 강한 근거. trusted가 하나라도 있으면 trusted다."""
    kinds = {item["strength"] for item in candidate.matched_entities}
    return "trusted" if "trusted" in kinds else "weak"


@pytest.mark.parametrize("case", params())
def test_scenario_matches_the_graph_rules(temp_database: HiddenUrl, case: dict[str, Any]) -> None:
    migrate(temp_database)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        built = build_case(conn, case)
        graph = graph_for(conn, built)
    names = {incident_id: name for name, incident_id in built.incidents.items()}
    candidates = [names[c.incident_id] for c in graph.candidates]
    expect = case["expect"]
    assert graph.coverage == "complete"
    if case["case"] == "6b-candidate-limit":
        # 후보 이름이 동적이라 이름·강도를 적지 않고 수만 본다
        assert len(candidates) > 5
        assert graph.reason == "paths_found"
    else:
        assert graph.reason == expect["reason"]
        assert candidates == expect["candidates"]
        assert {names[c.incident_id]: strongest(c) for c in graph.candidates} == case.get(
            "strength", {}
        )
    assert bool(graph.paths) == bool(candidates)
    assert all(path["strength"] in ("trusted", "weak") for path in graph.paths)

    calls = []

    def fake_run(task):
        calls.append(task)
        return AgentResult(
            ok=True,
            output={
                "decision": "new",
                "incident_id": None,
                "confidence": 0.9,
                "reason": "손제작 테스트 판단",
                "similar_ticket_ids": [],
            },
            failure=None,
            detail=None,
            run_id="run_01a19f93-1150-7000-8000-000000000601",
        )

    L2BranchWorker(
        temp_database,
        BranchSettings(5),
        run=fake_run,
        clock=lambda: to_datetime(NOW),
    ).handle(built.current_ticket_id)
    with psycopg.connect(temp_database) as conn:
        status, details = conn.execute(
            "SELECT status, details->'l2_branch' FROM tickets WHERE id = %s",
            (built.current_ticket_id,),
        ).fetchone()
        joined = conn.execute(
            "SELECT id FROM incidents WHERE %s = ANY(ticket_ids)", (built.current_ticket_id,)
        ).fetchone()[0]
    assert status == "linked"
    assert joined not in built.incidents.values()
    assert [
        names[item["incident_id"]] for task in calls for item in task.data["candidates"]
    ] == candidates
    assert bool(calls) == bool(candidates)
    assert details["coverage"] == "complete"
    assert details["reason"] == ("paths_found" if candidates else "no_candidate")
    assert details["decision_fallback"] == (None if candidates else "no_candidate")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("5c-same-public-src-different-environments", ["111111111111", "i-0aaaaaaaaaaaaaaaa"]),
        ("7c-no-src-entity", ["111111111111"]),
        ("5d-network-detection-shared-src", None),
        ("1a-same-source-same-src-ip", None),
    ],
)
def test_candidate_input_carries_the_path_alerts_target_hosts(
    temp_database: HiddenUrl, name: str, expected: list[str] | None
) -> None:
    case = next(item for item in CASES if item["case"] == name)
    migrate(temp_database)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        built = build_case(conn, case)
        graph = graph_for(conn, built)
        context = build_branch(conn, built.current_ticket_id)
    candidate = graph.candidates[0]
    hosts = list(candidate.target_hosts)
    assert hosts == (expected or [])

    task = make_task(
        context,
        (Candidate(candidate.incident, candidate.paths, candidate.target_hosts),),
        {"coverage": "complete", "reason": "paths_found", "paths": []},
    )
    summary = task.data["candidates"][0]
    assert ("target_hosts" in summary) == bool(expected)
    assert summary.get("target_hosts") == expected
