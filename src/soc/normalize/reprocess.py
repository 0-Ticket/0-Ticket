"""이미 정규화된 알럿·이벤트를 id를 유지한 채 다시 정규화한다(#334, D-063, #347, D-068).

alerts(또는 events)와 normalize_status를 직접 읽는다(임대 경로 claim_*_batch는 쓰지 않는다). id·
raw_id·triage와 status·result_id·result_kind는 바꾸지 않고, 정규화가 만드는 값 중 달라진 것만
UPDATE한다. 이벤트도 알럿과 같이 outcome·source·missing_fields·error_code를 비교해 한 트랜잭션에서
함께 갱신하고(#351), 품질이 하락하면 기존 결과를 보존한다. 출력에는 건수와 항목 종류만 있고
원문 값은 없다.
"""

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import psycopg
from psycopg import sql

from soc.asset_lookup import AssetLookupError
from soc.contracts import ContractError, to_datetime, to_epoch_ms
from soc.normalize.config import Settings
from soc.normalize.errors import NormalizeError
from soc.normalize.event_tables import load_event_summaries
from soc.normalize.llm_mapping import LlmMappings
from soc.normalize.mapping import RawRow, normalize
from soc.normalize.run import _checked_row, _failure_code, checked_result
from soc.normalize.store import (
    _db_value,
    flush_mapping_failures,
    load_active_mappings,
    record_mapping_use,
)
from soc.normalize.tables import load_tables

_RANK = {"fallback": 0, "partial": 1, "ok": 2}
_ALERT_COLUMNS = ("time", "severity", "title", "rule_id", "entities", "assets", "ocsf", "details")
_EVENT_COLUMNS = ("time", "ocsf_class", "summary", "entities", "assets", "ocsf", "details")
KINDS = ("alert", "event")

_CANDIDATES = """
SELECT s.raw_id FROM normalize_status s JOIN alerts a ON a.id = s.result_id
WHERE s.result_kind = 'alert' AND s.status = 'succeeded'
  AND (%s OR %s::text IS NOT NULL OR s.outcome IS NULL)
  AND (%s::timestamptz IS NULL OR a.time >= %s)
ORDER BY a.time, a.id
LIMIT %s
"""

# 이벤트는 품질이 비어 있는 행도 갱신 대상이라 정규화된 행 전부가 대상이다. since·limit만 건다.
# 근거 발급(source = issued)은 이미 인용한 근거라 내용을 바꾸지 않는다(#423)
_EVENT_CANDIDATES = """
SELECT s.raw_id FROM normalize_status s JOIN events e ON e.id = s.result_id
WHERE s.result_kind = 'event' AND s.status = 'succeeded'
  AND s.source IS DISTINCT FROM 'issued'
  AND (%s::timestamptz IS NULL OR e.time >= %s)
ORDER BY e.time, e.id
LIMIT %s
"""

_EVENT_CURRENT = """
SELECT e.id, e.time, e.ocsf_class, e.summary, e.entities, e.assets, e.ocsf, e.details,
       s.outcome, s.source, s.missing_fields, s.error_code, s.mapping_id
FROM normalize_status s JOIN events e ON e.id = s.result_id
WHERE s.raw_id = %s AND s.result_kind = 'event' AND s.status = 'succeeded'
  AND s.source IS DISTINCT FROM 'issued'
"""

_CURRENT = """
SELECT a.id, a.time, a.severity, a.title, a.rule_id, a.entities, a.assets, a.ocsf, a.details,
       s.outcome, s.source, s.missing_fields, s.error_code
FROM normalize_status s JOIN alerts a ON a.id = s.result_id
WHERE s.raw_id = %s AND s.result_kind = 'alert' AND s.status = 'succeeded'
"""


