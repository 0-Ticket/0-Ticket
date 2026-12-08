"""분석 요약이 없는 후보와 비교할 때의 L2 분류 품질을 실제 LLM으로 잰다(#445, llm 마커).

기본 실행과 CI에서는 돌지 않는다. #446 이후에는 개발 DB에 L2 LLM이 없거나 키를 풀지 못하면,
#446 전 커밋에서는 환경변수 LLM_API_KEY가 없으면 건너뛴다. 비용이 든다.
사람이 실행한다. #445에서는 사람이 돌리지 못할 때 AI 도구가 돌리는 것을 예외로 허용했다.

실행(#446 이후): DATABASE_URL=… QDRANT_URL=… LLM_MASTER_KEY=… UC445_RUNS=10 \
  uv run pytest -m llm -s tests/test_l2_unanalyzed_candidate_llm.py
- UC445_RUNS(기본 1)는 시나리오마다 모을 유효 회차 수다. 무효가 3회를 넘으면 멈춘다.
- 회차마다 `[445] {json}` 한 줄을 낸다. -s로 보고 notes에 옮긴다. 판단은 모델마다 달라
  단언하지 않는다.
- 이 파일과 tests/fixtures/l2/unanalyzed_candidate.json만 다른 커밋(#442 전, #453 전)의 worktree에
  복사하면 그 코드로 같은 측정을 한다. 어느 코드인지는 출력의 version·commit에 남는다.
- #453부터 분류는 Qdrant 색인을 쓰지 않는다. 색인 워커·대기 행이 없는 코드에서는 그 부분을 건너뛴다.
- 모델 연결은 #446 이후에는 개발 DB에 등록한 LLM(python -m soc.agent.dev_llm_seed)을 임시 DB로
  복사해 쓰고, #446 전 커밋에서는 config/local.toml의 [llm](키는 LLM_API_KEY)을 쓴다.
  나머지 설정은 config/default.toml에 local.toml의 [llm]·[agent]만 얹고, SIEM은 이 파일의
  가짜(httpx.MockTransport)만 쓴다.
- summarize_lookup()이 null 인자가 든 조회를 버리는지는 실행할 때 합성 줄로 확인한다
  (_rejects_null_arguments). 버리는 src에서만 null 인자를 뺀 뒤 넘기고,
  고쳐진 src에서는 그대로 넘긴다. 버전 이름(before-442·after-442)으로 정하지 않는다.
"""

import copy
import hashlib
import inspect
import ipaddress
import json
import logging
import os
import secrets
import subprocess
import tomllib
from collections.abc import Iterator
from fnmatch import fnmatchcase
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import psycopg
import pytest
from conftest import HiddenUrl, created_database
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

import soc
from soc.agent import AgentResult, run_agent, runner
from soc.agent.config import load_full_config
from soc.agent.executor import Executor
from soc.case_index.index import CaseIndexWorker
from soc.contracts import to_datetime
from soc.db.migrate import migrate
from soc.l2.analyze import worker as analyze_module
from soc.l2.branch.runtime import BranchService
from soc.l2.branch.worker import L2BranchWorker
from soc.l2.config import read_settings as read_branch_settings
from soc.store import BgeM3Embedder, VectorStore
from soc.store.config import read_settings as read_store_settings
from soc.tools import siem as siem_module

try:  # #453 전 코드에만 있다. 그 뒤로 분류는 Qdrant 색인을 쓰지 않는다(D-103)
    from soc.l2.branch.index import L2IndexWorker  # noqa: I001
    from soc.l2.branch.outbox import enqueue

    HAS_CLASSIFY_INDEX = True
except ImportError:
    HAS_CLASSIFY_INDEX = False

