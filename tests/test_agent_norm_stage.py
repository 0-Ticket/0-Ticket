"""정규화 LLM run을 위한 새 단계 norm·태스크 norm_event·대상 raw(#424)."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from contract_samples import load as load_contract

from soc.agent.config import load_config, load_full_config
from soc.agent.executor import EXECUTOR_STAGES
from soc.agent.llm import LLMConfigError, build_client, stage_config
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
    assert norm["max_input_chars"] == 56_000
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


# --- 모델 선택 ---


def _llm_config(norm_model: Any = None) -> dict[str, Any]:
    config: dict[str, Any] = {
        "llm": {
            "base_url": "https://llm.example.com/v1/",
            "model": "base-model",
            "api_key_env": "",
            "timeout_seconds": 60,
        },
        "agent": {"norm": {}, "l1": {}},
    }
    if norm_model is not None:
        config["agent"]["norm"]["model"] = norm_model
    return config


def _model(config: dict[str, Any], stage: str) -> str:
    return build_client(stage_config(config, stage))[1]


def test_the_stage_model_overrides_llm_model_and_empty_falls_back() -> None:
    assert _model(_llm_config("cheap-model"), "norm") == "cheap-model"
    assert _model(_llm_config(" cheap-model "), "norm") == "cheap-model"
    assert _model(_llm_config(""), "norm") == "base-model"
    assert _model(_llm_config(), "norm") == "base-model"
    assert _model(_llm_config("cheap-model"), "l1") == "base-model"
    assert build_client(_llm_config("cheap-model"))[1] == "base-model"  # 단계를 안 주면 [llm].model


def test_stage_config_keeps_the_connection_and_does_not_change_the_input() -> None:
    config = _llm_config("cheap-model")
    changed = stage_config(config, "norm")
    assert changed["llm"]["base_url"] == config["llm"]["base_url"]
    assert config["llm"]["model"] == "base-model"
    assert stage_config(config, "l1") is config


def test_a_stage_model_of_the_wrong_type_is_a_config_error() -> None:
    with pytest.raises(LLMConfigError):
        stage_config(_llm_config(5), "norm")


# --- 프롬프트 ---


def test_the_stage_prompt_exists_and_has_no_forbidden_phrase() -> None:
    from soc.agent.compose import PROMPT_DIR
    from soc.agent.types import contains_forbidden

    text = (PROMPT_DIR / "norm.md").read_text(encoding="utf-8")
    assert text.strip() and not contains_forbidden(text)
    assert json.dumps(text)  # 읽을 수 있는 문자열
