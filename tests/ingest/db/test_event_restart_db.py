"""이벤트 수집을 다시 켜는 마이그레이션 0112를 실제 PostgreSQL로 확인한다(db 마커, #423)."""

import shutil
from pathlib import Path

import psycopg
import pytest
from conftest import HiddenUrl
from fake_elk import FakeElk, make_settings
from psycopg.types.json import Jsonb

from soc.contracts import to_datetime
from soc.db.migrate import MIGRATIONS_DIR, migrate
from soc.ingest.config import Source
from soc.ingest.run import run

pytestmark = pytest.mark.db

NAME = "0112_event_ingest_restart.sql"
NOW = 1_793_800_000_000
DAY_MS = 86_400_000
OLD = NOW - 30 * DAY_MS
EVENTS = Source(kind="event", key="logs-nginx.access-*", time_field="@timestamp")


def add_checkpoint(conn: psycopg.Connection, kind: str, key: str) -> None:
    conn.execute(
        "INSERT INTO ingest_checkpoints (siem_profile, source_kind, source_key, cursor,"
        " updated_at) VALUES ('elk-test', %s, %s, %s, %s)",
        (kind, key, Jsonb({"time_ms": OLD}), to_datetime(OLD)),
    )


def test_a_database_already_at_0313_applies_0112_late_and_restarts_event_ingest(
    temp_database: HiddenUrl, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    older = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, older, ignore=shutil.ignore_patterns(NAME))
    migrate(temp_database, older)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        add_checkpoint(conn, "event", EVENTS.key)
        add_checkpoint(conn, "alert", ".alerts-security.alerts-default")
    capsys.readouterr()

    applied = migrate(temp_database)

    warning = capsys.readouterr().err
    assert applied == [NAME]
    assert "0112번" in warning and "작지만 적용한다" in warning
    with psycopg.connect(temp_database, autocommit=True) as conn:
        kept = conn.execute("SELECT source_kind FROM ingest_checkpoints").fetchall()
        assert kept == [("alert",)]
        assert conn.execute(
            "SELECT count(*) FROM pg_indexes WHERE indexname = 'raw_records_siem_ref_idx'"
        ).fetchone() == (1,)
        fake = FakeElk({EVENTS.key: ["elk_empty.json"]})
        with fake.client() as client:
            (result,) = run(make_settings(EVENTS), conn, client, now_ms=NOW)
    assert (result.failure, result.start_ms) == (None, NOW - DAY_MS)


def test_an_empty_database_applies_every_migration_in_order(
    temp_database: HiddenUrl, capsys: pytest.CaptureFixture[str]
) -> None:
    applied = migrate(temp_database)

    assert NAME in applied and applied == sorted(applied)
    assert "작지만 적용한다" not in capsys.readouterr().err
