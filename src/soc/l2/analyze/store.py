"""L2 Incident 분석 결과와 실패 라운드를 원자적으로 저장한다."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from soc.contracts import ContractError, Violation, to_datetime, validate_contract
from soc.entities import normalize_entity_value
from soc.evidence.records import record_entities
from soc.ids import new_id
from soc.l2.analyze.tasks import analysis_citations, findings_citations
from soc.l2.branch.read import _contract_row
from soc.ticketing import FALLBACK_TITLE, clean_title


@dataclass(frozen=True)
class SaveResult:
    saved: bool
    dropped_techniques: int = 0


# held 상태에서 되살아날 때 함께 지우는 표식. auto_retry=false는 복구 불가 실패로 held가 되어
# Ticket 구성(held_ticket_ids)이 바뀔 때까지 자동 재시도하지 않는다는 뜻이다(D-109)
_RETRY_MARKS = ("held_at", "auto_retry", "held_ticket_ids")
# 분석 1회에 인용 근거 레코드에서 더하는 엔티티의 상한(D-112). 기존·모델 엔티티는 자르지 않는다.
# 실데이터 측정 전의 초안이다(docs/notes/486-l2-record-entities.md)
RECORD_ENTITY_CAP = 50


class InputKeyValidationError(Exception):
    """The current input key could not be checked before a successful save."""


def build_records(
    incident_id: str,
    *,
    analysis_round: int,
    findings: dict[str, Any],
    analysis: dict[str, Any],
    attack_names: dict[str, str],
    now_ms: int,
) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    if (not findings["timeline"] or not analysis_citations(analysis)) and analysis["verdict"] != (
        "inconclusive"
    ):
        raise ContractError(
            "incident_artifact",
            [Violation("verdict", "inconclusive_when_timeline_or_report_citations_are_empty")],
        )
    techniques = [
        {**item, "name": attack_names[item["id"]]}
        for item in analysis["techniques"]
        if item["id"] in attack_names
    ]
    dropped = len(analysis["techniques"]) - len(techniques)
    artifact_id = new_id("art")
    artifact = {
        "id": artifact_id,
        "incident_id": incident_id,
        "analysis_round": analysis_round,
        "verdict": analysis["verdict"],
        "summary": analysis["summary"],
        "assessed_severity": analysis["assessed_severity"],
        "timeline": findings["timeline"],
        "techniques": techniques,
        "impact": analysis["impact"],
        "cause": analysis["cause"],
        "further_risk": analysis["further_risk"],
        "evidence_ids": list(
            dict.fromkeys([*findings_citations(findings), *analysis_citations(analysis)])
        ),
        "created_at": now_ms,
    }
    proposals = [
        {
            "id": new_id("prp"),
            "artifact_id": artifact_id,
            "kind": item["kind"],
            "seq": seq,
            "priority": item["priority"],
            "title": clean_title(item["title"]),
            "detail": item["detail"],
            "rationale": item["rationale"],
            "created_at": now_ms,
        }
        for seq, item in enumerate(analysis["recommendations"], 1)
    ]
    validate_contract("incident_artifact", artifact)
    for proposal in proposals:
        validate_contract("incident_proposal", proposal)
    return artifact, proposals, dropped


def save_success(
    conn: psycopg.Connection,
    incident_id: str,
    *,
    expected_round: int,
    expected_ticket_ids: list[str],
    findings: dict[str, Any],
    analysis: dict[str, Any],
    attack_names: dict[str, str],
    asset_lookup_failed: bool,
    now_ms: int,
    dropped_refs: int = 0,
    evidence_omitted: int = 0,
    unreadable_tickets: int = 0,
    expected_input_key: dict[str, Any] | None = None,
    input_key_is_current: Callable[[psycopg.Connection], bool] | None = None,
) -> SaveResult:
    """상태와 라운드가 읽은 값 그대로일 때 Artifact·Proposal·Incident를 저장한다."""
    with conn.transaction():
        incident = _locked_incident(conn, incident_id)
        if (
            incident is None
            or incident["status"] != "analyzing"
            or incident["analysis_round"] != expected_round
        ):
            return SaveResult(False)
        if expected_input_key is not None:
            checkpoint = read_checkpoint(conn, incident_id)
            if checkpoint is not None and not _checkpoint_matches_reservation(
                checkpoint, expected_round, expected_input_key
            ):
                return SaveResult(False)
        if input_key_is_current is not None:
            is_current = _check_input_key(conn, input_key_is_current)
            if is_current is None:
                raise InputKeyValidationError
        else:
            is_current = True
        if not is_current and incident["ticket_ids"] == expected_ticket_ids:
            if expected_input_key is not None:
                delete_checkpoint_key_locked(conn, incident_id, expected_round, expected_input_key)
            return SaveResult(False)
        next_round = expected_round + 1
        artifact, proposals, dropped = build_records(
            incident_id,
            analysis_round=next_round,
            findings=findings,
            analysis=analysis,
            attack_names=attack_names,
            now_ms=now_ms,
        )
        records, missing_rows = record_entities(conn, findings_citations(findings))
        model_entities = [item["entity"] for item in findings["entities"]]
        with_records, omitted = _add_record_entities(incident["entities"], records)
        record_keys = {_entity_key(entity) for entity in records}
        details = _diagnostics(
            incident["details"],
            asset_lookup_failed=asset_lookup_failed,
            dropped_techniques=dropped,
            dropped_refs=dropped_refs,
            evidence_omitted=evidence_omitted,
            unreadable_tickets=unreadable_tickets,
        )
        # 가장 최근 라운드 것만 남는 진단 값이다(D-112). 모델 엔티티는 entities에도 있는 값이다
        details = {
            **details,
            "model_only_entities": [
                entity for entity in model_entities if _entity_key(entity) not in record_keys
            ],
            "record_entities_omitted": omitted,
            "missing_evidence_rows": missing_rows,
        }
        # 제목은 부수 값이라 계약이 아니라 여기서 정리한다. 쓸 수 없으면 이전 제목을 유지한다(D-072)
        title = clean_title(analysis["title"])
        updated = {
            **incident,
            "title": incident["title"] if title == FALLBACK_TITLE else title,
            "summary": analysis["summary"],
            "status": (
                "analyzing"
                if incident["ticket_ids"] != expected_ticket_ids
                else "dismissed"
                if analysis["verdict"] == "not_threat"
                else "awaiting_review"
            ),
            # 기존 → 인용 근거 레코드 → 모델 순서. 같은 키는 먼저 들어온 role이 남는다(D-112)
            "entities": _merge_entities(with_records, model_entities),
            "assessed_severity": analysis["assessed_severity"],
            "analysis_round": next_round,
            "updated_at": now_ms,
            "details": details,
        }
        validate_contract("incident", updated)
        _insert_artifact(conn, artifact)
        for proposal in proposals:
            _insert_proposal(conn, proposal)
        _update_incident(conn, updated)
        if expected_input_key is None:
            delete_checkpoint_locked(conn, incident_id)
        else:
            delete_checkpoint_key_locked(conn, incident_id, expected_round, expected_input_key)
        return SaveResult(True, dropped)


def save_failure(
    conn: psycopg.Connection,
    incident_id: str,
    *,
    expected_round: int,
    failure: str,
    run_id: str | None,
    asset_lookup_failed: bool,
    max_failures: int,
    now_ms: int,
    unreadable_tickets: int = 0,
    unrecoverable: bool = False,
    expected_input_key: dict[str, Any] | None = None,
    input_key_is_current: Callable[[psycopg.Connection], bool] | None = None,
) -> bool:
    """실패 한 번을 저장한다. 연속 실패가 `max_failures`에 닿으면 held가 된다.

    `unrecoverable`(시간이 지나도 낫지 않는 실패)이면 held와 함께 자동 재시도 제외 표식을 남긴다.
    """
    with conn.transaction():
        incident = _locked_incident(conn, incident_id)
        if (
            incident is None
            or incident["status"] != "analyzing"
            or incident["analysis_round"] != expected_round
        ):
            return False
        if expected_input_key is not None:
            checkpoint = read_checkpoint(conn, incident_id)
            if checkpoint is not None and not _checkpoint_matches_reservation(
                checkpoint, expected_round, expected_input_key
            ):
                return False
        if input_key_is_current is not None:
            is_current = _check_input_key(conn, input_key_is_current)
        else:
            is_current = True
        if is_current is None:
            failure = "processing_error"
        elif not is_current:
            if expected_input_key is not None:
                delete_checkpoint_key_locked(conn, incident_id, expected_round, expected_input_key)
            return False
        next_round = expected_round + 1
        l2 = dict(incident["details"].get("l2_analyze", {}))
        l2["failure_streak"] = l2.get("failure_streak", 0) + 1
        l2["asset_lookup_failed"] = asset_lookup_failed
        l2["unreadable_tickets"] = unreadable_tickets
        l2["failures"] = [
            *l2.get("failures", []),
            {"attempt": next_round, "failure": failure, "run_id": run_id},
        ]
        updated = {
            **incident,
            "status": "held" if l2["failure_streak"] >= max_failures else "analyzing",
            "analysis_round": next_round,
            "updated_at": now_ms,
            "details": {**incident["details"], "l2_analyze": l2},
        }
        if updated["status"] == "held":
            l2["held_at"] = now_ms
            l2.pop("auto_retry", None)
            l2.pop("held_ticket_ids", None)
            if unrecoverable:
                l2["auto_retry"] = False
                l2["held_ticket_ids"] = list(incident["ticket_ids"])
        validate_contract("incident", updated)
        _update_incident(conn, updated)
        if updated["status"] == "held":
            if expected_input_key is None:
                delete_checkpoint_locked(conn, incident_id)
            else:
                delete_checkpoint_key_locked(conn, incident_id, expected_round, expected_input_key)
        else:
            if expected_input_key is None:
                conn.execute(
                    "UPDATE l2_analysis_checkpoints SET resume_round = %s "
                    "WHERE incident_id = %s AND resume_round = %s",
                    (next_round, incident_id, expected_round),
                )
            else:
                conn.execute(
                    "UPDATE l2_analysis_checkpoints SET resume_round = %s "
                    "WHERE incident_id = %s AND resume_round = %s "
                    "AND checkpoint->'reuse_key' = %s",
                    (next_round, incident_id, expected_round, Jsonb(expected_input_key)),
                )
        return True


def resume_held(database_url: str, incident_id: str, now_ms: int) -> bool:
    """held인 Incident만 analyzing으로 돌린다. 재개했으면 True(수동 재개, #475)."""
    with psycopg.connect(database_url) as conn, conn.transaction():
        incident = _locked_incident(conn, incident_id)
        if incident is None or incident["status"] != "held":
            return False
        l2 = dict(incident["details"].get("l2_analyze", {}))
        l2["failure_streak"] = 0
        for key in _RETRY_MARKS:
            l2.pop(key, None)
        updated = {
            **incident,
            "status": "analyzing",
            "updated_at": now_ms,
            "details": {**incident["details"], "l2_analyze": l2},
        }
        validate_contract("incident", updated)
        _update_incident(conn, updated)
        return True


def _diagnostics(
    details: dict[str, Any],
    *,
    asset_lookup_failed: bool,
    dropped_techniques: int,
    dropped_refs: int = 0,
    evidence_omitted: int = 0,
    unreadable_tickets: int = 0,
) -> dict[str, Any]:
    l2 = dict(details.get("l2_analyze", {}))
    l2.pop("stopped", None)
    for key in _RETRY_MARKS:
        l2.pop(key, None)
    l2.update(
        asset_lookup_failed=asset_lookup_failed,
        dropped_techniques=dropped_techniques,
        # 조사가 고른 SIEM 문서 중 저장하지 못해 버린 수(#382). 값은 남기지 않는다
        dropped_refs=dropped_refs,
        # 보고 입력 예산 때문에 발췌를 싣지 못한 발급 근거 수(#382)
        evidence_omitted=evidence_omitted,
        unreadable_tickets=unreadable_tickets,
        failure_streak=0,
    )
    return {**details, "l2_analyze": l2}


def read_checkpoint(conn: psycopg.Connection, incident_id: str) -> dict[str, Any] | None:
    """Caller holds the incident row lock so the checkpoint and round share one decision."""
    row = conn.execute(
        "SELECT resume_round, checkpoint FROM l2_analysis_checkpoints WHERE incident_id = %s",
        (incident_id,),
    ).fetchone()
    return None if row is None else {"resume_round": row[0], "checkpoint": row[1]}


def upsert_checkpoint_locked(
    conn: psycopg.Connection,
    incident_id: str,
    *,
    resume_round: int,
    checkpoint: dict[str, Any],
) -> None:
    """Caller holds the incident row lock and has revalidated its current input key."""
    conn.execute(
        "INSERT INTO l2_analysis_checkpoints (incident_id, resume_round, checkpoint) "
        "VALUES (%s, %s, %s) ON CONFLICT (incident_id) DO UPDATE "
        "SET resume_round = EXCLUDED.resume_round, checkpoint = EXCLUDED.checkpoint",
        (incident_id, resume_round, Jsonb(checkpoint)),
    )


def delete_checkpoint_locked(conn: psycopg.Connection, incident_id: str) -> None:
    """Delete the incident's checkpoint inside the transaction holding its row lock."""
    conn.execute("DELETE FROM l2_analysis_checkpoints WHERE incident_id = %s", (incident_id,))


def delete_checkpoint_key_locked(
    conn: psycopg.Connection,
    incident_id: str,
    resume_round: int,
    input_key: dict[str, Any],
) -> None:
    """Delete only the matching checkpoint, preserving a newer input's row."""
    conn.execute(
        "DELETE FROM l2_analysis_checkpoints WHERE incident_id = %s AND resume_round = %s "
        "AND checkpoint->'reuse_key' = %s",
        (incident_id, resume_round, Jsonb(input_key)),
    )


def _checkpoint_matches_reservation(
    checkpoint: dict[str, Any], resume_round: int, input_key: dict[str, Any]
) -> bool:
    payload = checkpoint["checkpoint"]
    return (
        checkpoint["resume_round"] == resume_round
        and isinstance(payload, dict)
        and payload.get("reuse_key") == input_key
    )


def _check_input_key(
    conn: psycopg.Connection,
    callback: Callable[[psycopg.Connection], bool],
) -> bool | None:
    """Run input revalidation in a savepoint so lookup errors do not poison the save."""
    try:
        with conn.transaction():
            return callback(conn)
    except Exception:
        # A failed callback must not be repeated by the failure path. If the database
        # connection itself is unavailable, the enclosing save will still fail too.
        return None


def _entity_key(entity: dict[str, Any]) -> tuple[str, str]:
    return entity["type"], normalize_entity_value(entity["type"], entity["value"])


def _add_record_entities(
    existing: list[dict[str, Any]], records: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], int]:
    """레코드 엔티티 중 새로 더해질 것을 인용 순서로 상한까지만 더하고, 넘긴 수를 센다."""
    added = _merge_entities(existing, records)[len(existing) :]
    return [*existing, *added[:RECORD_ENTITY_CAP]], max(0, len(added) - RECORD_ENTITY_CAP)


