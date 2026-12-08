"""공격자 측 엔티티 후보를 모두 검토하고 Incident 분류를 저장하는 L2 워커(#453, D-103)."""

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from soc.agent import AgentResult, AgentTask, run_agent
from soc.l2.branch import build_branch
from soc.l2.branch.candidates import candidate_context
from soc.l2.branch.decide import Candidate, Decision, make_task, resolve_decision
from soc.l2.branch.graph import read_graph
from soc.l2.branch.store import save_branch
from soc.l2.config import BranchSettings, read_settings

Run = Callable[[AgentTask], AgentResult]
_RETRYABLE_DEPENDENCY_FAILURES = {"provider_error", "rate_limited", "log_error"}
_LOGGER = logging.getLogger(__name__)
# 분류 방식(묶음 비교·승자 종료 규칙)이 바뀌면 올린다. 다른 버전이 저장한 진행은 이어 가지 않는다.
CLASSIFY_VERSION = 3


class BranchFailure(Exception):
    pass


class _BranchDependencyWait(Exception):
    def __init__(self, reason: str, *, clear_progress: bool = False) -> None:
        self.reason = reason
        self.clear_progress = clear_progress
        super().__init__(reason)


def _snapshot(candidates: Any) -> list[dict[str, Any]]:
    """후보 Incident와 그때 이어져 있던 Ticket 전부. 유사도 점수는 없다(D-103)."""
    return [
        {
            "incident_id": item.incident["id"],
            "ticket_ids": list(item.incident["ticket_ids"]),
            "updated_at": item.incident["updated_at"],
        }
        for item in candidates
    ]


def _same_candidates(previous: list[dict[str, Any]] | None, current: list[dict[str, Any]]) -> bool:
    """후보 Incident와 이어진 Ticket이 같으면 같은 후보다. updated_at 변화는 무시한다.

    Incident 내용이 바뀌어도 후보 집합이 같으면 진행을 이어 간다. 종료·상한·소속 변경은
    후보 재조회와 저장 직전 검증이 따로 잡는다.
    """
    if previous is None:
        return False
    return [_candidate_key(item) for item in previous] == [_candidate_key(item) for item in current]


def _candidate_key(item: dict[str, Any]) -> tuple[Any, Any]:
    return (item.get("incident_id"), tuple(item.get("ticket_ids", ())))


