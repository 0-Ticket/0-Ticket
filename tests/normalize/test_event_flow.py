"""이벤트의 클래스 결정, Base Event 폴백, 엔티티를 손으로 만든 샘플로 확인한다(#423).

샘플은 tests/fixtures/normalize/event_samples.json이다. 저장 없이 정규화 실행기의 검사까지 태운다.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from soc.asset_lookup import AssetLookupError
from soc.contracts import to_epoch_ms
from soc.ids import new_id
from soc.normalize import run as run_module
from soc.normalize.config import Settings
from soc.normalize.errors import NormalizeError
from soc.normalize.event_tables import load_event_tables
from soc.normalize.mapping import RawRow, Result, normalize
from soc.normalize.ocsf_schema import validate_event_ocsf
from soc.normalize.tables import MappingTableError

FIXTURE = Path(__file__).parent.parent / "fixtures" / "normalize" / "event_samples.json"
CASES = {case["case"]: case for case in json.loads(FIXTURE.read_text(encoding="utf-8"))}
STORED = [name for name, case in CASES.items() if "error" not in case["expect"]]
FAILED = [name for name, case in CASES.items() if "error" in case["expect"]]
SETTINGS = Settings(
    batch_size=200, lease_seconds=600, connect_timeout_seconds=5, asset_statement_timeout_ms=5000
)


@pytest.fixture(autouse=True)
def no_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_module, "lookup_assets", lambda *args: [])


def raw_row(name: str) -> RawRow:
    return RawRow(id=new_id("raw"), kind="event", original=CASES[name]["original"])


def checked(name: str) -> tuple[Result, dict[str, Any]]:
    """실행기가 저장하기 직전의 결과: 변환, OCSF·계약 검증, 필요하면 Base Event 폴백."""
    raw = raw_row(name)
    return run_module.checked_result(SETTINGS, None, raw, normalize(raw))


@pytest.mark.parametrize("name", STORED)
def test_sample_gets_its_class_quality_and_entities(name: str) -> None:
    expect = CASES[name]["expect"]

    result, row = checked(name)

    assert result.kind == "event"
    validate_event_ocsf(row["ocsf"])
    assert row["ocsf_class"] == row["ocsf"]["class_uid"] == expect["class_uid"]
    assert (result.outcome, result.error_code, result.source) == (
        expect["outcome"],
        expect["error_code"],
        expect["source"],
    )
    assert [[e["type"], e["role"], e["value"]] for e in row["entities"]] == expect["entities"]
    # 룰은 프로필을 선언하지 않으므로 프로필 속성(cloud)을 채우지 않는다
    assert "profiles" not in row["ocsf"]["metadata"]
    assert "cloud" not in row["ocsf"]
    if "time" in expect:
        assert row["time"] == to_epoch_ms(datetime.fromisoformat(expect["time"]))


@pytest.mark.parametrize("name", FAILED)
def test_sample_that_cannot_even_be_a_base_event_fails(name: str) -> None:
    with pytest.raises(NormalizeError) as raised:
        checked(name)

    assert raised.value.code == CASES[name]["expect"]["error"]


@pytest.mark.parametrize("name", list(CASES))
def test_no_event_ever_becomes_an_alert(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: Any) -> None:
        raise AssertionError("이벤트에 알럿 폴백을 불렀다")

    monkeypatch.setattr(run_module, "fallback_alert", forbidden)

    try:
        result, _ = checked(name)
    except NormalizeError:
        return
    assert result.kind == "event"


@pytest.mark.parametrize("name", ["cloudtrail_without_user_name", "cloudtrail_index"])
def test_a_lookup_failure_is_not_turned_into_a_fallback(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """일시 오류는 failed로 남아 재시도한다(D-059). 검증 실패만 Base Event가 된다."""

    def broken(*args: Any) -> None:
        raise AssetLookupError

    monkeypatch.setattr(run_module, "lookup_assets", broken)

    with pytest.raises(AssetLookupError):
        checked(name)


def test_copied_header_lines_are_masked_in_the_ocsf_document() -> None:
    _, row = checked("nginx_with_a_cookie_line_in_a_copied_field")

    assert row["ocsf"]["http_request"]["user_agent"] == "HandAgent/1.0\nCookie: [REDACTED]"
    assert "hand-made-value" not in json.dumps(row["ocsf"])


def test_the_original_is_not_modified_by_a_fallback() -> None:
    before = json.dumps(CASES["filebeat_modsecurity_broken_time_stamp"]["original"], sort_keys=True)

    checked("filebeat_modsecurity_broken_time_stamp")

    after = json.dumps(CASES["filebeat_modsecurity_broken_time_stamp"]["original"], sort_keys=True)
    assert after == before


def test_issued_is_not_a_source_table_name(tmp_path: Path) -> None:
    """normalize_status.source = issued는 근거 발급의 표시라 소스 표가 쓰지 못한다."""
    (tmp_path / "4002.yaml").write_text(
        "class_uid: 4002\nsummary: [activity_name]\nentries: []\n", encoding="utf-8"
    )
    (tmp_path / "issued.yaml").write_text(
        "class_uid: 4002\ndetect:\n  - field: [event.module]\n    equals: x\nentries: []\n",
        encoding="utf-8",
    )

    with pytest.raises(MappingTableError, match=r"^issued\.yaml: 소스 표 이름"):
        load_event_tables(tmp_path)


def test_the_http_class_table_declares_no_entities_of_its_own() -> None:
    """엔티티 규칙은 common.yaml 하나이고 소스 표가 더한다(D-059, D-062)."""
    assert load_event_tables().classes[4002].entities == ()
