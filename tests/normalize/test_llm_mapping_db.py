"""저장한 LLM 매핑의 저장·재사용·자동 폐기·다시 쓰기를 임시 DB에서 확인한다(db, #424).

원본은 tests/fixtures/normalize/llm_events.json의 손으로 만든 샘플이다.
"""

import dataclasses
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from conftest import HiddenUrl
from psycopg.types.json import Jsonb

from soc.contracts import to_datetime
from soc.db.migrate import migrate
from soc.ids import new_id, siem_ref_key
from soc.normalize.config import Settings
from soc.normalize.llm_mapping import signature
from soc.normalize.reprocess import reprocess, reprocess_event
from soc.normalize.run import run

pytestmark = pytest.mark.db

DATA = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "normalize" / "llm_events.json").read_text(
        encoding="utf-8"
    )
)
HITS, MAPPINGS = DATA["hits"], DATA["mappings"]
SETTINGS = Settings(
    batch_size=200, lease_seconds=600, connect_timeout_seconds=5, asset_statement_timeout_ms=5000
)


@pytest.fixture
def conn(temp_database: HiddenUrl) -> Iterator[psycopg.Connection]:
    migrate(temp_database)
    with psycopg.connect(temp_database, autocommit=True) as connection:
        yield connection


def add_raw(conn: psycopg.Connection, name: str) -> str:
    original = HITS[name]
    raw_id = new_id("raw")
    conn.execute(
        "INSERT INTO raw_records (id, kind, siem_profile, siem_ref, fetched_at, original_text)"
        " VALUES (%s, 'event', 'elk-test', %s, %s, %s)",
        (
            raw_id,
            siem_ref_key(f"{original['_index']}/{original['_id']}-{raw_id}"),
            to_datetime(1793754000000),
            json.dumps(original, ensure_ascii=True),
        ),
    )
    return raw_id


def add_mapping(
    conn: psycopg.Connection, mapping: str, hit: str, rule: str = "unknown", variant: str = ""
) -> int:
    sig = signature(HITS[hit], rule)
    assert sig is not None
    value = MAPPINGS[mapping]
    return conn.execute(
        "INSERT INTO event_llm_mappings (signature, variant, class_uid, mapping)"
        " VALUES (%s, %s, %s, %s) RETURNING id",
        (sig.base, variant, value["class_uid"], Jsonb(value)),
    ).fetchone()[0]


def bad_mapping(conn: psycopg.Connection, hit: str) -> int:
    """검증을 통과하지 못하는 매핑. 포트 칸에 IP 문자열을 옮긴다."""
    sig = signature(HITS[hit], "unknown")
    assert sig is not None
    value = json.loads(json.dumps(MAPPINGS["flow_4001"]))
    value["entries"].append({"target": "src_endpoint.port", "from": ["source.ip"]})
    return conn.execute(
        "INSERT INTO event_llm_mappings (signature, variant, class_uid, mapping)"
        " VALUES (%s, '', 4001, %s) RETURNING id",
        (sig.base, Jsonb(value)),
    ).fetchone()[0]


def status(conn: psycopg.Connection, raw_id: str) -> tuple[Any, ...]:
    return conn.execute(
        "SELECT status, outcome, error_code, source, mapping_id FROM normalize_status"
        " WHERE raw_id = %s",
        (raw_id,),
    ).fetchone()


def event(conn: psycopg.Connection, raw_id: str) -> tuple[Any, ...]:
    return conn.execute("SELECT id, ocsf_class FROM events WHERE raw_id = %s", (raw_id,)).fetchone()


def mapping_row(conn: psycopg.Connection, mapping_id: int) -> tuple[Any, ...]:
    return conn.execute(
        "SELECT status, uses, consecutive_failures, retired_reason FROM event_llm_mappings"
        " WHERE id = %s",
        (mapping_id,),
    ).fetchone()


# --- 표 ---


def test_only_one_active_mapping_per_signature_and_variant(conn: psycopg.Connection) -> None:
    first = add_mapping(conn, "flow_4001", "suricata_flow")
    with pytest.raises(psycopg.errors.UniqueViolation):
        add_mapping(conn, "flow_4001", "suricata_flow")
    add_mapping(conn, "flow_4001", "suricata_flow", variant="abc")  # 다른 변종은 따로다
    conn.execute(
        "UPDATE event_llm_mappings SET status = 'retired', retired_at = now(),"
        " retired_reason = 'manual' WHERE id = %s",
        (first,),
    )
    add_mapping(conn, "flow_4001", "suricata_flow")  # 폐기한 뒤에는 새 활성 매핑이 하나 더 들어간다


@pytest.mark.parametrize(
    "assignment",
    [
        "status = 'retired'",  # 폐기 시각·사유 없이
        "retired_reason = 'manual'",  # 활성인데 사유만
        "status = 'bad'",
        "uses = -1",
    ],
)
def test_mapping_row_checks(conn: psycopg.Connection, assignment: str) -> None:
    mapping_id = add_mapping(conn, "flow_4001", "suricata_flow")
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            f"UPDATE event_llm_mappings SET {assignment} WHERE id = %s",  # noqa: S608
            (mapping_id,),
        )


