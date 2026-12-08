"""Alert 하나의 방향과 공격자 쪽 연결 근거를 DB 없이 확인한다(#453)."""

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


def test_empty_input_is_unknown_without_keys() -> None:
    assert orientation([], [], None) == "unknown"
    assert join_keys([], [], None) == {}
