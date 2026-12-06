"""후보가 5개를 넘을 때의 이어가기와 최종 비교를 DB 없이 검증한다."""

from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from soc.agent import AgentResult
from soc.l2.branch import candidates as candidate_module
from soc.l2.branch import index as index_module
from soc.l2.branch.decide import Candidate
from soc.l2.branch.worker import CLASSIFY_VERSION, L2BranchWorker
from soc.l2.config import BranchSettings
from soc.store.qdrant import SearchHit


def test_index_cli_reports_failures_without_connection_details(monkeypatch, capsys) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:private@localhost/db")

    def fail(*_args):
        raise RuntimeError("private")

    monkeypatch.setattr(index_module, "resume", fail)
    assert index_module.main(["resume", "tkt_example"]) == 1
    assert "private" not in capsys.readouterr().err

    monkeypatch.setattr("soc.store.config.load_config", lambda: {"store": {}})
    monkeypatch.setattr(index_module, "read_settings", lambda _: None)
    monkeypatch.setattr(index_module, "get_service", lambda _: None)
    monkeypatch.setattr(
        index_module, "reindex", lambda *_args, **_kwargs: {"processed": 1, "failed": 1}
    )
    assert index_module.main(["reindex"]) == 1


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["tkt_example", "--all"],
        ["tkt_example", "--dry-run"],
        ["tkt_example", "--reason", "format_error"],
    ],
)
def test_resume_cli_rejects_conflicting_modes_and_bulk_options_on_single(
    args: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", "unused")
    with pytest.raises(SystemExit) as exc:
        index_module.main(["resume", *args])
    assert exc.value.code == 2


def test_tied_score_pages_are_reloaded_without_missing_hits(monkeypatch) -> None:
    monkeypatch.setattr(candidate_module, "_PAGE", 2)
    hits = tuple(SearchHit(str(n), 1.0, {"linked": True}) for n in range(3))

    class Store:
        def search(self, _vector, limit, _filter, *, offset=0, score_threshold=0):
            assert score_threshold == 0.8
            if limit == 3:
                return hits
            return (hits[0], hits[1]) if offset == 0 else (hits[1], hits[2]) if offset == 2 else ()

        def count(self, _filters=None):
            return 3

    found = candidate_module._search_all(SimpleNamespace(store=Store()), [1.0], 0.8)
    assert {hit.point_id for hit in found} == {"0", "1", "2"}


def make_candidates(count: int) -> tuple[Candidate, ...]:
    tickets = [f"tkt_01a19f93-1150-7000-8000-{n:012d}" for n in range(count)]
    return tuple(
        Candidate(
            {
                "id": f"inc_01a19f93-1150-7000-8000-{n:012d}",
                "title": f"case {n}",
                "ticket_ids": [tickets[n]],
                "created_at": 1000,
                "updated_at": 2000,
            },
            (),
            ticket_id=tickets[n],
            score=0.9,
        )
        for n in range(count)
    )


CONTEXT = SimpleNamespace(
    ticket={"id": "tkt_01a19f93-1150-7000-8000-000000000099"},
    alerts=(),
    events=(),
    hunt=None,
    evidence_ids=(),
    missing_evidence_count=0,
)


def result_for(choice: dict | None) -> AgentResult:
    return AgentResult(
        ok=True,
        output={
            "decision": "new" if choice is None else "existing",
            "incident_id": None if choice is None else choice["incident_id"],
            "similar_ticket_ids": [] if choice is None else [choice["representative_ticket_id"]],
        },
        failure=None,
        detail=None,
        run_id="run_01a19f93-1150-7000-8000-000000000001",
    )


class Harness:
    """_classify를 DB 없이 돌린다. 기록한 상태와 _finish에 넘긴 판정을 모은다."""

    def __init__(self, monkeypatch, run, **settings) -> None:
        self.saved: list[dict] = []
        self.decisions: list = []
        monkeypatch.setattr(
            "soc.l2.branch.worker._record", lambda _c, _t, s: self.saved.append(deepcopy(s))
        )
        monkeypatch.setattr(
            L2BranchWorker,
            "_finish",
            lambda _self, _conn, _ctx, decision, *_args: self.decisions.append(decision),
        )
        self.worker = L2BranchWorker(
            "unused",
            BranchSettings(86_400_000, 5, 10, **settings),
            run=run,
            clock=lambda: datetime.now(UTC),
        )

    def classify(self, candidates: tuple[Candidate, ...], state: dict) -> None:
        snapshot = [{"incident_id": c.incident["id"]} for c in candidates]
        self.worker._classify(None, CONTEXT, candidates, state, 1000, None, snapshot)


def choose_first(calls: list) -> object:
    def run(task):
        calls.append(task)
        return result_for(task.data["candidates"][0])

    return run


def test_twelve_candidates_resume_after_three_calls(monkeypatch) -> None:
    candidates = make_candidates(12)
    calls: list = []
    harness = Harness(monkeypatch, choose_first(calls))

    harness.classify(candidates, {"progress": {}})

    assert len(calls) == 3
    assert not harness.decisions
    assert harness.saved[-1]["progress"] == {
        "version": CLASSIFY_VERSION,
        "batch_size": 5,
        "phase": "final",
        "pool": [candidates[n].incident["id"] for n in (0, 5, 10)],
        "cursor": 0,
        "winners": [],
    }
    harness.classify(candidates, harness.saved[-1])
    assert len(calls) == 4
    assert harness.decisions[0].incident_id == candidates[0].incident["id"]
    assert all(len(call.data["candidates"]) <= 5 for call in calls)
    assert all(set(call.data["graph"]) == {"coverage", "reason", "phase"} for call in calls)


def test_single_winner_of_first_batch_finishes_after_two_calls_over_two_cycles(
    monkeypatch,
) -> None:
    candidates = make_candidates(6)
    calls: list = []

    def run(task):
        calls.append(task)
        return result_for(task.data["candidates"][0] if len(calls) == 1 else None)

    harness = Harness(monkeypatch, run, max_calls_per_cycle=1)
    state: dict = {"progress": {}, "failures": 2}

    harness.classify(candidates, state)
    assert len(calls) == 1
    assert not harness.decisions
    harness.classify(candidates, harness.saved[-1])

    assert len(calls) == 2
    assert len(harness.decisions) == 1
    decision = harness.decisions[0]
    assert (decision.incident_id, decision.source, decision.fallback) == (
        candidates[0].incident["id"],
        "agent",
        None,
    )


def test_two_batch_winners_still_get_a_final_comparison(monkeypatch) -> None:
    candidates = make_candidates(6)
    calls: list = []
    harness = Harness(monkeypatch, choose_first(calls))

    harness.classify(candidates, {"progress": {}})

    # 묶음 두 개의 승자가 둘이라 마지막 비교가 한 번 더 있다
    assert len(calls) == 3
    assert calls[2].data["graph"]["phase"] == "final"
    assert harness.decisions[0].incident_id == candidates[0].incident["id"]


def test_all_new_finishes_as_new(monkeypatch) -> None:
    candidates = make_candidates(6)
    harness = Harness(monkeypatch, lambda _task: result_for(None))

    harness.classify(candidates, {"progress": {}})

    assert harness.decisions[0].incident_id is None


@pytest.mark.parametrize(
    "progress",
    [
        # 이전 방식이 저장한 진행(버전·묶음 크기 없음)
        {"phase": "initial", "pool": [], "cursor": 5, "winners": []},
        {"version": CLASSIFY_VERSION - 1, "batch_size": 5},
        {"version": CLASSIFY_VERSION},
        {"batch_size": 5},
        {"version": CLASSIFY_VERSION, "batch_size": 3},
    ],
)
def test_progress_from_another_version_or_batch_size_restarts_from_first_batch(
    monkeypatch, progress: dict
) -> None:
    candidates = make_candidates(6)
    calls: list = []
    harness = Harness(monkeypatch, choose_first(calls))
    stale = {
        "phase": "initial",
        "pool": [c.incident["id"] for c in candidates],
        "cursor": 5,
        "winners": [],
        **progress,
    }
    state = {"progress": stale, "failures": 2}

    harness.classify(candidates, state)

    assert calls[0].data["candidates"][0]["incident_id"] == candidates[0].incident["id"]
    assert state["failures"] == 2


def test_current_progress_is_continued(monkeypatch) -> None:
    candidates = make_candidates(6)
    calls: list = []
    harness = Harness(monkeypatch, choose_first(calls), max_calls_per_cycle=1)
    harness.classify(candidates, {"progress": {}})
    saved = harness.saved[-1]
    assert saved["progress"]["cursor"] == 5

    harness.classify(candidates, saved)

    # 이어서 둘째 묶음(여섯째 후보)만 검토한다
    assert [item["incident_id"] for item in calls[1].data["candidates"]] == [
        candidates[5].incident["id"]
    ]
