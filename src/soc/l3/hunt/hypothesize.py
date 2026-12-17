"""가설 생성 run: 최근 뉴스·Case로 가설을 세우고 pending Hunt로 저장한다."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import psycopg

from soc.agent import AgentResult, AgentTask
from soc.contracts import to_epoch_ms, validate_contract
from soc.ids import new_id
from soc.l3.hunt import store
from soc.l3.hunt.prompts import load_prompt
from soc.l3.hunt.settings import HuntSettings

Run = Callable[[AgentTask], AgentResult]
# Agent Log details.task. 생성 워커가 마지막 시도를 이 이름으로 찾는다(#245)
TASK = "l3_hypothesize"
# 행위자 조회 도구(#389). 가설의 기법이 이 도구의 결과에 실렸는지로 관계 근거를 가른다
ACTOR_TOOL = "get_attack_actor"


@dataclass
class HypothesizeResult:
    """건수만 담는다. 가설 문장 같은 본문은 담지 않는다."""

    hunt_run_id: str | None = None
    saved: list[str] = field(default_factory=list)
    unknown_technique: int = 0  # 설정 버전의 attack_techniques에 없는 기법을 낸 가설
    over_limit: int = 0  # 유효 기법·반복 검사를 통과한 뒤 max_hypotheses 초과 수
    dropped_refs: int = 0  # 입력(뉴스·cases)이나 Case 검색 결과에 없던 참조
    failure: str | None = None  # 가설 생성 run의 failure
    skipped: str | None = None  # run을 하지 않은 이유
    repeated: int = 0  # 유효 기법 후보 중 최근 Hunt와 반복되어 버린 수


def _no_evidence(output: Any) -> tuple[str, ...]:
    """뉴스·Case 참조는 근거 ID(alt_·evt_·agl_)가 아니다. 입력과의 대조는 코드가 한다."""
    return ()


def hypothesize(
    conn: psycopg.Connection, settings: HuntSettings, *, run: Run, now: datetime
) -> HypothesizeResult:
    """conn은 autocommit 연결이다. 한 run의 Hunt는 한 트랜잭션으로 쓴다."""
    techniques = store.attack_names(conn, settings.attack_version)
    if not techniques:
        # 기법을 확인할 수 없으면 모든 가설이 버려지므로 LLM을 부르지 않는다
        return HypothesizeResult(skipped="no_attack_version")

    news = store.recent_news(
        conn, since=now - timedelta(days=settings.news_window_days), limit=settings.news_limit
    )
    cases = store.recent_cases(
        conn, since=now - timedelta(days=settings.case_window_days), limit=settings.case_limit
    )
    recent = store.recent_hunts(conn, since=now - timedelta(days=settings.lookback_days), limit=5)
    hunt_run_id = new_id("hrn")
    result = HypothesizeResult(hunt_run_id=hunt_run_id)

    agent_result = run(
        AgentTask(
            stage="l3",
            task=TASK,
            prompt=load_prompt("l3_hypothesize"),
            data={
                "news": news,
                "cases": cases,
                "recent_hunts": _recent_input(recent),
                "max_hypotheses": settings.max_hypotheses,
            },
            output_contract="hunt_hypotheses",
            cited_ids=_no_evidence,
            subject_type="hunt",
            subject_id=hunt_run_id,
            allowed_evidence_ids=(),
        )
    )
    if not agent_result.ok:
        result.failure = agent_result.failure
        return result

    basis = _attack_basis(conn, agent_result.run_id)
    hypotheses = agent_result.output["hypotheses"]
    news_by_id = {n["id"]: n for n in news}
    # 인용할 수 있는 Case는 입력(cases)과 이 run이 Case 검색 도구로 찾은 것이다(D-088).
    # Agent Log를 못 읽으면(None) 입력의 것만 인정하고 Hunt에 표시한다
    searched = _searched_cases(conn, agent_result.run_id)
    case_ids = {c["id"] for c in cases} | set(searched or ())
    created = to_epoch_ms(now)
    hunts = []
    for hypothesis in hypotheses:
        if any(t not in techniques for t in hypothesis["attack_techniques"]):
            result.unknown_technique += 1
            continue
        cited_news = [news_by_id[i] for i in hypothesis["news_ids"] if i in news_by_id]
        cited_cases = [i for i in hypothesis["case_ids"] if i in case_ids]
        result.dropped_refs += len(hypothesis["news_ids"]) - len(cited_news)
        result.dropped_refs += len(hypothesis["case_ids"]) - len(cited_cases)
        hunt = {
            "id": new_id("hnt"),
            "hunt_run_id": hunt_run_id,
            "status": "pending",
            "hypothesis": hypothesis["hypothesis"],
            "attack_techniques": hypothesis["attack_techniques"],
            "confidence": None,
            "reason": None,
            "evidence_ids": [],
            "entities": [],
            "attempts": 0,
            "verified_at": None,
            "created_at": created,
            "updated_at": created,
            # 뉴스는 다시 받으면 내용이 바뀌므로(#221) 그 시점의 제목·요약을 복사한다
            "details": {"sources": {"news": cited_news, "case_ids": cited_cases}},
        }
        if basis is not None:
            hunt["details"]["sources"]["attack_basis"] = _hypothesis_basis(
                basis, hypothesis["attack_techniques"]
            )
        if searched is None:
            hunt["details"]["sources"]["case_search"] = {"unavailable": True}
        validate_contract("hunt", hunt)
        hunts.append(hunt)
    if hunts:
        with conn.transaction():
            store.lock_generation(conn)
            # 잠금을 기다린 뒤 별도 statement로 읽어 직전 실행의 커밋도 본다(READ COMMITTED).
            previous = store.recent_hunts(conn, since=now - timedelta(days=settings.lookback_days))
            accepted = [h for h in hunts if not _is_repeated(h, previous)]
            result.repeated = len(hunts) - len(accepted)
            result.over_limit = max(0, len(accepted) - settings.max_hypotheses)
            hunts = accepted[: settings.max_hypotheses]
            store.insert_hunts(conn, hunts)
    result.saved = [h["id"] for h in hunts]
    return result


def _attack_basis(conn: psycopg.Connection, run_id: str) -> tuple[int, dict[str, list[str]]] | None:
    """이 가설 생성 run의 도구 호출 수와 결과에 실린 기법. 도구를 안 불렀으면 None이다.

    다른 run(검증 등)의 호출은 읽지 않는다. Agent Log를 읽지 못하면 (-1, {})로 표시한다.
    """
    try:
        calls, found = store.actor_tool_calls(conn, run_id, ACTOR_TOOL)
    except psycopg.Error:
        return (-1, {})
    return (calls, found) if calls else None


def _searched_cases(conn: psycopg.Connection, run_id: str) -> list[str] | None:
    """이 가설 생성 run이 Case 검색 도구로 찾은 Case ID. Agent Log를 읽지 못하면 None이다(D-088)."""
    try:
        return store.case_search_ids(conn, run_id, store.CASE_SEARCH_TOOL)[1]
    except psycopg.Error:
        return None


def _hypothesis_basis(
    basis: tuple[int, dict[str, list[str]]], techniques: list[str]
) -> dict[str, Any]:
    """코드가 도구 결과로 판단한 관계 근거. 모델이 한 말은 쓰지 않는다."""
    calls, found = basis
    if calls < 0:
        return {"unavailable": True}
    return {
        "tool_calls": calls,
        "grounded": [{"technique_id": t, "actors": found[t]} for t in techniques if t in found],
        "model_only": [t for t in techniques if t not in found],
    }


def _sources(hunt: dict[str, Any]) -> tuple[set[int], set[str]]:
    sources = hunt["details"].get("sources", {})
    return {n["id"] for n in sources.get("news", [])}, set(sources.get("case_ids", []))


def _is_repeated(candidate: dict[str, Any], previous: list[dict[str, Any]]) -> bool:
    news, cases = _sources(candidate)
    if not news and not cases:
        return False
    techniques = set(candidate["attack_techniques"])
    for old in previous:
        old_news, old_cases = _sources(old)
        if techniques.intersection(old["attack_techniques"]) and (
            news.intersection(old_news) or cases.intersection(old_cases)
        ):
            return True
    return False


def _recent_input(hunts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    projected = []
    for hunt in hunts[:5]:
        sources = hunt["details"].get("sources", {})
        original = {
            "hypothesis": hunt["hypothesis"],
            "attack_techniques": hunt["attack_techniques"],
            "news_ids": [n["id"] for n in sources.get("news", [])],
            "case_ids": sources.get("case_ids", []),
        }
        limits = {"hypothesis": 500, "attack_techniques": 10, "news_ids": 10, "case_ids": 10}
        projected.append(
            {
                "id": hunt["id"],
                "status": hunt["status"],
                **{key: value[: limits[key]] for key, value in original.items()},
                "truncated": {key: len(value) > limits[key] for key, value in original.items()},
            }
        )
    return projected
