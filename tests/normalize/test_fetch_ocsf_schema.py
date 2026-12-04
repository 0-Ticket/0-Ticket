"""scripts/fetch_ocsf_schema.py: 가짜 HTTP로 경로, 쓰기 전 검사, 파일 모양을 본다(#328, #422)."""

import copy
import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from soc.normalize.ocsf_schema import PROFILES

SCRIPT = Path(__file__).parent.parent.parent / "scripts" / "fetch_ocsf_schema.py"
spec = importlib.util.spec_from_file_location("fetch_ocsf_schema", SCRIPT)
assert spec and spec.loader
fetch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch)


def test_references_lists_object_types_only():
    definition = {
        "attributes": {
            "a": {"type": "object_t", "object_type": "analytic"},
            "b": {"type": "string_t"},
            "c": {"type": "object_t", "object_type": "win/reg_key"},
        }
    }
    assert fetch.references(definition) == {"analytic", "win/reg_key"}


def test_every_class_the_script_fetches_is_pinned_and_vice_versa():
    # 클래스 파일과 파생 클래스 목록이 어긋나면 설정 class(#340)가 목록에 없는 클래스를 허용한다
    ocsf = SCRIPT.parent.parent / "src" / "soc" / "normalize" / "ocsf"
    pinned = {int(path.stem) for path in (ocsf / "classes").glob("*.json")}
    listed = json.loads((ocsf / "derived" / "classes.json").read_text(encoding="utf-8"))
    assert pinned == {entry["uid"] for entry in listed}
    assert len(pinned) == fetch.CLASS_COUNT


def test_unsupported_constraint_kinds_are_reported():
    known = {"attributes": {}, "constraints": {"at_least_one": ["a"], "just_one": ["b"]}}
    unknown = {"attributes": {}, "constraints": {"all_of": ["a"]}}
    assert fetch.unsupported_constraints(known) == set()
    assert fetch.unsupported_constraints(known, unknown) == {"all_of"}


BASE = {
    "uid": 0,
    "name": "base_event",
    "description": "hand – 설명",
    "attributes": {"a": {"type": "object_t", "object_type": "win/reg_key"}},
}
REGISTRY = {"uid": 201001, "name": "registry_key_activity", "extension": "win", "attributes": {}}
REG_KEY = {"name": "reg_key", "extension": "win", "attributes": {}}


def _server() -> dict:
    """경로 → 응답. 클래스 2개와 객체 1개짜리 가짜 서버."""
    return {
        "profiles": {name: {} for name in PROFILES},
        "classes": [{"name": "base_event"}, {"name": "registry_key_activity", "extension": "win"}],
        "objects": [{"name": "reg_key", "extension": "win"}],
        "classes/base_event": copy.deepcopy(BASE),
        "classes/win/registry_key_activity": copy.deepcopy(REGISTRY),
        "objects/win/reg_key": copy.deepcopy(REG_KEY),
    }


@pytest.fixture
def small_counts(monkeypatch):
    """가짜 서버의 크기에 맞춘 기대 개수."""
    monkeypatch.setattr(fetch, "CLASS_COUNT", 2)
    monkeypatch.setattr(fetch, "OBJECT_COUNT", 1)


def _out(tmp_path: Path) -> Path:
    """이전에 받은 것이 있는 출력 폴더."""
    (tmp_path / "classes").mkdir()
    (tmp_path / "classes" / "9.json").write_text("old", encoding="utf-8")
    (tmp_path / "objects.json").write_text("old", encoding="utf-8")
    return tmp_path


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _run(out: Path, server: dict, requests: list | None = None) -> int:
    def handle(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        path = request.url.path.removeprefix("/api/1.9.0/")
        answer = server.get(path, 404)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer)
        return httpx.Response(200, json=answer)

    return fetch.main(transport=httpx.MockTransport(handle), out=out)


@pytest.mark.usefixtures("small_counts")
def test_fetches_every_listed_definition_and_writes_utf8_lf(tmp_path: Path) -> None:
    out = _out(tmp_path)
    requests: list[httpx.Request] = []

    assert _run(out, _server(), requests) == 0

    details = [r for r in requests if r.url.path.count("/") > 3]
    assert sorted(r.url.path.removeprefix("/api/1.9.0/") for r in details) == [
        "classes/base_event",
        "classes/win/registry_key_activity",
        "objects/win/reg_key",
    ]
    assert {r.url.params["profiles"] for r in details} == {",".join(PROFILES)}
    assert sorted(_snapshot(out)) == ["classes/0.json", "classes/201001.json", "objects.json"]
    base = (out / "classes" / "0.json").read_bytes()
    assert base == (json.dumps(BASE, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode()
    assert json.loads((out / "objects.json").read_text(encoding="utf-8")) == {
        "win/reg_key": REG_KEY
    }


@pytest.mark.parametrize(
    "break_server",
    [
        lambda s: s["profiles"].pop("cloud"),
        lambda s: s["profiles"].update(new_profile={}),
        lambda s: s["classes"].pop(),
        lambda s: s["classes"].append({"name": "base_event"}),
        lambda s: s["objects"].append({"name": "extra"}),
        lambda s: s["objects"].clear(),
        lambda s: s["classes/base_event"].update(constraints={"all_of": ["a"]}),
        lambda s: s["objects/win/reg_key"].update(constraints={"all_of": ["a"]}),
        lambda s: s.update({"objects/win/reg_key": 500}),
        lambda s: s.update({"classes/win/registry_key_activity": 404}),
        lambda s: s.update({"profiles": httpx.ConnectError("hand")}),
        lambda s: s.update({"objects/win/reg_key": httpx.ReadTimeout("hand")}),
        lambda s: s["classes/base_event"].update(name="other"),
        lambda s: s["objects/win/reg_key"].pop("extension"),
        lambda s: s["classes/base_event"].update(uid=201001),
        lambda s: s["classes/base_event"].update(uid="../../x"),
        lambda s: s["classes/base_event"]["attributes"]["a"].update(object_type="missing"),
    ],
    ids=[
        "profile_missing",
        "profile_extra",
        "class_count_short",
        "class_listed_twice",
        "object_count_long",
        "object_list_empty",
        "unknown_class_constraint",
        "unknown_object_constraint",
        "one_request_500",
        "one_request_404",
        "connect_error",
        "read_timeout",
        "response_name_differs",
        "response_extension_differs",
        "duplicate_class_uid",
        "class_uid_not_an_integer",
        "dangling_object_reference",
    ],
)
def test_any_failure_writes_nothing(small_counts, tmp_path: Path, break_server) -> None:
    out = _out(tmp_path)
    before = _snapshot(out)
    server = _server()
    break_server(server)

    assert _run(out, server) != 0

    assert _snapshot(out) == before
