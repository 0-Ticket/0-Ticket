"""Qdrant의 유사 Ticket을 PostgreSQL의 열린 Incident 후보로 검증한다."""

import ipaddress
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit

import psycopg
from psycopg.rows import dict_row

from soc.contracts import to_epoch_ms
from soc.entities import normalize_entity_value
from soc.l2.branch.read import _contract_row
from soc.l2.branch.runtime import BranchService
from soc.l2.branch.store import _INCIDENT_COLUMNS
from soc.store.qdrant import SearchHit

_OPEN = ("analyzing", "awaiting_review", "human_handling", "held")
_PAGE = 100
_LIST_CAP = 5
_TEXT_CAP = 120
_HOSTS_CAP = 10
_NOT_HOSTNAME = frozenset(chr(code) for code in (9, 10, 13, 32, 35, 47, 63, 64, 92))


class IndexWriteFailed(RuntimeError):
    """연결 Ticket의 현재 색인 revision을 기록하지 못했다."""


@dataclass(frozen=True)
class VectorCandidate:
    incident: dict[str, Any]
    ticket_id: str
    score: float
    target_hosts: tuple[str, ...] = ()
    first_seen_at: int | None = None
    last_seen_at: int | None = None
    destinations: tuple[str, ...] = ()
    attack_types: tuple[str, ...] = ()
    detection_names: tuple[str, ...] = ()
    source_ips: tuple[str, ...] = ()


def index_ready(conn: psycopg.Connection, service: BranchService) -> bool:
    """연결 Ticket의 대기·실패·point 없음을 후보 0건과 구분한다(D-013).

    분류 검색 대상은 연결 Ticket뿐이므로 비연결 Ticket의 색인 상태는 보지 않는다.
    """
    row = conn.execute(
        """SELECT count(*), count(*) FILTER (WHERE j.ticket_id IS NULL OR
        j.revision > j.indexed_revision), count(*) FILTER (WHERE j.failed_revision = j.revision)
        FROM tickets t LEFT JOIN l2_ticket_index_jobs j ON j.ticket_id = t.id
        WHERE t.status = 'linked'"""
    ).fetchone()
    assert row is not None
    total, pending, failed = row
    if failed:
        raise IndexWriteFailed("ticket_index_write_failed")
    if pending or not service.store.exists():
        return False
    return service.store.count({"linked": True}) == total


def find_candidates(
    conn: psycopg.Connection,
    service: BranchService,
    text: str,
    ticket_id: str,
    *,
    min_score: float,
    max_incident_tickets: int,
    with_context: bool = True,
) -> tuple[VectorCandidate, ...]:
    """하한 이상인 모든 point를 읽고 현재 DB 소속으로 검증한다.

    `with_context`면 순위를 정한 뒤 후보마다 Alert 문맥을 한 번 계산한다. 저장 직전 재검증은
    후보 집합만 보므로 끈다.
    """
    vector = service.embedder.embed(text)
    hits = _search_all(service, vector, min_score)
    ranked: dict[str, VectorCandidate] = {}
    for start in range(0, len(hits), _PAGE):
        page = hits[start : start + _PAGE]
        ids = [f"tkt_{hit.point_id}" for hit in page if f"tkt_{hit.point_id}" != ticket_id]
        if ids:
            with conn.cursor(row_factory=dict_row) as cur:
                rows = cur.execute(
                    """SELECT t.id AS ticket_id,
                    j.revision, j.indexed_revision, i.*
                    FROM tickets t
                    JOIN l2_ticket_index_jobs j ON j.ticket_id = t.id
                    JOIN incidents i ON t.id = ANY(i.ticket_ids)
                    WHERE t.id = ANY(%s) AND t.status = 'linked'
                      AND i.status = ANY(%s) AND cardinality(i.ticket_ids) < %s""",
                    (ids, list(_OPEN), max_incident_tickets),
                ).fetchall()
            by_ticket_id = {f"tkt_{hit.point_id}": hit for hit in page}
            for row in rows:
                hit = by_ticket_id[row["ticket_id"]]
                if row["indexed_revision"] != row["revision"]:
                    continue
                if (
                    hit.payload.get("revision") != row["revision"]
                    or hit.payload.get("linked") is not True
                ):
                    continue
                incident = _contract_row(
                    "incident", {column: row[column] for column in _INCIDENT_COLUMNS}
                )
                found = ranked.get(incident["id"])
                if found is None or hit.score > found.score:
                    ranked[incident["id"]] = VectorCandidate(incident, row["ticket_id"], hit.score)
    ordered = sorted(ranked.values(), key=lambda item: (-item.score, item.incident["id"]))
    if not with_context:
        return tuple(ordered)
    return tuple(replace(item, **candidate_context(conn, item.incident)) for item in ordered)


def _search_all(
    service: BranchService, vector: Sequence[float], min_score: float
) -> tuple[SearchHit, ...]:
    """동점으로 offset 페이지가 겹치면 전체 결과를 다시 읽어 누락을 막는다."""
    offset = 0
    hits: dict[str, SearchHit] = {}
    while True:
        page = service.store.search(
            vector, _PAGE, {"linked": True}, offset=offset, score_threshold=min_score
        )
        offset += len(page)
        hits.update((hit.point_id, hit) for hit in page)
        if len(page) < _PAGE:
            break
    if len(hits) < offset:
        # Qdrant는 동점 결과의 offset 페이지에서 같은 point를 다시 줄 수 있다.
        return service.store.search(
            vector, max(1, service.store.count()), {"linked": True}, score_threshold=min_score
        )
    return tuple(hits.values())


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
    """Alert 행(시각은 epoch 밀리초)을 VectorCandidate 문맥 필드로 줄인다. 빈 값은 키를 뺀다.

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
    source_ips = _unique(
        _source_ip(entity)
        for entities in [*(alert["entities"] for alert in ordered), incident_entities]
        for entity in entities
        if entity.get("type") == "ip" and entity.get("role") == "src"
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
        "source_ips": source_ips,
    }
    result.update({key: value for key, value in fields.items() if value})
    return result


def _unique(items: Iterable[str | None]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(item for item in items if item))[:_LIST_CAP]


def _clip(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()[:_TEXT_CAP]


def _source_ip(entity: Mapping[str, Any]) -> str | None:
    """유효한 IP 리터럴만 정규 표기로 돌려준다."""
    value = entity.get("value")
    if not isinstance(value, str):
        return None
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    if getattr(address, "scope_id", None):
        return None
    return str(address)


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
