"""LLM이 만든 이벤트 매핑을 검사하고 원문에 적용한다. 저장한 매핑의 재사용도 여기서 한다(#424).

모델은 값이 아니라 매핑(target OCSF 경로 ← from 원문 경로 | const 상수)을 낸다. 코드가 원문에서 값을
읽어 OCSF 문서를 만들고 `ocsf_violations`로 검사한다. 모델이 시각·UUID 같은 값을 지어낼 길이 없고,
`from` 경로가 원문에 없으면 그 항목이 떨어진다. 이 모듈은 DB를 읽지 않는다. 저장한 매핑은
배치 시작 때 읽어 `LlmMappings`로 넘겨 받는다.

사유 코드(오류 목록에는 경로와 코드만 담고 원문 값은 담지 않는다. 값은 밖에서 온 문자열이다):
- ocsf_schema의 VIOLATION_CODES: required_missing, unknown_path, type_mismatch, enum_out_of_range,
  constraint_violated, profile_invalid, unknown_class
- from_missing: from의 경로가 모두 원문에 없어 항목이 떨어졌다(알림이고 실패가 아니다)
- transform_failed: 변환이 값을 읽지 못했다. transform_unknown: 등록되지 않은 변환 이름이다
- entry_invalid: from과 const를 둘 다 썼거나 둘 다 안 썼다, 또는 enum이 아닌 속성에 const를 썼다.
  target_not_allowed: 코드가 채우는 경로다
- target_conflict: 한 target이 다른 target의 부모다

shortcut: 배열 속성(`evidences[]` 등)은 target으로 못 쓴다. 필요한 소스가 생기면 그때 더한다.
"""

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from soc.normalize.errors import NormalizeError
from soc.normalize.mapping import (
    OTHER_ID,
    UNKNOWN_ID,
    RawRow,
    Result,
    _event,
    _source,
)
from soc.normalize.ocsf_schema import (
    Violation,
    class_category,
    field_definition,
    has_class_definition,
    ocsf_violations,
)
from soc.normalize.tables import _read
from soc.normalize.transforms import TRANSFORMS

SOURCE_NAME = "llm"
UNMAPPED_VALUE_CODE = "llm_unmapped_value"
# events의 class_uid CHECK가 받지 않는 클래스(D-095). 알럿 전용이다
NOT_STORABLE = frozenset({2004})
# 코드가 채우는 경로. 모델은 이 값을 내지 못한다
_CODE_FILLED = frozenset({"class_uid", "category_uid", "type_uid"})
_CODE_FILLED_PREFIXES = ("metadata.version", "metadata.product", "metadata.profiles")
# 배열 속성이어도 변환이 목록을 만드는 target
_ARRAY_TRANSFORMS = frozenset({"geo_coordinates"})
UNMATCHED_NAME_MAX = 200
# 소스 서명을 가르는 필드. dataset(또는 module)이 같아도 문서 모양이 다른 소스다
_DISCRIMINATORS = {"suricata.eve": ("suricata.eve.event_type",)}
_INDEX_DATE = re.compile(r"[-.]\d{4}[-.]\d{2}(?:[-.]\d{2})?(?:-\d+)?$")


@dataclass(frozen=True)
class Signature:
    """같은 소스·같은 모양의 문서가 공유하는 키.

    Attributes:
        base: 실패한 룰 이름, dataset(또는 module 또는 인덱스 이름), 인덱스 패턴, 판별 필드 값.
        variant: 문서의 키 집합 해시. 저장한 매핑이 읽지 못하는 변종을 따로 배울 때만 쓴다.
    """

    base: str
    variant: str


