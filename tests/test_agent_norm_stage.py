"""정규화 LLM run을 위한 새 단계 norm·태스크 norm_event·대상 raw(#424)."""

import copy
import json
import logging
from pathlib import Path
from typing import Any

import pytest
from contract_samples import load as load_contract

from soc.agent import llm_store
from soc.agent.agent_log import MemoryLogSink
from soc.agent.config import load_config, load_full_config
from soc.agent.executor import EXECUTOR_STAGES, Executor
from soc.agent.runner import run_agent
from soc.agent.types import (
    STAGES,
    SUBJECT_TYPES,
    TASK_NAMES,
    AgentTask,
    TaskPrompt,
)
from soc.contracts import ContractError, validate_contract
from soc.tools import default_registry

RAW_ID = "raw_01a19f93-1150-7000-8000-000000000009"
REPO_CONFIG = Path(__file__).resolve().parents[1] / "config"
SCHEMA_TOOLS = ["list_ocsf_classes", "get_ocsf_class", "get_ocsf_object"]


def make_task(**changes: Any) -> AgentTask:
    values: dict[str, Any] = {
        "stage": "norm",
        "task": "norm_event",
        "prompt": TaskPrompt("원문을 매핑으로 옮긴다.", "v1"),
        "data": {},
        "output_contract": "l1_verdict",
        "cited_ids": lambda output: [],
        "subject_type": "raw",
        "subject_id": RAW_ID,
    }
    values.update(changes)
    return AgentTask(**values)


# --- 이름 ---


def test_the_new_stage_task_and_subject_are_known() -> None:
    assert "norm" in STAGES
    assert "norm_event" in TASK_NAMES
    assert "raw" in SUBJECT_TYPES


def test_a_task_name_starts_with_its_stage_and_no_stage_name_has_an_underscore() -> None:
    assert all("_" not in stage for stage in STAGES)
    assert all(task.split("_", 1)[0] in STAGES for task in TASK_NAMES)


def test_norm_is_an_executor_stage_apart_from_the_alert_normalize_thread() -> None:
    assert "normalize" in EXECUTOR_STAGES and "norm" in EXECUTOR_STAGES
    assert "norm" != "normalize"


def test_the_task_accepts_a_raw_id_and_rejects_other_shapes() -> None:
    assert make_task().subject_id == RAW_ID
    for bad in ("evt_01a19f93-1150-7000-8000-000000000009", "raw_x", ""):
        with pytest.raises(ValueError):
            make_task(subject_id=bad)
    with pytest.raises(ValueError):
        make_task(subject_type="alert")  # raw_ ID는 alert의 모양이 아니다


# --- Agent Log 계약 ---


def _sample() -> dict[str, Any]:
    return copy.deepcopy(load_contract("valid", "agent_log")[0]["data"])


def test_agent_log_contract_takes_the_new_stage_and_subject() -> None:
    row = _sample()
    row.update(stage="norm", subject_type="raw", subject_id=RAW_ID)
    validate_contract("agent_log", row)


@pytest.mark.parametrize(("field", "value"), [("stage", "l4"), ("subject_type", "event")])
def test_agent_log_contract_still_rejects_unknown_values(field: str, value: str) -> None:
    row = _sample()
    row[field] = value
    with pytest.raises(ContractError):
        validate_contract("agent_log", row)


# --- 설정 ---


def test_default_norm_budget_and_switches(default_config_dir: Path) -> None:
    config = load_full_config(default_config_dir)
    norm = config["agent"]["norm"]
    assert norm["max_turns"] == 10
    assert norm["max_input_chars"] == 60_000
    assert norm["max_tool_result_chars"] == 8_000
    assert norm["reasoning_effort"] == "low"
    assert "model" not in norm  # 비면 [llm].model
    executor = config["executor"]["norm"]
    assert executor["interval_seconds"] == 0  # 기본 꺼짐
    assert executor["poll_limit"] == 5
    assert executor["workers"] == ["soc.normalize.llm:build_worker"]
    assert config["tools"]["allowed"]["norm_event"] == SCHEMA_TOOLS