@dataclass
class ReprocessResult:
    """재처리 한 번의 결과.

    Attributes:
        dry_run: 쓰지 않고 센 결과인지.
        kind: 다시 정규화한 종류. "alert" 또는 "event".
        read: 읽어 다시 정규화한 행 수.
        changed: 달라져서 갱신한(dry_run이면 갱신할) 행 수.
        unchanged: 새 결과가 기존과 같은 행 수.
        other_source: `--source`와 새 결과의 소스가 달라 건드리지 않은 행 수.
        skipped: 건너뛴 사유별 건수. fallback, worse, 또는 정규화 실패 코드.
        errors: DB 오류로 그 행만 되돌린 건수.
        duplicates: 같은 raw_id에서 result_id가 아니라서 건드리지 않은 알럿(또는 이벤트) 수.
        by_source: 새 결과의 소스별 changed·unchanged·skipped 건수.
        columns: 바뀌는 컬럼 이름별 행 수.
        entity_changes: 엔티티 type·role 추가(`+ip/dst`)·제거(`-ip/dst`) 건수.
    """

    dry_run: bool = False
    kind: str = "alert"
    read: int = 0
    changed: int = 0
    unchanged: int = 0
    other_source: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    errors: int = 0
    duplicates: int = 0
    by_source: dict[str, dict[str, int]] = field(default_factory=dict)
    columns: dict[str, int] = field(default_factory=dict)
    entity_changes: dict[str, int] = field(default_factory=dict)


def reprocess(
    settings: Settings,
    conn: psycopg.Connection,
    *,
    source: str | None = None,
    since: datetime | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    all_rows: bool = False,
    kind: str = "alert",
    mappings: LlmMappings | None = None,
) -> ReprocessResult:
    """대상 알럿(또는 이벤트)을 새 로직으로 다시 정규화해 달라진 행만 갱신한다.

    Args:
        settings: 정규화 설정.
        conn: DB 연결(autocommit).
        source: 새 결과의 소스가 이것인 알럿만. 주면 outcome과 관계없이 모든 알럿을 읽는다.
            알럿 소스 이름이라 이벤트(`kind="event"`)에는 쓸 수 없다.
        since: alerts.time이 이 시각 이후인 알럿만.
        limit: 읽을(정규화할) 최대 행 수. alerts.time, id 오름차순.
        dry_run: 어떤 테이블에도 쓰지 않고 잠그지도 않는다.
        all_rows: outcome과 관계없이 기존 알럿 전체를 읽는다. 폴백·outcome 하락은 그대로 건너뛴다.
            이벤트는 품질이 빈 행도 갱신하므로 늘 전체를 읽는다.
        kind: 다시 정규화할 종류. "alert"(기본) 또는 "event".
        mappings: 이벤트가 쓸 활성 LLM 매핑(#424). 주지 않으면 DB에서 읽는다.

    Raises:
        ValueError: kind가 틀렸거나 이벤트에 source를 줬다.
        MappingTableError: 매핑표가 틀렸다. 읽기 전에 난다.
    """
    if kind not in KINDS or (kind == "event" and source is not None):
        raise ValueError("재처리 종류나 source가 맞지 않는다")
    load_tables()
    load_event_summaries()
    result = ReprocessResult(dry_run=dry_run, kind=kind)
    if kind == "event":
        if mappings is None:
            mappings = load_active_mappings(conn)
        rows = conn.execute(_EVENT_CANDIDATES, (since, since, limit)).fetchall()
    else:
        rows = conn.execute(_CANDIDATES, (all_rows, source, since, since, limit)).fetchall()
    for (raw_id,) in rows:
        result.read += 1
        try:
            with conn.transaction():
                if kind == "event":
                    _one_event(settings, conn, raw_id, dry_run, result, mappings)
                else:
                    _one(settings, conn, raw_id, source, dry_run, result)
        except (NormalizeError, AssetLookupError, ContractError) as error:
            _count_skip(result, None, _failure_code(error))
        except psycopg.Error:
            result.errors += 1
        if mappings is not None:
            _settle(conn, settings, mappings, dry_run)
    return result


