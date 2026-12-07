"""이벤트의 저장, 알럿 우선 처리, 재처리, #424 대상 선택을 임시 DB에서 확인한다(db, #423).

원본은 tests/fixtures/normalize/event_samples.json과 alert_skeleton.json의 손으로 만든 샘플이다.
"""

import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from conftest import HiddenUrl

from soc.contracts import to_datetime
from soc.db.migrate import migrate
from soc.evidence.issue import issue
from soc.ids import new_id, siem_ref_key
from soc.normalize.config import Settings
from soc.normalize.reprocess import reprocess
from soc.normalize.run import run, run_failed

pytestmark = pytest.mark.db

ROOT = Path(__file__).parent.parent / "fixtures" / "normalize"
CASES = {
    case["case"]: case
    for case in json.loads((ROOT / "event_samples.json").read_text(encoding="utf-8"))
}
ALERT = json.loads((ROOT / "alert_skeleton.json").read_text(encoding="utf-8"))[0]
NOW = 1793754000000
SETTINGS = Settings(
    batch_size=200, lease_seconds=600, connect_timeout_seconds=5, asset_statement_timeout_ms=5000
)
# 계획 docs/plans/423-event-normalize-restore.md "후속"이 #424에 넘기는 SQL
LLM_TARGETS = """
SELECT r.id FROM raw_records r JOIN normalize_status s ON s.raw_id = r.id
 WHERE r.kind = 'event'
   AND (s.status = 'failed'
        OR (s.outcome = 'fallback'
            AND s.error_code IN ('unsupported_event_mapping', 'class_validation_failed')))
"""


@pytest.fixture
def conn(temp_database: HiddenUrl) -> Iterator[psycopg.Connection]:
    migrate(temp_database)
    with psycopg.connect(temp_database, autocommit=True) as connection:
        yield connection


def add_raw(conn: psycopg.Connection, original: dict[str, Any], kind: str = "event") -> str:
    raw_id = new_id("raw")
    conn.execute(
        "INSERT INTO raw_records (id, kind, siem_profile, siem_ref, fetched_at, original_text)"
        " VALUES (%s, %s, 'elk-test', %s, %s, %s)",
        (
            raw_id,
            kind,
            siem_ref_key(f"{original['_index']}/{original['_id']}-{raw_id}"),
            to_datetime(NOW),
            json.dumps(original, ensure_ascii=True),
        ),
    )
    return raw_id


def add_cases(conn: psycopg.Connection, *names: str) -> dict[str, str]:
    return {name: add_raw(conn, CASES[name]["original"]) for name in names}


