"""Incident 화면의 Alert 방향과 공격자 측 집계(#478, D-110). DB 없이 계산만 확인한다.

샘플: tests/fixtures/api/incident_direction.json. DB를 거친 응답은 test_api_detail.py가 확인한다.
"""

import copy
import json
from pathlib import Path

import pytest

from soc.api import ui_read
from soc.ids import new_id
from soc.l2.branch.direction import TRUSTED, join_keys
from soc.normalize.mapping import RawRow, normalize

SAMPLE = json.loads(
    (Path(__file__).parent / "fixtures" / "api" / "incident_direction.json").read_text(
        encoding="utf-8"
    )
)


def rows(numbers):
    return [{"id": number, **SAMPLE["alerts"][number]} for number in numbers]


@pytest.mark.parametrize("number", list(SAMPLE["expected_alerts"]))
def test_alert_direction_reads_flow_direction_and_confirmation(number):
    (row,) = rows([number])
    assert ui_read.alert_direction(row) == SAMPLE["expected_alerts"][number]


@pytest.mark.parametrize("incident", list(SAMPLE["incidents"]))
def test_attacker_entities_match_the_hand_written_answer(incident):
    got = ui_read.attacker_entities(rows(SAMPLE["incidents"][incident]))
    assert got == SAMPLE["expected_attacker_entities"][incident]


@pytest.mark.parametrize("incident", list(SAMPLE["incidents"]))
def test_attacker_entities_equal_the_merged_join_keys_of_each_alert(incident):
    """화면 답이 L2 분류 답(Alert별 join_keys)과 같다. 어느 Alert에서든 키면 넣고 trusted 우선."""
    merged: dict[tuple[str, str], str] = {}
    for row in rows(SAMPLE["incidents"][incident]):
        for key, strength in join_keys(row["entities"], row["assets"], row["details"]).items():
            if merged.get(key) != TRUSTED:
                merged[key] = strength
    expected = [
        {"type": kind, "value": value, "strength": strength}
        for (kind, value), strength in sorted(
            merged.items(), key=lambda item: (item[1] != TRUSTED, item[0])
        )
    ]
    assert ui_read.attacker_entities(rows(SAMPLE["incidents"][incident])) == expected


def test_one_ip_is_attacker_side_in_one_incident_and_not_in_the_other():
    split = "203.0.113.50"
    first = ui_read.attacker_entities(rows(SAMPLE["incidents"]["1"]))
    second = ui_read.attacker_entities(rows(SAMPLE["incidents"]["2"]))
    assert {"type": "ip", "value": split, "strength": TRUSTED} in first
    assert all(item["value"] != split for item in second)


def test_flipped_packet_keeps_the_flow_started_to_received_order():
    (row,) = rows(["05"])
    packet = {e["role"]: e["value"] for e in row["entities"]}
    flow = ui_read.alert_direction(row)["flow"]
    assert (packet["src"], packet["dst"]) == (flow["received"], flow["started"])


def test_alert_without_details_is_unconfirmed():
    row = {"id": "x", "entities": [{"type": "ip", "value": "192.0.2.1", "role": "src"}]}
    row |= {"assets": [], "details": None}
    assert ui_read.alert_direction(row) == {
        "flow": None,
        "direction": "unknown",
        "direction_confirmed": False,
    }
    assert ui_read.attacker_entities([row]) == [
        {"type": "ip", "value": "192.0.2.1", "strength": "weak"}
    ]


def test_attacker_entities_of_no_alerts_is_empty():
    assert ui_read.attacker_entities([]) == []


def raw(source):
    base = {
        "kibana.alert.uuid": "u-1",
        "kibana.alert.start": "2026-11-13T00:00:00.000Z",
        "kibana.alert.original_time": "2026-11-12T23:59:00.000Z",
        "kibana.alert.rule.name": "Rule Name",
        "kibana.alert.rule.description": "Rule Description",
        "kibana.alert.rule.rule_id": "r-1",
        "kibana.alert.severity": "high",
    }
    original = {"_id": "h-1", "_index": "i", "_source": {**base, **copy.deepcopy(source)}}
    return RawRow(id=new_id("raw"), kind="alert", original=original)


@pytest.mark.parametrize(
    "name", [name for name in SAMPLE["raw_sources"] if not name.startswith("_")]
)
def test_fixed_direction_sources_put_the_starting_side_on_src(name):
    """화살표 가정: modsecurity·guardduty는 패킷 src→dst가 연결 시작→받은 쪽이다."""
    case = SAMPLE["raw_sources"][name]
    row = normalize(raw(case["source"])).row
    ips = {e["role"]: e["value"] for e in row["entities"] if e["type"] == "ip"}
    assert (ips["src"], ips["dst"]) == (case["started"], case["received"])
    got = ui_read.alert_direction(row | {"assets": []})
    assert (got["direction"], got["direction_confirmed"], got["flow"]) == (
        case["direction"],
        True,
        None,
    )