# --- 정규화 실행이 저장한 매핑을 쓴다 ---


def test_run_serves_documents_of_a_known_source_from_the_stored_mapping(
    conn: psycopg.Connection,
) -> None:
    mapping_id = add_mapping(conn, "flow_4001", "suricata_flow")
    first, second = add_raw(conn, "suricata_flow"), add_raw(conn, "suricata_flow_second")
    dns = add_raw(conn, "suricata_dns")

    result = run(SETTINGS, conn, "owner-1")

    assert (result.claimed, result.succeeded, result.failed) == (3, 3, 0)
    for raw_id in (first, second):
        assert status(conn, raw_id) == ("succeeded", "ok", None, "llm", mapping_id)
        assert event(conn, raw_id)[1] == 4001
    assert status(conn, dns)[:4] == (
        "succeeded",
        "fallback",
        "unsupported_event_mapping",
        "unknown",
    )
    assert event(conn, dns)[1] == 0 and status(conn, dns)[4] is None
    assert mapping_row(conn, mapping_id) == ("active", 2, 0, None)


def test_a_mapping_that_keeps_failing_is_retired_and_the_documents_stay_base_events(
    conn: psycopg.Connection,
) -> None:
    mapping_id = bad_mapping(conn, "suricata_flow")
    raws = [add_raw(conn, "suricata_flow"), add_raw(conn, "suricata_flow_second")]
    settings = dataclasses.replace(SETTINGS, retire_after_failures=2, batch_size=1)

    run(settings, conn, "owner-1")
    assert mapping_row(conn, mapping_id)[:3] == ("active", 1, 1)  # uses는 성공·실패 모두 센다
    run(settings, conn, "owner-1")

    assert mapping_row(conn, mapping_id) == ("retired", 2, 2, "auto_failures")
    for raw_id in raws:
        assert status(conn, raw_id)[:3] == ("succeeded", "fallback", "unsupported_event_mapping")
        assert event(conn, raw_id)[1] == 0


def test_a_successful_use_resets_the_failure_count(conn: psycopg.Connection) -> None:
    mapping_id = add_mapping(conn, "flow_4001", "suricata_flow")
    conn.execute(
        "UPDATE event_llm_mappings SET consecutive_failures = 3 WHERE id = %s", (mapping_id,)
    )
    add_raw(conn, "suricata_flow")

    run(SETTINGS, conn, "owner-1")

    assert mapping_row(conn, mapping_id) == ("active", 1, 0, None)


# --- 같은 evt_를 다시 쓴다 ---


def test_a_base_event_is_rewritten_in_place_when_a_mapping_appears(
    conn: psycopg.Connection,
) -> None:
    raw_id = add_raw(conn, "suricata_flow")
    run(SETTINGS, conn, "owner-1")
    before = event(conn, raw_id)
    assert before[1] == 0
    mapping_id = add_mapping(conn, "flow_4001", "suricata_flow")

    changed = reprocess_event(SETTINGS, conn, raw_id)

    assert changed.changed == 1
    after = event(conn, raw_id)
    assert after == (before[0], 4001)  # 같은 evt_
    assert status(conn, raw_id) == ("succeeded", "ok", None, "llm", mapping_id)
    assert conn.execute("SELECT count(*) FROM events").fetchone() == (1,)
    assert reprocess_event(SETTINGS, conn, raw_id).unchanged == 1


def test_an_issued_event_is_never_rewritten(conn: psycopg.Connection) -> None:
    raw_id = add_raw(conn, "suricata_flow")
    run(SETTINGS, conn, "owner-1")
    conn.execute(
        "UPDATE normalize_status SET source = 'issued', outcome = NULL WHERE raw_id = %s", (raw_id,)
    )
    add_mapping(conn, "flow_4001", "suricata_flow")

    reprocess_event(SETTINGS, conn, raw_id)

    assert event(conn, raw_id)[1] == 0 and status(conn, raw_id)[3] == "issued"


def test_reprocess_does_not_turn_an_llm_event_back_into_a_base_event(
    conn: psycopg.Connection,
) -> None:
    mapping_id = add_mapping(conn, "flow_4001", "suricata_flow")
    raw_id = add_raw(conn, "suricata_flow")
    run(SETTINGS, conn, "owner-1")
    conn.execute(
        "UPDATE event_llm_mappings SET status = 'retired', retired_at = now(),"
        " retired_reason = 'manual' WHERE id = %s",
        (mapping_id,),
    )

    result = reprocess(SETTINGS, conn, kind="event")

    assert result.skipped == {"worse": 1}
    assert event(conn, raw_id)[1] == 4001
    assert status(conn, raw_id)[3:] == ("llm", mapping_id)
