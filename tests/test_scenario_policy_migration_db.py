"""마이그레이션 0111: 시나리오 정책과 ticket_alerts(#415, D-091)."""

import shutil
from pathlib import Path

import psycopg
import pytest
from conftest import HiddenUrl
from test_ticketing_db import insert_ticket

from soc.db.migrate import MIGRATIONS_DIR, migrate
from soc.ticketing import Scenario, TicketingPolicy, read_active_policy

pytestmark = pytest.mark.db

MIGRATION = MIGRATIONS_DIR / "0111_scenario_grouping.sql"


@pytest.fixture
def legacy_database(temp_database: HiddenUrl, tmp_path: Path) -> HiddenUrl:
    """0111만 빼고 적용한 DB."""
    legacy_dir = tmp_path / "legacy_migrations"
    legacy_dir.mkdir()
    for migration in MIGRATIONS_DIR.glob("*.sql"):
        if migration.name != MIGRATION.name:
            shutil.copyfile(migration, legacy_dir / migration.name)
    migrate(temp_database, legacy_dir)
    return temp_database


def test_each_old_rule_id_becomes_one_scenario(legacy_database: HiddenUrl) -> None:
    with psycopg.connect(legacy_database, autocommit=True) as legacy:
        legacy.execute(
            "INSERT INTO ticketing_policy (id, mode, scenario_rule_ids) VALUES (1, %s, %s)",
            ("scenario", ["rule-b", "rule-a", "rule-b"]),
        )

    assert migrate(legacy_database) == [MIGRATION.name]

    with psycopg.connect(legacy_database) as conn:
        assert read_active_policy(conn) == TicketingPolicy(
            "scenario",
            (
                Scenario("rule-b", ("rule-b",), 15, "src_ip"),
                Scenario("rule-a", ("rule-a",), 15, "src_ip"),
            ),
        )
        columns = conn.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'ticketing_policy' ORDER BY column_name"
        ).fetchall()
        assert columns == [("id",), ("mode",), ("scenarios",)]


def test_empty_rule_list_migrates(legacy_database: HiddenUrl) -> None:
    with psycopg.connect(legacy_database, autocommit=True) as legacy:
        legacy.execute(
            "INSERT INTO ticketing_policy (id, mode, scenario_rule_ids) VALUES (1, 'default', '{}')"
        )

    migrate(legacy_database)

    with psycopg.connect(legacy_database) as conn:
        assert read_active_policy(conn) == TicketingPolicy("default", ())


def test_existing_w04_tickets_fill_ticket_alerts_and_l3_tickets_do_not(
    legacy_database: HiddenUrl,
) -> None:
    alert = "alt_01a19f93-1150-7000-8000-000000000801"
    with psycopg.connect(legacy_database, autocommit=True) as legacy:
        insert_ticket(
            legacy,
            ticket_id="tkt_01a19f93-1150-7000-8000-000000000801",
            origin="l1",
            alert_ids=[alert],
        )

    migrate(legacy_database)

    with psycopg.connect(legacy_database) as conn:
        assert conn.execute("SELECT alert_id, ticket_id FROM ticket_alerts").fetchall() == [
            (alert, "tkt_01a19f93-1150-7000-8000-000000000801")
        ]


def test_ticket_constraints_are_pinned(legacy_database: HiddenUrl) -> None:
    """0104의 단일 alert CHECK와 유일 인덱스가 origin별 CHECK와 ticket_alerts로 바뀐다."""
    migrate(legacy_database)

    with psycopg.connect(legacy_database) as conn:
        checks = conn.execute(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conname IN"
            " ('ticketing_policy_scenarios_check', 'tickets_origin_alert_count_check',"
            " 'tickets_auto_scenario_l1_single_alert_check') ORDER BY conname"
        ).fetchall()
        indexes = conn.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'tickets'"
            " AND indexname = 'tickets_auto_scenario_l1_alert_uidx'"
        ).fetchall()

    assert checks == [
        (
            "ticketing_policy_scenarios_check",
            "CHECK ((jsonb_typeof(scenarios) = 'array'::text))",
        ),
        (
            "tickets_origin_alert_count_check",
            "CHECK (((origin = 'l3'::text) OR (cardinality(alert_ids) = 1)"
            " OR ((origin = 'scenario'::text) AND ((cardinality(alert_ids) >= 1)"
            " AND (cardinality(alert_ids) <= 10)))))",
        ),
    ]
    assert indexes == []
