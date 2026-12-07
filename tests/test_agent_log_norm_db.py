"""0009·0113을 늦게 적용해도 되는지, agent_logs가 norm·raw를 받는지(db, #424)."""

import shutil
from pathlib import Path

import psycopg
import pytest

from soc.db.migrate import MIGRATIONS_DIR, migrate
from soc.ids import new_id

pytestmark = pytest.mark.db

LATE = ("0009_agent_log_norm.sql", "0113_event_llm_normalize.sql")
INSERT = (
    "INSERT INTO agent_logs (id, run_id, stage, subject_type, subject_id, seq, kind, name, input,"
    " outcome, started_at, duration_ms, details)"
    " VALUES (%s, %s, %s, %s, 'x', 1, 'model', 'm', '{}', 'ok', now(), 1, '{}')"
)


@pytest.fixture
def late_applied(temp_database: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> str:
    early = tmp_path / "early"
    early.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        if path.name not in LATE:
            shutil.copyfile(path, early / path.name)
    migrate(temp_database, early)  # 0313·0112까지만 있는 DB
    with psycopg.connect(temp_database, autocommit=True) as conn:
        conn.execute(INSERT, (new_id("agl"), new_id("run"), "l3", "hunt"))  # 옛 행
    capsys.readouterr()
    applied = migrate(temp_database)
    warning = capsys.readouterr().err
    assert applied == list(LATE)
    assert "0009" in warning  # 더 큰 번호 뒤에 적용한다는 경고가 정상이다
    return temp_database


def test_the_late_migrations_apply_and_old_rows_survive(late_applied: str) -> None:
    with psycopg.connect(late_applied) as conn:
        assert conn.execute("SELECT count(*) FROM agent_logs").fetchone() == (1,)
        names = {
            r[0]
            for r in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
            )
        }
        assert {"event_llm_mappings", "event_llm_status", "event_llm_signatures"} <= names
        assert conn.execute(
            "SELECT count(*) FROM information_schema.columns"
            " WHERE table_name = 'normalize_status' AND column_name = 'mapping_id'"
        ).fetchone() == (1,)


def test_agent_logs_takes_norm_and_raw_and_nothing_else_new(late_applied: str) -> None:
    with psycopg.connect(late_applied, autocommit=True) as conn:
        conn.execute(INSERT, (new_id("agl"), new_id("run"), "norm", "raw"))
        for stage, subject in (("l4", "raw"), ("norm", "event"), ("normalize", "raw")):
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(INSERT, (new_id("agl"), new_id("run"), stage, subject))


def test_a_fresh_database_gets_the_same_result(temp_database: str) -> None:
    migrate(temp_database)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        conn.execute(INSERT, (new_id("agl"), new_id("run"), "norm", "raw"))
        assert conn.execute("SELECT count(*) FROM agent_logs WHERE stage = 'norm'").fetchone() == (
            1,
        )