pytestmark = pytest.mark.llm

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = json.loads(
    (ROOT / "tests" / "fixtures" / "l2" / "unanalyzed_candidate.json").read_text(encoding="utf-8")
)
RUNS = int(os.environ.get("UC445_RUNS", "1"))
MAX_INVALID = 3
# #442 전 코드는 한 바퀴에 Ticket 하나만 연결해 5건에 5바퀴가 든다
MAX_ROUNDS = 8
READER = "soc_agent_reader"
ELK_URL = "https://elk.example.com:9200"
# 로컬 Qdrant의 개발 데이터와 외부 서비스를 읽는 도구는 뺀다. 두 버전에 똑같이 적용한다
TOOLS = {
    "l2_classify": ["get_alert", "get_event", "query_records"],
    "l2_investigate": ["get_alert", "get_event", "query_records", "query_siem", "get_raw"],
    "l2_report": [],
}


# #446 이후에는 LLM 연결이 DB에 있고, 이전 커밋에서는 config/local.toml에 있다
HAS_DB_LLM = hasattr(runner, "llm_store")


def _copy_db_llm(source_url: str, target_url: str) -> dict[str, dict[str, str]]:
    """#446 이후: 개발 DB의 LLM 설정을 임시 DB로 옮기고 L2 슬롯 정보를 돌려준다."""
    from llm_support import copy_settings

    try:
        copied = copy_settings(source_url, target_url)
    except psycopg.errors.UndefinedTable:
        pytest.skip("개발 DB에 LLM 테이블이 없다. 마이그레이션과 dev_llm_seed를 실행한다")
    if not copied:
        pytest.skip("개발 DB에 LLM이 없다. python -m soc.agent.dev_llm_seed로 등록한다")
    ready = runner.llm_store.ready_slots(target_url)
    missing = [slot for slot in TOOLS if slot not in ready]
    if missing:
        pytest.skip(
            f"개발 DB에 L2 LLM이 준비되지 않았다({', '.join(missing)}). "
            "python -m soc.agent.dev_llm_seed와 LLM_MASTER_KEY를 확인한다"
        )
    with psycopg.connect(target_url) as conn:
        rows = conn.execute(
            "SELECT s.slot, c.model, c.base_url FROM llm_slots s"
            " JOIN llm_connections c ON c.id = s.llm_id"
            " WHERE s.slot = ANY(%s)",
            (list(TOOLS),),
        ).fetchall()
    return {slot: {"model": model, "base_url": base_url} for slot, model, base_url in rows}


def _model_label(config: dict[str, Any], db_models: dict[str, dict[str, str]] | None) -> Any:
    if db_models is None:
        return config["llm"]["model"]
    names = {info["model"] for info in db_models.values()}
    if len(names) == 1:
        return next(iter(names))
    return {slot: info["model"] for slot, info in sorted(db_models.items())}


@pytest.fixture(autouse=True)
def _need_key() -> None:
    if not HAS_DB_LLM and not os.environ.get("LLM_API_KEY"):
        pytest.skip("환경변수 LLM_API_KEY가 없다")


@pytest.fixture
def reader(database_url: HiddenUrl, temp_database: HiddenUrl) -> Iterator[tuple[str, str]]:
    """도구가 회차별 임시 DB를 읽을 로그인 계정. (이름, 비밀번호)를 준다."""
    migrate(temp_database)  # soc_agent_reader 역할이 있어야 계정을 만든다
    if HAS_DB_LLM:
        _copy_db_llm(database_url, temp_database)
    name = f"soc_test_reader_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(16)
    with psycopg.connect(temp_database, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE {}").format(
                sql.Identifier(name), sql.Literal(password), sql.Identifier(READER)
            )
        )
    try:
        yield name, password
    finally:
        with psycopg.connect(temp_database, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name)))


def measurement_config() -> dict[str, Any]:
    """default.toml에 local.toml의 [llm]·[agent]만 얹고, 도구를 TOOLS로 줄인다."""
    # #446 전에는 없으면 default의 빈 [llm]으로 재게 된다(worktree에 복사를 잊는 경우)
    if not HAS_DB_LLM:
        assert (ROOT / "config" / "local.toml").exists(), "config/local.toml이 없다"
    config = tomllib.loads((ROOT / "config" / "default.toml").read_text(encoding="utf-8"))
    local = load_full_config()
    config["llm"], config["agent"] = local["llm"], local["agent"]
    config["tools"]["allowed"].update(copy.deepcopy(TOOLS))
    return config


