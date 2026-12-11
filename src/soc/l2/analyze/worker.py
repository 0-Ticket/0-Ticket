"""analyzing Incident를 조사하고 검토 가능한 Artifact로 저장하는 L2 워커."""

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
from soc.contracts import to_datetime, to_epoch_ms
from soc.evidence import evidence_excerpts, fit_to_budget, issue
from soc.l2.analyze.context import AnalyzeContext, read_context
from soc.l2.analyze.store import save_failure, save_success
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
        self._run = run
        self._clock = clock
        self._rate_limits = RateLimits()

    def poll(self, limit: int) -> list[str]:
        if type(limit) is not int or limit < 1:
            raise ValueError("limit은 양의 정수다")
        cutoff = to_epoch_ms(self._clock()) - self._settings.failure_retry_cooldown_ms
        with psycopg.connect(self._database_url, autocommit=True) as conn:
            rows = conn.execute(
                "SELECT id FROM incidents WHERE status = 'analyzing' OR "
                "(status = 'held' AND (details->'l2_analyze'->>'held_at')::bigint <= %s) "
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
        """한 번 분석한다. 429로 미뤘거나 상한에 닿았으면 "rate_limited", 취소면 "cancelled"."""
        now_ms = to_epoch_ms(self._clock())
        with psycopg.connect(self._database_url, autocommit=True) as conn:
            # 다른 작업(다른 프로세스 포함)이 분석 중이면 아무것도 하지 않는다(D-105)
            if not try_claim(conn, INCIDENT, incident_id):
                return None
            with conn.transaction():
                row = conn.execute(
                    "SELECT status, analysis_round, details FROM incidents "
                    "WHERE id = %s FOR UPDATE",
                    (incident_id,),
                ).fetchone()
                if row is None or row[0] not in ("analyzing", "held"):
                    return
                if row[0] == "held":
                    details = row[2]
                    l2 = dict(details.get("l2_analyze", {}))
                    held_at = l2.get("held_at")
                    if type(held_at) is not int or (
                        now_ms - held_at < self._settings.failure_retry_cooldown_ms
                    ):
                        return
                    l2["failure_streak"] = 0
                    l2.pop("held_at", None)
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
            context, investigate_task = _fit_context(context, incident_id, attempt)
            investigation = self._run(investigate_task)
            if investigation.failure == "cancelled":
                return "cancelled"
            if self._waits_for_rate_limit(incident_id, investigation):
                return "rate_limited"
            if not investigation.ok:
                self._save_failure(conn, incident_id, read_round, investigation, context)
                return investigation.failure

            with conn.cursor(row_factory=dict_row) as cursor:
                rows = cursor.execute(
                    "SELECT id, name, input, output, outcome FROM agent_logs "
                    "WHERE run_id = %s AND stage = 'l2' AND subject_type = 'incident' "
                    "AND subject_id = %s AND kind = 'tool' ORDER BY seq",
                    (investigation.run_id, incident_id),
                ).fetchall()
            lookup, lookup_errors = summarize_lookup(rows, window=context.window)
            if not lookup:
                self._save_failure(
                    conn,
                    incident_id,
                    read_round,
                    investigation,
                    context,
                    failure="missing_siem_query",
                )
                return

            # 조사가 고른 SIEM 문서를 여기서 발급한다(#382, D-085). 모델은 인용만 했다.
            # 실패는 그 근거만 버리고 계속한다. 버린 수만 보고 입력에 넣는다
            issued = issue(
                conn,
                investigation.cited_siem_refs,
                siem_config=self._siem_config,
                siem_profile=self._evidence_profile,
                now_ms=to_epoch_ms(self._clock()),
            )
            issued_ids = list(dict.fromkeys(issued.evidence_ids.values()))
            excerpts = evidence_excerpts(conn, issued_ids)

            def build(shown: list[dict[str, Any]]) -> AgentTask:
                return make_report_task(
                    incident_id,
                    attempt=attempt,
                    findings=investigation.output,
                    incident=context.incident,
                    assets=context.assets,
                    previous_artifact=context.previous_artifact,
                    asset_lookup_failed=context.asset_lookup_failed,
                    context_evidence=context.evidence_ids,
                    issued_evidence_ids=tuple(issued_ids),
                    dropped_refs=issued.dropped,
                    evidence=shown,
                    evidence_omitted=len(issued_ids) - len(shown),
                    lookup=lookup,
                    lookup_errors=lookup_errors,
                )

            try:
                report_task = fit_to_budget(excerpts, build, first_call_size)
            except Exception:  # 길이를 잴 수 없으면 발췌 없이 보낸다. 설정 오류는 run이 알린다
                report_task = build([])
            evidence_omitted = report_task.data["evidence_omitted"]
            report = self._run(report_task)
            if should_retry_report(report.failure):
                report = self._run(report_task)
            if report.failure == "cancelled":
                return "cancelled"
            # 즉시 재시도 뒤에도 429면 다음 라운드에 조사부터 다시 한다
            if self._waits_for_rate_limit(incident_id, report):
                return "rate_limited"
            if not report.ok:
                self._save_failure(conn, incident_id, read_round, report, context)
                return report.failure

            names = attack_names(conn, self._attack_version)
            save_success(
                conn,
                incident_id,
                expected_round=read_round,
                expected_ticket_ids=context.incident["ticket_ids"],
                findings=investigation.output,
                analysis=report.output,
                attack_names=names,
                asset_lookup_failed=context.asset_lookup_failed,
                now_ms=to_epoch_ms(self._clock()),
                dropped_refs=issued.dropped,
                evidence_omitted=evidence_omitted,
            )

    def _save_failure(
        self,
        conn: psycopg.Connection,
        incident_id: str,
        read_round: int,
        result: AgentResult,
        context: Any,
        *,
        failure: str | None = None,
    ) -> None:
        save_failure(
            conn,
            incident_id,
            expected_round=read_round,
            failure=failure or result.failure or "provider_error",
            run_id=result.run_id,
            asset_lookup_failed=context.asset_lookup_failed,
            max_failures=self._settings.max_failures,
            now_ms=to_epoch_ms(self._clock()),
        )


def _fit_context(
    context: AnalyzeContext, incident_id: str, attempt: int
) -> tuple[AnalyzeContext, AgentTask]:
    """입력 예산에 들어가는 Ticket까지만 실은 문맥과 조사 태스크(#453, D-103).

    Incident당 Ticket 상한이 없어 입력이 `[agent.l2] max_input_chars`를 넘을 수 있다. 넘으면
    `budget_exceeded`는 재시도 사유가 아니라 보류로 가고 입력이 줄지 않아 그 Incident는 다시
    분석되지 않는다. 그래서 앞쪽 Ticket까지만 싣고 뺀 수를 모델 입력(`omitted_tickets`)에 남긴다.
    Ticket 하나도 들어가지 않으면 하나만 싣는다(그래도 넘으면 기존대로 run이 알린다).
    """

    def build(shown: list[dict[str, Any]]) -> tuple[AnalyzeContext, AgentTask]:
        limited = context.limited(len(shown))
        return limited, make_investigate_task(
            incident_id,
            attempt=attempt,
            data=limited.investigate_data(),
            allowed_evidence_ids=limited.evidence_ids,
        )

    fitted, task = fit_to_budget(
        list(context.bundles),
        build,
        lambda pair: first_call_size(pair[1]),
        max_items=None,
        max_chars=None,
    )
    return (fitted, task) if fitted.tickets else build(list(context.bundles)[:1])


def build_worker(config: dict[str, Any]) -> L2AnalyzeWorker:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise ValueError("DATABASE_URL이 필요하다")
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
    )


def _positive(value: object, name: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name}은 양의 정수다")
    return value
