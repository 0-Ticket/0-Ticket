"""L2 Ticket 사이 공격자 측 엔티티 경로를 그래프 후보와 화면용 경로로 만든다(#453, D-103)."""

from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.rows import dict_row

from soc.contracts import to_epoch_ms, validate_contract
from soc.entities import normalize_entity_value
from soc.l2.branch.direction import TRUSTED, WEAK, join_keys

_OPEN_STATUSES = ("analyzing", "awaiting_review", "human_handling", "held")
_LOWER_TYPES = ("host", "domain", "file_hash", "user")
# 연결 근거가 될 수 있는 역할. target과 역할 없는 엔티티는 조회하지 않는다.
_JOINABLE_ROLES = ("src", "dst", "actor")
# 모델 입력이 커지지 않게 후보 하나가 싣는 target host 값의 상한이다(#362).
MAX_TARGET_HOSTS = 10
# 후보 하나가 싣는 일치 엔티티의 상한
MAX_MATCHED_ENTITIES = 5
_GRAPH_QUERY = """
WITH peers AS (
    SELECT i.id AS incident_id, i.updated_at, i.title, i.summary, i.status, i.ticket_ids,
           i.entities AS incident_entities, i.severity, i.assessed_severity, i.analysis_round,
           i.review_round, i.created_at, i.details AS incident_details,
           t.id AS ticket_id, 'alert'::text AS peer_kind, a.id AS peer_id, a.entities,
           a.assets, a.details AS peer_details
    FROM incidents i
    JOIN tickets t ON t.id = ANY(i.ticket_ids) AND t.status = 'linked'
    JOIN alerts a ON a.id = ANY(t.alert_ids)
    WHERE i.status = ANY(%s)
    UNION ALL
    SELECT i.id, i.updated_at, i.title, i.summary, i.status, i.ticket_ids,
           i.entities, i.severity, i.assessed_severity, i.analysis_round,
           i.review_round, i.created_at, i.details,
           t.id, 'hunt'::text, h.id, h.entities,
           '[]'::jsonb, '{}'::jsonb
    FROM incidents i
    JOIN tickets t ON t.id = ANY(i.ticket_ids) AND t.status = 'linked' AND t.hunt_id IS NOT NULL
    JOIN hunts h ON h.id = t.hunt_id
    WHERE i.status = ANY(%s)
), matches AS (
    SELECT p.*, seed.source_kind, seed.source_id, entity->>'type' AS entity_type,
           entity->>'value' AS entity_value, entity->>'role' AS entity_role
    FROM peers p
    CROSS JOIN jsonb_to_recordset(%s::jsonb) AS seed(
        source_kind text, source_id text, entity_type text, entity_value text
    )
    CROSS JOIN LATERAL jsonb_array_elements(p.entities) AS entity
    -- 어느 쪽이 공격자인지는 방향을 읽어야 알 수 있다. 값이 같은 후보만 줄여 파이썬이 가린다.
    WHERE entity->>'role' = ANY(%s)
      AND entity->>'type' = seed.entity_type
      AND CASE WHEN seed.entity_type = ANY(%s)
               THEN lower(btrim(entity->>'value')) = seed.entity_value
               -- 마스크 없는 IP끼리는 inet 정규형으로 비교하고 그 밖의 값은 문자열 비교로 되돌린다.
               -- ::inet은 WHEN이 참인 가지에서만 계산돼 잘못된 문자열이 오류를 내지 않는다.
               WHEN seed.entity_type = 'ip'
                    AND position('/' IN btrim(entity->>'value')) = 0
                    AND position('/' IN seed.entity_value) = 0
                    AND pg_input_is_valid(btrim(entity->>'value'), 'inet')
                    AND pg_input_is_valid(seed.entity_value, 'inet')
               THEN btrim(entity->>'value')::inet = seed.entity_value::inet
               ELSE btrim(entity->>'value') = seed.entity_value END
)
SELECT m.* FROM matches m
ORDER BY m.updated_at DESC, m.incident_id, m.ticket_id, m.peer_id, m.entity_type, m.entity_value
"""


@dataclass(frozen=True)
class GraphCandidate:
    incident_id: str
    paths: tuple[dict[str, Any], ...]
    incident: dict[str, Any]
    target_hosts: tuple[str, ...] = ()
    # 양쪽을 이어 준 엔티티와 근거 강도: {"type", "value", "strength"}
    matched_entities: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class GraphResult:
    candidates: tuple[GraphCandidate, ...]
    coverage: str
    reason: str
    paths: tuple[dict[str, Any], ...]

    def as_dict(self) -> dict[str, Any]:
        return {"coverage": self.coverage, "reason": self.reason, "paths": list(self.paths)}