def signature(hit: dict[str, Any], rule: str) -> Signature | None:
    """원본 hit의 서명. _source가 객체가 아니면 None이다.

    Args:
        hit: raw.original(_index, _id, _source).
        rule: 실패한 룰 이름. 클래스를 못 정했으면 unknown이다.
    """
    source = hit.get("_source")
    if not isinstance(source, dict):
        return None
    index = hit.get("_index")
    family = _INDEX_DATE.sub("", index.removeprefix(".ds-")) if isinstance(index, str) else ""
    dataset = _text(source, "event.dataset") or _text(source, "event.module") or ""
    discriminator = next(
        (v for path in _DISCRIMINATORS.get(dataset, ()) if (v := _text(source, path))), ""
    )
    base = "|".join([rule, dataset or "-", family or "-", discriminator or "-"])
    return Signature(base[:300], _key_set_hash(source))


def _text(source: dict[str, Any], path: str) -> str | None:
    value = _read({"_source": source}, path)
    return value.strip()[:100] if isinstance(value, str) and value.strip() else None


def _key_set_hash(source: dict[str, Any]) -> str:
    paths: list[str] = []

    def walk(node: dict[str, Any], prefix: str) -> None:
        for key, value in node.items():
            path = f"{prefix}{key}"
            if isinstance(value, dict) and value:
                walk(value, path + ".")
            else:
                paths.append(path)

    walk(source, "")
    return hashlib.sha256("\n".join(sorted(paths)).encode("utf-8")).hexdigest()[:10]


# --- 정적 검사 ---


def mapping_violations(mapping: dict[str, Any]) -> list[Violation]:
    """원문 없이 볼 수 있는 매핑의 문제를 모은다. 비어 있으면 적용해 볼 수 있다.

    Args:
        mapping: event_mapping 계약을 통과한 매핑.
    """
    class_uid = mapping.get("class_uid")
    if (
        type(class_uid) is not int
        or class_uid in NOT_STORABLE
        or not has_class_definition(class_uid)
    ):
        return [Violation("class_uid", "unknown_class")]
    found: list[Violation] = []
    targets: list[str] = []
    for index, entry in enumerate(mapping.get("entries", [])):
        found.extend(_entry_violations(class_uid, entry, f"entries[{index}]"))
        targets.append(entry.get("target", ""))
    for target in targets:
        if any(other != target and other.startswith(target + ".") for other in targets):
            found.append(Violation(target, "target_conflict"))
    return found


def _entry_violations(class_uid: int, entry: dict[str, Any], where: str) -> list[Violation]:
    target = entry.get("target", "")
    has_from, has_const = entry.get("from") is not None, entry.get("const") is not None
    if has_from == has_const:
        return [Violation(target, "entry_invalid")]
    if entry.get("value_map") is not None and not has_from:
        return [Violation(target, "entry_invalid")]
    if target in _CODE_FILLED or target.startswith(_CODE_FILLED_PREFIXES):
        return [Violation(target, "target_not_allowed")]
    transform = entry.get("transform")
    found: list[Violation] = []
    if transform is not None and transform not in TRANSFORMS:
        found.append(Violation(target, "transform_unknown"))
    attribute, problem = _resolve_target(class_uid, target, transform)
    if problem is not None:
        return [*found, Violation(target, problem)]
    assert attribute is not None
    enum = attribute.get("enum")
    value_map = entry.get("value_map")
    if value_map is not None:
        if attribute.get("type") not in ("integer_t", "long_t") or enum is None:
            found.append(Violation(target, "type_mismatch"))
        else:
            codes = [*value_map["map"].values(), value_map["otherwise"]]
            if any(str(code) not in enum for code in codes):
                found.append(Violation(target, "enum_out_of_range"))
    elif has_const:
        # 상수는 enum 안의 값만 쓴다. 아무 문자열이나 쓰면 모델이 값을 지어낼 수 있다
        if enum is None:
            found.append(Violation(target, "entry_invalid"))
        elif str(entry["const"]) not in enum:
            found.append(Violation(target, "enum_out_of_range"))
    return found


