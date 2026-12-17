"""#468 PostgreSQL 동시 실행·Case 원본·역할 권한 회귀."""

import copy
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_l3_hunt_db import (
    ALT_1,
    CAS_1,
    CAS_2,
    EVT_1,
    NOW,
    NOW_MS,
    FakeRun,
    add_hunt,
    cite_cases,
    hypotheses_output,
    ok,
    settings,
    tickets_of,
    verification,
    verifier,
)
from test_l3_hunt_db import conn as conn
from test_l3_hunt_db import db as db

from soc.contracts import validate_contract
from soc.ids import new_id
from soc.l3.hunt import store
from soc.l3.hunt.hypothesize import hypothesize

pytestmark = pytest.mark.db


def output():
    return {"hypotheses": [copy.deepcopy(hypotheses_output()["hypotheses"][0])]}


def test_invalid_then_repeat_then_limit(conn):
    old = hypothesize(conn, settings(), run=FakeRun(ok(output())), now=NOW)
    assert len(old.saved) == 1
    valid = hypotheses_output()["hypotheses"][2]
    candidates = [hypotheses_output()["hypotheses"][1], output()["hypotheses"][0], valid, valid]
    made = hypothesize(conn, settings(), run=FakeRun(ok({"hypotheses": candidates})), now=NOW)
    assert (len(made.saved), made.unknown_technique, made.repeated, made.over_limit) == (1, 1, 1, 1)


def test_failed_and_old_are_excluded_and_same_run_candidates_not_compared(conn):
    made = hypothesize(
        conn,
        settings(max_hypotheses=2),
        run=FakeRun(ok({"hypotheses": output()["hypotheses"] * 2})),
        now=NOW,
    )
    assert len(made.saved) == 2
    conn.execute("UPDATE hunts SET status = 'failed'")
    made2 = hypothesize(conn, settings(), run=FakeRun(ok(output())), now=NOW)
    assert len(made2.saved) == 1
    made3 = hypothesize(conn, settings(), run=FakeRun(ok(output())), now=NOW + timedelta(days=8))
    assert made3.repeated == 0


def test_concurrent_generators_recheck_after_lock(db):
    barrier = threading.Barrier(2)

    def generate():
        def run(task):
            barrier.wait(timeout=15)
            return ok(output())

        with psycopg.connect(db, autocommit=True) as connection:
            return hypothesize(connection, settings(), run=run, now=NOW)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: generate(), range(2)))
    assert sorted(len(r.saved) for r in results) == [0, 1]
    assert sorted(r.repeated for r in results) == [0, 1]


def test_case_window_filters_before_limit_and_includes_boundary(conn):
    conn.execute(
        "UPDATE cases SET confirmed_at = %s WHERE id = %s", (NOW - timedelta(days=7), CAS_1)
    )
    conn.execute(
        "UPDATE cases SET confirmed_at = %s WHERE id = %s",
        (NOW - timedelta(days=7, microseconds=1), CAS_2),
    )
    assert [c["id"] for c in store.recent_cases(conn, since=NOW - timedelta(days=7), limit=1)] == [
        CAS_1
    ]


def artifact(conn, case_id, evidence, round=1):
    conn.execute(
        "INSERT INTO incident_artifacts (id, incident_id, analysis_round, verdict, summary,"
        " assessed_severity, timeline, techniques, impact, cause, further_risk,"
        " evidence_ids, created_at)"
        " SELECT %s, incident_id, %s, 'succeeded', 'synthetic', 1, '[]', '[]', '', '', '',"
        " %s, %s FROM cases WHERE id = %s",
        (new_id("art"), round, evidence, NOW, case_id),
    )


@pytest.mark.parametrize("extra, status", [(False, "inconclusive"), (True, "confirmed")])
def test_latest_artifact_union_controls_ticket_and_keeps_contract(db, conn, extra, status):
    artifact(conn, CAS_1, [], round=1)
    artifact(conn, CAS_1, [ALT_1], round=2)
    artifact(conn, CAS_2, [EVT_1])
    hunt_id = add_hunt(conn)
    cite_cases(conn, hunt_id, [CAS_1, CAS_2])
    evidence = [ALT_1, EVT_1]
    if extra:
        # ID가 다른 근거는 같은 활동처럼 보여도 포함으로 보지 않는다.
        evidence.append("evt_01a19f93-1150-7000-8000-0000000000ff")
    verifier(db, FakeRun(ok(verification("confirmed", 0.9, evidence)))).handle(hunt_id)
    hunt = store.read_hunt(conn, hunt_id)
    validate_contract("hunt", hunt)
    from soc.api.models import Hunt

    assert Hunt.model_validate(hunt).model_dump(mode="json")["details"] == hunt["details"]
    assert hunt["status"] == status
    assert hunt["details"]["case_coverage"]["status"] == ("partial" if extra else "covered")
    assert len(tickets_of(conn, hunt_id)) == int(extra)
    if not extra:
        assert hunt["details"]["downgraded"]["rules"] == ["covered_by_case"]


