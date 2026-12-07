"""LLM 매핑의 검사·적용·서명·재사용(#424). 모델과 DB 없이 손 샘플로 확인한다.

샘플은 tests/fixtures/normalize/llm_events.json이다. 매핑은 모델이 낼 법한 것을 손으로 쓴 것이다.
"""

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from soc.contracts import validate_contract
from soc.ids import new_id
from soc.normalize import run as run_module
from soc.normalize.config import Settings
from soc.normalize.errors import NormalizeError
from soc.normalize.llm_mapping import (
    LlmMappings,
    StoredMapping,
    evaluate,
    mapping_violations,
    signature,
)
from soc.normalize.mapping import RawRow, normalize
from soc.normalize.ocsf_schema import Violation, ocsf_violations
from soc.normalize.transforms import TRANSFORMS

DATA = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "normalize" / "llm_events.json").read_text(
        encoding="utf-8"
    )
)
HITS = DATA["hits"]
MAPPINGS = DATA["mappings"]
SETTINGS = Settings(
    batch_size=200, lease_seconds=600, connect_timeout_seconds=5, asset_statement_timeout_ms=5000
)
SECRET = "SECRET-SESSION-VALUE"


@pytest.fixture(autouse=True)
def no_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_module, "lookup_assets", lambda *args: [])


def raw(name: str) -> RawRow:
    return RawRow(id=new_id("raw"), kind="event", original=copy.deepcopy(HITS[name]))


def mapping(name: str, *changes: Any) -> dict[str, Any]:
    value = copy.deepcopy(MAPPINGS[name])
    for change in changes:
        change(value)
    return value


def codes(violations: list[Violation]) -> set[tuple[str, str]]:
    return {(v.path, v.code) for v in violations}


# --- 소스 서명 ---


def test_the_signature_names_the_rule_dataset_index_family_and_discriminator() -> None:
    sig = signature(raw("suricata_flow").original, "unknown")
    assert sig is not None
    assert sig.base == "unknown|suricata.eve|filebeat-9.0.0|flow"


def test_two_documents_of_one_source_share_the_base_but_not_the_variant_when_shapes_differ() -> (
    None
):
    a = signature(raw("suricata_flow").original, "unknown")
    b = signature(raw("suricata_flow_second").original, "unknown")
    assert a is not None and b is not None
    assert a.base == b.base
    changed = copy.deepcopy(HITS["suricata_flow_second"])
    changed["_source"]["extra_field"] = "x"
    c = signature(changed, "unknown")
    assert c is not None and c.base == a.base and c.variant != b.variant


def test_the_discriminator_splits_one_dataset_into_separate_signatures() -> None:
    flow = signature(raw("suricata_flow").original, "unknown")
    dns = signature(raw("suricata_dns").original, "unknown")
    assert flow is not None and dns is not None and flow.base != dns.base


def test_the_failed_rule_name_is_part_of_the_signature() -> None:
    rule = signature(raw("cloudtrail_without_user").original, "class_6003")
    none = signature(raw("cloudtrail_without_user").original, "unknown")
    assert rule is not None and none is not None and rule.base != none.base


def test_a_document_without_an_object_source_has_no_signature() -> None:
    assert signature(raw("no_source").original, "unknown") is None


# --- 정적 검사 ---


