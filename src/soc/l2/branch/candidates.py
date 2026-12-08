"""후보 Incident의 Alert를 모델 입력용 문맥으로 줄인다(#440)."""

import ipaddress
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urlsplit

import psycopg

from soc.contracts import to_epoch_ms
from soc.entities import normalize_entity_value

_LIST_CAP = 5
_TEXT_CAP = 120
_HOSTS_CAP = 10
_NOT_HOSTNAME = frozenset(chr(code) for code in (9, 10, 13, 32, 35, 47, 63, 64, 92))


def candidate_context(conn: psycopg.Connection, incident: dict[str, Any]) -> dict[str, Any]:
    """후보에 연결된 모든 Alert에서 비교용 문맥을 한 번의 조회로 만든다.

    읽는 값은 id·time·title·entities와 OCSF의 `finding_info.types`·`related_analytics`뿐이다.
    """
    rows = conn.execute(
        """SELECT a.id, a.time, a.title, a.entities,
        a.ocsf #> '{finding_info,types}', a.ocsf #> '{finding_info,related_analytics}'
        FROM alerts a WHERE a.id IN (
            SELECT unnest(t.alert_ids) FROM tickets t WHERE t.id = ANY(%s))""",
        (incident["ticket_ids"],),
    ).fetchall()
    alerts = [
        {
            "id": alert_id,
            "time": to_epoch_ms(time),
            "title": title,
            "entities": entities,
            "types": types,
            "analytics": analytics,
        }
        for alert_id, time, title, entities, types, analytics in rows
    ]
    return summarize_alerts(alerts, incident.get("entities") or [])


def summarize_alerts(
    alerts: Iterable[Mapping[str, Any]], incident_entities: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """Alert 행(시각은 epoch 밀리초)을 후보 문맥 필드로 줄인다. 빈 값은 키를 뺀다.

    Alert는 관측 시각 내림차순, 동률이면 ID순으로 보고, 중복을 뺀 뒤 상한을 적용한다.
    """
    ordered = sorted(alerts, key=lambda alert: (-alert["time"], alert["id"]))
    result: dict[str, Any] = {}
    if ordered:
        result["first_seen_at"] = min(alert["time"] for alert in ordered)
        result["last_seen_at"] = max(alert["time"] for alert in ordered)
    hosts = tuple(
        sorted(
            {
                normalize_entity_value("host", entity["value"])
                for alert in ordered
                for entity in alert["entities"]
                if entity.get("type") == "host" and entity.get("role") == "target"
            }
        )[:_HOSTS_CAP]
    )
    destinations = _unique(
        _hostname(entity)
        for entities in [*(alert["entities"] for alert in ordered), incident_entities]
        for entity in entities
        if entity.get("role") == "dst"
    )
    attack_types: list[str | None] = []
    detection_names: list[str | None] = []
    for alert in ordered:
        types = alert["types"] if isinstance(alert["types"], list) else []
        analytics = alert["analytics"] if isinstance(alert["analytics"], list) else []
        attack_types.extend(_clip(item) for item in types)
        detection_names.extend(
            _clip(item.get("name")) for item in analytics if isinstance(item, dict)
        )
        if not types and not analytics:
            detection_names.append(_clip(alert["title"]))
    fields = {
        "target_hosts": hosts,
        "destinations": _unique(item for item in destinations if item not in hosts),
        "attack_types": _unique(attack_types),
        "detection_names": _unique(detection_names),
    }
    result.update({key: value for key, value in fields.items() if value})
    return result


def _unique(items: Iterable[str | None]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(item for item in items if item))[:_LIST_CAP]


def _clip(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()[:_TEXT_CAP]


def _hostname(entity: Mapping[str, Any]) -> str | None:
    """도메인·URL 엔티티의 hostname만 돌려준다. IP 리터럴과 긴 값은 버린다."""
    value = entity.get("value")
    if entity.get("type") not in ("domain", "url") or not isinstance(value, str):
        return None
    text = value.strip()
    try:
        host = urlsplit(text if "://" in text else f"//{text}").hostname
    except ValueError:
        return None
    if not host or len(host) > _TEXT_CAP or any(char in _NOT_HOSTNAME for char in host):
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return normalize_entity_value("domain", host)
    return None