def _settle(
    conn: psycopg.Connection, settings: Settings, mappings: LlmMappings, dry_run: bool
) -> None:
    """한 건에서 재사용이 실패한 LLM 매핑을 기록한다. dry_run이면 쓰지 않고 비우기만 한다."""
    if dry_run:
        mappings.drain_failed()
    else:
        flush_mapping_failures(conn, mappings, settings.retire_after_failures)


def reprocess_event(
    settings: Settings,
    conn: psycopg.Connection,
    raw_id: str,
    mappings: LlmMappings | None = None,
) -> ReprocessResult:
    """이벤트 원본 한 건을 지금의 룰과 활성 LLM 매핑으로 다시 정규화한다(#424).

    LLM 워커가 새 매핑을 저장한 뒤 그 원본을 같은 evt_로 다시 쓰고, reapply 명령이 매핑이 만든
    행을 다시 쓸 때 쓴다. 규칙은 reprocess --kind event와 같다(하락·발급분은 건너뛴다).

    Args:
        settings: 정규화 설정.
        conn: DB 연결(autocommit).
        raw_id: 다시 정규화할 이벤트 원본의 raw_records.id.
        mappings: 활성 LLM 매핑. 주지 않으면 DB에서 읽는다.
    """
    load_tables()
    load_event_summaries()
    mappings = mappings if mappings is not None else load_active_mappings(conn)
    result = ReprocessResult(kind="event", read=1)
    try:
        with conn.transaction():
            _one_event(settings, conn, raw_id, False, result, mappings)
    except (NormalizeError, AssetLookupError, ContractError) as error:
        _count_skip(result, None, _failure_code(error))
    except psycopg.Error:
        result.errors += 1
    _settle(conn, settings, mappings, False)
    return result


def _one(
    settings: Settings,
    conn: psycopg.Connection,
    raw_id: str,
    source: str | None,
    dry_run: bool,
    result: ReprocessResult,
) -> None:
    """원본 한 건을 다시 정규화해 기존 행과 비교하고, 달라졌으면 갱신한다. 열린 트랜잭션 안이다."""
    lock = sql.SQL("" if dry_run else " FOR UPDATE OF a, s")
    current = conn.execute(sql.SQL(_CURRENT) + lock, (raw_id,)).fetchone()
    raw = _read_raw(conn, raw_id)
    if current is None or raw is None:
        return  # 읽은 뒤 다른 곳에서 바뀌었다. 다음 실행이 다시 본다
    (alert_id, *old_alert, old_outcome, old_source, old_missing, old_code) = current
    old = dict(zip(_ALERT_COLUMNS, old_alert, strict=True))
    mapped = normalize(raw)
    new_source = mapped.source or "unknown"
    if source is not None and new_source != source:
        result.other_source += 1
        return
    if mapped.outcome == "fallback":
        _count_skip(result, new_source, "fallback")
        return
    if old_outcome is not None and _RANK[mapped.outcome or "ok"] < _RANK[old_outcome]:
        _count_skip(result, new_source, "worse")
        return
    row = _checked_row(settings, conn, mapped, (old["entities"], old["assets"]))
    changed_alert = {
        column: row[column]
        for column in _ALERT_COLUMNS
        if _differs(column, old[column], row[column])
    }
    new_status = {
        "outcome": mapped.outcome,
        "source": mapped.source,
        "missing_fields": list(mapped.missing_fields),
        "error_code": mapped.error_code,
    }
    old_status = {
        "outcome": old_outcome,
        "source": old_source,
        "missing_fields": list(old_missing),
        "error_code": old_code,
    }
    changed_status = {c: v for c, v in new_status.items() if v != old_status[c]}
    result.duplicates += conn.execute(
        "SELECT count(*) FROM alerts WHERE raw_id = %s AND id <> %s", (raw_id, alert_id)
    ).fetchone()[0]
    counts = result.by_source.setdefault(new_source, {"changed": 0, "unchanged": 0, "skipped": 0})
    if not changed_alert and not changed_status:
        result.unchanged += 1
        counts["unchanged"] += 1
        return
    result.changed += 1
    counts["changed"] += 1
    for column in (*changed_alert, *changed_status):
        result.columns[column] = result.columns.get(column, 0) + 1
    if "entities" in changed_alert:
        _count_entities(result, old["entities"], row["entities"])
    if not dry_run:
        _update(conn, raw_id, "alerts", alert_id, changed_alert, changed_status)


