"""시나리오 묶음 Ticket(#415, D-091)을 손으로 만든 샘플과 임시 PostgreSQL로 확인한다."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any

import psycopg
import pytest
from conftest import HiddenUrl
from psycopg.types.json import Jsonb
from test_ticketing_db import NOW_MS, conn, insert_ticket, migrated_database, seed_cases

from soc.contracts import to_epoch_ms
from soc.l1.ticketing import _insert_ticket, _make_ticket, run
from soc.ticketing import Scenario, TicketingPolicy

pytestmark = pytest.mark.db
__all__ = ["conn", "migrated_database"]  # pytest fixture를 가져온다

SCENARIO_ALERTS = json.loads(
    (Path(__file__).parent / "fixtures" / "ticketing" / "scenario_alerts.json").read_text(
        encoding="utf-8"
    )
)
ALERTS = {row["case"]: row["alert"] for row in SCENARIO_ALERTS}
BRUTE = Scenario("brute-then-login", ("sc-brute", "sc-login"), 15, "src_ip")
EXFIL = Scenario("exfil", ("sc-exfil",), 15, "src_ip")
POLICY = TicketingPolicy("scenario", (BRUTE, EXFIL))
WINDOW_MS = 15 * 60_000


def process(conn: psycopg.Connection, *names: str, now_ms: int = NOW_MS) -> Any:
    seed_cases(conn, names, SCENARIO_ALERTS)
    return run(conn, POLICY, clock=lambda: now_ms)


def tickets(conn: psycopg.Connection) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=psycopg.rows.dict_row) as cursor:
        return cursor.execute(
            "SELECT id, title, origin, status, alert_ids, entities, details, created_at"
            " FROM tickets ORDER BY created_at, id"
        ).fetchall()


def test_alert_of_the_same_scenario_and_key_in_the_window_joins_the_new_ticket(
    conn: psycopg.Connection,
) -> None:
    first = process(conn, "first")
    second = process(conn, "second", now_ms=NOW_MS + 1000)

    assert (first.created, second.created, second.attached) == (1, 0, 1)
    [ticket] = tickets(conn)
    assert ticket["origin"] == "scenario"
    assert ticket["alert_ids"] == [ALERTS["first"]["id"], ALERTS["second"]["id"]]
    # 소속 alert 엔티티의 합집합. 둘 다 있는 src는 한 번만 남는다
    assert ticket["entities"] == [
        {"type": "ip", "value": "203.0.113.10", "role": "src"},
        {"type": "ip", "value": "198.51.100.5", "role": "dst"},
        {"type": "user", "value": "kim.admin", "role": "actor"},
    ]
    # 판정 전 제목은 심각도가 가장 높은 alert의 제목으로 다시 계산한다
    assert ticket["title"] == "Login after brute force"
    assert ticket["details"] == {
        "scenario": {
            "name": "brute-then-login",
            "group_by": "src_ip",
            "group_value": "203.0.113.10",
            "anchor_time": ALERTS["first"]["time"],
            "window_minutes": 15,
            "judge_after": NOW_MS + WINDOW_MS,
        }
    }
    assert to_epoch_ms(ticket["created_at"]) == NOW_MS
    assert conn.execute(
        "SELECT alert_id FROM ticket_alerts WHERE ticket_id = %s ORDER BY alert_id",
        (ticket["id"],),
    ).fetchall() == [(ALERTS["first"]["id"],), (ALERTS["second"]["id"],)]
    # 분류는 공격자 측 엔티티로 후보를 찾으므로 색인을 예약하지 않는다(#453, D-103)
    assert conn.execute(
        "SELECT count(*) FROM l2_ticket_index_jobs WHERE ticket_id = %s", (ticket["id"],)
    ).fetchone() == (0,)


def test_late_alert_before_the_anchor_joins_and_keeps_the_anchor(
    conn: psycopg.Connection,
) -> None:
    process(conn, "first")
    result = process(conn, "late")

    assert result.attached == 1
    [ticket] = tickets(conn)
    assert ticket["alert_ids"] == [ALERTS["first"]["id"], ALERTS["late"]["id"]]
    assert ticket["details"]["scenario"]["anchor_time"] == ALERTS["first"]["time"]


@pytest.mark.parametrize("case", ["outside_window", "other_key", "other_scenario"])
def test_alert_that_does_not_match_gets_its_own_ticket(conn: psycopg.Connection, case: str) -> None:
    process(conn, "first")
    result = process(conn, case)

    assert (result.created, result.attached) == (1, 0)
    assert [t["alert_ids"] for t in tickets(conn)] == [
        [ALERTS["first"]["id"]],
        [ALERTS[case]["id"]],
    ]


@pytest.mark.parametrize("status", ["closed", "held", "escalated", "linked"])
def test_alert_does_not_join_a_judged_ticket(conn: psycopg.Connection, status: str) -> None:
    process(conn, "first")
    conn.execute(
        "UPDATE tickets SET status = %s, verdict = %s",
        (
            status,
            Jsonb(
                {
                    "decision": "undetermined",
                    "confidence": 0.1,
                    "reason": "fixture",
                    "evidence_ids": [],
                    "decided_at": NOW_MS,
                }
            ),
        ),
    )

    result = process(conn, "second")

    assert (result.created, result.attached) == (1, 0)
    assert len(tickets(conn)) == 2


def test_alert_does_not_join_a_ticket_that_already_has_ten_alerts(
    conn: psycopg.Connection,
) -> None:
    full = [f"alt_01a19f93-1150-7000-8000-{900 + n:012d}" for n in range(10)]
    insert_ticket(
        conn,
        ticket_id="tkt_01a19f93-1150-7000-8000-000000000901",
        origin="scenario",
        alert_ids=full,
    )
    conn.execute(
        "UPDATE tickets SET details = %s",
        (
            Jsonb(
                {
                    "scenario": {
                        "name": BRUTE.name,
                        "group_by": "src_ip",
                        "group_value": "203.0.113.10",
                        "anchor_time": ALERTS["first"]["time"],
                        "window_minutes": 15,
                        "judge_after": NOW_MS + WINDOW_MS,
                    }
                }
            ),
        ),
    )

    result = process(conn, "first")

    assert (result.created, result.attached) == (1, 0)
    assert sorted(len(t["alert_ids"]) for t in tickets(conn)) == [1, 10]


@pytest.mark.parametrize("case", ["no_key", "two_keys"])
def test_alert_without_exactly_one_key_value_stays_alone(
    conn: psycopg.Connection, case: str
) -> None:
    process(conn, case)
    result = process(conn, "first")

    assert (result.created, result.attached) == (1, 0)
    alone = next(t for t in tickets(conn) if t["alert_ids"] == [ALERTS[case]["id"]])
    assert alone["details"]["scenario"]["group_value"] is None


def test_first_alerts_processed_at_the_same_time_make_one_ticket(
    migrated_database: HiddenUrl,
) -> None:
    with psycopg.connect(migrated_database, autocommit=True) as setup:
        seed_cases(setup, ("first", "second"), SCENARIO_ALERTS)
    barrier = Barrier(2)

    def execute() -> Any:
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            waited = False

            def wait_once() -> int:
                nonlocal waited
                if not waited:
                    waited = True
                    barrier.wait(timeout=10)
                return NOW_MS

            return run(connection, POLICY, clock=wait_once)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [f.result(timeout=20) for f in [pool.submit(execute), pool.submit(execute)]]

    assert sum(r.failed for r in results) == 0
    assert sum(r.created for r in results) == 1
    with psycopg.connect(migrated_database) as verify:
        rows = verify.execute("SELECT alert_ids FROM tickets").fetchall()
        assert len(rows) == 1
        assert sorted(rows[0][0]) == [ALERTS["first"]["id"], ALERTS["second"]["id"]]


def test_an_alert_cannot_belong_to_two_tickets_and_counts_follow_the_origin(
    conn: psycopg.Connection,
) -> None:
    ids = [f"alt_01a19f93-1150-7000-8000-{950 + n:012d}" for n in range(11)]
    insert_ticket(
        conn,
        ticket_id="tkt_01a19f93-1150-7000-8000-000000000951",
        origin="scenario",
        alert_ids=ids[:2],
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        insert_ticket(
            conn,
            ticket_id="tkt_01a19f93-1150-7000-8000-000000000952",
            origin="l1",
            alert_ids=[ids[1]],
        )
    insert_ticket(
        conn,
        ticket_id="tkt_01a19f93-1150-7000-8000-000000000955",
        origin="auto",
        alert_ids=[ids[5]],
    )
    # 다른 Ticket의 alert를 붙이는 것도 막는다
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(
            "UPDATE tickets SET alert_ids = alert_ids || %s::text WHERE id = %s",
            (ids[5], "tkt_01a19f93-1150-7000-8000-000000000951"),
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_ticket(
            conn,
            ticket_id="tkt_01a19f93-1150-7000-8000-000000000953",
            origin="scenario",
            alert_ids=ids[:11],
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_ticket(
            conn,
            ticket_id="tkt_01a19f93-1150-7000-8000-000000000954",
            origin="auto",
            alert_ids=ids[2:4],
        )
    conn.execute("DELETE FROM tickets")
    assert conn.execute("SELECT count(*) FROM ticket_alerts").fetchone() == (0,)


def _l1_ticket(alert_id: str) -> dict[str, Any]:
    alert = {"id": alert_id, "title": "fixture", "severity": 3, "time": NOW_MS, "entities": []}
    return _make_ticket(alert, "l1", NOW_MS)


def test_insert_conflict_returns_the_ticket_that_already_owns_the_alert(
    conn: psycopg.Connection,
) -> None:
    """트리거가 낸 ticket_alerts_pkey 위반을 기존 Ticket 재사용으로 바꾼다(0104 인덱스 대신)."""
    alert_id = "alt_01a19f93-1150-7000-8000-000000000971"
    owner = "tkt_01a19f93-1150-7000-8000-000000000971"
    insert_ticket(conn, ticket_id=owner, origin="auto", alert_ids=[alert_id])
    duplicate = _l1_ticket(alert_id)

    with conn.transaction():
        existing = _insert_ticket(conn, duplicate)

    assert existing is not None and existing["id"] == owner
    assert conn.execute("SELECT id FROM tickets").fetchall() == [(owner,)]
    assert conn.execute(
        "SELECT count(*) FROM l2_ticket_index_jobs WHERE ticket_id = %s", (duplicate["id"],)
    ).fetchone() == (0,)


def test_concurrent_insert_of_the_same_alert_reuses_the_committed_ticket(
    migrated_database: HiddenUrl,
) -> None:
    """먼저 넣은 쪽이 커밋할 때까지 기다린 뒤 PK 위반을 받고, 그 Ticket을 돌려받는다."""
    alert_id = "alt_01a19f93-1150-7000-8000-000000000972"
    first, second = _l1_ticket(alert_id), _l1_ticket(alert_id)

    def insert_second() -> Any:
        with psycopg.connect(migrated_database, autocommit=True) as two:
            with two.transaction():
                return _insert_ticket(two, second)

    # 스레드를 기다리기(pool 종료) 전에 첫 트랜잭션을 커밋해야 서로 막히지 않는다
    with (
        ThreadPoolExecutor(max_workers=1) as pool,
        psycopg.connect(migrated_database, autocommit=True) as one,
        psycopg.connect(migrated_database, autocommit=True) as watch,
    ):
        with one.transaction():
            assert _insert_ticket(one, first) is None
            pending = pool.submit(insert_second)
            for _ in range(200):  # 두 번째 INSERT가 PK 잠금을 기다리기 시작할 때까지
                waiting = watch.execute(
                    "SELECT count(*) FROM pg_stat_activity"
                    " WHERE datname = current_database() AND wait_event_type = 'Lock'"
                ).fetchone()
                if waiting == (1,):
                    break
                time.sleep(0.05)
            else:
                pytest.fail("두 번째 INSERT가 잠금을 기다리지 않았다")
        existing = pending.result(timeout=20)

    assert existing is not None and existing["id"] == first["id"]
    with psycopg.connect(migrated_database) as verify:
        assert verify.execute("SELECT id FROM tickets").fetchall() == [(first["id"],)]


def test_removed_or_deleted_alerts_free_their_ticket_alerts_rows(
    conn: psycopg.Connection,
) -> None:
    a, b = (f"alt_01a19f93-1150-7000-8000-{n:012d}" for n in (981, 982))
    grouped = "tkt_01a19f93-1150-7000-8000-000000000981"
    insert_ticket(conn, ticket_id=grouped, origin="scenario", alert_ids=[a, b])

    conn.execute("UPDATE tickets SET alert_ids = %s WHERE id = %s", ([a], grouped))
    assert conn.execute("SELECT alert_id FROM ticket_alerts").fetchall() == [(a,)]
    insert_ticket(
        conn, ticket_id="tkt_01a19f93-1150-7000-8000-000000000982", origin="auto", alert_ids=[b]
    )

    conn.execute("DELETE FROM tickets WHERE id = %s", (grouped,))
    assert conn.execute("SELECT alert_id FROM ticket_alerts").fetchall() == [(b,)]
    insert_ticket(
        conn, ticket_id="tkt_01a19f93-1150-7000-8000-000000000983", origin="l1", alert_ids=[a]
    )
