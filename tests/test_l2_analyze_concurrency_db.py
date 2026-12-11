"""L2 분석의 동시 실행(#464): 같은 Incident lock(D-105), 429 처리(D-106), 같은 사건 Ticket 묶음."""

import json
import threading
from pathlib import Path
from typing import Any

import psycopg
import pytest
from test_l2_branch_db import (
    BURST,
    BurstRound,
    add_burst_tickets,
    analysis_outputs,
    analyze_worker,
    failed,
    incidents_of,
    insert,
    load_sample,
    ok,
    prepare_analyzing_incident,
    ticket_branch,
)

from soc.agent import AgentResult, AgentTask
from soc.agent.claim import INCIDENT, RATE_LIMIT_CAP, try_claim
from soc.db.migrate import migrate

pytestmark = pytest.mark.db

WAIT = 10


@pytest.fixture
def incident(temp_database: str) -> tuple[str, str, dict[str, Any]]:
    """analyzing Incident 하나가 든 격리 DB(test_l2_branch_db의 l2 샘플)."""
    migrate(temp_database)
    sample = load_sample()
    with psycopg.connect(temp_database) as conn:
        for table in (
            "raw_records",
            "alerts",
            "events",
            "hunts",
            "tickets",
            "agent_logs",
            "incidents",
        ):
            for data in sample[table]:
                insert(conn, table, data)
    return temp_database, prepare_analyzing_incident(temp_database, sample), sample


def state(database_url: str, incident_id: str) -> tuple[str, int, int]:
    with psycopg.connect(database_url) as conn:
        status, round_, details = conn.execute(
            "SELECT status, analysis_round, details FROM incidents WHERE id = %s", (incident_id,)
        ).fetchone()
    return status, round_, details.get("l2_analyze", {}).get("failure_streak", 0)


def succeeding(sample: dict[str, Any], calls: list[str]) -> Any:
    investigation, report = analysis_outputs(sample)

    def run(task: AgentTask) -> AgentResult:
        calls.append(task.task)
        return ok(investigation if task.task == "l2_investigate" else report)

    return run


def test_incident_locked_by_another_connection_waits_until_it_disconnects(
    incident: tuple[str, str, dict[str, Any]],
) -> None:
    database_url, incident_id, sample = incident
    calls: list[str] = []
    holder = psycopg.connect(database_url, autocommit=True)
    assert try_claim(holder, INCIDENT, incident_id)

    analyze_worker(database_url, succeeding(sample, calls)).handle(incident_id)
    assert calls == []
    assert state(database_url, incident_id) == ("analyzing", 0, 0)

    holder.close()
    analyze_worker(database_url, succeeding(sample, calls)).handle(incident_id)
    assert calls == ["l2_investigate", "l2_report"]
    assert state(database_url, incident_id)[:2] == ("awaiting_review", 1)


def test_same_incident_is_analyzed_once_by_two_concurrent_handles(
    incident: tuple[str, str, dict[str, Any]],
) -> None:
    database_url, incident_id, sample = incident
    calls: list[str] = []
    entered, release = threading.Event(), threading.Event()
    run = succeeding(sample, calls)

    def held(task: AgentTask) -> AgentResult:
        entered.set()
        assert release.wait(WAIT)
        return run(task)

    first = threading.Thread(target=analyze_worker(database_url, held).handle, args=(incident_id,))
    first.start()
    assert entered.wait(WAIT)
    analyze_worker(database_url, held).handle(incident_id)
    release.set()
    first.join(WAIT)
    assert calls == ["l2_investigate", "l2_report"]
    assert state(database_url, incident_id)[:2] == ("awaiting_review", 1)


def test_rate_limited_investigation_is_not_a_failure_until_the_tenth_in_a_row(
    incident: tuple[str, str, dict[str, Any]],
) -> None:
    database_url, incident_id, _ = incident
    analyzer = analyze_worker(database_url, lambda task: failed("rate_limited"))
    for _ in range(RATE_LIMIT_CAP - 1):
        analyzer.handle(incident_id)
    assert state(database_url, incident_id) == ("analyzing", 0, 0)
    analyzer.handle(incident_id)  # 연속 10회째는 일반 실패 1회
    assert state(database_url, incident_id) == ("analyzing", 1, 1)
    for _ in range(RATE_LIMIT_CAP - 1):  # 0부터 다시 센다
        analyzer.handle(incident_id)
    assert state(database_url, incident_id) == ("analyzing", 1, 1)


