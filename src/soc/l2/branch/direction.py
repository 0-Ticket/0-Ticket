"""Alert·Hunt 하나의 방향을 읽고 공격자 쪽 엔티티만 연결 근거로 고른다(#453, D-103).

`role`은 공격자 쪽을 뜻하지 않는다. 나간 연결(outbound)에서 `src`는 우리 자산이고 상대는 `dst`다.
그래서 먼저 방향을 읽고, 그 방향에서 바깥쪽인 역할만 연결 근거로 쓴다.
"""

import ipaddress
from typing import Any

from soc.entities import normalize_entity_value

INBOUND = "inbound"
OUTBOUND = "outbound"
UNKNOWN = "unknown"

TRUSTED = "trusted"
WEAK = "weak"

# 방향을 믿을 수 있는 소스. 그 밖(suricata·source_kind 없는 기존 Alert·Hunt)은 추정한다.
_FIXED_DIRECTION = {"modsecurity": INBOUND, "guardduty": INBOUND}
# 방향이 분명할 때 바깥쪽인 역할
_OUTSIDE_ROLE = {INBOUND: "src", OUTBOUND: "dst"}


def orientation(
    entities: list[dict[str, Any]],
    assets: list[dict[str, Any]],
    details: dict[str, Any] | None,
) -> str:
    """이 관측이 들어온 것인지 나간 것인지 읽는다. 모르면 `unknown`."""
    kind = (details or {}).get("source_kind")
    if kind == "guardduty":
        network = (details or {}).get("network_direction")
        if network is not None:
            return network if network in (INBOUND, OUTBOUND) else UNKNOWN
    if kind in _FIXED_DIRECTION:
        return _FIXED_DIRECTION[kind]
    return _guess(entities, assets)


def join_keys(
    entities: list[dict[str, Any]],
    assets: list[dict[str, Any]],
    details: dict[str, Any] | None,
) -> dict[tuple[str, str], str]:
    """연결 근거로 쓸 (type, 정규화 값) → 강도(`trusted`·`weak`)를 돌려준다.

    방향이 분명하면 바깥쪽 역할이 `trusted`, 방향을 모르면 `src`가 `weak`다. 계정·역할
    이름(`actor`)은 언제나 `weak`고, 피해 대상(`target`)과 역할 없는 엔티티는 넣지 않는다.
    """
    direction = orientation(entities, assets, details)
    outside = _OUTSIDE_ROLE.get(direction)
    keys: dict[tuple[str, str], str] = {}
    for entity in entities:
        role = entity.get("role")
        if role is None:
            # 역할 없는 엔티티는 연결 근거가 아니다. 방향을 모를 때 outside도 None이라 먼저 막는다.
            continue
        if role == outside:
            strength = TRUSTED
        elif role == "actor" or (role == "src" and direction == UNKNOWN):
            strength = WEAK
        else:
            continue
        key = (entity["type"], _normalized(entity))
        if keys.get(key) != TRUSTED:
            keys[key] = strength
    return keys


def _guess(entities: list[dict[str, Any]], assets: list[dict[str, Any]]) -> str:
    """소스가 방향을 적지 않으면 자산 값과 공인 IP로 어느 쪽이 우리인지 추정한다."""
    ours = {(asset["entity"]["type"], asset["entity"]["value"]) for asset in assets}
    by_role = {
        role: [entity for entity in entities if entity.get("role") == role]
        for role in ("src", "dst")
    }
    inside = {
        role: any((entity["type"], _normalized(entity)) in ours for entity in found)
        for role, found in by_role.items()
    }
    if inside["src"] != inside["dst"]:
        return OUTBOUND if inside["src"] else INBOUND
    remote = {
        role: any(_is_public_ip(entity) for entity in found) for role, found in by_role.items()
    }
    if remote["src"] != remote["dst"]:
        return INBOUND if remote["src"] else OUTBOUND
    return UNKNOWN


def _normalized(entity: dict[str, Any]) -> str:
    return normalize_entity_value(entity["type"], entity["value"])


def _is_public_ip(entity: dict[str, Any]) -> bool:
    """문서용·사설 대역은 공인 IP가 아니다. 그래서 샘플은 이 가지를 밟지 못한다."""
    if entity["type"] != "ip":
        return False
    try:
        return ipaddress.ip_address(_normalized(entity)).is_global
    except ValueError:
        return False