def classify_graph(
    ticket_id: str,
    source: dict[str, Any] | tuple[dict[str, Any], ...],
    matches: list[dict[str, Any]],
    *,
    max_candidates: int,
) -> GraphResult:
    """공격자 측 엔티티가 이어 주는 Incident 경로를 만든다.

    양쪽 모두에서 방향을 읽어 공격자 쪽으로 쓸 수 있는 엔티티만 이어 준다(`direction.join_keys`).
    matches는 Alert·Hunt 노드만 포함해야 한다. Event는 그래프 연결 근거가 아니다.
    """
    source_list = [source] if isinstance(source, dict) else list(source)
    if not source_list or any(item.get("kind") not in ("alert", "hunt") for item in source_list):
        raise ValueError("그래프 출발 노드는 Alert 또는 Hunt여야 한다")
    if max_candidates < 1:
        raise ValueError("max_candidates는 양수여야 한다")

    sources = {item["id"]: item for item in source_list}
    source_keys = {source_id: _keys(item) for source_id, item in sources.items()}
    incident_paths: dict[str, list[dict[str, Any]]] = {}
    incident_hosts: dict[str, set[str]] = {}
    incident_matched: dict[str, dict[tuple[str, str], str]] = {}
    all_paths = []
    for match in matches:
        if match.get("kind") not in ("alert", "hunt"):
            continue
        peer_keys = _keys(match)
        for entity in match.get("entities", []):
            key = (entity["type"], normalize_entity_value(entity["type"], entity["value"]))
            peer_strength = peer_keys.get(key)
            if peer_strength is None:
                continue
            source_ids = (
                [match["source_id"]] if match.get("source_id") in sources else list(sources)
            )
            for source_id in source_ids:
                seed_strength = source_keys[source_id].get(key)
                if seed_strength is None:
                    continue
                strength = TRUSTED if seed_strength == peer_strength == TRUSTED else WEAK
                path = _path(ticket_id, sources[source_id], match, entity, strength)
                if path not in all_paths:
                    all_paths.append(path)
                paths = incident_paths.setdefault(match["incident_id"], [])
                if path not in paths:
                    paths.append(path)
                incident_hosts.setdefault(match["incident_id"], set()).update(_target_hosts(match))
                found = incident_matched.setdefault(match["incident_id"], {})
                if found.get(key) != TRUSTED:
                    found[key] = strength

    incidents = {match["incident_id"]: _incident(match) for match in matches}
    candidates = tuple(
        GraphCandidate(
            incident_id,
            tuple(paths),
            incidents[incident_id],
            tuple(sorted(incident_hosts[incident_id])[:MAX_TARGET_HOSTS]),
            _matched_entities(incident_matched[incident_id]),
        )
        for incident_id, paths in sorted(incident_paths.items())
    )
    reason = "paths_found" if candidates else "no_path"
    return GraphResult(candidates, "complete", reason, tuple(all_paths))


def _keys(item: dict[str, Any]) -> dict[tuple[str, str], str]:
    """Alert·Hunt 하나의 공격자 측 엔티티 키와 근거 강도.

    조회 결과(`_match_row`)의 `entities`는 일치한 엔티티 하나로 덮어쓰이므로, 방향은
    `peer_entities`의 전체 목록으로 읽는다.
    """
    entities = item.get("peer_entities") or item.get("entities") or []
    return join_keys(entities, item.get("assets") or [], item.get("details"))


def _matched_entities(found: dict[tuple[str, str], str]) -> tuple[dict[str, Any], ...]:
    """일치한 엔티티를 trusted 먼저, 그다음 타입·값 순으로 상한까지 돌려준다."""
    ordered = sorted(found.items(), key=lambda item: (item[1] != TRUSTED, item[0]))
    return tuple(
        {"type": kind, "value": value, "strength": strength}
        for (kind, value), strength in ordered[:MAX_MATCHED_ENTITIES]
    )


