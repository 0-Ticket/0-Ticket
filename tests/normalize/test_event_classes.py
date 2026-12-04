"""Event로 저장할 수 있는 클래스가 정의 파일, DB CHECK, 계약, 시드 생성에서 같은지 본다(#422)."""

import json
import re
from pathlib import Path

import pytest

from soc.db.migrate import MIGRATIONS_DIR
from soc.normalize import ocsf_schema
from soc.normalize.mapping import seed_event_ocsf

OCSF_DIR = Path(ocsf_schema.__file__).parent / "ocsf"
CONTRACT = Path(__file__).parent.parent.parent / "contracts" / "event.schema.json"
# 알럿 전용 클래스(2004)는 events에 저장하지 않는다
ALLOWED = sorted({int(path.stem) for path in (OCSF_DIR / "classes").glob("*.json")} - {2004})


def test_allowed_classes_are_every_pinned_class_but_the_alert_class() -> None:
    assert len(ALLOWED) == 86


def test_the_latest_events_class_check_lists_the_allowed_classes() -> None:
    texts = [path.read_text(encoding="utf-8") for path in sorted(MIGRATIONS_DIR.glob("*.sql"))]
    check = re.compile(
        r"ADD CONSTRAINT events_ocsf_class_uid_check\s+"
        r"CHECK \(\(ocsf ->> 'class_uid'\) IN \(([^)]*)\)\)"
    )
    latest = [found for text in texts for found in check.findall(text)][-1]
    assert sorted(int(value) for value in re.findall(r"'(\d+)'", latest)) == ALLOWED


def test_the_event_contract_enum_lists_the_allowed_classes() -> None:
    schema = json.loads(CONTRACT.read_text(encoding="utf-8"))
    assert schema["properties"]["class_uid"]["enum"] == ALLOWED


@pytest.mark.parametrize("class_uid", ALLOWED)
def test_the_seed_builder_takes_each_category_from_the_definition(class_uid: int) -> None:
    # 확장 클래스 번호는 확장 번호 * 100000 + 카테고리 * 1000 + 클래스다
    assert seed_event_ocsf({"class_uid": class_uid}, 1, "m")["category_uid"] == (
        class_uid % 100_000 // 1000
    )