def _resolve_target(
    class_uid: int, target: str, transform: str | None
) -> tuple[dict[str, Any] | None, str | None]:
    """target이 클래스 정의의 스칼라 속성인지 본다. (속성 정의, 문제 코드)를 돌려준다."""
    parts = target.split(".")
    attribute: dict[str, Any] | None = None
    for count in range(1, len(parts) + 1):
        attribute = field_definition(class_uid, ".".join(parts[:count]))
        if attribute is None:
            return None, "unknown_path"
        last = count == len(parts)
        if attribute.get("is_array") and not (last and transform in _ARRAY_TRANSFORMS):
            return None, "type_mismatch"
        if attribute.get("type") == "object_t" and attribute.get("object_type") == "object":
            return attribute, None  # 이름 없는 객체(unmapped 등)는 안쪽 경로를 막지 않는다
        if not last and attribute.get("type") != "object_t":
            return None, "unknown_path"
    assert attribute is not None
    if attribute.get("type") == "object_t":
        return None, "type_mismatch"
    return attribute, None


# --- 적용 ---


@dataclass
class Evaluation:
    """매핑을 원문 하나에 적용한 결과.

    Attributes:
        result: 검증을 통과한 정규화 결과. 통과하지 못했으면 None이다.
        violations: 모델에게 돌려줄 오류와 알림(from_missing 등). 경로와 코드만 담는다.
    """

    result: Result | None
    violations: list[Violation] = field(default_factory=list)


def evaluate(raw: RawRow, mapping: dict[str, Any], mapping_id: int | None = None) -> Evaluation:
    """매핑을 원문에 적용해 OCSF 문서를 만들고 검사한다. 예외를 내지 않는다.

    Args:
        raw: kind가 event인 원본.
        mapping: event_mapping 계약을 통과한 매핑.
        mapping_id: 저장한 매핑을 쓰는 경우 그 ID. 결과의 mapping_id가 된다.
    """
    static = mapping_violations(mapping)
    if static:
        return Evaluation(None, static)
    try:
        source = _source(raw)
    except NormalizeError:
        return Evaluation(None, [Violation("_source", "type_mismatch")])
    notes: list[Violation] = []
    values: dict[str, Any] = {}
    unmapped: list[str] = []
    unmatched_text: str | None = None
    for entry in mapping["entries"]:
        found = _entry_value(raw, entry, notes)
        if found is _NONE:
            continue
        value, matched = found
        if entry.get("value_map") is not None and not matched:
            unmapped.append(entry["target"])
            if entry["target"] == "activity_id" and isinstance(value, str):
                unmatched_text = value[:UNMATCHED_NAME_MAX] or None
            value = entry["value_map"]["otherwise"]
        values[entry["target"]] = value
    errors = [*notes]
    time_ms = values.pop("time", None)
    if type(time_ms) is not int:
        errors.append(Violation("time", "required_missing" if time_ms is None else "type_mismatch"))
        return Evaluation(None, errors)
    nested = _nest(values, errors)
    if nested is None:
        return Evaluation(None, errors)
    activity_id = nested.pop("activity_id", UNKNOWN_ID)
    severity_id = nested.pop("severity_id", 1)
    if activity_id == OTHER_ID and unmatched_text and "activity_name" not in nested:
        nested["activity_name"] = unmatched_text
    class_uid = mapping["class_uid"]
    result = _event(
        raw,
        source,
        class_uid,
        class_category(class_uid),
        activity_id,
        nested,
        time_ms=time_ms,
        severity_id=severity_id,
        source_name=SOURCE_NAME,
        missing=unmapped,
        error_code=UNMAPPED_VALUE_CODE if unmapped else None,
    )
    violations = ocsf_violations(result.row["ocsf"])
    if violations:
        return Evaluation(None, [*errors, *violations])
    return Evaluation(_with_mapping(result, mapping_id), errors)


_NONE = object()


