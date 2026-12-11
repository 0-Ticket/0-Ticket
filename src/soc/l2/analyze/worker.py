"""analyzing Incident를 조사하고 검토 가능한 Artifact로 저장하는 L2 워커."""

import hashlib
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from itertools import chain
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from soc.agent import AgentResult, AgentTask, first_call_size, run_agent
from soc.agent.claim import INCIDENT, RateLimits, try_claim
from soc.contracts import ContractError, to_datetime, to_epoch_ms
from soc.evidence import evidence_excerpts, fit_to_budget, issue
from soc.l2.analyze.context import AnalyzeContext, read_context
from soc.l2.analyze.store import (
    InputKeyValidationError,
    delete_checkpoint_locked,
    read_checkpoint,
    save_failure,
    save_success,
    upsert_checkpoint_locked,
)
from soc.l2.analyze.tasks import make_investigate_task, make_report_task
from soc.l2.config import AnalyzeSettings, read_analyze_settings
from soc.l3.hunt.store import attack_names
from soc.tools.siem import TARGET_FILTERS

Run = Callable[[AgentTask], AgentResult]
_RETRYABLE_REPORT_FAILURES = {"provider_error", "rate_limited", "log_error"}
# query_siem의 공통 인자. 필터는 대상별 목록(TARGET_FILTERS)에서 가져온다
_COMMON_QUERY_KEYS = frozenset({"target", "start_ms", "end_ms", "sort", "limit"})
_QUERY_KEYS = _COMMON_QUERY_KEYS | set(chain.from_iterable(TARGET_FILTERS.values()))
_EVIDENCE_KEYS = _COMMON_QUERY_KEYS | set(TARGET_FILTERS["evidence"])
# 조사 멀티턴에서 도구 결과가 쌓일 여유(#475, D-107). 보고(8,000자)보다 크게 잡는다
INVESTIGATE_RESERVE_CHARS = 24_000


def should_retry_report(failure: str | None) -> bool:
    return failure in _RETRYABLE_REPORT_FAILURES


def summarize_lookup(
    rows: list[dict[str, Any]], *, window: dict[str, int]
) -> tuple[list[dict[str, Any]], int]:
    """성공한 evidence 조회만 보고 입력으로 줄인다. Agent Log 원문 히트는 넘기지 않는다.

    값이 None인 인자는 "쓰지 않음"이라 뺀다(siem.py `_used_filters`와 같다). 모르는 키는 값이
    None이어도 거부한다. 사건 구간(`window`)과 겹치지 않는 조회는 오류로 세지 않고 뺀다(#456).
    """
    lookup = []
    errors = 0
    for row in rows:
        args, output = row["input"], row["output"]
        if row["name"] != "query_siem":
            continue
        if row["outcome"] == "error":
            errors += 1
            continue
        if not isinstance(args, dict) or row["outcome"] != "ok" or not set(args) <= _QUERY_KEYS:
            continue
        cleaned = {key: value for key, value in args.items() if value is not None}
        if cleaned.get("target") != "evidence":
            continue
        start, end = cleaned.get("start_ms"), cleaned.get("end_ms")
        if (
            not isinstance(row["id"], str)
            or not row["id"].startswith("agl_")
            or not set(cleaned) <= _EVIDENCE_KEYS
            or type(start) is not int
            or type(end) is not int
            or not 0 <= start < end
            # 사건 구간과 겹치는 조회만 인정한다. to는 handle 시작 시각이라 end_ms가 넘을 수 있다
            or not (start < window["to"] and end > window["from"])
            or any(
                type(value) is not (int if key in ("status_code", "limit") else str)
                or (isinstance(value, str) and not value)
                for key, value in cleaned.items()
                if key not in ("target", "start_ms", "end_ms")
            )
            or ("sort" in cleaned and cleaned["sort"] not in ("time_asc", "time_desc"))
            or ("limit" in cleaned and cleaned["limit"] < 1)
        ):
            continue
        if not isinstance(output, dict) or output.get("target") != "evidence":
            continue
        total, relation, hits, omitted = (
            output.get("total"),
            output.get("total_relation"),
            output.get("hits"),
            output.get("omitted"),
        )
        if (
            type(total) is not int
            or total < 0
            or relation not in ("eq", "gte")
            or not isinstance(hits, list)
            or type(omitted) is not int
            or omitted < 0
            or total < len(hits) + omitted
            or (total > 0 and not hits and omitted == 0)
        ):
            continue
        lookup.append(
            {
                "call_id": row["id"],
                "query": cleaned,
                "total": total,
                "total_relation": relation,
                "shown": len(hits),
                "omitted": omitted,
            }
        )
    return lookup, errors