@dataclass(frozen=True)
class L2BranchWorker:
    database_url: str
    settings: BranchSettings
    run: Run = run_agent
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    stage = "l2"
    name = "l2_branch"

    def poll(self, limit: int) -> list[str]:
        if type(limit) is not int or limit < 1:
            raise ValueError("limit은 양의 정수다")
        now_ms = int(self.clock().timestamp() * 1000)
        with psycopg.connect(self.database_url, autocommit=True) as conn:
            rows = conn.execute(
                """SELECT id FROM tickets WHERE status = 'escalated'
                AND COALESCE((details #>> '{l2_branch,next_retry_at}')::bigint, 0) <= %s
                ORDER BY COALESCE((details #>> '{l2_branch,next_retry_at}')::bigint,
                    floor(extract(epoch FROM updated_at) * 1000)::bigint), id LIMIT %s""",
                (now_ms, limit),
            ).fetchall()
        return [row[0] for row in rows]

    def handle(self, ticket_id: str) -> None:
        now = self.clock()
        now_ms = int(now.timestamp() * 1000)
        with psycopg.connect(self.database_url, autocommit=True) as conn:
            row = conn.execute(
                "SELECT status, details #>> '{l2_branch,next_retry_at}' FROM tickets WHERE id = %s",
                (ticket_id,),
            ).fetchone()
            if row is None or row[0] != "escalated" or row[1] and int(row[1]) > now_ms:
                return
            try:
                context = build_branch(conn, ticket_id)
                graph = read_graph(
                    conn,
                    ticket_id,
                    _sources(context),
                    max_candidates=self.settings.max_candidates,
                )
                candidates = tuple(
                    Candidate(
                        item.incident,
                        item.paths,
                        matched_entities=item.matched_entities,
                        **candidate_context(conn, item.incident),
                    )
                    for item in graph.candidates
                )
                snapshot = _snapshot(candidates)
                previous = context.ticket["details"].get("l2_branch", {})
                progress = (
                    previous.get("progress", {})
                    if _same_candidates(previous.get("snapshot"), snapshot)
                    else {}
                )
                state = {
                    "coverage": "complete",
                    "reason": graph.reason if candidates else "no_candidate",
                    "paths": list(graph.paths[:50]),
                    "candidates": snapshot,
                    "snapshot": snapshot,
                    "progress": progress,
                    "failures": previous.get("failures", 0),
                }
                if not candidates:
                    self._finish(
                        conn,
                        context,
                        Decision(None, "default", "no_candidate"),
                        state,
                        now_ms,
                        snapshot,
                    )
                    return
                self._classify(conn, context, candidates, state, now_ms, snapshot)
            except _BranchDependencyWait as exc:
                self._wait_for_dependency(
                    conn, ticket_id, exc.reason, clear_progress=exc.clear_progress
                )
            except BranchFailure as exc:
                _failure(
                    conn,
                    ticket_id,
                    str(exc),
                    int(self.clock().timestamp() * 1000),
                    self.settings,
                )
            except Exception as exc:
                _failure(
                    conn,
                    ticket_id,
                    type(exc).__name__,
                    int(self.clock().timestamp() * 1000),
                    self.settings,
                )

    def _classify(
        self,
        conn: psycopg.Connection,
        context: Any,
        candidates: tuple[Candidate, ...],
        state: dict[str, Any],
        now_ms: int,
        snapshot: list[dict[str, Any]],
    ) -> None:
        by_id = {candidate.incident["id"]: candidate for candidate in candidates}
        progress = state["progress"]
        if progress and (
            progress.get("version") != CLASSIFY_VERSION
            or progress.get("batch_size") != self.settings.max_candidates
        ):
            # 다른 방식·묶음 크기로 저장한 진행은 앞 묶음의 승자가 맞지 않을 수 있어 처음부터 한다.
            progress = {}
        progress = progress or self._new_progress("initial", list(by_id))
        calls = 0
        while calls < self.settings.max_calls_per_cycle:
            pool = progress["pool"]
            batch = tuple(
                by_id[key]
                for key in pool[
                    progress["cursor"] : progress["cursor"] + self.settings.max_candidates
                ]
            )
            if not batch:
                raise BranchFailure("empty_batch")
            result = self.run(
                make_task(
                    context,
                    batch,
                    {
                        "coverage": "complete",
                        "reason": "paths_found",
                        "phase": progress["phase"],
                    },
                )
            )
            if result.failure == "cancelled":
                return
            decision = resolve_decision(result, batch)
            if decision.source == "error":
                if decision.fallback in _RETRYABLE_DEPENDENCY_FAILURES:
                    raise _BranchDependencyWait(decision.fallback)
                raise BranchFailure(decision.fallback or "model_error")
            calls += 1
            if decision.incident_id is not None:
                progress["winners"].append(decision.incident_id)
            progress["cursor"] += len(batch)
            state["progress"] = progress
            if progress["cursor"] < len(pool):
                _record(conn, context.ticket["id"], state)
                continue
            winners = list(dict.fromkeys(progress["winners"]))
            if len(winners) <= 1:
                # 승자가 없으면 새 Incident, 한 명이면 마지막 묶음이 new여도 그 승자를 쓴다
                winner = Decision(winners[0] if winners else None, "agent", None)
                self._finish(conn, context, winner, state, now_ms, snapshot)
                return
            progress = self._new_progress("final", winners)
            state["progress"] = progress
            _record(conn, context.ticket["id"], state)
        _record(conn, context.ticket["id"], state)

    def _new_progress(self, phase: str, pool: list[str]) -> dict[str, Any]:
        return {
            "version": CLASSIFY_VERSION,
            "batch_size": self.settings.max_candidates,
            "phase": phase,
            "pool": pool,
            "cursor": 0,
            "winners": [],
        }

    def _finish(
        self,
        conn: psycopg.Connection,
        context: Any,
        decision: Decision,
        state: dict[str, Any],
        now_ms: int,
        snapshot: list[dict[str, Any]],
    ) -> None:
        fresh = read_graph(
            conn,
            context.ticket["id"],
            _sources(context),
            max_candidates=self.settings.max_candidates,
        ).candidates
        if not _same_candidates(snapshot, _snapshot(fresh)):
            state["reason"] = "candidates_changed"
            state["progress"] = {}
            _record(conn, context.ticket["id"], state)
            return
        details = {
            **state,
            "decision_source": decision.source,
            "decision_fallback": decision.fallback,
        }
        details.pop("progress", None)
        saved = save_branch(conn, context, decision, details, now_ms=now_ms)
        if not saved.saved and saved.reason:
            raise BranchFailure(saved.reason)

    def _wait_for_dependency(
        self,
        conn: psycopg.Connection,
        ticket_id: str,
        reason: str,
        *,
        clear_progress: bool = False,
    ) -> None:
        next_retry_at = int(self.clock().timestamp() * 1000) + self.settings.failure_retry_delay_ms
        patch: dict[str, Any] = {
            "coverage": "incomplete",
            "reason": reason,
            "next_retry_at": next_retry_at,
        }
        if clear_progress:
            patch["progress"] = {}
        if _patch_branch_state(conn, ticket_id, patch):
            _LOGGER.warning(
                "L2 branch dependency wait reason=%s ticket_id=%s next_retry_at=%s",
                reason,
                ticket_id,
                next_retry_at,
            )


