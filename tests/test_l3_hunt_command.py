"""수동 L3 헌팅 명령의 준비(#466). DB·모델·Qdrant 없이 본다.

수동 명령은 실행기와 같은 준비(도구 설정 검사, 공유 서비스, 근거 발급·인용 Case 설정)를 거치고,
설정이 틀리면 수집·모델 호출 전에 종료 코드 2로 끝난다.
"""

import threading
from pathlib import Path
from typing import Any

import psycopg
import pytest

from soc.agent import executor
from soc.agent.config import load_full_config
from soc.case_index import runtime as case_runtime
from soc.l3 import __main__ as l3_main
from soc.similar import runtime as similar_runtime
from soc.tools import default_registry, services

FIXTURES = Path(__file__).parent / "fixtures" / "tools"
FAKE_URL = "postgresql://nobody:s3cret-value@127.0.0.1:1/none"  # 접속하지 않는다
CASE_TOOL = "search_confirmed_cases"


class NoRecorder:
    """도구 묶음만 만들고 도구는 부르지 않는다."""


def no_database(*_: Any, **__: Any) -> Any:
    raise AssertionError("설정 오류인데 DB에 접속했다(수집·모델 호출까지 갔다)")


@pytest.fixture
def command_env(default_config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """기본 설정만 읽고, LLM은 연결돼 있고, DB에 접속하면 실패하는 환경."""
    monkeypatch.setenv("DATABASE_URL", FAKE_URL)
    monkeypatch.delenv("QDRANT_URL", raising=False)
    monkeypatch.setattr(l3_main.llm_store, "ready_slots", lambda _: {"l3_hypothesize", "l3_verify"})
    monkeypatch.setattr(
        l3_main, "load_full_config", lambda: load_full_config(default_config_dir), raising=False
    )
    monkeypatch.setattr(psycopg, "connect", no_database)
    return default_config_dir


def run_main(config_dir: Path, local: str) -> int:
    (config_dir / "local.toml").write_text(local, encoding="utf-8")
    return l3_main.main(["hunt"])


@pytest.mark.parametrize(
    ("local", "message"),
    [
        (
            "[tools.allowed]\nl3_verify = ['no_such_tool']\n",
            "도구 설정 오류: 허용 목록에 등록되지 않은 도구 이름이 있다",
        ),
        ("[tools.confirmed_cases]\nlimit_max = 0\n", f"도구 설정 오류: {CASE_TOOL}"),
        (
            "[tools.siem]\nevidence_siem_profile = ''\n",
            "설정 오류: [tools.siem] evidence_siem_profile이 필요하다",
        ),
        (
            (FIXTURES / "bad_confirmed_cases.toml").read_text(encoding="utf-8"),
            "도구 설정 오류: [tools.confirmed_cases]",
        ),
        ("[[[", "설정 파일을 읽지 못했다(TOMLDecodeError)"),
    ],
    ids=["unknown_tool", "tool_config", "no_profile", "case_settings_not_allowed", "bad_toml"],
)
def test_command_config_errors_exit_two_before_any_work(
    command_env: Path, capsys: pytest.CaptureFixture[str], local: str, message: str
) -> None:
    assert run_main(command_env, local) == 2

    printed = capsys.readouterr()
    assert message in printed.err
    assert "s3cret-value" not in printed.out + printed.err


def sessions(config: dict[str, Any], shared: dict[str, Any]) -> list[list[str]]:
    registry = default_registry()
    return [
        [
            tool.name
            for tool in registry.session(
                stage="l3", task=task, config=config, recorder=NoRecorder(), services=shared
            ).function_tools()
        ]
        for task in ("l3_hypothesize", "l3_verify")
    ]


def services_at_hunt_time(monkeypatch: pytest.MonkeyPatch, config_dir: Path) -> dict[str, Any]:
    """main이 run_hunt를 부르는 시점의 도구 공유 객체."""
    seen: list[dict[str, Any]] = []

    def fake_hunt(*_: Any, **__: Any) -> int:
        seen.append(services.snapshot())
        return 0

    monkeypatch.setattr(l3_main, "run_hunt", fake_hunt)
    assert run_main(config_dir, "") == 0
    return seen[0]


def test_command_l3_sessions_get_the_case_search_tool_with_qdrant_settings(
    command_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QDRANT_URL", "http://127.0.0.1:1")
    # 임베더와 Qdrant 클라이언트를 만들지 않는다
    monkeypatch.setattr(case_runtime, "get_embedder", lambda _: object())
    monkeypatch.setattr(case_runtime, "get_store", lambda _: object())
    monkeypatch.setattr(similar_runtime, "BgeM3Embedder", lambda *_: object())
    monkeypatch.setattr(similar_runtime, "VectorStore", lambda *_: object())

    shared = services_at_hunt_time(monkeypatch, command_env)

    assert all(CASE_TOOL in names for names in sessions(load_full_config(command_env), shared))


def test_command_l3_sessions_lack_the_case_search_tool_without_qdrant(
    command_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = services_at_hunt_time(monkeypatch, command_env)

    assert shared == {}
    assert not any(CASE_TOOL in names for names in sessions(load_full_config(command_env), shared))


def test_executor_with_l3_on_exits_two_on_broken_case_settings(
    default_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", FAKE_URL)
    monkeypatch.delenv("QDRANT_URL", raising=False)
    monkeypatch.setattr(psycopg, "connect", no_database)
    # L1·L2를 끄지 않으면 그 워커를 먼저 만든다
    local = (FIXTURES / "bad_confirmed_cases.toml").read_text(encoding="utf-8") + (
        "[executor.l1]\ninterval_seconds = 0\n[executor.l2]\ninterval_seconds = 0\n"
        "[executor.l3]\ninterval_seconds = 600\n"
    )
    (default_config_dir / "local.toml").write_text(local, encoding="utf-8")
    stop = threading.Event()
    stop.set()

    assert executor.main([], config_dir=default_config_dir, stop_event=stop) == 2

    err = capsys.readouterr().err
    assert "soc.l3.hunt.verify:build_worker" in err
    assert "ToolConfigError" in err