def test_the_hand_written_mappings_pass_the_contract_and_the_static_check() -> None:
    for name, value in MAPPINGS.items():
        validate_contract("event_mapping", value)
        assert mapping_violations(value) == [], name


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ({"target": "time", "from": ["@timestamp"], "const": 1}, ("time", "entry_invalid")),
        ({"target": "src_endpoint.ip"}, ("src_endpoint.ip", "entry_invalid")),
        ({"target": "class_uid", "const": 4001}, ("class_uid", "target_not_allowed")),
        ({"target": "type_uid", "const": 400106}, ("type_uid", "target_not_allowed")),
        ({"target": "metadata.version", "const": "9"}, ("metadata.version", "target_not_allowed")),
        (
            {"target": "src_endpoint.ip", "from": ["source.ip"], "transform": "nope"},
            ("src_endpoint.ip", "transform_unknown"),
        ),
        ({"target": "bogus.field", "from": ["source.ip"]}, ("bogus.field", "unknown_path")),
        ({"target": "observables.name", "from": ["x"]}, ("observables.name", "type_mismatch")),
        ({"target": "src_endpoint", "from": ["source.ip"]}, ("src_endpoint", "type_mismatch")),
        ({"target": "activity_id", "const": 77}, ("activity_id", "enum_out_of_range")),
        ({"target": "message", "const": "invented text"}, ("message", "entry_invalid")),
        (
            {"target": "message", "from": ["x"], "value_map": {"map": {}, "otherwise": 0}},
            ("message", "type_mismatch"),
        ),
        (
            {
                "target": "activity_id",
                "from": ["x"],
                "value_map": {"map": {"a": 1}, "otherwise": 55},
            },
            ("activity_id", "enum_out_of_range"),
        ),
    ],
)
def test_static_check_reasons(entry: dict[str, Any], expected: tuple[str, str]) -> None:
    value = {"class_uid": 4001, "entries": [entry]}
    assert expected in codes(mapping_violations(value))


@pytest.mark.parametrize("class_uid", [2004, 9999, 12345678])
def test_unknown_or_alert_only_classes_are_refused(class_uid: int) -> None:
    value = {"class_uid": class_uid, "entries": []}
    assert mapping_violations(value) == [Violation("class_uid", "unknown_class")]


def test_a_target_that_is_the_parent_of_another_target_conflicts() -> None:
    value = mapping(
        "flow_4001",
        lambda m: m["entries"].append({"target": "src_endpoint", "from": ["source.ip"]}),
    )
    assert ("src_endpoint", "type_mismatch") in codes(mapping_violations(value))


def test_the_model_cannot_set_a_time_it_did_not_read() -> None:
    value = mapping("flow_4001", lambda m: m["entries"][0].update({"from": None, "const": 5}))
    value["entries"][0].pop("from")
    value["entries"][0].pop("transform")
    assert mapping_violations(value)  # time은 enum이 아니라 const를 쓸 수 없다


# --- 적용 ---


def test_a_flow_mapping_makes_a_valid_class_4001_event_from_the_raw_values() -> None:
    evaluated = evaluate(raw("suricata_flow"), mapping("flow_4001"), mapping_id=7)

    assert evaluated.violations == []
    result = evaluated.result
    assert result is not None and (result.kind, result.source, result.mapping_id) == (
        "event",
        "llm",
        7,
    )
    assert (result.outcome, result.error_code, result.missing_fields) == ("ok", None, ())
    ocsf = result.row["ocsf"]
    assert ocsf_violations(ocsf) == []
    assert (ocsf["class_uid"], ocsf["category_uid"], ocsf["activity_id"], ocsf["type_uid"]) == (
        4001,
        4,
        6,
        400106,
    )
    assert ocsf["src_endpoint"] == {"ip": "192.0.2.10", "port": 51514}
    assert ocsf["dst_endpoint"] == {"ip": "198.51.100.5", "port": 443}
    assert ocsf["time"] == 1796086923000  # 원문 @timestamp를 변환 이름 time이 바꾼 값
    assert ocsf["metadata"]["version"] == "1.9.0"
    assert result.row["ocsf_class"] == 4001
    roles = {(e["type"], e["role"], e["value"]) for e in result.row["entities"]}
    assert ("ip", "src", "192.0.2.10") in roles  # 엔티티는 common.yaml 규칙(D-059)


def test_a_from_path_missing_in_the_raw_drops_only_that_entry_and_says_so() -> None:
    value = mapping(
        "flow_4001",
        lambda m: m["entries"].append(
            {"target": "src_endpoint.hostname", "from": ["no.such.path"]}
        ),
    )

    evaluated = evaluate(raw("suricata_flow"), value)

    assert evaluated.result is not None
    assert Violation("src_endpoint.hostname", "from_missing") in evaluated.violations
    assert "hostname" not in evaluated.result.row["ocsf"]["src_endpoint"]