class L2AnalyzeWorker:
    stage = "l2"
    name = "l2_analyze"
    # 실행기가 [executor.l2] concurrency만큼 동시에 부른다(D-105). 같은 건은 lock으로 막는다
    concurrent = True

    def __init__(
        self,
        database_url: str,
        settings: AnalyzeSettings,
        *,
        max_range_days: int,
        asset_statement_timeout_ms: int,
        attack_version: str,
        siem_config: dict[str, Any] | None = None,
        evidence_profile: str = "",
        max_checkpoint_chars: int = 78_000,
        run: Run = run_agent,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._database_url = database_url
        self._settings = settings
        self._max_range_days = max_range_days
        self._asset_statement_timeout_ms = asset_statement_timeout_ms
        self._attack_version = attack_version
        # 근거 발급(#382). 설정이 없으면 빈 값이고, 인용된 문서가 없으면 쓰이지 않는다
        self._siem_config = siem_config or {}
        self._evidence_profile = evidence_profile
        self._max_checkpoint_chars = _positive(max_checkpoint_chars, "agent.l2.max_input_chars")
        self._run = run
        self._clock = clock
        self._rate_limits = RateLimits()

    def poll(self, limit: int) -> list[str]:
        if type(limit) is not int or limit < 1:
            raise ValueError("limit은 양의 정수다")
        cutoff = to_epoch_ms(self._clock()) - self._settings.failure_retry_cooldown_ms
        with psycopg.connect(self._database_url, autocommit=True) as conn:
            rows = conn.execute(
                "SELECT id FROM incidents WHERE status = 'analyzing' OR (status = 'held' AND ("
                # 복구 불가 표식(D-107)이 있으면 Ticket 구성이 바뀔 때만, 없으면 쿨다운 뒤(D-028)
                "CASE WHEN details->'l2_analyze'->'auto_retry' = 'false'::jsonb "
                "THEN to_jsonb(ticket_ids) <> details->'l2_analyze'->'held_ticket_ids' "
                "ELSE (details->'l2_analyze'->>'held_at')::bigint <= %s END)) "
                "ORDER BY updated_at, id LIMIT %s",
                (cutoff, limit),
            ).fetchall()
        return [row[0] for row in rows]

    def handle(self, incident_id: str) -> None:
        try:
            outcome = self._analyze(incident_id)
        except Exception:
            self._rate_limits.reset(incident_id)
            raise
        if outcome not in ("rate_limited", "cancelled"):  # 취소는 횟수를 바꾸지 않는다(D-106)
            self._rate_limits.reset(incident_id)

    def _waits_for_rate_limit(self, incident_id: str, result: AgentResult) -> bool:
        """429면 세지 않고 다음 라운드에 다시 한다(True). 연속 상한이면 실패로 센다(D-106)."""
        return result.failure == "rate_limited" and not self._rate_limits.hit(
            self.name, incident_id
        )

    def _analyze(self, incident_id: str) -> str | None:
        """한 번 분석한다. 429로 미뤘으면 "rate_limited", 취소면 "cancelled"."""
        now_ms = to_epoch_ms(self._clock())
        checkpoint: dict[str, Any] | None = None
        investigate_task: AgentTask | None = None
        with psycopg.connect(self._database_url, autocommit=True) as conn:
            # 다른 작업(다른 프로세스 포함)이 분석 중이면 아무것도 하지 않는다(D-105).
            # 세션 lock이라 아래 FOR UPDATE 트랜잭션·체크포인트 저장과 따로 연결이 닫힐 때까지 쥔다
            if not try_claim(conn, INCIDENT, incident_id):
                return None
            with conn.transaction():
                row = conn.execute(
                    "SELECT status, analysis_round, details, ticket_ids FROM incidents "
                    "WHERE id = %s FOR UPDATE",
                    (incident_id,),
                ).fetchone()
                if row is None or row[0] not in ("analyzing", "held"):
                    return
                if row[0] == "held":
                    details = row[2]
                    l2 = dict(details.get("l2_analyze", {}))
                    if l2.get("auto_retry") is False:
                        # 복구 불가 실패(D-107): Ticket 구성이 그대로면 쿨다운이 지나도 쉬고,
                        # 바뀌었으면(순서까지 비교) 쿨다운 없이 바로 다시 한다
                        if list(row[3]) == l2.get("held_ticket_ids"):
                            return
                    else:
                        held_at = l2.get("held_at")
                        if type(held_at) is not int or (
                            now_ms - held_at < self._settings.failure_retry_cooldown_ms
                        ):
                            return
                    l2["failure_streak"] = 0
                    for key in ("held_at", "auto_retry", "held_ticket_ids"):
                        l2.pop(key, None)
                    conn.execute(
                        "UPDATE incidents SET status = 'analyzing', details = %s, updated_at = %s "
                        "WHERE id = %s",
                        (Jsonb({**details, "l2_analyze": l2}), to_datetime(now_ms), incident_id),
                    )
                read_round = row[1]
                context = read_context(
                    conn,
                    incident_id,
                    self._settings,
                    now_ms=now_ms,
                    max_range_days=self._max_range_days,
                    asset_statement_timeout_ms=self._asset_statement_timeout_ms,
                )
                if context is None:
                    return
                attempt = read_round + 1
                if context.tickets:
                    context, investigate_task = _fit_context(context, incident_id, attempt)
                reuse_key = _checkpoint_reuse_key(context)
                row_checkpoint = read_checkpoint(conn, incident_id)
                if row_checkpoint is not None:
                    payload = row_checkpoint["checkpoint"]
                    if (
                        row_checkpoint["resume_round"] == read_round
                        and _checkpoint_payload_valid(payload)
                        and payload["reuse_key"] == reuse_key
                        and _checkpoint_size(payload) <= self._max_checkpoint_chars
                    ):
                        checkpoint = payload
                    else:
                        # This transaction holds the Incident lock, so no newer checkpoint can
                        # be removed between input comparison and deletion.
                        delete_checkpoint_locked(conn, incident_id)

            if not context.tickets:
                self._save_failure(
                    conn,
                    incident_id,
                    read_round,
                    run_id=None,
                    failure="unreadable_tickets",
                    asset_lookup_failed=context.asset_lookup_failed,
                    unreadable_tickets=len(context.unreadable_tickets),
                    input_key=reuse_key,
                    unrecoverable=True,
                )
                return

            attempt = read_round + 1
            if checkpoint is None:
                if investigate_task is None:
                    context, investigate_task = _fit_context(context, incident_id, attempt)
                investigation = self._run(investigate_task)
                if investigation.failure == "cancelled":
                    return "cancelled"
                if self._waits_for_rate_limit(incident_id, investigation):
                    return "rate_limited"
                if not investigation.ok:
                    self._save_failure(
                        conn,
                        incident_id,
                        read_round,
                        run_id=investigation.run_id,
                        failure=investigation.failure or "provider_error",
                        asset_lookup_failed=context.asset_lookup_failed,
                        unreadable_tickets=len(context.unreadable_tickets),
                        input_key=reuse_key,
                        # 첫 호출이 보내지기 전에 입력 예산에 막힌 실패는 시간이 지나도 낫지 않는다
                        unrecoverable=(
                            investigation.failure == "budget_exceeded"
                            and investigation.usage.get("turns") == 0
                        ),
                    )
                    return

                current_run_id = investigation.run_id
                post_failure: str | None = None
                findings: dict[str, Any] = {}
                lookup: list[dict[str, Any]] = []
                lookup_errors = 0
                issued_ids: list[str] = []
                dropped_refs = 0
                try:
                    findings = {
                        key: value
                        for key, value in investigation.output.items()
                        if key != "siem_refs"
                    }
                    with conn.cursor(row_factory=dict_row) as cursor:
                        rows = cursor.execute(
                            "SELECT id, name, input, output, outcome FROM agent_logs "
                            "WHERE run_id = %s AND stage = 'l2' AND subject_type = 'incident' "
                            "AND subject_id = %s AND kind = 'tool' ORDER BY seq",
                            (investigation.run_id, incident_id),
                        ).fetchall()
                    lookup, lookup_errors = summarize_lookup(rows, window=context.window)
                    if not lookup:
                        post_failure = "missing_siem_query"
                    else:
                        # 조사에서 고른 SIEM 문서를 발급한다. 실패한 참조 수만 보고 입력에 넣는다.
                        issued = issue(
                            conn,
                            investigation.cited_siem_refs,
                            siem_config=self._siem_config,
                            siem_profile=self._evidence_profile,
                            now_ms=to_epoch_ms(self._clock()),
                        )
                        issued_ids = list(dict.fromkeys(issued.evidence_ids.values()))
                        dropped_refs = issued.dropped
                        checkpoint_payload = {
                            "findings": findings,
                            "lookup": lookup,
                            "lookup_errors": lookup_errors,
                            "issued_ids": issued_ids,
                            "dropped_refs": dropped_refs,
                            "reuse_key": reuse_key,
                        }
                        checkpoint_result = self._save_checkpoint(
                            conn,
                            incident_id,
                            read_round,
                            checkpoint_payload,
                            reuse_key,
                        )
                        if checkpoint_result in ("stale", "occupied"):
                            return
                        if checkpoint_result == "saved":
                            checkpoint = checkpoint_payload
                except Exception:
                    post_failure = "processing_error"
                if post_failure is not None:
                    self._save_failure(
                        conn,
                        incident_id,
                        read_round,
                        run_id=current_run_id,
                        failure=post_failure,
                        asset_lookup_failed=context.asset_lookup_failed,
                        unreadable_tickets=len(context.unreadable_tickets),
                        input_key=reuse_key,
                    )
                    return
            else:
                findings = checkpoint["findings"]
                lookup = checkpoint["lookup"]
                lookup_errors = checkpoint["lookup_errors"]
                issued_ids = checkpoint["issued_ids"]
                dropped_refs = checkpoint["dropped_refs"]
                # A checkpoint belongs to an earlier attempt. Only runs started in this
                # attempt are eligible for its failure record.
                current_run_id = None

            report: AgentResult | None = None
            evidence_omitted = 0
            report_failure: str | None = None
            try:
                excerpts = evidence_excerpts(conn, issued_ids)

                def build(shown: list[dict[str, Any]]) -> AgentTask:
                    return make_report_task(
                        incident_id,
                        attempt=attempt,
                        findings=findings,
                        incident=context.incident,
                        assets=context.assets,
                        previous_artifact=context.previous_artifact,
                        asset_lookup_failed=context.asset_lookup_failed,
                        context_evidence=context.evidence_ids,
                        issued_evidence_ids=tuple(issued_ids),
                        dropped_refs=dropped_refs,
                        evidence=shown,
                        evidence_omitted=len(issued_ids) - len(shown),
                        lookup=lookup,
                        lookup_errors=lookup_errors,
                    )

                report_task = fit_to_budget(excerpts, build, first_call_size)
                evidence_omitted = report_task.data["evidence_omitted"]
                report = self._run(report_task)
                report_run_id = report.run_id
                if report_run_id is not None:
                    current_run_id = report_run_id
                if should_retry_report(report.failure):
                    report = self._run(report_task)
                    report_run_id = report.run_id
                    if report_run_id is not None:
                        current_run_id = report_run_id
            except Exception:
                report_failure = "processing_error"

            if report_failure is not None:
                self._save_failure(
                    conn,
                    incident_id,
                    read_round,
                    run_id=current_run_id,
                    failure=report_failure,
                    asset_lookup_failed=context.asset_lookup_failed,
                    unreadable_tickets=len(context.unreadable_tickets),
                    input_key=reuse_key,
                )
                return
            if report is None:
                return
            if report.failure == "cancelled":
                return "cancelled"
            # 즉시 재시도 뒤에도 429면 다음 라운드에 다시 한다. 체크포인트가 있으면 보고만 다시 한다
            if self._waits_for_rate_limit(incident_id, report):
                return "rate_limited"
            if not report.ok:
                self._save_failure(
                    conn,
                    incident_id,
                    read_round,
                    run_id=current_run_id,
                    failure=report.failure or "provider_error",
                    asset_lookup_failed=context.asset_lookup_failed,
                    unreadable_tickets=len(context.unreadable_tickets),
                    input_key=reuse_key,
                )
                return

            try:
                names = attack_names(conn, self._attack_version)
                save_success(
                    conn,
                    incident_id,
                    expected_round=read_round,
                    expected_ticket_ids=context.incident["ticket_ids"],
                    findings=findings,
                    analysis=report.output,
                    attack_names=names,
                    asset_lookup_failed=context.asset_lookup_failed,
                    now_ms=to_epoch_ms(self._clock()),
                    dropped_refs=dropped_refs,
                    evidence_omitted=evidence_omitted,
                    unreadable_tickets=len(context.unreadable_tickets),
                    expected_input_key=reuse_key,
                    input_key_is_current=lambda current_conn: self._input_key_matches(
                        current_conn, incident_id, read_round, reuse_key
                    ),
                )
            except InputKeyValidationError:
                self._save_failure(
                    conn,
                    incident_id,
                    read_round,
                    run_id=current_run_id,
                    failure="processing_error",
                    asset_lookup_failed=context.asset_lookup_failed,
                    unreadable_tickets=len(context.unreadable_tickets),
                    input_key=reuse_key,
                    validate_input=False,
                )
            except ContractError:
                self._save_failure(
                    conn,
                    incident_id,
                    read_round,
                    run_id=current_run_id,
                    failure="artifact_contract_error",
                    asset_lookup_failed=context.asset_lookup_failed,
                    unreadable_tickets=len(context.unreadable_tickets),
                    input_key=reuse_key,
                )
            except Exception:
                self._save_failure(
                    conn,
                    incident_id,
                    read_round,
                    run_id=current_run_id,
                    failure="processing_error",
                    asset_lookup_failed=context.asset_lookup_failed,
                    unreadable_tickets=len(context.unreadable_tickets),
                    input_key=reuse_key,
                )

    def _save_failure(
        self,
        conn: psycopg.Connection,
        incident_id: str,
        read_round: int,
        *,
        run_id: str | None,
        failure: str,
        asset_lookup_failed: bool,
        unreadable_tickets: int,
        input_key: dict[str, Any],
        validate_input: bool = True,
        unrecoverable: bool = False,
    ) -> None:
        save_failure(
            conn,
            incident_id,
            expected_round=read_round,
            failure=failure,
            run_id=run_id,
            asset_lookup_failed=asset_lookup_failed,
            max_failures=self._settings.max_failures,
            now_ms=to_epoch_ms(self._clock()),
            unreadable_tickets=unreadable_tickets,
            unrecoverable=unrecoverable,
            expected_input_key=input_key,
            input_key_is_current=(
                lambda current_conn: self._input_key_matches(
                    current_conn, incident_id, read_round, input_key
                )
            )
            if validate_input
            else None,
        )

    def _input_key_matches(
        self,
        conn: psycopg.Connection,
        incident_id: str,
        read_round: int,
        expected_key: dict[str, Any],
    ) -> bool:
        context = read_context(
            conn,
            incident_id,
            self._settings,
            now_ms=to_epoch_ms(self._clock()),
            max_range_days=self._max_range_days,
            asset_statement_timeout_ms=self._asset_statement_timeout_ms,
        )
        if context is None:
            return False
        if context.tickets:
            context, _ = _fit_context(context, incident_id, read_round + 1)
        return _checkpoint_reuse_key(context) == expected_key

    def _save_checkpoint(
        self,
        conn: psycopg.Connection,
        incident_id: str,
        expected_round: int,
        payload: dict[str, Any],
        expected_key: dict[str, Any],
    ) -> str:
        serialized_size = _checkpoint_size(payload)
        with conn.transaction():
            row = conn.execute(
                "SELECT status, analysis_round FROM incidents WHERE id = %s FOR UPDATE",
                (incident_id,),
            ).fetchone()
            if row is None or row[0] != "analyzing" or row[1] != expected_round:
                return "stale"

            current_context = read_context(
                conn,
                incident_id,
                self._settings,
                now_ms=to_epoch_ms(self._clock()),
                max_range_days=self._max_range_days,
                asset_statement_timeout_ms=self._asset_statement_timeout_ms,
            )
            if current_context is None:
                delete_checkpoint_locked(conn, incident_id)
                return "stale"
            if current_context.tickets:
                current_context, _ = _fit_context(current_context, incident_id, expected_round + 1)
            current_key = _checkpoint_reuse_key(current_context)
            existing = read_checkpoint(conn, incident_id)
            if current_key != expected_key:
                if existing is not None:
                    existing_payload = existing["checkpoint"]
                    if (
                        existing["resume_round"] != expected_round
                        or not _checkpoint_payload_valid(existing_payload)
                        or existing_payload["reuse_key"] != current_key
                    ):
                        delete_checkpoint_locked(conn, incident_id)
                return "stale"
            if existing is not None:
                existing_payload = existing["checkpoint"]
                if (
                    existing["resume_round"] == expected_round
                    and _checkpoint_payload_valid(existing_payload)
                    and existing_payload["reuse_key"] == expected_key
                ):
                    return "occupied"
                delete_checkpoint_locked(conn, incident_id)
            if serialized_size > self._max_checkpoint_chars:
                return "oversized"
            upsert_checkpoint_locked(
                conn,
                incident_id,
                resume_round=expected_round,
                checkpoint=payload,
            )
            return "saved"


def _fit_context(
    context: AnalyzeContext, incident_id: str, attempt: int
) -> tuple[AnalyzeContext, AgentTask]:
    """입력 예산(여유 INVESTIGATE_RESERVE_CHARS 제외)에 들어가는 만큼만 실은 문맥과 조사 태스크.

    Incident당 Ticket 상한이 없어 입력이 `[agent.l2] max_input_chars`를 넘을 수 있다. 넘으면
    `budget_exceeded`는 재시도 사유가 아니라 보류로 가고 입력이 줄지 않아 그 Incident는 다시
    분석되지 않는다(#453, D-103). 그래서 앞쪽 Ticket까지만 싣고 뺀 수를 `omitted_tickets`에
    남긴다. Ticket 하나도 통째로 들어가지 않으면 첫 Ticket의 Alert를 시간순으로 예산까지만
    싣고 뺀 수를 `omitted_alerts`에 남긴다(#475). Alert가 하나도 안 들어가도 그 Ticket은
    보내고, 그래도 넘으면 기존대로 run이 알린다.
    """

    def build(shown: list[dict[str, Any]]) -> tuple[AnalyzeContext, AgentTask]:
        return _investigate(context.limited(len(shown)), incident_id, attempt)

    def measure(pair: tuple[AnalyzeContext, AgentTask]) -> tuple[int, int]:
        return first_call_size(pair[1])

    fitted, task = fit_to_budget(
        list(context.bundles),
        build,
        measure,
        max_items=None,
        max_chars=None,
        reserve_chars=INVESTIGATE_RESERVE_CHARS,
    )
    if fitted.tickets:
        return fitted, task
    # 첫 Ticket도 통째로는 안 들어간다. 그 Ticket의 Alert를 시간순으로 예산까지만 싣는다
    first = context.limited(1)
    ordered = sorted(first.alerts, key=lambda item: (item["time"], item["id"]))
    return fit_to_budget(
        ordered,
        lambda shown: _investigate(context.limited(1, len(shown)), incident_id, attempt),
        measure,
        max_items=None,
        max_chars=None,
        reserve_chars=INVESTIGATE_RESERVE_CHARS,
    )


def _investigate(
    limited: AnalyzeContext, incident_id: str, attempt: int
) -> tuple[AnalyzeContext, AgentTask]:
    return limited, make_investigate_task(
        incident_id,
        attempt=attempt,
        data=limited.investigate_data(),
        allowed_evidence_ids=limited.evidence_ids,
    )


def _checkpoint_reuse_key(context: AnalyzeContext) -> dict[str, Any]:
    """Return only stable IDs and a fingerprint for the reconstructed report context."""
    evidence_fingerprint = hashlib.sha256(
        json.dumps(
            sorted(set(context.evidence_ids)), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    return {
        "ticket_ids": sorted(set(context.incident["ticket_ids"])),
        "read_ticket_ids": sorted({bundle["ticket"]["id"] for bundle in context.bundles}),
        "input_ticket_ids": sorted({ticket["id"] for ticket in context.tickets}),
        "context_evidence_fingerprint": evidence_fingerprint,
        "review_round": context.incident["review_round"],
        "latest_rejection_id": context.latest_rejection_id,
        "previous_artifact_id": (
            None if context.previous_artifact is None else context.previous_artifact["id"]
        ),
    }


def _checkpoint_size(payload: dict[str, Any]) -> int:
    return len(
        json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def _checkpoint_payload_valid(payload: Any) -> bool:
    if not isinstance(payload, dict) or set(payload) != {
        "findings",
        "lookup",
        "lookup_errors",
        "issued_ids",
        "dropped_refs",
        "reuse_key",
    }:
        return False
    if (
        not isinstance(payload["findings"], dict)
        or "siem_refs" in payload["findings"]
        or not isinstance(payload["lookup"], list)
        or type(payload["lookup_errors"]) is not int
        or payload["lookup_errors"] < 0
        or not isinstance(payload["issued_ids"], list)
        or any(not isinstance(item, str) for item in payload["issued_ids"])
        or type(payload["dropped_refs"]) is not int
        or payload["dropped_refs"] < 0
        or not isinstance(payload["reuse_key"], dict)
    ):
        return False
    return True


def build_worker(config: dict[str, Any]) -> L2AnalyzeWorker:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise ValueError("DATABASE_URL이 필요하다")
    agent_config = config.get("agent", {})
    if not isinstance(agent_config, dict):
        raise ValueError("agent.l2.max_input_chars must be a positive integer")
    l2_agent_config = agent_config.get("l2", {})
    if not isinstance(l2_agent_config, dict):
        raise ValueError("agent.l2.max_input_chars must be a positive integer")
    max_input_chars = _positive(
        l2_agent_config.get("max_input_chars", 78_000), "agent.l2.max_input_chars"
    )
    settings = read_analyze_settings(config["l2"])
    max_range_days = _positive(config["tools"]["max_range_days"], "tools.max_range_days")
    asset_timeout = _positive(
        config["asset_lookup"]["statement_timeout_ms"],
        "asset_lookup.statement_timeout_ms",
    )
    attack_version = config["l3"]["intel"]["attack"]["version"]
    if not isinstance(attack_version, str) or not attack_version:
        raise ValueError("l3.intel.attack.version이 필요하다")
    siem = config["tools"].get("siem", {})
    evidence_profile = siem.get("evidence_siem_profile", "")
    if not isinstance(evidence_profile, str) or not evidence_profile:
        raise ValueError("[tools.siem] evidence_siem_profile이 필요하다")
    return L2AnalyzeWorker(
        database_url,
        settings,
        max_range_days=max_range_days,
        asset_statement_timeout_ms=asset_timeout,
        attack_version=attack_version,
        siem_config=dict(siem),
        evidence_profile=evidence_profile,
        max_checkpoint_chars=max_input_chars,
    )


def _positive(value: object, name: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name}은 양의 정수다")
    return value
