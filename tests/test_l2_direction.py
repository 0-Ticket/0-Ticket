"""Alert 하나의 방향과 공격자 쪽 연결 근거를 DB 없이 확인한다(#453, #473)."""

import copy
import json
from pathlib import Path

import pytest

from soc.l2.branch.direction import join_keys, orientation

SAMPLE = json.loads(
    (Path(__file__).parent / "fixtures" / "l2" / "direction.json").read_text(encoding="utf-8")
)
CASES = {case["name"]: case for case in SAMPLE["cases"]}


@pytest.mark.parametrize("name", list(CASES))
def test_sample_direction_and_keys(name: str) -> None:
    case = CASES[name]
    assert (
        orientation(case["entities"], case["assets"], case["details"]) == (case["expect_direction"])
    ), case["why"]
    found = sorted(
        [kind, value, strength]
        for (kind, value), strength in join_keys(
            case["entities"], case["assets"], case["details"]
        ).items()
    )
    assert found == sorted(case["expect_keys"]), case["why"]


def test_public_remote_ip_decides_direction_without_assets() -> None:
    """문서용 대역은 공인 IP로 보이지 않아 샘플로 밟을 수 없는 가지다. 값으로만 확인한다."""
    entities = [
        {"type": "ip", "value": "198.51.100.7", "role": "src"},
        {"type": "ip", "value": "2606:4700::1", "role": "dst"},
    ]
    assert orientation(entities, [], {"source_kind": "suricata"}) == "outbound"
    assert join_keys(entities, [], {}) == {("ip", "2606:4700::1"): "trusted"}


def test_flow_public_remote_ip_decides_direction_without_assets() -> None:
    entities = [
        {"type": "ip", "value": "2606:4700::1", "role": "src"},
        {"type": "ip", "value": "192.0.2.20", "role": "dst"},
    ]
    details = {"source_kind": "suricata", "flow": {"src": "192.0.2.20", "dst": "2606:4700::1"}}

    assert orientation(entities, [], details) == "outbound"
    assert join_keys(entities, [], details) == {("ip", "2606:4700::1"): "trusted"}


def test_suricata_request_and_response_share_the_flow_attacker_key() -> None:
    request = CASES["suricata-flow-request-unknown"]
    response = CASES["suricata-flow-response-unknown"]

    assert (
        join_keys(request["entities"], [], request["details"])
        == join_keys(response["entities"], [], response["details"])
        == {("ip", "198.51.100.7"): "weak"}
    )


def test_suricata_response_never_keys_our_shared_server_ip() -> None:
    response = CASES["suricata-flow-response-unknown"]

    assert ("ip", "192.0.2.20") not in join_keys(response["entities"], [], response["details"])


def test_suricata_responses_from_different_attackers_share_no_join_key() -> None:
    first = CASES["suricata-flow-response-unknown"]
    second = copy.deepcopy(first)
    second["entities"][1]["value"] = "203.0.113.8"
    second["details"]["flow"]["src"] = "203.0.113.8"

    first_keys = join_keys(first["entities"], [], first["details"])
    second_keys = join_keys(second["entities"], [], second["details"])

    assert first_keys.keys().isdisjoint(second_keys)
    assert first_keys == {("ip", "198.51.100.7"): "weak"}
    assert second_keys == {("ip", "203.0.113.8"): "weak"}


def test_modsecurity_client_ip_is_trusted_and_server_ip_is_not_joined() -> None:
    case = CASES["modsecurity-inbound"]

    assert orientation(case["entities"], case["assets"], case["details"]) == "inbound"
    keys = join_keys(case["entities"], case["assets"], case["details"])
    assert keys[("ip", "203.0.113.9")] == "trusted"
    assert ("ip", "192.0.2.10") not in keys


def test_flow_does_not_override_guardduty_or_hunt_direction() -> None:
    guardduty = CASES["guardduty-inbound"]
    details = {
        **guardduty["details"],
        "flow": {"src": "192.0.2.21", "dst": "203.0.113.9"},
    }
    assert orientation(guardduty["entities"], [], details) == "inbound"
    assert join_keys(guardduty["entities"], [], details) == {("ip", "203.0.113.9"): "trusted"}

    hunt = CASES["hunt-entities-only"]
    assert orientation(hunt["entities"], [], None) == "unknown"
    assert join_keys(hunt["entities"], [], None) == {("ip", "198.51.100.7"): "weak"}


def test_empty_input_is_unknown_without_keys() -> None:
    assert orientation([], [], None) == "unknown"
    assert join_keys([], [], None) == {}
