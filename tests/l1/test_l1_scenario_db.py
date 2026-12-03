"""L1이 시나리오 묶음 Ticket을 창이 끝난 뒤 판정하고 요약 제목을 쓴다(#415, D-071, D-091)."""

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row
from test_scenario_grouping_db import ALERTS, POLICY, SCENARIO_ALERTS, WINDOW_MS
from test_ticketing_db import NOW_MS, seed_cases

from soc.agent import AgentResult, AgentTask
from soc.contracts import to_datetime
from soc.db.migrate import migrate
from soc.ids import new_id
from soc.l1.judge import L1Worker
from soc.l1.ticketing import run

pytestmark = pytest.mark.db
AFTER_WINDOW = NOW_MS + WINDOW_MS


@pytest.fixture
def db(temp_database: str) -> str:
    """first·second가 묶인 Ticket 하나와 other_key 혼자인 Ticket 하나가 있는 DB."""
    migrate(temp_database)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        seed_cases(conn, ("first", "second", "other_key"), SCENARIO_ALERTS)
        run(conn, POLICY, clock=lambda: NOW_MS)
    return temp_database


@pytest.fixture
def conn(db: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(db, autocommit=True, row_factory=dict_row) as connection:
        yield connection


def ticket_of(conn: psycopg.Connection, case: str) -> dict[str, Any]:
    return conn.execute(
        "SELECT * FROM tickets WHERE %s = ANY(alert_ids)", (ALERTS[case]["id"],)
    ).fetchone()


def output(evidence: str, title: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "decision": "malicious",
        "confidence": 0.9,
        "reason": "fixture",
        "evidence_ids": [evidence],
        "decided_at": NOW_MS,
        "siem_refs": [],
    }
    if title is not None:
        out["title"] = title
    return out


def result(out: dict[str, Any]) -> AgentResult:
    return AgentResult(
        ok=True,
        output=out,
        failure=None,
        detail=None,
        run_id=new_id("run"),
        cited_evidence_ids=out["evidence_ids"],
    )


def worker(db: str, run_fn: Any, now_ms: int) -> L1Worker:
    return L1Worker(db, 0.8, run=run_fn, clock=lambda: to_datetime(now_ms))


def test_scenario_ticket_waits_until_created_at_plus_window(
    db: str, conn: psycopg.Connection
) -> None:
    grouped = ticket_of(conn, "first")
    calls: list[AgentTask] = []

    def fake(task: AgentTask) -> AgentResult:
        calls.append(task)
        return result(output(ALERTS["first"]["id"]))

    early = worker(db, fake, AFTER_WINDOW - 1)
    assert grouped["id"] not in early.poll(10)
    early.handle(grouped["id"])
    assert calls == []
    assert ticket_of(conn, "first")["status"] == "new"

    later = worker(db, fake, AFTER_WINDOW)
    assert grouped["id"] in later.poll(10)
    later.handle(grouped["id"])
    assert len(calls) == 1
    assert [a["id"] for a in calls[0].data["alerts"]] == grouped["alert_ids"]
    assert ticket_of(conn, "first")["status"] == "escalated"


def test_alert_added_during_judgment_discards_the_verdict_without_a_failure(
    db: str, conn: psycopg.Connection
) -> None:
    grouped = ticket_of(conn, "first")
    seed_cases(conn, ("late",), SCENARIO_ALERTS)

    def attach_during_run(task: AgentTask) -> AgentResult:
        conn.execute(
            "UPDATE tickets SET alert_ids = alert_ids || %s::text WHERE id = %s",
            (ALERTS["late"]["id"], grouped["id"]),
        )
        return result(output(ALERTS["first"]["id"]))

    worker(db, attach_during_run, AFTER_WINDOW).handle(grouped["id"])

    after = ticket_of(conn, "first")
    assert (after["status"], after["verdict"]) == ("new", None)
    assert conn.execute("SELECT count(*) AS n FROM l1_attempts").fetchone()["n"] == 0

    seen: list[AgentTask] = []

    def judge(task: AgentTask) -> AgentResult:
        seen.append(task)
        return result(output(ALERTS["first"]["id"]))

    worker(db, judge, AFTER_WINDOW).handle(grouped["id"])
    assert len(seen[0].data["alerts"]) == 3
    assert ticket_of(conn, "first")["status"] == "escalated"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("  Brute force   then login\tfrom one source ", "Brute force then login from one source"),
        (" 　 ", "Login after brute force"),
        (None, "Login after brute force"),
    ],
    ids=["cleaned", "fallback_keeps_title", "missing_keeps_title"],
)
def test_grouped_ticket_takes_the_model_title(
    db: str, conn: psycopg.Connection, title: str | None, expected: str
) -> None:
    grouped = ticket_of(conn, "first")

    worker(db, lambda task: result(output(ALERTS["first"]["id"], title)), AFTER_WINDOW).handle(
        grouped["id"]
    )

    after = ticket_of(conn, "first")
    assert after["title"] == expected
    assert after["verdict"] is not None and "title" not in after["verdict"]
    assert "siem_refs" not in after["verdict"]


def test_single_alert_ticket_keeps_the_alert_title(db: str, conn: psycopg.Connection) -> None:
    alone = ticket_of(conn, "other_key")

    worker(
        db, lambda task: result(output(ALERTS["other_key"]["id"], "모델 제목")), AFTER_WINDOW
    ).handle(alone["id"])

    after = ticket_of(conn, "other_key")
    assert after["status"] == "escalated"
    assert after["title"] == ALERTS["other_key"]["title"]
    assert "title" not in after["verdict"]