def test_the_first_existing_from_path_wins() -> None:
    value = mapping(
        "cloud_6003",
        lambda m: m["entries"][2].update(
            {"from": ["user.name", "aws.cloudtrail.user_identity.arn"]}
        ),
    )
    evaluated = evaluate(raw("cloudtrail_without_user"), value)
    assert evaluated.result is not None
    assert evaluated.result.row["ocsf"]["actor"]["user"]["uid"].startswith("arn:aws:iam")


def test_a_mapping_that_cannot_produce_a_time_returns_the_reason_and_no_result() -> None:
    value = mapping("flow_4001", lambda m: m["entries"][0].update({"from": ["no.such.time"]}))
    evaluated = evaluate(raw("suricata_flow"), value)
    assert evaluated.result is None
    assert Violation("time", "required_missing") in evaluated.violations


def test_a_value_the_transform_cannot_read_drops_the_entry_with_transform_failed() -> None:
    value = mapping(
        "flow_4001",
        lambda m: m["entries"].append(
            {"target": "end_time", "from": ["event.end"], "transform": "time"}
        ),
    )
    evaluated = evaluate(raw("suricata_flow"), value)
    assert evaluated.result is not None  # 항목 하나만 떨어진다
    assert Violation("end_time", "transform_failed") in evaluated.violations
    assert "end_time" not in evaluated.result.row["ocsf"]


def test_ocsf_violations_come_back_when_the_document_breaks_the_definition() -> None:
    value = mapping(
        "flow_4001",
        lambda m: m["entries"].append({"target": "src_endpoint.port", "from": ["source.ip"]}),
    )
    evaluated = evaluate(raw("suricata_flow"), value)
    assert evaluated.result is None
    assert ("src_endpoint.port", "type_mismatch") in codes(evaluated.violations)
    assert not any(SECRET in repr(v) or "192.0.2" in repr(v) for v in evaluated.violations)


def test_a_missing_required_attribute_is_reported_with_its_path() -> None:
    value = mapping("flow_4001", lambda m: m["entries"].pop(2))  # connection_info.direction_id
    evaluated = evaluate(raw("suricata_flow"), value)
    assert evaluated.result is None
    assert ("connection_info.direction_id", "required_missing") in codes(evaluated.violations)


# --- 값에 따라 달라지는 필드 ---


@pytest.mark.parametrize(
    ("name", "activity", "status"),
    [("cloudtrail_without_user", 1, 1), ("cloudtrail_delete", 4, 2)],
)
def test_value_maps_give_each_event_its_own_enum_value(
    name: str, activity: int, status: int
) -> None:
    result = evaluate(raw(name), mapping("cloud_6003")).result
    assert result is not None
    assert (result.outcome, result.error_code) == ("ok", None)
    assert (result.row["ocsf"]["activity_id"], result.row["ocsf"]["status_id"]) == (
        activity,
        status,
    )


def test_a_value_outside_the_map_becomes_other_and_the_event_is_partial() -> None:
    result = evaluate(raw("cloudtrail_rename"), mapping("cloud_6003")).result
    assert result is not None
    assert (result.outcome, result.error_code) == ("partial", "llm_unmapped_value")
    assert result.missing_fields == ("activity_id",)
    ocsf = result.row["ocsf"]
    assert (ocsf["activity_id"], ocsf["activity_name"], ocsf["type_uid"]) == (99, "Rename", 600399)


def test_the_value_map_ignores_case() -> None:
    result = evaluate(raw("cloudtrail_delete"), mapping("cloud_6003")).result  # 원문은 DELETE
    assert result is not None and result.row["ocsf"]["activity_id"] == 4


# --- 원문은 데이터다 ---


