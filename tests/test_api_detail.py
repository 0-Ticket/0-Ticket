"""Ticket·Incident 상세 응답(#365): 원본 Alert 요약과 소속 Ticket 제목(db 마커).

샘플: tests/fixtures/api/ui_seed.json. Ticket 01~07은 Alert 하나씩, Ticket 08은 L3 Ticket이다.
"""

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from auth_support import admin_client
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from test_api_ui import INC, SEED, TKT, insert_row

from soc.api import db as api_db
from soc.contracts import to_epoch_ms
from soc.db.migrate import migrate
from soc.l2.branch.direction import TRUSTED, join_keys

pytestmark = pytest.mark.db


@pytest.fixture
def detail_db(temp_database, monkeypatch):
    migrate(temp_database)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        for table, rows in SEED.items():
            for row in rows:
                insert_row(conn, table, row)
    monkeypatch.setenv("DATABASE_URL", temp_database)
    return temp_database


ALT = {n: f"alt_01a19f93-1266-7000-8000-0000000000{n}" for n in ("05", "06", "07")}


def alert_rows(url):
    with psycopg.connect(url, row_factory=dict_row) as conn:
        return {r["id"]: r for r in conn.execute("SELECT id, title, time, severity FROM alerts")}


def expected(row):
    return {
        "id": row["id"],
        "title": row["title"],
        "time": to_epoch_ms(row["time"]),
        "severity": row["severity"],
    }


def set_alerts(url, ticket_id, alert_ids):
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("UPDATE tickets SET alert_ids=%s WHERE id=%s", (alert_ids, ticket_id))


def test_ticket_detail_summarizes_its_alert(detail_db):
    rows = alert_rows(detail_db)
    ticket = admin_client().get("/api/tickets/" + TKT["01"]).json()
    (alert_id,) = ticket["ticket"]["alert_ids"]
    assert ticket["alerts"] == [expected(rows[alert_id])]
    assert set(ticket["alerts"][0]) == {"id", "title", "time", "severity"}


def test_alert_summaries_follow_alert_ids_order_and_skip_unknown_ids(detail_db):
    rows = alert_rows(detail_db)
    ids = sorted(rows, reverse=True)[:3]
    unknown = "alt_01a19f93-1266-7000-8000-0000000000ff"
    set_alerts(detail_db, TKT["08"], [ids[1], unknown, ids[0], ids[2]])
    got = admin_client().get("/api/tickets/" + TKT["08"]).json()
    assert [a["id"] for a in got["alerts"]] == [ids[1], ids[0], ids[2]]
    assert got["ticket"]["alert_ids"][1] == unknown  # 원본 목록은 그대로다


def test_ticket_without_alerts_has_an_empty_summary_list(detail_db):
    assert admin_client().get("/api/tickets/" + TKT["08"]).json()["alerts"] == []


def test_alert_strings_come_back_unchanged(detail_db):
    with psycopg.connect(detail_db, autocommit=True) as conn:
        conn.execute("UPDATE alerts SET title=%s", ("<b>x</b> <script>alert(1)</script>",))
    got = admin_client().get("/api/tickets/" + TKT["01"]).json()
    assert got["alerts"][0]["title"] == "<b>x</b> <script>alert(1)</script>"