def count(conn: psycopg.Connection, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608


def status(conn: psycopg.Connection, raw_id: str) -> tuple[Any, ...]:
    return conn.execute(
        "SELECT status, result_kind, outcome, error_code, source FROM normalize_status"
        " WHERE raw_id = %s",
        (raw_id,),
    ).fetchone()


def event_of(conn: psycopg.Connection, raw_id: str) -> tuple[Any, ...]:
    return conn.execute(
        "SELECT id, ocsf_class, ocsf, entities FROM events WHERE raw_id = %s", (raw_id,)
    ).fetchone()


def owner() -> str:
    return uuid.uuid4().hex


def test_run_stores_every_sample_by_class_and_never_makes_an_alert(
    conn: psycopg.Connection,
) -> None:
    ids = add_cases(conn, *CASES)
    stored = {n: c["expect"] for n, c in CASES.items() if "error" not in c["expect"]}

    result = run(SETTINGS, conn, owner())

    assert (result.succeeded, result.failed) == (len(stored), len(CASES) - len(stored))
    assert result.failures == {"validation_failed": len(CASES) - len(stored)}
    assert count(conn, "alerts") == 0
    assert count(conn, "events") == len(stored)
    for name, case in CASES.items():
        expect = case["expect"]
        if "error" in expect:
            assert status(conn, ids[name])[:2] == ("failed", None), name
            continue
        assert status(conn, ids[name]) == (
            "succeeded",
            "event",
            expect["outcome"],
            expect["error_code"],
            expect["source"],
        ), name
        assert event_of(conn, ids[name])[1] == expect["class_uid"], name


def test_a_new_alert_is_picked_before_events_that_have_no_status_row_yet(
    conn: psycopg.Connection,
) -> None:
    """상태 행 생성 순서: 앞선 이벤트가 배치보다 많아도 새 알럿이 첫 배치에 든다."""
    events = [add_raw(conn, CASES["filebeat_suricata"]["original"]) for _ in range(5)]
    alert = add_raw(conn, ALERT["original"], "alert")

    run(Settings(2, 600, 5, 5000), conn, owner())

    assert status(conn, alert)[:2] == ("succeeded", "alert")
    done = [raw for raw in events if status(conn, raw) and status(conn, raw)[0] == "succeeded"]
    assert len(done) == 1  # 배치의 나머지 한 칸은 가장 오래된 이벤트다


def test_a_new_alert_is_leased_before_older_pending_events(conn: psycopg.Connection) -> None:
    """임대 순서: 이벤트가 이미 pending으로 쌓여 있어도 알럿을 먼저 집는다."""
    events = [add_raw(conn, CASES["filebeat_suricata"]["original"]) for _ in range(5)]
    for raw in events:
        conn.execute("INSERT INTO normalize_status (raw_id) VALUES (%s)", (raw,))
    alert = add_raw(conn, ALERT["original"], "alert")

    run(Settings(1, 600, 5, 5000), conn, owner())

    assert status(conn, alert)[:2] == ("succeeded", "alert")
    assert {status(conn, raw)[0] for raw in events} == {"pending"}


def test_retry_picks_a_failed_alert_before_failed_events(conn: psycopg.Connection) -> None:
    event = add_raw(conn, CASES["nginx_unreadable_timestamp"]["original"])
    alert = add_raw(conn, ALERT["original"], "alert")
    for raw in (event, alert):
        conn.execute(
            "INSERT INTO normalize_status (raw_id, status, error_code) VALUES (%s, 'failed', 'x')",
            (raw,),
        )

    run_failed(Settings(1, 600, 5, 5000), conn, owner())

    assert status(conn, alert)[0] == "succeeded"
    assert status(conn, event)[0] == "failed"


def issue_document(conn: psycopg.Connection, original: dict[str, Any]) -> str:
    ref = siem_ref_key(f"{original['_index']}/{original['_id']}")
    issued = issue(
        conn,
        {ref: (original["_index"], original["_id"])},
        siem_config={},
        siem_profile="elk-evidence",
        now_ms=NOW,
        fetch=lambda *args: original,
    )
    return issued.evidence_ids[ref]


def test_the_llm_target_query_picks_fallbacks_and_failed_events_only(
    conn: psycopg.Connection,
) -> None:
    ids = add_cases(
        conn,
        "cloudtrail_index",
        "filebeat_suricata",
        "cloudtrail_without_user_name",
        "nginx_unreadable_timestamp",
    )
    add_raw(conn, {"_index": "hand", "_id": "broken-alert", "_source": {}}, "alert")
    issue_document(conn, CASES["azure_index"]["original"])
    run(SETTINGS, conn, owner())

    picked = {row[0] for row in conn.execute(LLM_TARGETS).fetchall()}

    assert picked == {
        ids["filebeat_suricata"],
        ids["cloudtrail_without_user_name"],
        ids["nginx_unreadable_timestamp"],
    }


def test_event_reprocess_skips_issued_evidence(conn: psycopg.Connection) -> None:
    event_id = issue_document(conn, CASES["cloudtrail_index"]["original"])
    before = conn.execute("SELECT * FROM events WHERE id = %s", (event_id,)).fetchone()

    result = reprocess(SETTINGS, conn, kind="event")

    assert (result.read, result.changed) == (0, 0)
    assert conn.execute("SELECT * FROM events WHERE id = %s", (event_id,)).fetchone() == before
    assert conn.execute(
        "SELECT source FROM normalize_status WHERE result_id = %s", (event_id,)
    ).fetchone() == ("issued",)


def replace_original(conn: psycopg.Connection, raw_id: str, original: dict[str, Any]) -> None:
    """룰이 바뀐 것을 흉내 내려고 저장한 원본을 바꾼다(실제 코드는 원본을 바꾸지 않는다)."""
    conn.execute(
        "UPDATE raw_records SET original_text = %s WHERE id = %s",
        (json.dumps(original, ensure_ascii=True), raw_id),
    )


@pytest.mark.parametrize(
    ("good", "bad"),
    [
        ("cloudtrail_index", "cloudtrail_without_user_name"),
        ("filebeat_nginx_access", "nginx_without_request_or_response"),
    ],
)
def test_event_reprocess_does_not_lower_a_class_to_a_base_event(
    conn: psycopg.Connection, good: str, bad: str
) -> None:
    raw_id = add_cases(conn, good)[good]
    run(SETTINGS, conn, owner())
    before = (event_of(conn, raw_id), status(conn, raw_id))
    replace_original(conn, raw_id, CASES[bad]["original"])

    result = reprocess(SETTINGS, conn, kind="event")

    assert result.skipped == {"worse": 1}
    assert (event_of(conn, raw_id), status(conn, raw_id)) == before


def test_event_reprocess_records_a_rule_failure_on_an_existing_base_event(
    conn: psycopg.Connection,
) -> None:
    raw_id = add_cases(conn, "filebeat_suricata")["filebeat_suricata"]
    run(SETTINGS, conn, owner())
    event_id = event_of(conn, raw_id)[0]
    replace_original(conn, raw_id, CASES["cloudtrail_without_user_name"]["original"])

    reprocess(SETTINGS, conn, kind="event")

    assert event_of(conn, raw_id)[:2] == (event_id, 0)
    assert status(conn, raw_id)[2:] == ("fallback", "class_validation_failed", "class_6003")
