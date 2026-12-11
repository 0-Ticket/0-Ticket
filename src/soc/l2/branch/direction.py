"""Alert·Hunt 하나의 방향을 읽고 공격자 쪽 엔티티만 연결 근거로 고른다(#453, D-103, #473, D-107).

`role`은 공격자 쪽을 뜻하지 않는다. 나간 연결(outbound)에서 `src`는 우리 자산이고 상대는 `dst`다.
그래서 먼저 방향을 읽고, 그 방향에서 바깥쪽인 역할만 연결 근거로 쓴다.

`role`은 **패킷** 기준이라 Suricata 응답 쪽 알럿에서 뒤집힌다. 정규화가 `details.flow`에 연결
양 끝을 남겼으면(#473) 역할이 아니라 그 값으로 방향과 IP 키를 고른다. 시작한 쪽이 곧 공격자는 아니다
(C2로 나간 연결은 침해된 우리 호스트가 시작한다). 그래서 flow는 "어느 쪽이 시작했는가"만 알려 주고,
공격자 쪽을 고르는 규칙(자산 조회 → 공인 IP)은 D-103 그대로 두되 패킷 끝이 아니라 flow 끝에 쓴다.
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
# details.flow를 쓰는 소스. 다른 소스에 이 키가 있어도 읽지 않는다(#473, D-107).
_FLOW_SOURCE = "suricata"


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
    flow = flow_ends(details)
    if flow is not None:
        return _flow_direction(flow, assets)
    return _guess(entities, assets)


def join_keys(
    entities: list[dict[str, Any]],
    assets: list[dict[str, Any]],
    details: dict[str, Any] | None,
) -> dict[tuple[str, str], str]:
    """연결 근거로 쓸 (type, 정규화 값) → 강도(`trusted`·`weak`)를 돌려준다.

    방향이 분명하면 바깥쪽 역할이 `trusted`, 방향을 모르면 `src`가 `weak`다. 계정·역할
    이름(`actor`)은 언제나 `weak`고, 피해 대상(`target`)과 역할 없는 엔티티는 넣지 않는다.

    `details.flow`를 쓸 수 있으면 **IP 키는 역할이 아니라 flow가 정한다**(#473). 들어온 연결이면
    시작한 쪽, 나간 연결이면 받은 쪽이 공격자 쪽이고, 방향을 모르면 시작한 쪽이 `weak`다. 응답 쪽
    알럿의 패킷 `src`(우리 서버)가 키가 되지 않아, 서로 다른 공격자가 같은 서버 IP로 묶이지 않는다.
    IP가 아닌 엔티티(도메인·계정 등)는 flow가 정한 방향으로 기존 역할 규칙을 그대로 따른다.
    """
    direction = orientation(entities, assets, details)
    outside = _OUTSIDE_ROLE.get(direction)
    flow = flow_ends(details)
    keys: dict[tuple[str, str], str] = {}
    if flow is not None:
        started, received = flow
        attacker = received if direction == OUTBOUND else started
        keys[("ip", attacker)] = WEAK if direction == UNKNOWN else TRUSTED
    for entity in entities:
        if flow is not None and entity["type"] == "ip" and _normalized(entity) in flow:
            # 연결 양 끝의 IP 키는 flow가 정했다. 패킷 역할로 다시 넣으면 뒤집힌 알럿에서 우리
            # 쪽이 키가 된다. 양 끝이 아닌 IP(예: URL 호스트가 IP 리터럴)는 기존 규칙을 따른다.
            continue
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


def flow_ends(details: dict[str, Any] | None) -> tuple[str, str] | None:
    """`details.flow`의 (시작한 쪽, 받은 쪽) 정규화 IP. 쓸 수 없으면 None(#473, D-107).

    정규화가 양 끝이 모두 유효할 때만 남기지만, DB에서 읽은 값이고 소스가 바뀔 수 있으므로 여기서
    다시 검사한다(`docs/security.md` "밖에서 온 문자열"). 한쪽만 있거나 IP가 아니면 쓰지 않고,
    그 알럿은 기존 추정 경로로 간다.

    Args:
        details: Alert details. Hunt는 None이다.
    """
    if (details or {}).get("source_kind") != _FLOW_SOURCE:
        return None
    flow = (details or {}).get("flow")
    if not isinstance(flow, dict):
        return None
    ends = []
    for key in ("src", "dst"):
        value = flow.get(key)
        if not isinstance(value, str) or not _is_ip(value):
            return None
        ends.append(normalize_entity_value("ip", value))
    return ends[0], ends[1]


def _flow_direction(flow: tuple[str, str], assets: list[dict[str, Any]]) -> str:
    """flow 양 끝에 자산 조회와 공인 IP를 적용해 들어온 것인지 나간 것인지 읽는다(#473).

    한쪽만 우리 자산이면 방향이 정해진다. **양 끝이 모두 우리 자산이면 unknown이다**: flow는 연결의
    두 끝을 정확히 가리키므로 둘 다 우리 것이면 바깥쪽이 없다는 뜻이고, 거기서 공인 IP로 한쪽을
    고르면 **우리 자산이 trusted 공격자 키**가 되어 D-103이 막은 합침이 되살아난다(공인 IP를 쓰는
    DMZ 호스트가 그렇다). 양 끝 모두 우리 자산이 아닐 때만 공인 IP로 넘어간다.

    `_guess`는 같은 상황에서 공인 IP로 넘어간다. 거기서는 역할별 엔티티 목록이 연결의 두 끝이라는
    보장이 없어 "둘 다 우리 것"을 단정할 수 없기 때문이다. 그 차이는 의도한 것이다.
    """
    started, received = flow
    ours = {(asset["entity"]["type"], asset["entity"]["value"]) for asset in assets}
    inside_started, inside_received = ("ip", started) in ours, ("ip", received) in ours
    if inside_started != inside_received:
        return OUTBOUND if inside_started else INBOUND
    if inside_started and inside_received:
        return UNKNOWN
    remote_started, remote_received = _is_public(started), _is_public(received)
    if remote_started != remote_received:
        return INBOUND if remote_started else OUTBOUND
    return UNKNOWN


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


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value.strip())
    except ValueError:
        return False
    return True


def _is_public(value: str) -> bool:
    """문서용·사설 대역은 공인 IP가 아니다. 그래서 샘플은 이 가지를 밟지 못한다."""
    try:
        return ipaddress.ip_address(value).is_global
    except ValueError:
        return False


def _is_public_ip(entity: dict[str, Any]) -> bool:
    """문서용·사설 대역은 공인 IP가 아니다. 그래서 샘플은 이 가지를 밟지 못한다."""
    if entity["type"] != "ip":
        return False
    return _is_public(_normalized(entity))
