"""L1 판정의 동시 실행(#464): 같은 건 lock(D-105)과 429 처리(D-106)를 임시 PostgreSQL에서 본다."""

import threading
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_agent_core import CONFIG, REGISTRY, make_task
from test_agent_executor import SlowModel, wait_until
from test_l1_judge_db import auto_alert, failure, pending_alert, success, verdict, worker
from test_ticketing_db import insert_ticket, seed_cases

from soc.agent import AgentResult, AgentTask
from soc.agent.agent_log import MemoryLogSink
from soc.agent.claim import ALERT, RATE_LIMIT_CAP, try_claim
from soc.agent.executor import Executor
from soc.agent.runner import run_task
from soc.agent.types import TASK_NAMES
from soc.db.migrate import migrate
from soc.ids import new_id

pytestmark = pytest.mark.db

WAIT = 10


@pytest.fixture
def db(temp_database: str) -> str:
    """판정 대기 Alert 하나와 Ticket용 Alert 하나가 든 격리 DB(test_l1_judge_db와 같은 샘플)."""
    migrate(temp_database)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        cases = seed_cases(conn, ("scenario_mismatch", "auto_alert"))
        conn.execute(
            "UPDATE alerts SET triage = %s WHERE id = %s",
            (
                Jsonb({"status": "pending", "verdict": None}),
                cases["scenario_mismatch"]["alert"]["id"],
            ),
        )
    return temp_database


@pytest.fixture
def conn(db: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(db, autocommit=True) as connection:
        yield connection


def status(conn: psycopg.Connection, alert_id: str) -> tuple[Any, Any]:
    triage = conn.execute("SELECT triage->>'status' FROM alerts WHERE id = %s", (alert_id,))
    attempts = conn.execute("SELECT failures FROM l1_attempts WHERE subject_id = %s", (alert_id,))
    row = attempts.fetchone()
    return triage.fetchone()[0], None if row is None else row[0]


def new_ticket(conn: psycopg.Connection) -> str:
    ticket_id = new_id("tkt")
    insert_ticket(conn, ticket_id=ticket_id, origin="auto", alert_ids=[auto_alert(conn)])
    return ticket_id


def test_subject_locked_by_another_connection_waits_until_it_disconnects(
    db: str, conn: psycopg.Connection
) -> None:
    """다른 명령(soc.agent·soc.pipeline)이 처리 중인 건과, 그 프로세스가 죽은 뒤를 대신한다."""
    alert_id = pending_alert(conn)
    calls: list[str] = []

    def run(task: AgentTask) -> AgentResult:
        calls.append(task.subject_id)
        return success(verdict(alert_id))

    holder = psycopg.connect(db, autocommit=True)
    assert try_claim(holder, ALERT, alert_id)
    worker(db, run).handle(alert_id)
    assert calls == []
    assert status(conn, alert_id) == ("pending", None)  # 실패로도 세지 않는다

    holder.close()  # 연결이 끊기면 lock이 풀린다
    worker(db, run).handle(alert_id)
    assert calls == [alert_id]
    assert status(conn, alert_id) == ("promoted", None)


def test_same_ticket_is_judged_once_by_two_concurrent_handles(
    db: str, conn: psycopg.Connection
) -> None:
    ticket_id = new_ticket(conn)
    alert_id = auto_alert(conn)
    entered, release = threading.Event(), threading.Event()
    calls: list[str] = []

    def run(task: AgentTask) -> AgentResult:
        calls.append(task.subject_id)
        entered.set()
        assert release.wait(WAIT)
        return success(verdict(alert_id))

    first = threading.Thread(target=worker(db, run).handle, args=(ticket_id,))
    first.start()
    assert entered.wait(WAIT)
    worker(db, run).handle(ticket_id)  # 첫 작업이 lock을 쥔 동안 들어온 둘째 작업
    release.set()
    first.join(WAIT)
    assert calls == [ticket_id]
    assert conn.execute("SELECT status FROM tickets WHERE id = %s", (ticket_id,)).fetchone() == (
        "escalated",
    )


def test_rate_limited_is_not_a_failure_until_the_tenth_in_a_row(
    db: str, conn: psycopg.Connection
) -> None:
    alert_id = pending_alert(conn)
    judge = worker(db, lambda task: failure("rate_limited"))
    for _ in range(RATE_LIMIT_CAP - 1):
        judge.handle(alert_id)
    assert status(conn, alert_id) == ("pending", None)
    judge.handle(alert_id)  # 연속 10회째는 일반 실패 1회
    assert status(conn, alert_id) == ("pending", 1)
    for _ in range(RATE_LIMIT_CAP - 1):  # 0부터 다시 센다
        judge.handle(alert_id)
    assert status(conn, alert_id) == ("pending", 1)


def test_another_result_resets_the_rate_limit_count(db: str, conn: psycopg.Connection) -> None:
    alert_id = pending_alert(conn)
    outcomes = iter(
        ["rate_limited"] * 5 + ["provider_error"] + ["rate_limited"] * (RATE_LIMIT_CAP - 1)
    )
    judge = worker(db, lambda task: failure(next(outcomes)))
    for _ in range(5 + 1 + RATE_LIMIT_CAP - 1):
        judge.handle(alert_id)
    assert status(conn, alert_id) == ("pending", 1)  # provider_error 1회만 셌다


@pytest.mark.parametrize("ending", ["cancelled", "exception"])
def test_cancelled_or_failed_subject_is_polled_again(
    db: str, conn: psycopg.Connection, ending: str
) -> None:
    alert_id = pending_alert(conn)

    def run(task: AgentTask) -> AgentResult:
        if ending == "exception":
            raise RuntimeError("테스트")
        return failure("cancelled")

    judge = worker(db, run)
    judge.handle(alert_id)
    assert status(conn, alert_id) == ("pending", None if ending == "cancelled" else 1)
    assert alert_id in judge.poll(10)


def test_stop_cancels_every_concurrent_judgment_and_leaves_them_waiting(
    db: str, conn: psycopg.Connection
) -> None:
    alert_id, ticket_id = pending_alert(conn), new_ticket(conn)
    models = {alert_id: SlowModel(), ticket_id: SlowModel()}

    def run(task: AgentTask) -> AgentResult:
        return run_task(
            make_task(),
            model=models[task.subject_id],
            model_name="slow",
            log_sink=MemoryLogSink(),
            config=CONFIG,
            registry=REGISTRY,
        )

    judge = worker(db, run)
    config = {
        "executor": {
            "shutdown_timeout_seconds": 5,
            "l1": {
                "interval_seconds": 0.01,
                "poll_limit": 10,
                "concurrency": 2,
                "workers": ["soc.test:l1"],
            },
        }
    }
    executor = Executor(
        config, resolve=lambda path: lambda _: judge, ready_slots=lambda: set(TASK_NAMES)
    )
    executor.start()
    assert all(m.called.wait(WAIT) for m in models.values())  # 두 run이 함께 돌고 있다
    assert executor.stop() == []
    assert status(conn, alert_id) == ("pending", None)
    assert conn.execute("SELECT status FROM tickets WHERE id = %s", (ticket_id,)).fetchone() == (
        "new",
    )
    assert wait_until(lambda: set(judge.poll(10)) >= {alert_id, ticket_id})
