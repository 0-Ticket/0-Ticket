"""scripts/derive_ocsf_schema.py: 파생 정의의 형식과 원본 대조(--check)(#422)."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent.parent / "scripts" / "derive_ocsf_schema.py"


@pytest.fixture(scope="module")
def derive():
    spec = importlib.util.spec_from_file_location("derive_ocsf_schema", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CLASS = {
    "uid": 201001,
    "name": "registry_key_activity",
    "extension": "win",
    "caption": "Registry Key Activity",
    "category_uid": 1,
    "description": "Hand <code>sample</code> – 설명",
    "@deprecated": {"since": "1.0.0", "message": "hand"},
    "constraints": {"at_least_one": ["a", "b"]},
    "attributes": {
        "activity_id": {
            "type": "integer_t",
            "requirement": "required",
            "description": "long text",
            "enum": {"1": {"caption": "Create", "description": "long text"}},
        },
        "a": {"type": "object_t", "object_type": "win/reg_key", "requirement": "optional"},
        "b": {
            "type": "string_t",
            "requirement": "recommended",
            "is_array": True,
            "profiles": ["cloud"],
        },
        "c": {"type": "string_t", "requirement": "optional", "profiles": None},
    },
}
OBJECT = {"name": "reg_key", "extension": "win", "attributes": {}}


def _tree(root: Path) -> Path:
    (root / "classes").mkdir(parents=True)
    (root / "classes" / "201001.json").write_text(json.dumps(CLASS), encoding="utf-8")
    (root / "objects.json").write_text(json.dumps({"win/reg_key": OBJECT}), encoding="utf-8")
    return root


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_derived_files_keep_only_the_agreed_fields(derive, tmp_path: Path) -> None:
    source = _tree(tmp_path)

    assert derive.main([], source=source) == 0

    assert _load(source / "derived" / "classes.json") == [
        {
            "uid": 201001,
            "name": "win/registry_key_activity",
            "caption": "Registry Key Activity",
            "category_uid": 1,
            "description": "Hand <code>sample</code> – 설명",
            "deprecated": True,
        }
    ]
    assert _load(source / "derived" / "classes" / "201001.json") == {
        "attributes": {
            "activity_id": {"type": "integer_t", "req": "required", "enum": {"1": "Create"}},
            "a": {"obj": "win/reg_key"},
            "b": {"type": "string_t", "array": True, "req": "recommended", "profiles": ["cloud"]},
            "c": {"type": "string_t"},
        },
        "constraints": {"at_least_one": ["a", "b"]},
    }
    assert _load(source / "derived" / "objects.json") == {"win/reg_key": {"attributes": {}}}
    written = (source / "derived" / "classes.json").read_bytes()
    assert b"\r\n" not in written and "–".encode() in written


def test_check_ignores_line_endings_only(derive, tmp_path: Path) -> None:
    source = _tree(tmp_path)
    derive.main([], source=source)
    assert derive.main(["--check"], source=source) == 0

    for path in (source / "derived").rglob("*.json"):
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))

    assert derive.main(["--check"], source=source) == 0


@pytest.mark.parametrize(
    "drift",
    [
        lambda s: (s / "objects.json").write_text(
            json.dumps({"win/reg_key": {**OBJECT, "attributes": {"x": {"type": "string_t"}}}}),
            encoding="utf-8",
        ),
        lambda s: (s / "derived" / "classes" / "201001.json").write_text("{}", encoding="utf-8"),
        lambda s: (s / "derived" / "classes.json").unlink(),
        lambda s: (s / "derived" / "classes" / "9.json").write_text("{}", encoding="utf-8"),
    ],
    ids=["source_changed", "derived_edited", "derived_missing", "derived_extra"],
)
def test_check_fails_on_drift_and_writes_nothing(derive, tmp_path: Path, drift) -> None:
    source = _tree(tmp_path)
    derive.main([], source=source)
    drift(source)
    before = {p: p.read_bytes() for p in source.rglob("*.json")}

    assert derive.main(["--check"], source=source) == 1

    assert {p: p.read_bytes() for p in source.rglob("*.json")} == before


def test_generating_again_removes_files_that_no_longer_have_a_source(
    derive, tmp_path: Path
) -> None:
    source = _tree(tmp_path)
    derive.main([], source=source)
    extra = source / "derived" / "classes" / "9.json"
    extra.write_text("{}", encoding="utf-8")

    assert derive.main([], source=source) == 0

    assert not extra.exists()


def test_committed_derived_files_match_the_pinned_definitions(derive) -> None:
    assert derive.main(["--check"]) == 0