def test_rate_limited_report_after_its_retry_is_not_a_failure(
    incident: tuple[str, str, dict[str, Any]],
) -> None:
    database_url, incident_id, sample = incident
    investigation, _ = analysis_outputs(sample)
    calls: list[str] = []

    def run(task: AgentTask) -> AgentResult:
        calls.append(task.task)
        return ok(investigation) if task.task == "l2_investigate" else failed("rate_limited")

    analyze_worker(database_url, run).handle(incident_id)
    # 보고는 기존대로 즉시 1회 다시 하고, 그래도 429면 다음 라운드에 조사부터 다시 한다
    assert calls == ["l2_investigate", "l2_report", "l2_report"]
    assert state(database_url, incident_id) == ("analyzing", 0, 0)


def test_rate_limited_report_keeps_the_checkpoint_and_next_round_reports_only(
    incident: tuple[str, str, dict[str, Any]],
) -> None:
    """429 처리(D-106)와 #460 체크포인트가 만나는 곳: 다음 라운드는 조사를 다시 하지 않는다."""
    database_url, incident_id, sample = incident
    investigation, report = analysis_outputs(sample)
    calls: list[str] = []
    limited = [True]

    def run(task: AgentTask) -> AgentResult:
        calls.append(task.task)
        if task.task == "l2_investigate":
            return ok(investigation)
        return failed("rate_limited") if limited[0] else ok(report)

    analyzer = analyze_worker(database_url, run)
    analyzer.handle(incident_id)
    assert calls == ["l2_investigate", "l2_report", "l2_report"]
    assert state(database_url, incident_id) == ("analyzing", 0, 0)
    with psycopg.connect(database_url) as conn:
        assert conn.execute(
            "SELECT resume_round FROM l2_analysis_checkpoints WHERE incident_id = %s",
            (incident_id,),
        ).fetchone() == (0,)

    limited[0] = False
    calls.clear()
    analyzer.handle(incident_id)
    assert calls == ["l2_report"]  # 저장된 조사 결과를 다시 쓴다
    assert state(database_url, incident_id)[:2] == ("awaiting_review", 1)


def test_another_result_resets_the_rate_limit_count(
    incident: tuple[str, str, dict[str, Any]],
) -> None:
    database_url, incident_id, _ = incident
    outcomes = iter(
        ["rate_limited"] * 5 + ["format_error"] + ["rate_limited"] * (RATE_LIMIT_CAP - 1)
    )
    analyzer = analyze_worker(database_url, lambda task: failed(next(outcomes)))
    for _ in range(5 + 1 + RATE_LIMIT_CAP - 1):
        analyzer.handle(incident_id)
    assert state(database_url, incident_id) == ("analyzing", 1, 1)  # format_error 1회만 셌다


@pytest.mark.parametrize("ending", ["cancelled", "exception"])
def test_cancelled_or_failed_incident_is_polled_again(
    incident: tuple[str, str, dict[str, Any]], ending: str
) -> None:
    database_url, incident_id, _ = incident

    def run(task: AgentTask) -> AgentResult:
        if ending == "exception":
            raise RuntimeError("테스트")
        return failed("cancelled")

    analyzer = analyze_worker(database_url, run)
    if ending == "exception":
        with pytest.raises(RuntimeError):  # 실행기가 잡아 종류만 남기고 다음 건으로 간다
            analyzer.handle(incident_id)
    else:
        analyzer.handle(incident_id)
    assert state(database_url, incident_id) == ("analyzing", 0, 0)
    assert incident_id in analyzer.poll(10)


@pytest.fixture
def burst(temp_database: str) -> tuple[str, dict[str, Any]]:
    migrate(temp_database)
    return temp_database, json.loads(BURST.read_text(encoding="utf-8"))


def test_same_attack_burst_makes_one_incident_with_concurrent_analysis(
    burst: tuple[str, dict[str, Any]], default_config_dir: Path
) -> None:
    """엔티티가 겹치는 Ticket 5건이 함께 들어와도 분류는 1건씩이라 Incident는 하나다."""
    database_url, sample = burst
    ids = add_burst_tickets(database_url, sample, sample["tickets"])
    run_round = BurstRound(database_url, sample, default_config_dir, [sample["now"]], concurrency=3)

    run_round()

    assert [ticket_branch(database_url, i)[0] for i in ids] == ["linked"] * 5
    assert incidents_of(database_url) == [("awaiting_review", ids, 1)]
    assert run_round.classified == ids[1:]
    assert run_round.investigated == [("analyzing", ids)]