def test_missing_original_keeps_verdict_and_records_unavailable(db, conn):
    artifact(conn, CAS_1, [ALT_1])
    hunt_id = add_hunt(conn)
    cite_cases(conn, hunt_id, [CAS_1, CAS_2])
    verifier(db, FakeRun(ok(verification("confirmed", 0.9, [ALT_1])))).handle(hunt_id)
    hunt = store.read_hunt(conn, hunt_id)
    assert hunt["status"] == "confirmed"
    assert hunt["details"]["case_coverage"]["missing_case_ids"] == [CAS_2]


def test_minimum_reader_columns_can_read_raw_case_evidence(conn):
    artifact(conn, CAS_1, [ALT_1])
    conn.execute("SET ROLE soc_agent_reader")
    try:
        assert store.case_evidence(conn, [CAS_1]) == ({ALT_1}, [])
    finally:
        conn.execute("RESET ROLE")


def test_rollback_releases_generation_lock(db, conn):
    with pytest.raises(RuntimeError):
        with conn.transaction():
            store.lock_generation(conn)
            raise RuntimeError("synthetic rollback")
    with psycopg.connect(db, autocommit=True) as other:
        with other.transaction():
            other.execute("SET LOCAL lock_timeout = '1s'")
            store.lock_generation(other)


def test_comparison_uses_all_original_hunts_and_removes_unallowed_refs(conn):
    made = hypothesize(conn, settings(), run=FakeRun(ok(output())), now=NOW)
    for _ in range(6):
        add_hunt(conn, created_at=NOW_MS + 1)
    duplicate = hypothesize(conn, settings(), run=FakeRun(ok(output())), now=NOW)
    assert duplicate.saved == [] and duplicate.repeated == 1
    forged = output()
    forged["hypotheses"][0]["news_ids"] = [99]
    forged["hypotheses"][0]["case_ids"] = []
    conn.execute(
        "UPDATE hunts SET details = %s WHERE id = %s",
        (Jsonb({"sources": {"news": [{"id": 99}], "case_ids": []}}), made.saved[0]),
    )
    accepted = hypothesize(conn, settings(), run=FakeRun(ok(forged)), now=NOW)
    assert len(accepted.saved) == 1 and accepted.repeated == 0


@pytest.mark.parametrize("permission", [True, False])
def test_real_query_error_keeps_verdict_and_saves_safe_record(db, conn, monkeypatch, permission):
    hunt_id = add_hunt(conn)
    cite_cases(conn, hunt_id, [CAS_1])

    def broken(connection, case_ids):
        if permission:
            # 실제 PostgreSQL 권한 오류, autocommit이어서 뒤 저장은 가능하다.
            connection.execute("SET ROLE soc_agent_reader")
            try:
                connection.execute("SELECT * FROM incident_reviews")
            finally:
                connection.execute("RESET ROLE")
        else:
            connection.execute("SELECT synthetic_missing_column FROM cases")

    monkeypatch.setattr(store, "case_evidence", broken)
    verifier(db, FakeRun(ok(verification("confirmed", 0.9, [ALT_1])))).handle(hunt_id)
    hunt = store.read_hunt(conn, hunt_id)
    assert hunt["status"] == "confirmed"
    assert hunt["details"]["case_coverage"] == {
        "case_ids": [CAS_1],
        "status": "unavailable",
        "error": "permission_denied" if permission else "db_error",
    }
    assert "verify_failures" not in hunt["details"]
    assert len(tickets_of(conn, hunt_id)) == 1


def test_search_results_are_never_used_for_coverage(db, conn, monkeypatch):
    artifact(conn, CAS_1, [ALT_1])
    hunt_id = add_hunt(conn)
    monkeypatch.setattr(store, "case_search_ids", lambda *args: (1, [CAS_1]))
    verifier(db, FakeRun(ok(verification("confirmed", 0.9, [ALT_1])))).handle(hunt_id)
    hunt = store.read_hunt(conn, hunt_id)
    assert hunt["status"] == "confirmed"
    assert hunt["details"]["case_coverage"]["status"] == "no_cases"
    assert hunt["details"]["verify_cases"]["case_ids"] == [CAS_1]


def test_recent_hunts_period_status_and_five_projection(conn):
    from test_l3_hunt_db import DAY_MS

    from soc.l3.hunt.hypothesize import _recent_input

    boundary = add_hunt(conn, created_at=NOW_MS - 7 * DAY_MS)
    older = add_hunt(conn, created_at=NOW_MS - 7 * DAY_MS - 1)
    failed = add_hunt(conn)
    conn.execute("UPDATE hunts SET status = 'failed' WHERE id = %s", (failed,))
    for _ in range(6):
        add_hunt(conn)
    recent = store.recent_hunts(conn, since=NOW - timedelta(days=7))
    ids = {h["id"] for h in recent}
    assert boundary in ids and older not in ids and failed not in ids
    assert len(recent) == 7
    projected = _recent_input(store.recent_hunts(conn, since=NOW - timedelta(days=7), limit=5))
    assert len(projected) == 5
    assert all(h["status"] == "pending" for h in projected)