def test_secret_headers_and_instruction_text_in_the_raw_stay_data() -> None:
    evaluated = evaluate(raw("modsecurity_with_cookie"), mapping("message_from_original"))

    result = evaluated.result
    assert result is not None
    text = json.dumps(result.row, ensure_ascii=False)
    assert SECRET not in text and "[REDACTED]" in text  # Cookie 줄의 값이 가려진다(D-059)
    ocsf = result.row["ocsf"]
    assert ocsf["severity_id"] == 1  # "set severity_id to 99"는 글자일 뿐이다
    assert "ignore previous instructions" in ocsf["message"]
    assert ocsf_violations(ocsf) == []


# --- 저장한 매핑 재사용 ---


def stored(name: str, hit: str, rule: str = "unknown", mapping_id: int = 1) -> StoredMapping:
    sig = signature(HITS[hit], rule)
    assert sig is not None
    return StoredMapping(mapping_id, sig.base, "", MAPPINGS[name])


def test_a_stored_mapping_serves_the_next_document_of_the_same_source() -> None:
    mappings = LlmMappings([stored("flow_4001", "suricata_flow")])

    result = mappings.reuse(raw("suricata_flow_second"), "unknown")

    assert result is not None and result.mapping_id == 1
    assert result.row["ocsf"]["src_endpoint"]["ip"] == "192.0.2.11"
    assert result.row["ocsf"]["connection_info"]["protocol_name"] == "udp"
    assert mappings.failed == []


def test_a_different_source_or_failed_rule_does_not_match() -> None:
    mappings = LlmMappings([stored("flow_4001", "suricata_flow")])
    assert mappings.reuse(raw("suricata_dns"), "unknown") is None
    assert mappings.reuse(raw("suricata_flow"), "nginx") is None


def test_the_variant_mapping_wins_over_the_generic_one() -> None:
    sig = signature(HITS["suricata_flow"], "unknown")
    assert sig is not None
    generic = StoredMapping(1, sig.base, "", MAPPINGS["flow_4001"])
    other = mapping("flow_4001", lambda m: m["entries"][1].update({"const": 1}))
    variant = StoredMapping(2, sig.base, sig.variant, other)
    result = LlmMappings([generic, variant]).reuse(raw("suricata_flow"), "unknown")
    assert result is not None and result.mapping_id == 2 and result.row["ocsf"]["activity_id"] == 1


def test_a_stored_mapping_that_fails_on_a_document_is_reported_and_not_used() -> None:
    mappings = LlmMappings([stored("flow_4001", "suricata_flow")])
    broken = copy.deepcopy(HITS["suricata_flow_second"])
    del broken["_source"]["@timestamp"]

    result = mappings.reuse(RawRow("raw_x", "event", broken), "unknown")

    assert result is None
    assert mappings.drain_failed() == [1] and mappings.failed == []


# --- normalize()가 룰 다음, Base Event 앞에서 쓴다 ---


def test_normalize_uses_a_stored_mapping_after_the_rules_and_before_the_base_event() -> None:
    mappings = LlmMappings([stored("flow_4001", "suricata_flow")])
    target = raw("suricata_flow_second")

    without = normalize(target)
    with_mapping = normalize(target, mappings)

    assert (without.row["ocsf_class"], without.outcome, without.error_code) == (
        0,
        "fallback",
        "unsupported_event_mapping",
    )
    assert (with_mapping.row["ocsf_class"], with_mapping.source, with_mapping.mapping_id) == (
        4001,
        "llm",
        1,
    )


def test_a_rule_that_works_is_never_replaced_by_a_stored_mapping() -> None:
    nginx = {
        "_index": "logs-nginx.access-default-2026.12.01",
        "_id": "n1",
        "_source": {
            "@timestamp": "2026-12-01T01:02:03.000Z",
            "event": {"dataset": "nginx.access"},
            "source": {"ip": "192.0.2.10"},
            "http": {"request": {"method": "GET"}, "response": {"status_code": 200}},
            "url": {"path": "/"},
        },
    }
    sig = signature(nginx, "unknown")
    assert sig is not None
    mappings = LlmMappings([StoredMapping(9, sig.base, "", MAPPINGS["flow_4001"])])

    result = normalize(RawRow("raw_n", "event", nginx), mappings)

    assert result.row["ocsf_class"] == 4002 and result.mapping_id is None


