"""OCSF 1.9.0 클래스·객체 정의 전체를 프로필 속성까지 공식 API에서 받아 ocsf/에 고정한다.

    uv run python scripts/fetch_ocsf_schema.py
    uv run python scripts/derive_ocsf_schema.py   # 받은 뒤 파생 정의도 다시 만든다

출처와 방법은 src/soc/normalize/ocsf/SOURCE.md에 있다.
받은 정의는 직접 고치지 않고 이 스크립트로 다시 만든다.
전부 받아 검사를 통과한 뒤에만 쓴다. 하나라도 실패하면 아무것도 쓰지 않는다.
"""

import json
import sys
from pathlib import Path
from typing import Any

import httpx

from soc.normalize.ocsf_schema import PROFILES, SUPPORTED_CONSTRAINTS

API = "https://schema.ocsf.io/api/1.9.0"
# 1.9.0의 개수. Windows 확장의 클래스 7개와 객체 4개를 포함한다
CLASS_COUNT = 87
OBJECT_COUNT = 194
OUT = Path(__file__).resolve().parent.parent / "src" / "soc" / "normalize" / "ocsf"


class SchemaError(Exception):
    """서버의 응답이 고정할 수 있는 모양이 아니다."""


def get(client: httpx.Client, path: str, **params: str) -> Any:
    """API 한 건을 받는다. 2xx가 아니면 예외다.

    Args:
        client: HTTP 클라이언트.
        path: API 아래 경로. 예: "classes", "objects/win/reg_key".
        params: 질의 인자.
    """
    response = client.get(f"{API}/{path}", params=params or None)
    response.raise_for_status()
    return response.json()


def key_of(entry: dict[str, Any]) -> str:
    """목록 항목이나 정의의 상세 경로 이름. 확장은 "win/reg_key"처럼 확장 이름이 앞에 붙는다.

    Args:
        entry: name과 선택적 extension을 가진 목록 항목 또는 정의.
    """
    extension = entry.get("extension")
    return f"{extension}/{entry['name']}" if extension else entry["name"]


def references(definition: dict[str, Any]) -> set[str]:
    """정의 속성이 가리키는 객체 이름을 모은다.

    Args:
        definition: 클래스 또는 객체 정의.
    """
    return {
        attribute["object_type"]
        for attribute in definition["attributes"].values()
        if attribute.get("type") == "object_t" and "object_type" in attribute
    }


def unsupported_constraints(*definitions: dict[str, Any]) -> set[str]:
    """스키마 로더가 처리하지 않는 constraints 종류를 돌려준다.

    Args:
        definitions: 클래스·객체 정의들.
    """
    kinds = {kind for definition in definitions for kind in definition.get("constraints", {})}
    return kinds - SUPPORTED_CONSTRAINTS


def collect(client: httpx.Client) -> tuple[dict[str, Any], dict[str, Any]]:
    """클래스·객체 목록 전체의 정의를 프로필 15개를 명시해 받는다(상속은 서버가 풀어 준다).

    Args:
        client: HTTP 클라이언트.

    Returns:
        (경로 이름 → 클래스 정의, 경로 이름 → 객체 정의).

    Raises:
        SchemaError: 프로필 이름이나 개수, 응답의 이름이 기대와 다르다.
    """
    # 서버는 모르는 프로필 이름을 오류 없이 무시하므로 이름이 같은지 먼저 본다
    served = set(get(client, "profiles"))
    if served != set(PROFILES):
        raise SchemaError(f"프로필이 다르다: {sorted(served ^ set(PROFILES))}")
    profiles = ",".join(PROFILES)
    found: list[dict[str, Any]] = []
    for kind, count in (("classes", CLASS_COUNT), ("objects", OBJECT_COUNT)):
        keys = [key_of(entry) for entry in get(client, kind)]
        if len(keys) != count or len(set(keys)) != count:
            raise SchemaError(f"{kind}가 {count}개가 아니다: {len(set(keys))}개")
        definitions = {}
        for key in keys:
            definition = get(client, f"{kind}/{key}", profiles=profiles)
            if key_of(definition) != key:
                raise SchemaError(f"{kind}/{key}의 응답이 다른 정의다")
            definitions[key] = definition
        found.append(definitions)
    return found[0], found[1]


def check(classes: dict[str, Any], objects: dict[str, Any]) -> None:
    """받은 정의가 검증기가 쓸 수 있는 모양인지 본다.

    Args:
        classes: 클래스 정의.
        objects: 객체 정의.

    Raises:
        SchemaError: 클래스 번호, 객체 참조, constraints 종류 중 하나가 잘못됐다.
    """
    uids = [definition["uid"] for definition in classes.values()]
    # 번호가 파일 이름이 되므로 정수만 받는다
    if not all(type(uid) is int and uid >= 0 for uid in uids) or len(set(uids)) != len(uids):
        raise SchemaError("클래스 번호가 겹치거나 0 이상의 정수가 아니다")
    definitions = [*classes.values(), *objects.values()]
    missing = set().union(*map(references, definitions)) - objects.keys()
    if missing:
        raise SchemaError(f"받은 객체에 없는 참조: {sorted(missing)}")
    bad = unsupported_constraints(*definitions)
    if bad:
        raise SchemaError(f"스키마 로더가 처리하지 않는 constraints 종류: {sorted(bad)}")


def write(path: Path, value: Any) -> None:
    """키를 정렬한 JSON을 UTF-8·LF로 쓴다. 어느 환경에서 다시 받아도 같은 파일이 나온다.

    Args:
        path: 쓸 파일.
        value: JSON 값.
    """
    text = json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def main(transport: httpx.BaseTransport | None = None, out: Path = OUT) -> int:
    """정의를 모두 받아 검사하고 classes/<번호>.json과 objects.json을 쓴다.

    Args:
        transport: HTTP 전송. 없으면 연결 실패만 2번 다시 시도하는 기본 전송을 쓴다.
        out: 쓸 폴더.
    """
    try:
        with httpx.Client(timeout=30, transport=transport or httpx.HTTPTransport(retries=2)) as c:
            classes, objects = collect(c)
        check(classes, objects)
    except (httpx.HTTPError, SchemaError, KeyError, TypeError, ValueError) as error:
        print(f"받지 못했다. 아무것도 쓰지 않았다: {error!r}", file=sys.stderr)
        return 1
    (out / "classes").mkdir(parents=True, exist_ok=True)
    names = {f"{definition['uid']}.json": definition for definition in classes.values()}
    for name, definition in names.items():
        write(out / "classes" / name, definition)
    for path in (out / "classes").glob("*.json"):
        if path.name not in names:
            path.unlink()
    write(out / "objects.json", objects)
    print(f"classes={len(classes)} objects={len(objects)} profiles={len(PROFILES)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
