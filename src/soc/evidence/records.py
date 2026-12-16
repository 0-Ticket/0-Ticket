"""근거 ID가 가리키는 Alert·Event의 엔티티를 읽는다. L2 분석 저장과 L3 검증이 같이 쓴다(#486)."""

from collections.abc import Sequence
from typing import Any

import psycopg


def record_entities(
    conn: psycopg.Connection, evidence_ids: Sequence[str]
) -> tuple[list[dict[str, Any]], int]:
    """근거 ID 중 alt_·evt_가 가리키는 Alert·Event의 엔티티(근거 순서대로)와, 행이 없는 ID 수."""
    alert_ids = [i for i in evidence_ids if i.startswith("alt_")]
    event_ids = [i for i in evidence_ids if i.startswith("evt_")]
    found: dict[str, list[dict[str, Any]]] = {}
    for table, ids in (("alerts", alert_ids), ("events", event_ids)):
        if ids:
            rows = conn.execute(
                f"SELECT id, entities FROM {table} WHERE id = ANY(%s)",  # 테이블 이름은 상수다
                (ids,),
            ).fetchall()
            found.update(dict(rows))
    entities = [e for i in evidence_ids if i in found for e in found[i]]
    missing = sum(1 for i in [*alert_ids, *event_ids] if i not in found)
    return entities, missing