def _one_event(
    settings: Settings,
    conn: psycopg.Connection,
    raw_id: str,
    dry_run: bool,
    result: ReprocessResult,
    mappings: LlmMappings | None = None,
) -> None:
    """이벤트 원본 한 건을 다시 정규화해 기존 행과 비교하고, 달라졌으면 갱신한다.

    새 품질이 기존보다 낮으면 건너뛴다(worse). 새 결과가 fallback인데 기존 이벤트가 Base Event(0)가
    아니면 기존 outcome이 비어 있어도 보존한다. 열린 트랜잭션 안이다.
    """
    lock = sql.SQL("" if dry_run else " FOR UPDATE OF e, s")
    current = conn.execute(sql.SQL(_EVENT_CURRENT) + lock, (raw_id,)).fetchone()
    raw = _read_raw(conn, raw_id)
    if current is None or raw is None:
        return  # 읽은 뒤 다른 곳에서 바뀌었다. 다음 실행이 다시 본다
    (event_id, *old_event, old_outcome, old_source, old_missing, old_code, old_mapping) = current
    old = dict(zip(_EVENT_COLUMNS, old_event, strict=True))
    # 새 정규화와 같은 폴백을 거친 결과를 비교한다(D-073)
    mapped, row = checked_result(
        settings,
        conn,
        raw,
        normalize(raw, mappings) if mappings else normalize(raw),
        (old["entities"], old["assets"]),
        mappings,
    )
    new_source = mapped.source or "unknown"
    base_downgrade = mapped.outcome == "fallback" and old["ocsf_class"] != 0
    lower = old_outcome is not None and _RANK[mapped.outcome or "ok"] < _RANK[old_outcome]
    if base_downgrade or lower:
        _count_skip(result, new_source, "worse")
        return
    changed_event = {
        column: row[column]
        for column in _EVENT_COLUMNS
        if _differs(column, old[column], row[column])
    }
    new_status = {
        "outcome": mapped.outcome,
        "source": mapped.source,
        "missing_fields": list(mapped.missing_fields),
        "error_code": mapped.error_code,
        "mapping_id": mapped.mapping_id,
    }
    old_status = {
        "outcome": old_outcome,
        "source": old_source,
        "missing_fields": list(old_missing),
        "error_code": old_code,
        "mapping_id": old_mapping,
    }
    changed_status = {c: v for c, v in new_status.items() if v != old_status[c]}
    result.duplicates += conn.execute(
        "SELECT count(*) FROM events WHERE raw_id = %s AND id <> %s", (raw_id, event_id)
    ).fetchone()[0]
    counts = result.by_source.setdefault(new_source, {"changed": 0, "unchanged": 0, "skipped": 0})
    if not changed_event and not changed_status:
        result.unchanged += 1
        counts["unchanged"] += 1
        return
    result.changed += 1
    counts["changed"] += 1
    for column in (*changed_event, *changed_status):
        result.columns[column] = result.columns.get(column, 0) + 1
    if "entities" in changed_event:
        _count_entities(result, old["entities"], row["entities"])
    if not dry_run:
        _update(conn, raw_id, "events", event_id, changed_event, changed_status)
        if mapped.mapping_id is not None:  # LLM 매핑이 이 행을 만들었다(#424)
            record_mapping_use(conn, mapped.mapping_id, True, settings.retire_after_failures)


def _read_raw(conn: psycopg.Connection, raw_id: str) -> RawRow | None:
    """원본 한 건을 읽는다. 저장된 JSON 글자를 그대로 되살린다(D-049)."""
    row = conn.execute(
        "SELECT id, kind, original_text, fetched_at FROM raw_records WHERE id = %s", (raw_id,)
    ).fetchone()
    if row is None:
        return None
    return RawRow(
        id=row[0], kind=row[1], original=json.loads(row[2]), fetched_at=to_epoch_ms(row[3])
    )


