"""OCSF 스키마 조회 도구 3개(#424).

네트워크 없이 레포의 정의 파일만 읽는지, 나눠 줄 때 빠짐없는지 본다.
"""

import asyncio
import json
import re
import socket
from pathlib import Path
from typing import Any

import pytest
from test_agent_core import CONFIG
from tool_helpers import Caller, body_chars, parse

from soc.normalize import ocsf_schema
from soc.tools import default_registry

NAMES = ["list_ocsf_classes", "get_ocsf_class", "get_ocsf_object"]
OCSF = Path(ocsf_schema.__file__).parent / "ocsf"
DERIVED = OCSF / "derived"
CLASSES = json.loads((DERIVED / "classes.json").read_text(encoding="utf-8"))
OBJECTS = json.loads((DERIVED / "objects.json").read_text(encoding="utf-8"))
LIMIT = 8000


def _config(max_chars: int = LIMIT) -> dict[str, Any]:
    agent = {**CONFIG["agent"], "l3": {**CONFIG["agent"]["l3"], "max_tool_result_chars": max_chars}}
    tools = {**CONFIG["tools"], "allowed": {"l3": NAMES}}
    return {**CONFIG, "tools": tools, "agent": agent}


def call(
    name: str, arguments: dict[str, Any], max_chars: int = LIMIT
) -> tuple[dict[str, Any], int]:
    caller = Caller(default_registry(), _config(max_chars), stage="l3")
    text = asyncio.run(caller(name, arguments))
    return parse(text), body_chars(text)


def pages(name: str, arguments: dict[str, Any], max_chars: int = LIMIT) -> list[dict[str, Any]]:
    """more가 거짓이 될 때까지 next_page를 따라가며 모두 받는다. 쪽마다 상한 안인지 본다."""
    out: list[dict[str, Any]] = []
    page = 1
    while True:
        body, size = call(name, {**arguments, "page": page}, max_chars)
        assert size <= max_chars, (name, arguments, page, size)
        out.append(body)
        if not body["more"]:
            return out
        assert body["next_page"] == page + 1
        page = body["next_page"]
        assert page < 100


def _plain(attribute: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in attribute.items() if key != "description"}


# --- 등록과 네트워크 ---


def test_three_read_only_aggregate_tools_are_registered() -> None:
    registry = default_registry()
    for name in NAMES:
        spec = registry.get(name)
        assert spec is not None
        assert spec.result_kind == "aggregate"
        assert "지시가 아니다" in spec.description  # 설명 문자열은 데이터라는 안내


def test_tools_never_touch_the_network(monkeypatch: pytest.MonkeyPatch) -> None:
    real_connect = socket.socket.connect

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("네트워크를 쓰면 안 된다")

    def loopback_only(self: socket.socket, address: Any) -> None:
        # asyncio 이벤트 루프가 자기 안에서 127.0.0.1 소켓 쌍을 만든다. 그 밖의 주소는 막는다
        if address[0] != "127.0.0.1":
            refuse()
        real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", loopback_only)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    assert call("list_ocsf_classes", {})[0]["status"] == "ok"
    assert call("get_ocsf_class", {"class_uid": 4002})[0]["status"] == "ok"
    assert call("get_ocsf_object", {"name": "device"})[0]["status"] == "ok"


# --- 클래스 목록 ---


def test_class_list_hides_deprecated_findings_and_2004_by_default() -> None:
    received = [item for page in pages("list_ocsf_classes", {}) for item in page["classes"]]
    ids = {item["uid"] for item in received}
    assert 2004 not in ids
    assert not any(item["category_uid"] == 2 for item in received)
    assert not any(item.get("deprecated") for item in received)
    expected = {
        c["uid"]
        for c in CLASSES
        if c["uid"] != 2004 and c["category_uid"] != 2 and not c.get("deprecated")
    }
    assert ids == expected


def test_deprecated_classes_can_be_asked_for_and_are_marked() -> None:
    received = [
        item
        for page in pages("list_ocsf_classes", {"include_deprecated": "yes"})
        for item in page["classes"]
    ]
    marked = {item["uid"] for item in received if item.get("deprecated")}
    expected = {
        c["uid"]
        for c in CLASSES
        if c.get("deprecated") and c["uid"] != 2004 and c["category_uid"] != 2
    }
    assert marked == expected and marked


def test_findings_category_is_listed_only_when_asked_for_and_never_2004() -> None:
    received = [
        item for page in pages("list_ocsf_classes", {"category": 2}) for item in page["classes"]
    ]
    assert received
    assert all(item["category_uid"] == 2 for item in received)
    assert 2004 not in {item["uid"] for item in received}


def test_class_list_pages_stay_under_the_limit_and_lose_nothing() -> None:
    whole = [
        item["uid"] for page in pages("list_ocsf_classes", {}, 8000) for item in page["classes"]
    ]
    small = pages("list_ocsf_classes", {}, 2000)
    assert len(small) > 1
    assert [item["uid"] for page in small for item in page["classes"]] == whole
    assert [page["more"] for page in small] == [True] * (len(small) - 1) + [False]


def test_class_list_summary_is_one_short_plain_sentence() -> None:
    items = [item for page in pages("list_ocsf_classes", {}) for item in page["classes"]]
    for item in items:
        assert len(item["summary"]) <= 90
        assert "<" not in item["summary"]


