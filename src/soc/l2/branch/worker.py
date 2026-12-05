"""모든 유사 Ticket 후보를 이어서 검토하고 Incident 분류를 저장하는 L2 워커."""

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
from soc.l2.branch.candidates import IndexWriteFailed, find_candidates, index_ready
from soc.l2.branch.decide import Candidate, Decision, make_task, resolve_decision
from soc.l2.branch.embed import embedding_text
from soc.l2.branch.graph import read_graph
from soc.l2.branch.runtime import BranchService, get_service
from soc.l2.branch.store import save_branch
from soc.l2.config import BranchSettings, read_settings
from soc.store import StoreError
from soc.store.config import StoreSettings
from soc.store.config import read_settings as read_store_settings

Run = Callable[[AgentTask], AgentResult]
_RETRYABLE_DEPENDENCY_FAILURES = {"provider_error", "rate_limited", "log_error"}
_LOGGER = logging.getLogger(__name__)


class BranchFailure(Exception):
    pass


class _BranchDependencyWait(Exception):
    def __init__(self, reason: str, *, clear_progress: bool = False) -> None:
        self.reason = reason
        self.clear_progress = clear_progress
        super().__init__(reason)


def _snapshot(vectors: Any) -> list[dict[str, Any]]:
    return [
        {
            "incident_id": item.incident["id"],
            "ticket_id": item.ticket_id,
            "score": round(item.score, 6),
            "updated_at": item.incident["updated_at"],
        }
        for item in vectors
    ]


def _same_candidates(previous: list[dict[str, Any]] | None, current: list[dict[str, Any]]) -> bool:
    """후보 Incident·대표 Ticket·점수가 같으면 같은 후보다. updated_at 변화는 무시한다.

    Incident 내용이 바뀌어도 후보 집합이 같으면 진행을 이어 간다. 종료·상한·소속 변경은
    후보 재조회와 저장 직전 검증이 따로 잡는다.
    """
    if previous is None:
        return False
    return [_candidate_key(item) for item in previous] == [_candidate_key(item) for item in current]


def _candidate_key(item: dict[str, Any]) -> tuple[Any, Any, Any]:
    return (item.get("incident_id"), item.get("ticket_id"), item.get("score"))