def _differs(column: str, old: Any, new: Any) -> bool:
    """저장된 값과 새 값이 다른지. 시각은 DB 값(datetime)과 epoch 밀리초를 맞춰 비교한다."""
    return old != (to_datetime(new) if column == "time" else new)


def _count_skip(result: ReprocessResult, source: str | None, reason: str) -> None:
    result.skipped[reason] = result.skipped.get(reason, 0) + 1
    if source is not None:
        counts = result.by_source.setdefault(source, {"changed": 0, "unchanged": 0, "skipped": 0})
        counts["skipped"] += 1


def _count_entities(result: ReprocessResult, old: list[Any], new: list[Any]) -> None:
    """엔티티 type·role이 더해지고 빠진 건수를 센다. 값은 세지 않는다."""
    before = Counter((e["type"], e.get("role"), e["value"]) for e in old)
    after = Counter((e["type"], e.get("role"), e["value"]) for e in new)
    for sign, entries in (("+", after - before), ("-", before - after)):
        for (kind, role, _value), number in entries.items():
            key = f"{sign}{kind}/{role}"
            result.entity_changes[key] = result.entity_changes.get(key, 0) + number


def _update(
    conn: psycopg.Connection,
    raw_id: str,
    table: str,
    row_id: str,
    result_changes: dict[str, Any],
    status: dict[str, Any],
) -> None:
    """달라진 컬럼만 UPDATE한다. 열린 트랜잭션 안이고 행은 이미 잠겨 있다.

    Args:
        conn: 열린 트랜잭션 안의 연결.
        raw_id: normalize_status의 raw_id.
        table: 결과 테이블. "alerts" 또는 "events".
        row_id: 결과 행의 id.
        result_changes: 결과 행에서 달라진 컬럼.
        status: normalize_status에서 달라진 컬럼.
    """
    for target, changes, key, value in (
        (table, result_changes, "id", row_id),
        ("normalize_status", status, "raw_id", raw_id),
    ):
        if not changes:
            continue
        assignments = sql.SQL(", ").join(
            sql.SQL("{} = {}").format(sql.Identifier(column), sql.Placeholder())
            for column in changes
        )
        query = sql.SQL("UPDATE {} SET {} WHERE {} = {}").format(
            sql.Identifier(target), assignments, sql.Identifier(key), sql.Placeholder()
        )
        conn.execute(query, [*(_db_value(c, v) for c, v in changes.items()), value])


def exit_code(result: ReprocessResult) -> int:
    """DB 오류가 있으면 1, 없으면 0. 건너뜀은 정상 동작이다."""
    return 1 if result.errors else 0


def format_result(result: ReprocessResult) -> str:
    """결과를 줄로 만든다. 건수와 항목 종류만 있다."""
    verb = "would_update" if result.dry_run else "updated"
    prefix = "dry-run " if result.dry_run else ""
    skipped = " ".join(f"{k}={v}" for k, v in sorted(result.skipped.items()))
    lines = [
        f"{prefix}read={result.read} {verb}={result.changed} unchanged={result.unchanged}"
        f" skipped={sum(result.skipped.values())} other_source={result.other_source}"
        f" errors={result.errors} duplicate_{result.kind}s={result.duplicates}"
    ]
    if skipped:
        lines.append(f"skipped by reason: {skipped}")
    for name, counts in sorted(result.by_source.items()):
        lines.append(
            f"{name} {verb}={counts['changed']} unchanged={counts['unchanged']}"
            f" skipped={counts['skipped']}"
        )
    if result.columns:
        lines.append("columns: " + " ".join(f"{k}={v}" for k, v in sorted(result.columns.items())))
    if result.entity_changes:
        lines.append(
            "entities: " + " ".join(f"{k}={v}" for k, v in sorted(result.entity_changes.items()))
        )
    return "\n".join(lines)