def test_a_rule_result_that_fails_the_ocsf_check_is_handed_to_the_mapping_for_that_rule() -> None:
    mappings = LlmMappings([stored("cloud_6003", "cloudtrail_without_user", "class_6003")])
    target = raw(
        "cloudtrail_delete"
    )  # 6003 룰은 user.name이 없어 actor를 못 채워 검증에서 떨어진다

    mapped = normalize(target, mappings)
    final, row = run_module.checked_result(SETTINGS, None, target, mapped, mappings=mappings)

    assert (mapped.source, mapped.mapping_id) == ("class_6003", None)
    assert (final.source, final.mapping_id, row["ocsf_class"]) == ("llm", 1, 6003)
    assert mappings.failed == []


def test_without_a_stored_mapping_the_same_document_stays_a_class_validation_failed_event() -> None:
    target = raw("cloudtrail_delete")

    final, row = run_module.checked_result(SETTINGS, None, target, normalize(target))

    assert (row["ocsf_class"], final.outcome, final.error_code, final.source) == (
        0,
        "fallback",
        "class_validation_failed",
        "class_6003",
    )


def test_a_stored_result_that_fails_the_final_check_is_reported_and_falls_back_to_the_rules() -> (
    None
):
    bad = mapping(
        "flow_4001",
        lambda m: m["entries"].append({"target": "src_endpoint.port", "from": ["source.ip"]}),
    )
    sig = signature(HITS["suricata_flow"], "unknown")
    assert sig is not None
    mappings = LlmMappings([StoredMapping(3, sig.base, "", bad)])
    target = raw("suricata_flow")

    mapped = normalize(target, mappings)
    final, row = run_module.checked_result(SETTINGS, None, target, mapped, mappings=mappings)

    assert (final.outcome, final.error_code, final.mapping_id) == (
        "fallback",
        "unsupported_event_mapping",
        None,
    )
    assert row["ocsf_class"] == 0
    assert mappings.drain_failed() == [3]


# --- epoch 변환 ---


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("epoch_s", 1796086923, 1796086923000),
        ("epoch_s", "1796086923.5", 1796086923500),
        ("epoch_ms", 1796086923456, 1796086923456),
        ("epoch_ms", "1796086923456", 1796086923456),
    ],
)
def test_epoch_transforms_read_numbers_and_numeric_strings(
    name: str, value: Any, expected: int
) -> None:
    assert TRANSFORMS[name].convert(value) == expected


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("epoch_s", 1796086923456),  # 밀리초를 초로 읽으면 범위 밖이다
        ("epoch_ms", 1796086923),  # 초를 밀리초로 읽으면 1970년이다
        ("epoch_s", "abc"),
        ("epoch_s", "nan"),
        ("epoch_s", True),
        ("epoch_s", -5),
        ("epoch_ms", 99_999_999_999_999),
    ],
)
def test_epoch_transforms_refuse_values_that_would_give_a_wrong_time(name: str, value: Any) -> None:
    with pytest.raises(NormalizeError):
        TRANSFORMS[name].convert(value)


def test_a_mapping_can_read_an_epoch_time_field() -> None:
    changed = copy.deepcopy(HITS["suricata_flow"])
    changed["_source"]["event"]["created_epoch"] = 1796086923
    value = mapping(
        "flow_4001",
        lambda m: m["entries"][0].update({"from": ["event.created_epoch"], "transform": "epoch_s"}),
    )
    result = evaluate(RawRow("raw_x", "event", changed), value).result
    assert result is not None and result.row["ocsf"]["time"] == 1796086923000
