"""프로필 선언에 따른 판정과 점 경로 제약을 손 샘플로 확인한다(#422)."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from soc.evidence.issue import evidence_ocsf
from soc.normalize import ocsf_schema
from soc.normalize.errors import NormalizeError
from soc.normalize.mapping import RawRow, fallback_alert, normalize
from soc.normalize.ocsf_schema import PROFILES, field_definition, required_children, validate_ocsf

FIXTURES = Path(__file__).parent.parent / "fixtures" / "normalize"
SAMPLES = json.loads((FIXTURES / "ocsf_profiles.json").read_text(encoding="utf-8"))
ALERT = next(
    case
    for case in json.loads((FIXTURES / "raw.json").read_text(encoding="utf-8"))
    if case["kind"] == "alert" and "error" not in case["expect"]
)
OCSF_DIR = Path(ocsf_schema.__file__).parent / "ocsf"


def _document(case: dict[str, Any]) -> dict[str, Any]:
    document = copy.deepcopy(SAMPLES["documents"][case["document"]])
    document.update(copy.deepcopy(case.get("set", {})))
    for name in case.get("remove", []):
        del document[name]
    if "profiles" in case:
        document["metadata"]["profiles"] = case["profiles"]
    return document


def _check(ocsf: dict[str, Any], valid: bool) -> None:
    if valid:
        validate_ocsf(ocsf)
        return
    with pytest.raises(NormalizeError) as raised:
        validate_ocsf(ocsf)
    assert raised.value.code == "schema_failed"


@pytest.mark.parametrize("case", SAMPLES["cases"], ids=lambda case: case["case"])
def test_profile_and_constraint_samples(case: dict[str, Any]) -> None:
    _check(_document(case), case["valid"])


def test_current_alert_and_fallback_alert_still_pass() -> None:
    raw = RawRow("raw_hand", "alert", copy.deepcopy(ALERT["original"]), fetched_at=1793754000000)

    alert = normalize(raw).row["ocsf"]
    fallback = fallback_alert(raw, "validation_failed").row["ocsf"]

    assert (alert["class_uid"], fallback["class_uid"]) == (2004, 0)
    _check(alert, True)
    _check(fallback, True)


def test_issued_evidence_event_passes_the_ocsf_check() -> None:
    """발급 Event는 정규화 Event와 같은 표에서 읽히므로 같은 OCSF 검사를 통과한다(#423)."""
    issued = evidence_ocsf({"_source": {"event": {"dataset": "hand"}}}, 1793678577500)
    _check(issued, True)
    assert (issued["activity_id"], issued["category_uid"], issued["type_uid"]) == (0, 0, 0)


def test_field_definition_and_required_children_see_native_attributes_only() -> None:
    assert field_definition(6003, "cloud") is None
    assert field_definition(1007, "process.euid") is None
    assert field_definition(5023, "cloud") is not None
    required = required_children(6003)
    assert "api" in required
    assert not {"cloud", "osint"} & set(required)
    assert "osint" in required_children(5021)


@pytest.mark.parametrize("kind", ["at_least_one", "just_one"])
def test_dotted_constraint_member_is_followed_into_nested_objects(kind: str) -> None:
    definition = {
        "attributes": {"a": {"type": "json_t", "requirement": "optional"}},
        "constraints": {kind: ["a.b.c", "a.d"]},
    }
    assert ocsf_schema._object_is_valid(definition, {"a": {"b": {"c": 1}}})
    assert ocsf_schema._object_is_valid(definition, {"a": {"d": 1}})
    assert not ocsf_schema._object_is_valid(definition, {"a": {"b": {}}})
    assert not ocsf_schema._object_is_valid(definition, {"a": "b.c"})
    assert ocsf_schema._object_is_valid(definition, {"a": {"b": {"c": 1}, "d": 1}}) is (
        kind == "at_least_one"
    )


def test_profile_names_are_exactly_the_ones_the_pinned_definitions_use() -> None:
    definitions = [
        json.loads(path.read_text(encoding="utf-8")) for path in (OCSF_DIR / "classes").glob("*")
    ]
    definitions += json.loads((OCSF_DIR / "objects.json").read_text(encoding="utf-8")).values()
    used = {
        profile
        for definition in definitions
        for attribute in definition["attributes"].values()
        for profile in attribute.get("profiles") or []
    }
    assert len(PROFILES) == 15
    assert used == set(PROFILES)