def log_documents(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ticket 줄마다 접근 로그 문서 하나를 만든다."""
    target = SAMPLE["target"]
    return [
        {
            "_index": SAMPLE["log_index"],
            "_id": f"log-{number}",
            "_source": {
                "@timestamp": row["time"] - 1000,
                "event": {"module": "nginx", "dataset": "nginx.access"},
                "source": {"ip": row["src_ip"]},
                "destination": {"ip": target["ip"]},
                "host": {"name": target["host"]},
                "url": {"path": row["path"], "query": row["query"]},
                "http": {
                    "request": {"method": "GET"},
                    "response": {"status_code": row["status"]},
                },
                "user_agent": {"original": "Mozilla/5.0"},
            },
        }
        for number, row in enumerate(rows, 1)
    ]


def _field(source: Any, name: str) -> Any:
    for part in name.split("."):
        source = source.get(part) if isinstance(source, dict) else None
    return source


def _in_indices(index: str, patterns: list[str]) -> bool:
    """백킹 인덱스 이름이나 데이터 스트림 이름이 패턴에 맞는지 본다."""
    stream = index.removeprefix(".ds-").rsplit("-", 2)[0]
    return any(fnmatchcase(name, pattern) for name in (index, stream) for pattern in patterns)


def _matches(source: dict[str, Any], name: str, value: Any) -> bool:
    """term 조건 하나. ip 필드는 ELK처럼 CIDR도 받는다."""
    actual = _field(source, name)
    if name.endswith(".ip"):
        return ipaddress.ip_address(actual) in ipaddress.ip_network(value, strict=False)
    return str(actual).lower() == str(value).lower()


class FakeSiem:
    """조회 조건대로 샘플 로그를 돌려주는 가짜 ELK. 호출 수에 제한이 없다.

    조건을 무시하고 전부 돌려주면 한 공격의 분석에 다른 공격의 로그가 섞여 요약이 달라진다.
    """

    def __init__(self, documents: list[dict[str, Any]]) -> None:
        self.documents = documents
        self.searches = 0
        self.searches_with_hits = 0
        self.fetches = 0
        self.rejected: list[str] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.split("/")
        if request.method == "POST" and parts[-1] == "_search":
            self.searches += 1
            indices = unquote(parts[1]).split(",")
            return self._search(indices, json.loads(request.content))
        if request.method == "GET" and len(parts) == 4 and parts[2] == "_doc":
            self.fetches += 1
            return self._document(unquote(parts[1]), unquote(parts[3]))
        self.rejected.append(f"{request.method} {request.url.path}")
        return httpx.Response(599)

    def _search(self, indices: list[str], body: dict[str, Any]) -> httpx.Response:
        # alerts·cloudtrail 대상에 접근 로그가 걸리지 않게 index도 본다
        found = [doc for doc in self.documents if _in_indices(doc["_index"], indices)]
        for condition in body["query"]["bool"]["filter"]:
            if "range" in condition:
                ((name, bounds),) = condition["range"].items()
                found = [
                    doc
                    for doc in found
                    if bounds["gte"] <= _field(doc["_source"], name) < bounds["lt"]
                ]
            else:
                ((name, value),) = condition["term"].items()
                found = [doc for doc in found if _matches(doc["_source"], name, value)]
        newest_first = "desc" in json.dumps(body.get("sort", []))
        found = sorted(found, key=lambda d: d["_source"]["@timestamp"], reverse=newest_first)
        self.searches_with_hits += bool(found)
        return httpx.Response(
            200,
            json={
                "took": 1,
                "timed_out": False,
                "hits": {
                    "total": {"value": len(found), "relation": "eq"},
                    "hits": found[: body.get("size", 10)],
                },
            },
        )

    def _document(self, index: str, doc_id: str) -> httpx.Response:
        for doc in self.documents:
            if (doc["_index"], doc["_id"]) == (index, doc_id):
                return httpx.Response(200, json={**doc, "found": True})
        return httpx.Response(404, json={"found": False})


def _insert(conn: psycopg.Connection, table: str, data: dict[str, Any]) -> None:
    conn.execute(
        sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(table),
            sql.SQL(", ").join(map(sql.Identifier, data)),
            sql.SQL(", ").join(sql.Placeholder() * len(data)),
        ),
        list(data.values()),
    )


def add_tickets(database_url: str, rows: list[dict[str, Any]]) -> dict[str, str]:
    """줄마다 raw 기록·Alert·escalated Ticket을 넣고 {ticket_id: group}을 돌려준다.

    색인은 L1이 남긴 대기 상태로 둔다.
    """
    groups = {}
    target = SAMPLE["target"]
    with psycopg.connect(database_url) as conn:
        for number, row in enumerate(rows, 1):
            suffix = f"01a19f93-1150-7000-8000-0000000445{number:02d}"
            ticket_id, alert_id, raw_id = f"tkt_{suffix}", f"alt_{suffix}", f"raw_{suffix}"
            attack = SAMPLE["attacks"][row["attack"]]
            entities = [
                {"type": "ip", "value": row["src_ip"], "role": "src"},
                {"type": "ip", "value": target["ip"], "role": "dst"},
                {"type": "host", "value": target["host"], "role": "target"},
            ]
            observed = to_datetime(row["time"])
            decided = to_datetime(row["time"] + 1000)
            _insert(
                conn,
                "raw_records",
                {
                    "id": raw_id,
                    "kind": "alert",
                    "siem_profile": "elk-alerts",
                    "siem_ref": raw_id,
                    "fetched_at": observed,
                    "original_text": json.dumps(
                        {
                            "@timestamp": row["time"],
                            "rule": {"id": attack["rule_id"], "name": attack["alert_title"]},
                            "source": {"ip": row["src_ip"]},
                            "destination": {"ip": target["ip"]},
                            "host": {"name": target["host"]},
                            "url": {"path": row["path"], "query": row["query"]},
                        }
                    ),
                },
            )
            _insert(
                conn,
                "alerts",
                {
                    "id": alert_id,
                    "raw_id": raw_id,
                    "time": observed,
                    "severity": 4,
                    "title": attack["alert_title"],
                    "rule_id": attack["rule_id"],
                    "entities": Jsonb(entities),
                    "assets": Jsonb([]),
                    "triage": None,
                    "ocsf": Jsonb(
                        {
                            "class_uid": 2004,
                            "severity_id": 4,
                            "time": row["time"],
                            "message": attack["message"].format(**row),
                            "finding_info": {
                                "uid": alert_id,
                                "title": attack["alert_title"],
                                "types": [attack["attack_type"]],
                            },
                        }
                    ),
                    "details": Jsonb({}),
                },
            )
            _insert(
                conn,
                "tickets",
                {
                    "id": ticket_id,
                    "title": attack["ticket_title"],
                    "origin": "auto",
                    "status": "escalated",
                    "hunt_id": None,
                    "alert_ids": [alert_id],
                    "entities": Jsonb(entities),
                    "verdict": Jsonb(
                        {
                            "decision": "malicious",
                            "confidence": 0.9,
                            "reason": attack["reason"],
                            "evidence_ids": [alert_id],
                            "decided_at": row["time"] + 1000,
                        }
                    ),
                    "created_at": decided,
                    "updated_at": decided,
                    "details": Jsonb({}),
                },
            )
            if HAS_CLASSIFY_INDEX:
                enqueue(conn, ticket_id)
            groups[ticket_id] = row["group"]
    return groups


def _tokens(results: list[AgentResult], key: str) -> int:
    return sum((result.usage or {}).get(key) or 0 for result in results)


def _without_null_arguments(row: dict[str, Any]) -> dict[str, Any]:
    """Agent Log의 도구 줄에서 모델이 null로 채운 인자를 뺀다."""
    if not isinstance(row["input"], dict):
        return row
    return {**row, "input": {k: v for k, v in row["input"].items() if v is not None}}


def _rejects_null_arguments(summarize: Any) -> bool:
    """summarize가 null 인자가 든 query_siem 줄을 버리면 True다. 합성 줄 하나로 확인한다."""
    probe = {
        "id": "agl_probe",
        "name": "query_siem",
        "outcome": "ok",
        "input": {
            "target": "evidence",
            "start_ms": 1000,
            "end_ms": 2000,
            "source_ip": "192.0.2.1",
            "rule_name": None,
            "limit": None,
        },
        "output": {
            "target": "evidence",
            "total": 0,
            "total_relation": "eq",
            "hits": [],
            "omitted": 0,
        },
    }
    kwargs = {}
    if "window" in inspect.signature(summarize).parameters:
        kwargs["window"] = {"from": 0, "to": 10_000}
    lookup, _errors = summarize([probe], **kwargs)
    return not lookup


class Measurement:
    """임시 DB 하나에서 [executor.l2] 바퀴를 5건이 모두 연결될 때까지 돌린 한 회차."""

    def __init__(
        self,
        database_url: str,
        rows: list[dict[str, Any]],
        config: dict[str, Any],
        service: BranchService | None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self.url = database_url
        self.now = [SAMPLE["now"]]
        self.groups = add_tickets(database_url, rows)
        self.siem = FakeSiem(log_documents(rows))
        self.classified: list[dict[str, Any]] = []
        self.results: dict[str, list[AgentResult]] = {}
        self.analysis_failures: list[str] = []

        # run_agent·도구·근거 발급이 모두 같은 설정과 가짜 SIEM을 쓰게 한다
        monkeypatch.setattr(runner, "load_config", lambda: copy.deepcopy(config))
        real_siem_tools = _REAL["siem_tools"]
        monkeypatch.setattr(
            siem_module,
            "siem_tools",
            lambda *_args, **_kwargs: real_siem_tools(transport=self.siem.transport()),
        )
        real_issue, fetch = _REAL["issue"], _REAL["fetch_document"]
        monkeypatch.setattr(
            analyze_module,
            "issue",
            partial(
                real_issue,
                fetch=lambda siem, index, doc_id: fetch(
                    siem, index, doc_id, transport=self.siem.transport()
                ),
            ),
        )
        real_save_failure = _REAL["save_failure"]

        def save_failure(*args: Any, **kwargs: Any) -> Any:
            self.analysis_failures.append(kwargs["failure"])
            return real_save_failure(*args, **kwargs)

        monkeypatch.setattr(analyze_module, "save_failure", save_failure)

        # null 인자를 버리는 src에서만 뺀다. 고쳐진 src는 window 같은 인자를 그대로 받는다
        real_summarize_lookup = _REAL["summarize_lookup"]
        if _rejects_null_arguments(real_summarize_lookup):
            monkeypatch.setattr(
                analyze_module,
                "summarize_lookup",
                lambda rows, **kwargs: real_summarize_lookup(
                    [_without_null_arguments(row) for row in rows], **kwargs
                ),
            )

        analyze = analyze_module.build_worker(config)
        analyze._run = self._run
        analyze._clock = self._clock
        workers = {
            "soc.l2.branch:build_worker": L2BranchWorker(
                database_url,
                read_branch_settings(config["l2"]),
                run=self._run,
                clock=self._clock,
                **({"service": service} if HAS_CLASSIFY_INDEX else {}),
            ),
            "soc.l2.analyze:build_worker": analyze,
            "soc.case_index:build_worker": CaseIndexWorker(database_url, None),
        }
        if HAS_CLASSIFY_INDEX:
            workers["soc.l2.branch.index:build_worker"] = L2IndexWorker(database_url, None, service)
        executor = Executor(
            {
                "executor": {
                    "shutdown_timeout_seconds": config["executor"]["shutdown_timeout_seconds"],
                    "l2": config["executor"]["l2"],
                }
            },
            resolve=lambda path: lambda _config: workers[path],
        )
        (stage,) = executor._threads
        self._round = stage._round
        self._interval_ms = int(config["executor"]["l2"]["interval_seconds"] * 1000)

    def _clock(self) -> Any:
        return to_datetime(self.now[0])

    def _run(self, task: Any) -> AgentResult:
        result = run_agent(task)
        self.results.setdefault(task.task, []).append(result)
        if task.task == "l2_classify":
            output = result.output or {}
            self.classified.append(
                {
                    "ticket": task.subject_id[-2:],
                    "group": self.groups[task.subject_id],
                    "candidates": [
                        {
                            "summary_chars": len(item["summary"]),
                            "score": round(item.get("similarity_score") or 0, 3),
                            "paths": len(item["paths"]),
                            "strength": sorted(
                                {entity["strength"] for entity in item.get("matched_entities", [])}
                            ),
                        }
                        for item in task.data["candidates"]
                    ],
                    "ok": result.ok,
                    "failure": result.failure,
                    "decision": output.get("decision"),
                    "confidence": output.get("confidence"),
                    "reason": output.get("reason"),
                }
            )
        return result

    def linked(self) -> int:
        with psycopg.connect(self.url) as conn:
            return conn.execute("SELECT count(*) FROM tickets WHERE status = 'linked'").fetchone()[
                0
            ]

    def run(self) -> int:
        """돈 바퀴 수를 돌려준다."""
        rounds = 0
        while rounds < MAX_ROUNDS and self.linked() < len(self.groups):
            self._round()
            self.now[0] += self._interval_ms
            rounds += 1
        return rounds

    def record(self, rounds: int, version: str) -> dict[str, Any]:
        with psycopg.connect(self.url) as conn:
            incidents = conn.execute(
                "SELECT ticket_ids, status, summary FROM incidents ORDER BY id"
            ).fetchall()
            # missing_siem_query의 원인을 볼 수 있게 조회 인자와 결과 모양을 남긴다
            lookups = conn.execute(
                "SELECT input, outcome, output FROM agent_logs "
                "WHERE kind = 'tool' AND name = 'query_siem' ORDER BY id"
            ).fetchall()
        members = [[self.groups[ticket] for ticket in ids] for ids, _, _ in incidents]
        wrong_merge = any(len(set(groups)) > 1 for groups in members)
        split = any(
            sum(group in groups for groups in members) > 1 for group in set(self.groups.values())
        )
        invalid = []
        if self.linked() != len(self.groups):
            invalid.append("classification_incomplete")
        # #442 쪽은 원래 요약 없는 후보와 비교하므로 이 사유를 쓰지 않는다
        if version == "before-442" and any(
            candidate["summary_chars"] == 0
            for call in self.classified
            for candidate in call["candidates"]
        ):
            invalid.append("empty_summary_candidate")
        analysis = self.results.get("l2_investigate", []) + self.results.get("l2_report", [])
        every = [result for results in self.results.values() for result in results]
        return {
            "valid": not invalid,
            "invalid_reasons": invalid,
            "wrong_merge": wrong_merge,
            "split": split,
            "incidents": ["".join(sorted(groups)) for groups in members],
            "rounds": rounds,
            "classify_runs": len(self.results.get("l2_classify", [])),
            "investigate_runs": len(self.results.get("l2_investigate", [])),
            "report_runs": len(self.results.get("l2_report", [])),
            "analysis_failures": self.analysis_failures,
            "failed_runs": [result.failure for result in every if not result.ok],
            "model_turns": _tokens(every, "turns"),
            "tokens_in": _tokens(every, "tokens_in"),
            "tokens_out": _tokens(every, "tokens_out"),
            "analysis_tokens_in": _tokens(analysis, "tokens_in"),
            "analysis_tokens_out": _tokens(analysis, "tokens_out"),
            "lookups": [
                {
                    "input": args,
                    "outcome": outcome,
                    **{
                        key: output[key]
                        for key in ("target", "total", "omitted", "code")
                        if isinstance(output, dict) and key in output
                    },
                }
                for args, outcome, output in lookups
            ],
            "siem_searches": self.siem.searches,
            "siem_searches_with_hits": self.siem.searches_with_hits,
            "siem_fetches": self.siem.fetches,
            "siem_rejected": self.siem.rejected,
            "summaries": [
                {"status": status, "summary": (summary or "")[:200]}
                for _, status, summary in incidents
            ],
            "classified": self.classified,
        }


# 회차마다 다시 바꿔 끼우므로 처음의 함수를 잡아 둔다
_REAL = {
    "siem_tools": siem_module.siem_tools,
    "fetch_document": siem_module.fetch_document,
    "issue": analyze_module.issue,
    "save_failure": analyze_module.save_failure,
    "summarize_lookup": analyze_module.summarize_lookup,
}


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.mark.parametrize("scenario", ["q4", "q5"])
def test_classification_against_unanalyzed_candidates(
    scenario: str,
    database_url: HiddenUrl,
    reader: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # worktree에서 돌릴 때 다른 체크아웃의 src를 재지 않게 한다
    assert Path(soc.__file__).resolve().is_relative_to(ROOT), soc.__file__
    if not HAS_CLASSIFY_INDEX:
        version = "after-453"
    elif "index_one" in inspect.getsource(L2BranchWorker._finish):
        version = "after-442"
    else:
        version = "before-442"
    commit = _git("rev-parse", "--short", "HEAD")
    src_tree = _git("rev-parse", "--short", "HEAD:src")
    # 커밋하지 않은 수정이 있으면 commit·src_tree가 잰 코드를 말해 주지 못한다
    assert not _git("status", "--porcelain", "--", "src", "config/default.toml")
    # .env의 실제 ELK 주소·키가 있어도 쓰지 않는다
    monkeypatch.setenv("ELK_URL", ELK_URL)
    monkeypatch.setenv("ELK_API_KEY", "fake-key")
    caplog.set_level(logging.WARNING, logger="soc")
    config = measurement_config()
    service = store = None
    if HAS_CLASSIFY_INDEX:
        store_settings = read_store_settings(config["store"])
        embedder = BgeM3Embedder(store_settings.embedder)
        store = VectorStore("test_branch_445", embedder, store_settings)
        service = BranchService(embedder, store)

    valid = invalid = 0
    try:
        while valid < RUNS:
            if store is not None:
                if store.exists():
                    store.drop_collection()
                store.ensure_collection()
            caplog.clear()
            with created_database(database_url) as url, monkeypatch.context() as patch:
                migrate(url)
                db_models = _copy_db_llm(database_url, url) if HAS_DB_LLM else None
                name, password = reader
                patch.setenv("DATABASE_URL", url)  # run_agent·실행기가 읽는 임시 DB
                patch.setenv("AGENT_DATABASE_URL", make_conninfo(url, user=name, password=password))
                measurement = Measurement(
                    url, SAMPLE["scenarios"][scenario], config, service, patch
                )
                record = measurement.record(measurement.run(), version)
            settings_payload = (
                [config["llm"], config["agent"], db_models]
                if db_models is not None
                else [config["llm"], config["agent"]]
            )
            config_hash = hashlib.sha256(
                json.dumps(settings_payload, sort_keys=True).encode()
            ).hexdigest()[:12]
            record = {
                "scenario": scenario,
                "version": version,
                "commit": commit,
                "src_tree": src_tree,
                "model": _model_label(config, db_models),
                "config_hash": config_hash,
                "attempt": valid + invalid + 1,
                **record,
                "warnings": len(caplog.records),
            }
            print("[445] " + json.dumps(record, ensure_ascii=False))  # noqa: T201
            if record["valid"]:
                valid += 1
            else:
                invalid += 1
                if invalid > MAX_INVALID:
                    pytest.fail(f"무효가 {MAX_INVALID}회를 넘었다(유효 {valid}회). 멈춘다")
    finally:
        if store is not None and store.exists():
            store.drop_collection()
    print(f"[445-요약] {scenario} {version} 유효={valid} 무효={invalid}")  # noqa: T201