def read_graph(
    conn: psycopg.Connection,
    ticket_id: str,
    sources: tuple[dict[str, Any], ...],
    *,
    max_candidates: int,
) -> GraphResult:
    """열린 Incident의 linked Ticket들을 공격자 측 엔티티로 연결한다. Event는 읽지 않는다.

    시간 창과 Incident당 Ticket 상한으로 후보를 줄이지 않는다(D-103). 종결 Incident는 제외한다.
    """
    seeds = [
        {
            "source_kind": source["kind"],
            "source_id": source["id"],
            "entity_type": kind,
            "entity_value": value,
        }
        for source in sources
        for kind, value in _keys(source)
    ]
    if not seeds:
        return GraphResult((), "complete", "no_path", ())
    params = (
        list(_OPEN_STATUSES),
        list(_OPEN_STATUSES),
        psycopg.types.json.Jsonb(seeds),
        list(_JOINABLE_ROLES),
        list(_LOWER_TYPES),
    )
    with conn.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(_GRAPH_QUERY, params).fetchall()
    matches = [_match_row(row) for row in rows]
    return classify_graph(ticket_id, sources, matches, max_candidates=max_candidates)


def _path(
    ticket_id: str,
    source: dict[str, Any],
    match: dict[str, Any],
    entity: dict[str, Any],
    strength: str,
) -> dict[str, Any]:
    start_kind = "alert" if source["kind"] == "alert" else "hunt"
    end_kind = match["kind"]
    nodes = [
        {"id": ticket_id, "kind": "ticket"},
        {"id": source["id"], "kind": start_kind},
        {
            "id": f"{entity['type']}:{normalize_entity_value(entity['type'], entity['value'])}",
            "kind": "entity",
            "type": entity["type"],
            "value": normalize_entity_value(entity["type"], entity["value"]),
        },
        {"id": match["id"], "kind": end_kind},
        {"id": match["ticket_id"], "kind": "ticket"},
        {"id": match["incident_id"], "kind": "incident"},
    ]
    relations = [
        f"has_{start_kind}",
        "contains_entity",
        "shares_entity",
        f"has_{end_kind}",
        "belongs_to",
    ]
    return {
        "incident_id": match["incident_id"],
        "ticket_id": match["ticket_id"],
        "strength": strength,
        "nodes": nodes,
        "edges": [
            {"from": nodes[index]["id"], "to": nodes[index + 1]["id"], "kind": relation}
            for index, relation in enumerate(relations)
        ],
    }


def _target_hosts(match: dict[str, Any]) -> set[str]:
    """경로로 연결된 알럿의 target host 값(계정 ID·인스턴스 ID 등)을 정규화해 모은다."""
    return {
        normalize_entity_value("host", entity["value"])
        for entity in match.get("alert_entities", [])
        if entity.get("type") == "host" and entity.get("role") == "target"
    }


def _match_row(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    for field in ("created_at", "updated_at"):
        data[field] = to_epoch_ms(data[field])
    incident = validate_contract(
        "incident",
        {
            "id": data["incident_id"],
            "title": data["title"],
            "summary": data["summary"],
            "status": data["status"],
            "ticket_ids": data["ticket_ids"],
            "entities": data["incident_entities"],
            "severity": data["severity"],
            "assessed_severity": data["assessed_severity"],
            "analysis_round": data["analysis_round"],
            "review_round": data["review_round"],
            "created_at": data["created_at"],
            "updated_at": data["updated_at"],
            "details": data["incident_details"],
        },
    ).model_dump(mode="json")
    data["incident"] = incident
    data["id"] = data["peer_id"]
    data["kind"] = data["peer_kind"]
    # entities는 아래서 매칭된 엔티티 하나로 덮어쓰인다. 환경 비교용 전체 목록은 따로 둔다.
    # Hunt는 제외한다.
    data["alert_entities"] = row["entities"] if data["peer_kind"] == "alert" else []
    # 방향은 이 노드의 엔티티 전체·자산·details로 읽는다. 일치한 엔티티 하나만으로는 알 수 없다.
    data["peer_entities"] = row["entities"]
    data["assets"] = row["assets"] or []
    data["details"] = row["peer_details"] or {}
    data["entities"] = [
        {"type": data["entity_type"], "value": data["entity_value"], "role": data["entity_role"]}
    ]
    return data


def _incident(match: dict[str, Any]) -> dict[str, Any]:
    incident = match.get("incident")
    if incident is not None:
        return incident
    return {
        "id": match["incident_id"],
        "title": match.get("incident_title", ""),
        "ticket_ids": [match["ticket_id"]],
        "created_at": 0,
        "updated_at": 0,
    }
