"""이벤트 LLM 정규화 단계 norm이 실행기·활성화 파이프에서 옵트인으로 도는지 본다(#424, D-054).

DB 없이 본다. 기본은 꺼짐이고, 켜면 알럿 정규화와 다른 스레드로 돈다.
"""

from pathlib import Path
from typing import Any

import pytest

from soc.agent import llm_store
from soc.agent.config import load_full_config
from soc.agent.executor import Executor, ExecutorConfigError, check_tools
from soc.pipeline import check as check_module
from soc.pipeline.check import Probes, Skip, probe_llm, run_checks
from soc.pipeline.config import build_executor_config

ENV = {
    "DATABASE_URL": "x",
    "AGENT_DATABASE_URL": "x",
    "ELK_URL": "https://elk.example.com:9200",
    "ELK_API_KEY": "x",
    "QDRANT_URL": "x",
}
OK = Probes(
    db=lambda c: None,
    migrations=lambda c: None,
    agent_db=lambda c: None,
    qdrant=lambda c: None,
    embedder=lambda c: None,
    llm=lambda c: None,
)


class Fake:
    def __init__(self, stage: str, name: str) -> None:
        self.stage, self.name = stage, name

    def poll(self, limit: int) -> list[str]:
        return []

    def handle(self, subject_id: str) -> None:
        pass


def resolve(path: str) -> Any:
    """경로로 단계를 정한다. norm 워커의 경로(soc.normalize.llm)는 normalize가 아니라 norm이다."""
    stage = (
        "norm"
        if path.startswith("soc.normalize.llm")
        else next((s for s in ("normalize", "ticketing", "l1", "notify") if s in path), "l2")
    )
    return lambda _config: Fake(stage, path)


def enabled(directory: Path) -> dict[str, Any]:
    (directory / "local.toml").write_text(
        "[executor.norm]\ninterval_seconds = 60\n", encoding="utf-8"
    )
    return load_full_config(directory)


def test_norm_is_off_by_default_for_the_agent_executor_and_the_pipeline(
    default_config_dir: Path,
) -> None:
    config = load_full_config(default_config_dir)
    assert config["executor"]["norm"]["interval_seconds"] == 0
    assert Executor(config, resolve=resolve).stages == ["l1", "l2", "notify"]
    assert "norm" not in Executor(build_executor_config(config), resolve=resolve).stages


def test_the_agent_executor_runs_norm_when_it_is_switched_on(default_config_dir: Path) -> None:
    config = enabled(default_config_dir)
    assert Executor(config, resolve=resolve).stages == ["l1", "l2", "norm", "notify"]


def test_the_pipeline_runs_norm_beside_the_alert_normalizer_but_in_its_own_thread(
    default_config_dir: Path,
) -> None:
    built = build_executor_config(enabled(default_config_dir))

    assert built["executor"]["norm"]["interval_seconds"] == 60  # 파이프가 누르지 않는다
    assert built["executor"]["l3"]["interval_seconds"] == 0
    executor = Executor(built, resolve=resolve)
    assert executor.stages == ["normalize", "ticketing", "l1", "l2", "norm", "notify"]
    assert len(set(executor.stages)) == len(executor.stages)  # 단계마다 스레드가 따로다


def test_the_norm_worker_must_declare_the_norm_stage(default_config_dir: Path) -> None:
    config = enabled(default_config_dir)

    def resolve_wrong(path: str) -> Any:
        if path.startswith("soc.normalize.llm"):
            return lambda _config: Fake("normalize", path)
        return resolve(path)

    with pytest.raises(ExecutorConfigError, match=r"executor\.norm"):
        Executor(config, resolve=resolve_wrong)


def checks(config: dict[str, Any]) -> dict[str, Any]:
    return {c.name: c for c in run_checks(config, OK, ENV)}


def test_the_readiness_check_ignores_norm_while_it_is_off(default_config_dir: Path) -> None:
    config = load_full_config(default_config_dir)
    config["tools"]["allowed"]["norm_event"] = ["no_such_tool"]
    del config["agent"]["norm"]["max_tool_result_chars"]

    assert {c.status for c in checks(config).values()} == {"OK"}


def test_the_readiness_check_looks_at_the_norm_tools_once_it_is_on(
    default_config_dir: Path,
) -> None:
    config = enabled(default_config_dir)
    assert {c.status for c in checks(config).values()} == {"OK"}

    broken = enabled(default_config_dir)
    broken["tools"]["allowed"]["norm_event"] = ["no_such_tool"]
    assert checks(broken)["tools_config"].code == "unknown_tool"

    no_limit = enabled(default_config_dir)
    del no_limit["agent"]["norm"]["max_tool_result_chars"]
    assert checks(no_limit)["tools_config"].code == "tool_limits"


def test_the_agent_executor_checks_the_norm_tools_at_start_only_when_it_is_on(
    default_config_dir: Path,
) -> None:
    assert check_tools(load_full_config(default_config_dir)) is None
    config = enabled(default_config_dir)
    config["tools"]["allowed"]["norm_event"] = ["no_such_tool"]
    assert check_tools(config) is not None


def _asked_tasks(monkeypatch: pytest.MonkeyPatch, connected: set[str]) -> list[str]:
    asked: list[str] = []

    def load(url: str, task: str) -> llm_store.LLMConnection:
        asked.append(task)
        if task not in connected:
            raise llm_store.NotConfigured("LLM 미설정")
        return llm_store.LLMConnection("https://llm.example.com/v1/", "m", None)

    monkeypatch.setenv("DATABASE_URL", "x")
    monkeypatch.setattr(llm_store, "load_connection", load)
    return asked


def test_the_llm_check_skips_when_norm_is_on_but_the_norm_event_slot_is_empty(
    default_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _asked_tasks(monkeypatch, connected=set())
    config = enabled(default_config_dir)

    with pytest.raises(Skip):
        probe_llm(config)
    assert "norm_event" in asked  # 켜졌으니 본다. 비어 있으면 FAIL이 아니라 SKIP이다

    probes = Probes(**{**OK.__dict__, "llm": probe_llm})
    result = {c.name: c for c in run_checks(config, probes, ENV)}
    assert result["llm"].status == "SKIP"
    assert {c.status for n, c in result.items() if n != "llm"} == {"OK"}


def test_the_llm_check_ignores_norm_event_while_norm_is_off(
    default_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _asked_tasks(monkeypatch, connected=set())

    with pytest.raises(Skip):
        probe_llm(load_full_config(default_config_dir))
    assert "norm_event" not in asked


def test_the_llm_probe_sends_a_fixed_ping_without_any_token_limit(
    default_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 추론 모델과 옛 OpenAI 호환 서버가 모두 받도록 토큰 상한 인자를 보내지 않는다(#472)
    _asked_tasks(monkeypatch, connected={"l1_alert_triage"})
    sent: list[dict[str, Any]] = []

    class FakeCompletions:
        async def create(self, **kwargs: Any) -> None:
            sent.append(kwargs)

    class FakeClient:
        chat = type("Chat", (), {"completions": FakeCompletions()})()

        async def close(self) -> None:
            pass

    monkeypatch.setattr(
        check_module, "build_client", lambda config, connection: (FakeClient(), "m")
    )

    probe_llm(load_full_config(default_config_dir))

    assert len(sent) == 1
    assert "max_tokens" not in sent[0]
    assert "max_completion_tokens" not in sent[0]
    assert sent[0]["messages"] == [{"role": "user", "content": "ping"}]