def test_ticket_detail_query_count_does_not_grow_with_alerts(detail_db, monkeypatch):
    calls: list[str] = []
    real = api_db.connect

    class Counting:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, query, *args, **kwargs):
            calls.append(str(query))
            return self._conn.execute(query, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    @contextmanager
    def counting(settings):
        with real(settings) as conn:
            yield Counting(conn)

    monkeypatch.setattr(api_db, "connect", counting)
    ids = sorted(alert_rows(detail_db))
    client = admin_client()

    def queries(alert_ids):
        set_alerts(detail_db, TKT["08"], alert_ids)
        calls.clear()
        got = client.get("/api/tickets/" + TKT["08"]).json()
        assert len(got["alerts"]) == len(alert_ids)
        return len(calls)

    one = queries(ids[:1])
    many = queries(ids)
    assert len(ids) >= 5 and one == many


def test_incident_detail_has_the_title_of_each_ticket_in_ticket_ids_order(detail_db):
    titles = {t["id"]: t["title"] for t in SEED["tickets"]}
    got = admin_client().get("/api/incidents/" + INC["1"]).json()
    assert [(t["id"], t["title"], t["decision"]) for t in got["tickets"]] == [
        (TKT["05"], titles[TKT["05"]], None)
    ]
    ids = [TKT["07"], TKT["05"], TKT["06"]]
    with psycopg.connect(detail_db, autocommit=True) as conn:
        conn.execute("UPDATE incidents SET ticket_ids=%s WHERE id=%s", (ids, INC["1"]))
    got = admin_client().get("/api/incidents/" + INC["1"]).json()
    assert [t["id"] for t in got["tickets"]] == ids
    assert got["incident"]["ticket_ids"] == ids  # 기존 필드는 그대로다
    assert [t["title"] for t in got["tickets"]] == [titles[i] for i in ids]


def test_dashboard_top_incidents_leave_out_confirmed_and_dismissed(detail_db):
    """Top 10 기준(D-077): 분석 중·승인 대기·사람 처리·보류만 대상이고 확정·기각은 뺀다."""
    top = admin_client().get("/api/dashboard").json()["top_incidents"]
    statuses = {
        INC["1"]: "analyzing",
        INC["2"]: "awaiting_review",
        INC["4"]: "human_handling",
        INC["6"]: "analyzing",
        INC["7"]: "analyzing",
    }
    assert {i["id"]: i["status"] for i in top} == statuses
    assert INC["3"] not in {i["id"] for i in top}  # confirmed
    assert INC["5"] not in {i["id"] for i in top}  # dismissed


def test_dashboard_top_incidents_keep_held_ones(detail_db):
    with psycopg.connect(detail_db, autocommit=True) as conn:
        conn.execute("UPDATE incidents SET status='held' WHERE id=%s", (INC["1"],))
    top = admin_client().get("/api/dashboard").json()["top_incidents"]
    assert {i["id"]: i["status"] for i in top}[INC["1"]] == "held"


def test_waiting_count_is_every_awaiting_review_incident_not_per_user(detail_db):
    """ "승인 대기"는 로그인한 사용자와 무관하게 awaiting_review 전체 수다(D-077)."""
    with psycopg.connect(detail_db, autocommit=True) as conn:
        conn.execute("UPDATE incidents SET status='awaiting_review' WHERE id=%s", (INC["4"],))
    waiting = admin_client().get("/api/dashboard").json()["incident_status"]["awaiting_review"]
    assert waiting == 2


PANEL = json.loads(
    (Path(__file__).parent / "fixtures" / "api" / "incident_panel.json").read_text(encoding="utf-8")
)


@pytest.fixture
def panel_db(detail_db):
    with psycopg.connect(detail_db, autocommit=True) as conn:
        conn.execute(
            "UPDATE incidents SET ticket_ids=%s WHERE id=%s",
            ([TKT[n] for n in PANEL["ticket_ids"]], INC[PANEL["incident"]]),
        )
        for number, verdict in PANEL["verdicts"].items():
            conn.execute(
                "UPDATE tickets SET verdict=%s WHERE id=%s",
                (None if verdict is None else Jsonb(verdict), TKT[number]),
            )
        for number, assets in PANEL["alert_assets"].items():
            conn.execute("UPDATE alerts SET assets=%s WHERE id=%s", (Jsonb(assets), ALT[number]))
    return detail_db


def panel_detail():
    return admin_client().get("/api/incidents/" + INC[PANEL["incident"]]).json()


def test_incident_detail_gives_each_ticket_its_verdict_decision(panel_db):
    got = panel_detail()
    assert {t["id"]: t["decision"] for t in got["tickets"]} == {
        TKT[n]: d for n, d in PANEL["expected_decisions"].items()
    }
    assert set(got["tickets"][0]) == {
        "id",
        "title",
        "decision",
        "severity",
        "created_at",
        "evidence_count",
        "alert_ids",
        "entities",
    }


def test_entity_criticality_takes_the_highest_value_and_skips_nulls(panel_db):
    got = panel_detail()
    assert got["entity_criticality"] == PANEL["expected_criticality"]  # ip는 값이 없어 빠진다


def test_entity_criticality_is_empty_without_asset_values(detail_db):
    with psycopg.connect(detail_db, autocommit=True) as conn:
        conn.execute("UPDATE alerts SET assets='[]'::jsonb")
    got = admin_client().get("/api/incidents/" + INC["1"]).json()
    assert got["entity_criticality"] == []
    assert [t["decision"] for t in got["tickets"]] == [None]


def test_incident_detail_query_count_does_not_grow_with_tickets(panel_db, monkeypatch):
    calls: list[str] = []
    real = api_db.connect

    class Counting:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, query, *args, **kwargs):
            calls.append(str(query))
            return self._conn.execute(query, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    @contextmanager
    def counting(settings):
        with real(settings) as conn:
            yield Counting(conn)

    monkeypatch.setattr(api_db, "connect", counting)
    client = admin_client()

    def queries(numbers):
        with psycopg.connect(panel_db, autocommit=True) as conn:
            ids = [TKT[n] for n in numbers]
            conn.execute("UPDATE incidents SET ticket_ids=%s WHERE id=%s", (ids, INC["1"]))
        calls.clear()
        client.get("/api/incidents/" + INC["1"])
        return len(calls)

    assert queries(["05"]) == queries(["05", "06", "07", "08"])


PAGE = json.loads(
    (Path(__file__).parent / "fixtures" / "api" / "incident_page.json").read_text(encoding="utf-8")
)


@pytest.fixture
def page_db(panel_db):
    with psycopg.connect(panel_db, autocommit=True) as conn:
        for number, item in PAGE["alerts"].items():
            when = datetime.fromtimestamp(item["time"] / 1000, tz=UTC)
            conn.execute(
                "UPDATE alerts SET time=%s, entities=%s WHERE id=%s",
                (when, Jsonb(item["entities"]), ALT[number]),
            )
        for number, entities in PAGE["ticket_entities"].items():
            conn.execute(
                "UPDATE tickets SET entities=%s WHERE id=%s", (Jsonb(entities), TKT[number])
            )
        for number, extra in PAGE["extra_alert_links"].items():
            conn.execute(
                "UPDATE tickets SET alert_ids = alert_ids || %s WHERE id=%s",
                ([ALT[n] for n in extra], TKT[number]),
            )
    return panel_db


def test_incident_detail_tickets_carry_what_the_ticket_table_shows(page_db):
    with psycopg.connect(page_db, row_factory=dict_row) as conn:
        db = {r["id"]: r for r in conn.execute("SELECT * FROM tickets")}
        severity = {r["id"]: r["severity"] for r in conn.execute("SELECT id, severity FROM alerts")}
    got = panel_detail()["tickets"]
    assert len(got) == 4
    for item in got:
        row = db[item["id"]]
        number = item["id"][-2:]
        assert item["severity"] == max([severity[a] for a in row["alert_ids"]], default=0)
        assert item["created_at"] == to_epoch_ms(row["created_at"])
        assert item["alert_ids"] == row["alert_ids"]
        assert item["entities"] == row["entities"]
        assert item["evidence_count"] == PAGE["expected_evidence_count"][number]


ALERT_KEYS = {"id", "time", "entities", "flow", "direction", "direction_confirmed"}


def test_incident_detail_lists_each_alert_once_with_time_and_entities(page_db):
    got = panel_detail()
    assert [a["id"] for a in got["alerts"]] == [ALT[n] for n in PAGE["expected_alert_order"]]
    for alert in got["alerts"]:
        item = PAGE["alerts"][alert["id"][-2:]]
        assert set(alert) == ALERT_KEYS  # details 원문은 싣지 않는다(#478)
        assert {k: alert[k] for k in ("id", "time", "entities")} == {
            "id": alert["id"],
            "time": item["time"],
            "entities": item["entities"],
        }
    shared = [t for t in got["tickets"] if ALT["05"] in t["alert_ids"]]
    assert len(shared) == 2  # 같은 Alert가 두 Ticket에 걸려도 alerts[]에는 한 번만 나온다


def test_incident_detail_without_alerts_has_an_empty_alert_list(detail_db):
    with psycopg.connect(detail_db, autocommit=True) as conn:
        conn.execute("UPDATE incidents SET ticket_ids=%s WHERE id=%s", ([TKT["08"]], INC["1"]))
    got = admin_client().get("/api/incidents/" + INC["1"]).json()
    assert got["alerts"] == []
    (ticket,) = got["tickets"]
    assert (ticket["alert_ids"], ticket["severity"], ticket["evidence_count"]) == ([], 0, 0)


DIRECTION = json.loads(
    (Path(__file__).parent / "fixtures" / "api" / "incident_direction.json").read_text(
        encoding="utf-8"
    )
)
ALT_ALL = {n: f"alt_01a19f93-1266-7000-8000-0000000000{n}" for n in DIRECTION["alerts"]}


@pytest.fixture
def direction_db(detail_db):
    """Incident 1·2에 방향 샘플 Alert를 붙인다(#478)."""
    with psycopg.connect(detail_db, autocommit=True) as conn:
        for number, item in DIRECTION["alerts"].items():
            conn.execute(
                "UPDATE alerts SET entities=%s, assets=%s, details=%s WHERE id=%s",
                (
                    Jsonb(item["entities"]),
                    Jsonb(item["assets"]),
                    Jsonb(item["details"]),
                    ALT_ALL[number],
                ),
            )
        for incident, tickets in DIRECTION["incidents"].items():
            conn.execute(
                "UPDATE incidents SET ticket_ids=%s WHERE id=%s",
                ([TKT[n] for n in tickets], INC[incident]),
            )
    return detail_db


def direction_detail(incident):
    return admin_client().get("/api/incidents/" + INC[incident]).json()


@pytest.mark.parametrize("incident", list(DIRECTION["incidents"]))
def test_incident_alerts_carry_flow_direction_and_confirmation(direction_db, incident):
    got = direction_detail(incident)["alerts"]
    assert sorted(a["id"] for a in got) == sorted(
        ALT_ALL[n] for n in DIRECTION["incidents"][incident]
    )
    for alert in got:
        assert set(alert) == ALERT_KEYS
        expected = DIRECTION["expected_alerts"][alert["id"][-2:]]
        assert {k: alert[k] for k in expected} == expected


@pytest.mark.parametrize("incident", list(DIRECTION["incidents"]))
def test_incident_attacker_entities_equal_the_join_keys_of_its_alerts(direction_db, incident):
    """응답의 attacker_entities가 DB의 Alert별 direction.join_keys를 모은 것과 같다(#478)."""
    with psycopg.connect(direction_db, row_factory=dict_row) as conn:
        rows = conn.execute(
            "SELECT entities, assets, details FROM alerts WHERE id = ANY(%s)",
            ([ALT_ALL[n] for n in DIRECTION["incidents"][incident]],),
        ).fetchall()
    merged: dict[tuple[str, str], str] = {}
    for row in rows:
        for key, strength in join_keys(row["entities"], row["assets"], row["details"]).items():
            if merged.get(key) != TRUSTED:
                merged[key] = strength
    got = direction_detail(incident)["attacker_entities"]
    assert {(i["type"], i["value"]): i["strength"] for i in got} == merged
    assert got == DIRECTION["expected_attacker_entities"][incident]


def test_one_ip_is_attacker_side_only_in_one_of_two_incidents(direction_db):
    first = direction_detail("1")["attacker_entities"]
    second = direction_detail("2")["attacker_entities"]
    assert {"type": "ip", "value": "203.0.113.50", "strength": "trusted"} in first
    assert all(item["value"] != "203.0.113.50" for item in second)


def test_incident_detail_does_not_return_alert_details(direction_db):
    body = admin_client().get("/api/incidents/" + INC["1"]).text
    assert "src_field" not in body and "network_direction" not in body


def test_incident_without_alerts_has_no_attacker_entities(detail_db):
    with psycopg.connect(detail_db, autocommit=True) as conn:
        conn.execute("UPDATE incidents SET ticket_ids=%s WHERE id=%s", ([TKT["08"]], INC["1"]))
    assert admin_client().get("/api/incidents/" + INC["1"]).json()["attacker_entities"] == []


SEEDED = {k: v for k, v in DIRECTION["seed_incidents"].items() if not k.startswith("_")}


@pytest.mark.parametrize("incident", list(SEEDED))
def test_seeded_incidents_show_flow_direction_and_attacker_side(detail_db, incident):
    """개발 시드(ui_seed.json)만으로 화면이 방향과 공격자 측을 받는다(#478)."""
    got = direction_detail(incident)
    expected = SEEDED[incident]
    fields = ("flow", "direction", "direction_confirmed")
    assert {a["id"][-2:]: {k: a[k] for k in fields} for a in got["alerts"]} == expected["alerts"]
    assert got["attacker_entities"] == expected["attacker_entities"]


def test_seeded_response_alert_has_a_flipped_packet():
    alerts = {a["id"][-2:]: a for a in SEED["alerts"]}
    request = {e["role"]: e["value"] for e in alerts["08"]["entities"]}
    response = {e["role"]: e["value"] for e in alerts["09"]["entities"]}
    assert (response["src"], response["dst"]) == (request["dst"], request["src"])