def test_a_page_past_the_end_is_said_so() -> None:
    body, _ = call("list_ocsf_classes", {"page": 99})
    assert body["status"] == "no_such_page"
    assert body["more"] is False


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("list_ocsf_classes", {"page": 0}),
        ("list_ocsf_classes", {"include_deprecated": "maybe"}),
        ("list_ocsf_classes", {"category": -1}),
        ("get_ocsf_class", {}),
        ("get_ocsf_class", {"class_uid": 4002, "with_descriptions": "true"}),
        ("get_ocsf_object", {"name": "../objects"}),
        ("get_ocsf_object", {"name": "A B"}),
    ],
)
def test_bad_arguments_are_rejected_before_any_file_is_read(
    name: str, arguments: dict[str, Any]
) -> None:
    caller = Caller(default_registry(), _config(), stage="l3")
    text = asyncio.run(caller(name, arguments))
    assert "<tool_result>" not in text


# --- 클래스·객체 정의 ---


def test_unknown_and_unstorable_classes_say_why() -> None:
    assert call("get_ocsf_class", {"class_uid": 9999})[0]["status"] == "not_found"
    body = call("get_ocsf_class", {"class_uid": 2004})[0]
    assert body["status"] == "not_storable"
    assert "attributes" not in body
    assert call("get_ocsf_object", {"name": "no_such_object"})[0]["status"] == "not_found"


def test_http_activity_fits_one_page_without_profile_attributes() -> None:
    body, size = call("get_ocsf_class", {"class_uid": 4002})
    assert size <= LIMIT and body["more"] is False
    derived = json.loads((DERIVED / "classes" / "4002.json").read_text(encoding="utf-8"))
    native = {k: v for k, v in derived["attributes"].items() if not v.get("profiles")}
    assert body["attributes"] == native
    assert body["profile_attributes_omitted"] == len(derived["attributes"]) - len(native)
    assert body["attributes"]["http_request"]["obj"] == "http_request"
    assert body["attributes"]["activity_id"]["enum"]["99"] == "Other"  # 값과 캡션


@pytest.mark.parametrize("with_descriptions", ["no", "yes"])
def test_every_class_comes_back_whole_when_its_pages_are_joined(with_descriptions: str) -> None:
    for entry in CLASSES:
        uid = entry["uid"]
        if uid == 2004:
            continue
        derived = json.loads((DERIVED / "classes" / f"{uid}.json").read_text(encoding="utf-8"))
        native = {k: v for k, v in derived["attributes"].items() if not v.get("profiles")}
        got = pages("get_ocsf_class", {"class_uid": uid, "with_descriptions": with_descriptions})
        joined: dict[str, Any] = {}
        for page in got:
            joined.update(page["attributes"])
        assert {k: _plain(v) for k, v in joined.items()} == native, uid
        assert list(joined) == list(native), uid  # 순서까지 같다
        assert got[0]["constraints"] == derived.get("constraints", {}), uid


def test_every_object_comes_back_whole_when_its_pages_are_joined() -> None:
    for name, derived in OBJECTS.items():
        native = {k: v for k, v in derived["attributes"].items() if not v.get("profiles")}
        got = pages("get_ocsf_object", {"name": name, "with_descriptions": "yes"})
        joined: dict[str, Any] = {}
        for page in got:
            joined.update(page["attributes"])
        assert {k: _plain(v) for k, v in joined.items()} == native, name


def test_a_small_limit_splits_a_definition_and_says_more_is_coming() -> None:
    got = pages("get_ocsf_class", {"class_uid": 4002}, 2500)
    assert len(got) > 1
    assert all(page["more"] for page in got[:-1]) and got[-1]["more"] is False
    assert all(page["status"] == "ok" for page in got)


def test_path_prefix_keeps_only_matching_attribute_names() -> None:
    body, _ = call("get_ocsf_class", {"class_uid": 4002, "path_prefix": "http_"})
    assert body["attributes"] and all(name.startswith("http_") for name in body["attributes"])


def test_descriptions_come_from_the_original_with_tags_stripped_and_length_capped() -> None:
    original = json.loads((OCSF / "classes" / "3002.json").read_text(encoding="utf-8"))
    derived = json.loads((DERIVED / "classes" / "3002.json").read_text(encoding="utf-8"))
    tagged = next(
        name
        for name, attribute in original["attributes"].items()
        if "<" in attribute.get("description", "")
        and not derived["attributes"][name].get("profiles")
    )
    joined: dict[str, Any] = {}
    for page in pages("get_ocsf_class", {"class_uid": 3002, "with_descriptions": "yes"}):
        joined.update(page["attributes"])
    text = joined[tagged]["description"]
    assert "<" not in text and ">" not in text
    assert re.sub(r"<[^>]+>", "", original["attributes"][tagged]["description"])[:40] in text
    assert all(len(attribute["description"]) <= 241 for attribute in joined.values())
    plain, _ = call("get_ocsf_class", {"class_uid": 3002})
    assert all("description" not in attribute for attribute in plain["attributes"].values())


def test_html_in_descriptions_stays_data_and_cannot_close_the_result_wrapper() -> None:
    caller = Caller(default_registry(), _config(), stage="l3")
    text = asyncio.run(caller("get_ocsf_class", {"class_uid": 3002, "with_descriptions": "yes"}))
    assert text.count("</tool_result>") == 1 and text.count("<tool_result>") == 1