def _entry_value(raw: RawRow, entry: dict[str, Any], notes: list[Violation]) -> Any:
    """항목 하나의 값. (값, 대응표에 맞았는지)를 돌려주고, 값이 없으면 _NONE이다."""
    target = entry["target"]
    if entry.get("const") is not None:
        return entry["const"], True
    transform = TRANSFORMS.get(entry["transform"]) if entry.get("transform") else None
    original = next(
        (
            value
            for path in entry["from"]
            if (value := _read(raw.original, path)) is not None
            and _usable(value, transform.accepts if transform else None)
        ),
        None,
    )
    if original is None:
        notes.append(Violation(target, "from_missing"))
        return _NONE
    value_map = entry.get("value_map")
    if value_map is not None:
        key = _key(original)
        table = {_key(k): v for k, v in value_map["map"].items()}
        if key in table:
            return table[key], True
        return original, False
    if transform is None:
        return original, True
    try:
        converted = transform.convert(original)
    except NormalizeError:
        notes.append(Violation(target, "transform_failed"))
        return _NONE
    if converted is None:
        notes.append(Violation(target, "from_missing"))
        return _NONE
    return converted, True


def _usable(value: Any, accepts: Any) -> bool:
    if accepts is not None:
        return bool(accepts(value))
    return not (isinstance(value, str) and not value.strip())


def _key(value: Any) -> str:
    """대응표 키. 대소문자를 구분하지 않고, 불리언은 true/false로 맞춘다."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip().casefold()


def _nest(values: dict[str, Any], errors: list[Violation]) -> dict[str, Any] | None:
    nested: dict[str, Any] = {}
    for path, value in values.items():
        *parents, leaf = path.split(".")
        node = nested
        for part in parents:
            child = node.setdefault(part, {})
            if not isinstance(child, dict):
                errors.append(Violation(path, "target_conflict"))
                return None
            node = child
        if isinstance(node.get(leaf), dict):
            errors.append(Violation(path, "target_conflict"))
            return None
        node[leaf] = value
    return nested


def _with_mapping(result: Result, mapping_id: int | None) -> Result:
    return Result(
        result.kind,
        result.row,
        result.outcome,
        result.error_code,
        result.missing_fields,
        result.source,
        mapping_id,
    )


# --- 저장한 매핑 재사용 ---


@dataclass(frozen=True)
class StoredMapping:
    """저장한 매핑 하나(event_llm_mappings의 active 행)."""

    id: int
    signature: str
    variant: str
    mapping: dict[str, Any]


class LlmMappings:
    """배치 하나가 쓰는 활성 매핑 모음. normalize()가 룰 다음, Base Event 앞에서 찾아 쓴다.

    normalize()는 DB를 읽지 않으므로 호출하는 쪽이 배치 시작 때 읽어 넘긴다. 재사용이 실패한
    매핑 ID는 failed에 모이고, 호출하는 쪽이 비워 가며 DB에 기록한다.
    """

    def __init__(self, stored: Iterable[StoredMapping] = ()) -> None:
        self._by_key = {(m.signature, m.variant): m for m in stored}
        self.failed: list[int] = []

    def __len__(self) -> int:
        return len(self._by_key)

    def find(self, sig: Signature) -> StoredMapping | None:
        """변종 해시가 같은 매핑을 먼저, 없으면 변종 없는 매핑을 돌려준다."""
        return self._by_key.get((sig.base, sig.variant)) or self._by_key.get((sig.base, ""))

    def drain_failed(self) -> list[int]:
        """재사용이 실패한 매핑 ID를 돌려주고 비운다."""
        failed, self.failed = self.failed, []
        return failed

    def reuse(self, raw: RawRow, rule: str) -> Result | None:
        """저장한 매핑으로 정규화한다. 맞는 매핑이 없거나 적용이 실패하면 None이다."""
        sig = signature(raw.original, rule)
        stored = self.find(sig) if sig is not None else None
        if stored is None:
            return None
        evaluated = evaluate(raw, stored.mapping, stored.id)
        if evaluated.result is None:
            self.failed.append(stored.id)
        return evaluated.result