@dataclass(frozen=True)
class L2BranchWorker:
    database_url: str
    settings: BranchSettings
    run: Run = run_agent
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    store_settings: StoreSettings | None = None
    service: BranchService | None = None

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
                service = self.service or get_service(self.store_settings)  # type: ignore[arg-type]
                if not index_ready(conn, service):
                    _mark_index_pending(conn, ticket_id)
                    return
                context = build_branch(conn, ticket_id)
                vectors = find_candidates(
                    conn,
                    service,
                    embedding_text(context),
                    ticket_id,
                    min_score=self.settings.min_score,
                    max_incident_tickets=self.settings.max_incident_tickets,
                )
                sources = tuple(
                    {
                        "kind": "alert",
                        "id": alert["details"]["id"],
                        "entities": alert["details"]["entities"],
                    }
                    for alert in context.alerts
                )
                if not sources and context.hunt is not None:
                    sources = (
                        {
                            "kind": "hunt",
                            "id": context.hunt["id"],
                            "entities": context.hunt["entities"],
                        },
                    )
                graph = read_graph(
                    conn,
                    ticket_id,
                    sources,
                    now,
                    candidate_window_ms=self.settings.candidate_window_ms,
                    max_candidates=self.settings.max_candidates,
                    max_incident_tickets=self.settings.max_incident_tickets,
                    incident_ids=tuple(item.incident["id"] for item in vectors),
                )
                paths = {candidate.incident_id: candidate.paths for candidate in graph.candidates}
                candidates = tuple(
                    Candidate(
                        item.incident,
                        paths.get(item.incident["id"], ()),
                        item.target_hosts,
                        item.ticket_id,
                        item.score,
                    )
                    for item in vectors
                )
                snapshot = _snapshot(vectors)
                previous = context.ticket["details"].get("l2_branch", {})
                progress = (
                    previous.get("progress", {})
                    if _same_candidates(previous.get("snapshot"), snapshot)
                    else {}
                )
                state = {
                    "coverage": "complete",
                    "reason": graph.reason if candidates else "no_similar_candidate",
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
                        Decision(None, "vector_default", "no_similar_candidate"),
                        state,
                        now_ms,
                        service,
                        snapshot,
                    )
                    return
                self._classify(conn, context, candidates, state, now_ms, service, snapshot)
            except _BranchDependencyWait as exc:
                self._wait_for_dependency(
                    conn, ticket_id, exc.reason, clear_progress=exc.clear_progress
                )
            except IndexWriteFailed:
                self._wait_for_dependency(conn, ticket_id, "index_failed")
            except StoreError:
                self._wait_for_dependency(conn, ticket_id, StoreError.__name__)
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
        service: BranchService,
        snapshot: list[dict[str, Any]],
    ) -> None:
        by_id = {candidate.incident["id"]: candidate for candidate in candidates}
        progress = state["progress"] or {
            "phase": "initial",
            "pool": list(by_id),
            "cursor": 0,
            "winners": [],
        }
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
                        "reason": "paths_found"
                        if any(item.paths for item in batch)
                        else "vector_only",
                        "paths": [path for item in batch for path in item.paths[:5]],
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
            if progress["phase"] == "initial" and len(pool) <= self.settings.max_candidates:
                self._finish(conn, context, decision, state, now_ms, service, snapshot)
                return
            winners = list(dict.fromkeys(progress["winners"]))
            if not winners:
                self._finish(
                    conn, context, Decision(None, "agent", None), state, now_ms, service, snapshot
                )
                return
            if progress["phase"] == "final" and len(pool) <= self.settings.max_candidates:
                self._finish(conn, context, decision, state, now_ms, service, snapshot)
                return
            progress = {"phase": "final", "pool": winners, "cursor": 0, "winners": []}
            state["progress"] = progress
            _record(conn, context.ticket["id"], state)
        _record(conn, context.ticket["id"], state)

    def _finish(
        self,
        conn: psycopg.Connection,
        context: Any,
        decision: Decision,
        state: dict[str, Any],
        now_ms: int,
        service: BranchService,
        snapshot: list[dict[str, Any]],
    ) -> None:
        try:
            if not index_ready(conn, service):
                # 색인이 끝날 때까지 기다린 진행은 믿지 않고 다음 주기에 처음부터 다시 분류한다.
                state["coverage"] = "incomplete"
                state["reason"] = "index_pending"
                state["progress"] = {}
                _record(conn, context.ticket["id"], state)
                return
            fresh = find_candidates(
                conn,
                service,
                embedding_text(context),
                context.ticket["id"],
                min_score=self.settings.min_score,
                max_incident_tickets=self.settings.max_incident_tickets,
            )
        except IndexWriteFailed:
            raise _BranchDependencyWait("index_failed", clear_progress=True) from None
        except StoreError:
            # 마무리 검증에 실패한 진행은 복구 뒤 처음부터 다시 검토한다.
            raise _BranchDependencyWait(StoreError.__name__, clear_progress=True) from None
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
        saved = save_branch(
            conn,
            context,
            decision,
            details,
            now_ms=now_ms,
            max_incident_tickets=self.settings.max_incident_tickets,
        )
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


def _record(conn: psycopg.Connection, ticket_id: str, state: dict[str, Any]) -> None:
    conn.execute(
        """UPDATE tickets SET details = jsonb_set(details, '{l2_branch}', %s),
        updated_at = now() WHERE id = %s AND status = 'escalated'""",
        (Jsonb(state), ticket_id),
    )


def _mark_index_pending(conn: psycopg.Connection, ticket_id: str) -> None:
    """이전 진행·실패 횟수를 지우지 않고 색인 대기 사유만 덮어쓴다."""
    _patch_branch_state(
        conn,
        ticket_id,
        {"coverage": "incomplete", "reason": "index_pending"},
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
    return L2BranchWorker(
        database_url,
        read_settings(config["l2"]),
        store_settings=read_store_settings(config["store"]),
    )
