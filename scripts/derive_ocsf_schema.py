"""고정한 OCSF 정의(ocsf/)에서 스키마 조회용 파생 정의(ocsf/derived/)를 만든다.

네트워크를 쓰지 않는다.

    uv run python scripts/derive_ocsf_schema.py          # derived/를 다시 만든다
    uv run python scripts/derive_ocsf_schema.py --check  # 커밋된 파일과 다르면 실패한다

classes.json은 클래스 목록, classes/<번호>.json과 objects.json은 설명을 뺀 줄인 정의다.
설명은 원본 정의에서 읽는다. 파생 파일은 직접 고치지 않는다.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

OCSF = Path(__file__).resolve().parent.parent / "src" / "soc" / "normalize" / "ocsf"


def reduced(definition: dict[str, Any]) -> dict[str, Any]:
    """정의에서 속성의 타입(객체 타입), 배열, 요구 수준, enum 값과 캡션, 프로필과 제약만 남긴다.

    Args:
        definition: 클래스 또는 객체 정의.
    """
    attributes = {}
    for name, attribute in definition["attributes"].items():
        if attribute["type"] == "object_t":
            item = {"obj": attribute["object_type"]}
        else:
            item = {"type": attribute["type"]}
        if attribute.get("is_array"):
            item["array"] = True
        if attribute.get("requirement", "optional") != "optional":
            item["req"] = attribute["requirement"]
        if "enum" in attribute:
            item["enum"] = {key: value.get("caption") for key, value in attribute["enum"].items()}
        if attribute.get("profiles"):
            item["profiles"] = attribute["profiles"]
        attributes[name] = item
    result = {"attributes": attributes}
    if definition.get("constraints"):
        result["constraints"] = definition["constraints"]
    return result


def listing(definition: dict[str, Any]) -> dict[str, Any]:
    """클래스 목록의 한 항목.

    Args:
        definition: 클래스 정의. 확장 클래스의 name에는 확장 이름을 붙인다.
    """
    extension = definition.get("extension")
    item = {key: definition[key] for key in ("uid", "caption", "category_uid", "description")}
    item["name"] = f"{extension}/{definition['name']}" if extension else definition["name"]
    if "@deprecated" in definition:
        item["deprecated"] = True
    return item


def render(value: Any) -> str:
    """원본 정의와 같은 모양(1칸 들여쓰기, 키 정렬)의 JSON 글자.

    Args:
        value: JSON 값.
    """
    return json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def build(source: Path) -> dict[str, str]:
    """derived/ 아래 상대 경로 → 파일 내용.

    Args:
        source: classes/와 objects.json이 있는 폴더.
    """
    classes = sorted(
        (
            json.loads(path.read_text(encoding="utf-8"))
            for path in (source / "classes").glob("*.json")
        ),
        key=lambda definition: definition["uid"],
    )
    objects = json.loads((source / "objects.json").read_text(encoding="utf-8"))
    files = {
        "classes.json": render([listing(definition) for definition in classes]),
        "objects.json": render({key: reduced(value) for key, value in objects.items()}),
    }
    for definition in classes:
        files[f"classes/{definition['uid']}.json"] = render(reduced(definition))
    return files


def main(argv: list[str] | None = None, source: Path = OCSF) -> int:
    """파생 정의를 만들거나(기본) 커밋된 파일과 대조한다(--check).

    Args:
        argv: 명령줄 인자. 없으면 sys.argv를 읽는다.
        source: 원본 정의 폴더. 결과는 그 아래 derived/다.

    Returns:
        0, 또는 --check에서 어긋난 파일이 있으면 1.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="쓰지 않고 커밋된 파일과 대조한다")
    args = parser.parse_args(argv)
    target = source / "derived"
    expected = build(source)
    existing = {path.relative_to(target).as_posix() for path in target.rglob("*.json")}
    if args.check:
        # read_text가 CRLF를 LF로 읽으므로 줄바꿈 차이는 어긋남이 아니다
        wrong = sorted(
            {
                name
                for name, text in expected.items()
                if name not in existing or (target / name).read_text(encoding="utf-8") != text
            }
            | (existing - expected.keys())
        )
        if wrong:
            print(f"derived/가 원본과 다르다({len(wrong)}개): {wrong[:10]}", file=sys.stderr)
        return 1 if wrong else 0
    for name, text in expected.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    for name in existing - expected.keys():
        (target / name).unlink()
    print(f"derived 파일 {len(expected)}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