def test_the_norm_task_gets_only_the_schema_tools() -> None:
    config = load_config(REPO_CONFIG)
    assert default_registry().check_allowed(config, stages=["norm"]) is None
    names = default_registry().names()
    assert all(name in names for name in SCHEMA_TOOLS)


# --- 모델 선택(#446의 LLM 슬롯) ---


def _patch_run_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://soc@127.0.0.1:1/soc")
    monkeypatch.setattr("soc.agent.runner.PostgresLogSink", lambda *a, **k: MemoryLogSink())
    monkeypatch.setattr("soc.agent.runner.load_config", lambda: load_config(REPO_CONFIG))


def test_there_is_no_stage_model_key_and_the_norm_task_is_a_slot() -> None:
    assert "model" not in load_config(REPO_CONFIG)["agent"]["norm"]
    assert "norm_event" in TASK_NAMES
    assert llm_store.WORKERS["event_llm"] == ("norm", ("norm_event",))


def test_run_agent_reads_the_connection_of_the_norm_event_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_run_agent(monkeypatch)
    asked: list[str] = []

    def load(url: str, task: str) -> llm_store.LLMConnection:
        asked.append(task)
        return llm_store.LLMConnection("https://llm.example.com/v1/", "slot-model", None)

    def stop(config: Any, connection: llm_store.LLMConnection) -> None:
        assert connection.model == "slot-model"
        raise RuntimeError("여기서 멈춘다")

    monkeypatch.setattr(llm_store, "load_connection", load)
    monkeypatch.setattr("soc.agent.runner.build_client", stop)
    result = run_agent(make_task())
    assert asked == ["norm_event"]
    assert result.ok is False and result.failure == "provider_error"


def test_run_agent_without_a_norm_event_connection_is_a_provider_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_run_agent(monkeypatch)

    def not_configured(url: str, task: str) -> None:
        raise llm_store.NotConfigured("LLM 미설정")

    monkeypatch.setattr(llm_store, "load_connection", not_configured)
    result = run_agent(make_task())
    assert result.ok is False and result.failure == "provider_error"


class _Norm:
    stage = "norm"
    name = "event_llm"

    def __init__(self) -> None:
        self.polls = 0

    def poll(self, limit: int) -> list[str]:
        self.polls += 1
        return []

    def handle(self, subject_id: str) -> None:
        raise AssertionError


def test_the_norm_worker_waits_until_the_norm_event_slot_is_connected(
    caplog: pytest.LogCaptureFixture,
) -> None:
    worker = _Norm()
    ready: set[str] = set(TASK_NAMES) - {"norm_event"}
    config = {
        "executor": {
            "shutdown_timeout_seconds": 1,
            "norm": {"interval_seconds": 1, "poll_limit": 1, "workers": ["soc.t:norm"]},
        }
    }
    executor = Executor(
        config, resolve=lambda path: lambda cfg: worker, ready_slots=lambda: set(ready)
    )
    caplog.set_level(logging.INFO, logger="soc.agent.executor")
    stage = executor._threads[0]
    stage._round()
    stage._round()
    assert worker.polls == 0  # 슬롯이 비면 원본을 집지도 않는다
    assert caplog.text.count("LLM 미설정") == 1 and "norm_event" in caplog.text
    ready.add("norm_event")
    stage._round()
    assert worker.polls == 1


# --- 프롬프트 ---


def test_the_stage_prompt_exists_and_has_no_forbidden_phrase() -> None:
    from soc.agent.compose import PROMPT_DIR
    from soc.agent.types import contains_forbidden

    text = (PROMPT_DIR / "norm.md").read_text(encoding="utf-8")
    assert text.strip() and not contains_forbidden(text)
    assert json.dumps(text)  # 읽을 수 있는 문자열