def _merge_entities(
    existing: list[dict[str, Any]], added: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    out = list(existing)
    seen = {_entity_key(item) for item in out}
    for entity in added:
        key = _entity_key(entity)
        if key not in seen:
            seen.add(key)
            out.append(entity)
    return out


def _locked_incident(conn: psycopg.Connection, incident_id: str) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cursor:
        row = cursor.execute(
            "SELECT * FROM incidents WHERE id = %s FOR UPDATE", (incident_id,)
        ).fetchone()
    return None if row is None else _contract_row("incident", row)


def _insert_artifact(conn: psycopg.Connection, artifact: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO incident_artifacts "
        "(id, incident_id, analysis_round, verdict, summary, assessed_severity, timeline, "
        "techniques, impact, cause, further_risk, evidence_ids, created_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            artifact["id"],
            artifact["incident_id"],
            artifact["analysis_round"],
            artifact["verdict"],
            artifact["summary"],
            artifact["assessed_severity"],
            Jsonb(artifact["timeline"]),
            Jsonb(artifact["techniques"]),
            artifact["impact"],
            artifact["cause"],
            artifact["further_risk"],
            artifact["evidence_ids"],
            to_datetime(artifact["created_at"]),
        ),
    )


def _insert_proposal(conn: psycopg.Connection, proposal: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO incident_proposals "
        "(id, artifact_id, kind, seq, priority, title, detail, rationale, created_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            proposal["id"],
            proposal["artifact_id"],
            proposal["kind"],
            proposal["seq"],
            proposal["priority"],
            proposal["title"],
            proposal["detail"],
            proposal["rationale"],
            to_datetime(proposal["created_at"]),
        ),
    )


def _update_incident(conn: psycopg.Connection, incident: dict[str, Any]) -> None:
    conn.execute(
        "UPDATE incidents SET title = %s, summary = %s, status = %s, entities = %s, "
        "assessed_severity = %s, analysis_round = %s, updated_at = %s, details = %s "
        "WHERE id = %s",
        (
            incident["title"],
            incident["summary"],
            incident["status"],
            Jsonb(incident["entities"]),
            incident["assessed_severity"],
            incident["analysis_round"],
            to_datetime(incident["updated_at"]),
            Jsonb(incident["details"]),
            incident["id"],
        ),
    )