def _sources(context: Any) -> tuple[dict[str, Any], ...]:
    """방향을 읽을 수 있게 엔티티와 함께 자산·details를 넘긴다(#453)."""
    sources = tuple(
        {
            "kind": "alert",
            "id": alert["details"]["id"],
            "entities": alert["details"]["entities"],
            "assets": alert["details"]["assets"],
            "details": alert["details"],
        }
        for alert in context.alerts
    )
    if sources or context.hunt is None:
        return sources
    return (
        {
            "kind": "hunt",
            "id": context.hunt["id"],
            "entities": context.hunt["entities"],
            "assets": [],
            "details": None,
        },
    )


def _record(conn: psycopg.Connection, ticket_id: str, state: dict[str, Any]) -> None:
    conn.execute(
        """UPDATE tickets SET details = jsonb_set(details, '{l2_branch}', %s),
        updated_at = now() WHERE id = %s AND status = 'escalated'""",
        (Jsonb(state), ticket_id),
    )


def _patch_branch_state(conn: psycopg.Connection, ticket_id: str, patch: dict[str, Any]) -> bool:
    updated = conn.execute(
        """UPDATE tickets SET details = jsonb_set(details, '{l2_branch}',
        COALESCE(details->'l2_branch', '{}'::jsonb) || %s), updated_at = now()
        WHERE id = %s AND status = 'escalated' RETURNING id""",
        (Jsonb(patch), ticket_id),
    ).fetchone()
    return updated is not None


def _failure(
    conn: psycopg.Connection,
    ticket_id: str,
    reason: str,
    now_ms: int,
    settings: BranchSettings,
) -> None:
    with conn.transaction():
        row = conn.execute(
            "SELECT details FROM tickets WHERE id = %s AND status = 'escalated' FOR UPDATE",
            (ticket_id,),
        ).fetchone()
        if row is None:
            return
        previous = row[0].get("l2_branch", {})
        failures = previous.get("failures", 0) + 1
        state = {
            **previous,
            "coverage": "incomplete",
            "reason": reason,
            "failures": failures,
            "next_retry_at": now_ms + settings.failure_retry_delay_ms,
        }
        if failures >= settings.max_failures:
            state["held_by"] = "l2_branch"
        conn.execute(
            """UPDATE tickets SET status = %s,
            details = jsonb_set(details, '{l2_branch}', %s), updated_at = now()
            WHERE id = %s""",
            ("held" if failures >= settings.max_failures else "escalated", Jsonb(state), ticket_id),
        )


def build_worker(config: dict[str, Any]) -> L2BranchWorker:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise ValueError("DATABASE_URL이 필요하다")
    return L2BranchWorker(database_url, read_settings(config["l2"]))
