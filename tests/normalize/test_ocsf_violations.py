"""검증 오류 목록 함수가 validate_ocsf와 같은 판정을 하고 사유를 구분하는지 확인한다(#424)."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from soc.normalize.errors import NormalizeError
from soc.normalize.ocsf_schema import Violation, ocsf_violations, validate_ocsf

FIXTURES = Path(__file__).parent.parent / "fixtures" / "normalize"
SAMPLES = json.loads((FIXTURES / "ocsf_profiles.json").read_text(encoding="utf-8"))
SECRET = "SECRET-VALUE-123"


def _document(case: dict[str, Any]) -> dict[str, Any]:
    document = copy.deepcopy(SAMPLES["documents"][case["document"]])
    document.update(copy.deepcopy(case.get("set", {})))
    for name in case.get("remove", []):
        del document[name]
    if "profiles" in case:
        document["metadata"]["profiles"] = case["profiles"]
    return document


def _api() -> dict[str, Any]:
    return copy.deepcopy(SAMPLES["documents"]["api"])


@pytest.mark.parametrize("case", SAMPLES["cases"], ids=lambda case: case["case"])
def test_violations_agree_with_validate_ocsf_on_every_hand_sample(case: dict[str, Any]) -> None:
    document = _document(case)
    violations = ocsf_violations(document)
    assert (not violations) == case["valid"]
    if case["valid"]:
        validate_ocsf(document)
    else:
        with pytest.raises(NormalizeError) as raised:
            validate_ocsf(document)
        assert raised.value.code == "schema_failed"


def _drop(document: dict[str, Any]) -> None:
    del document["metadata"]


def _unknown(document: dict[str, Any]) -> None:
    document["bogus"] = SECRET


def _enum(document: dict[str, Any]) -> None:
    document["severity_id"] = 77


def _type(document: dict[str, Any]) -> None:
    document["time"] = SECRET


def _nested_type(document: dict[str, Any]) -> None:
    document["src_endpoint"]["ip"] = 5


def _profile(document: dict[str, Any]) -> None:
    document["metadata"]["profiles"] = ["nope"]


def _class(document: dict[str, Any]) -> None:
    document["class_uid"] = 9999


def _not_a_list(document: dict[str, Any]) -> None:
    document["metadata"]["profiles"] = SECRET


@pytest.mark.parametrize(
    ("change", "path", "code"),
    [
        (_drop, "metadata", "required_missing"),
        (_unknown, "bogus", "unknown_path"),
        (_enum, "severity_id", "enum_out_of_range"),
        (_type, "time", "type_mismatch"),
        (_nested_type, "src_endpoint.ip", "type_mismatch"),
        (_profile, "metadata.profiles", "profile_invalid"),
        (_not_a_list, "metadata.profiles", "profile_invalid"),
        (_class, "class_uid", "unknown_class"),
    ],
)
def test_each_reason_is_told_apart_with_its_path(change: Any, path: str, code: str) -> None:
    document = _api()
    change(document)
    assert Violation(path, code) in ocsf_violations(document)


def test_a_constraint_is_reported_at_the_object_that_declares_it() -> None:
    case = next(c for c in SAMPLES["cases"] if c["case"] == "dotted_constraint_none_present")
    assert Violation("", "constraint_violated") in ocsf_violations(_document(case))


def test_array_items_are_told_apart_by_index() -> None:
    document = _api()
    document["observables"] = [{"name": "a", "type_id": 0}, {"name": 5, "type_id": 0}]
    assert Violation("observables[1].name", "type_mismatch") in ocsf_violations(document)


def test_a_valid_document_has_no_violations() -> None:
    assert ocsf_violations(_api()) == []


def test_messages_carry_paths_and_codes_but_never_the_raw_value() -> None:
    document = _api()
    document["bogus"] = SECRET
    document["time"] = SECRET
    document["metadata"]["profiles"] = SECRET
    text = json.dumps([[v.path, v.code] for v in ocsf_violations(document)])
    assert SECRET not in text
    assert all(
        isinstance(v.path, str) and isinstance(v.code, str) for v in ocsf_violations(document)
    )
