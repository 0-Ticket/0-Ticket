"""실행기(#215): 단계별 스레드, 단계 안 순차, 예외 격리, interval 0, 종료 시 cancelled.
종료 코드: 0 정상, 1 종료 대기 초과, 2 설정 오류, 3 단계 스레드가 죽음(#280).

DB 없이 본다.

워커는 테스트 안의 가짜 워커다. 등록 모듈은 soc. 아래만 받으므로, 테스트는 resolve 인자로
"soc.test:<이름>" 경로를 가짜 build_worker에 잇는다.
"""

import asyncio
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from agents.models.interface import Model
from test_agent_core import CONFIG, REGISTRY, make_task

from soc.agent import AgentWorker
from soc.agent import executor as executor_module
from soc.agent.agent_log import MemoryLogSink
from soc.agent.config import load_full_config
from soc.agent.executor import Executor, ExecutorConfigError, main, resolve_factory
from soc.agent.runner import run_task

WAIT = 5.0  # 테스트가 기다리는 최대 초. 정상이면 훨씬 빨리 끝난다


class FakeWorker:
    """items를 한 번씩 내놓는다. handle은 on_handle(subject_id)을 부른다."""

    def __init__(
        self,
        stage: str,
        name: str,
        items: Sequence[str] = (),
        *,
        on_handle: Callable[[str], None] | None = None,
        poll_error: bool = False,
    ) -> None:
        self.stage = stage
        self.name = name
        self.queue = list(items)
        self.on_handle = on_handle
        self.poll_error = poll_error
        self.polls: list[int] = []
        self.handled: list[str] = []

    def poll(self, limit: int) -> list[str]:
        self.polls.append(limit)
        if self.poll_error:
            raise RuntimeError("poll 실패(테스트)")
        out, self.queue = self.queue[:limit], self.queue[limit:]
        return out

    def handle(self, subject_id: str) -> None:
        self.handled.append(subject_id)
        if self.on_handle is not None:
            self.on_handle(subject_id)


def executor_config(
    stages: dict[str, dict[str, Any]], *, shutdown_timeout_seconds: float = 5
) -> dict[str, Any]:
    section: dict[str, Any] = {"shutdown_timeout_seconds": shutdown_timeout_seconds}
    for stage in ("l1", "l2", "l3"):
        section[stage] = {"interval_seconds": 0, "poll_limit": 10, "workers": []}
        section[stage].update(stages.get(stage, {}))
    return {"executor": section}


def resolver(workers: dict[str, Any]) -> Callable[[str], Callable[[dict[str, Any]], Any]]:
    """ "soc.test:<이름>" → workers[이름]을 돌려주는 build_worker."""

    def resolve(path: str) -> Callable[[dict[str, Any]], Any]:
        name = path.split(":", 1)[1]
        return lambda config: workers[name]

    return resolve


def start(stages: dict[str, dict[str, Any]], workers: dict[str, Any], **kwargs: Any) -> Executor:
    executor = Executor(executor_config(stages, **kwargs), resolve=resolver(workers))
    executor.start()
    return executor


def wait_until(condition: Callable[[], bool], timeout: float = WAIT) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


def test_fake_worker_matches_protocol() -> None:
    worker: AgentWorker = FakeWorker("l1", "fake")  # 타입 검사용
    assert worker.stage == "l1"


def test_stages_run_in_parallel() -> None:
    """l1의 handle은 l2의 handle이 시작해야 끝난다. 둘이 동시에 돌지 않으면 시간 안에 못 끝난다."""
    l1_started, l2_started = threading.Event(), threading.Event()
    met: list[str] = []

    def l1_handle(subject_id: str) -> None:
        l1_started.set()
        if l2_started.wait(WAIT):
            met.append("l1")

    def l2_handle(subject_id: str) -> None:
        l2_started.set()
        if l1_started.wait(WAIT):
            met.append("l2")

    workers = {
        "a": FakeWorker("l1", "a", ["alt_1"], on_handle=l1_handle),
        "b": FakeWorker("l2", "b", ["tkt_1"], on_handle=l2_handle),
    }
    executor = start(
        {
            "l1": {"interval_seconds": 0.01, "workers": ["soc.test:a"]},
            "l2": {"interval_seconds": 0.01, "workers": ["soc.test:b"]},
        },
        workers,
    )
    try:
        assert wait_until(lambda: len(met) == 2)
    finally:
        assert executor.stop() == []
    assert sorted(met) == ["l1", "l2"]


def test_workers_in_one_stage_run_one_at_a_time_in_turn() -> None:
    active = 0
    peak = 0
    order: list[str] = []
    lock = threading.Lock()

    def track(subject_id: str) -> None:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            order.append(subject_id)
        time.sleep(0.02)
        with lock:
            active -= 1

    workers = {
        "a": FakeWorker("l1", "a", ["a1", "a2", "a3"], on_handle=track),
        "b": FakeWorker("l1", "b", ["b1", "b2", "b3"], on_handle=track),
    }
    executor = start(
        {
            "l1": {
                "interval_seconds": 0.01,
                "poll_limit": 2,
                "workers": ["soc.test:a", "soc.test:b"],
            }
        },
        workers,
    )
    try:
        assert wait_until(lambda: len(order) == 6)
    finally:
        assert executor.stop() == []
    assert peak == 1
    # 라운드마다 등록 순서대로 워커가 poll_limit개씩 처리한다
    assert order == ["a1", "a2", "b1", "b2", "a3", "b3"]
    assert workers["a"].polls[0] == 2


def test_exception_in_one_worker_does_not_stop_others(caplog: pytest.LogCaptureFixture) -> None:
    def boom(subject_id: str) -> None:
        if subject_id == "a1":
            raise RuntimeError("공격자가 쓴 문장일 수 있는 메시지")

    workers = {
        "a": FakeWorker("l1", "a", ["a1", "a2"], on_handle=boom),
        "b": FakeWorker("l1", "b", ["b1"]),
        "c": FakeWorker("l1", "c", poll_error=True),
        "d": FakeWorker("l2", "d", ["d1"]),
    }
    executor = start(
        {
            "l1": {
                "interval_seconds": 0.01,
                "workers": ["soc.test:a", "soc.test:b", "soc.test:c"],
            },
            "l2": {"interval_seconds": 0.01, "workers": ["soc.test:d"]},
        },
        workers,
    )
    try:
        assert wait_until(
            lambda: (
                workers["a"].handled == ["a1", "a2"]
                and workers["b"].handled == ["b1"]
                and workers["d"].handled == ["d1"]
                and len(workers["c"].polls) >= 2
            )
        )
    finally:
        assert executor.stop() == []
    # 로그에는 워커 이름·subject ID·예외 종류만 남고 메시지는 남지 않는다
    text = caplog.text
    assert "RuntimeError" in text and "a1" in text
    assert "공격자" not in text and "poll 실패(테스트)" not in text


def test_stage_with_interval_zero_is_not_polled() -> None:
    workers = {
        "a": FakeWorker("l1", "a", ["a1"]),
        "z": FakeWorker("l3", "z", ["hnt_1"]),
    }
    executor = start(
        {
            "l1": {"interval_seconds": 0.01, "workers": ["soc.test:a"]},
            "l3": {"interval_seconds": 0, "workers": ["soc.test:z"]},
        },
        workers,
    )
    try:
        assert wait_until(lambda: workers["a"].handled == ["a1"])
        time.sleep(0.05)
    finally:
        assert executor.stop() == []
    assert executor.stages == ["l1"]
    assert workers["z"].polls == []


def test_stage_without_workers_starts_no_thread() -> None:
    executor = Executor(executor_config({"l1": {"interval_seconds": 10}}), resolve=resolver({}))
    assert executor.stages == []


class SlowModel(Model):
    """모델 호출이 끝나지 않는다. 취소돼야만 돌아온다."""

    def __init__(self) -> None:
        self.called = threading.Event()

    async def get_response(self, *args: Any, **kwargs: Any) -> Any:
        self.called.set()
        await asyncio.sleep(60)

    def stream_response(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError


def test_stop_cancels_running_run_agent() -> None:
    model = SlowModel()
    sink = MemoryLogSink()
    results: list[Any] = []

    def run_one(subject_id: str) -> None:
        results.append(
            run_task(
                make_task(),
                model=model,
                model_name="slow",
                log_sink=sink,
                config=CONFIG,
                registry=REGISTRY,
            )
        )

    workers = {"a": FakeWorker("l1", "a", ["a1", "a2"], on_handle=run_one)}
    executor = start({"l1": {"interval_seconds": 0.01, "workers": ["soc.test:a"]}}, workers)
    assert model.called.wait(WAIT)
    started = time.monotonic()
    assert executor.stop() == []
    assert time.monotonic() - started < 2
    assert [r.failure for r in results] == ["cancelled"]  # 종료 뒤 다음 건(a2)은 시작하지 않는다
    assert workers["a"].handled == ["a1"]
    assert [(r["kind"], r["outcome"], r["details"]["failure"]) for r in sink.rows] == [
        ("model", "error", "cancelled")
    ]


def test_stop_cancels_a_run_that_starts_after_the_stop_request() -> None:
    """형식 오류 재요청처럼 handle 안에서 run이 이어질 때도 다음 run까지 취소한다."""
    model = SlowModel()
    results: list[Any] = []
    gate = threading.Event()

    def later_run(subject_id: str) -> None:
        gate.set()
        time.sleep(0.3)  # 이 사이에 종료 요청이 온다(루프에는 아직 작업이 없다)
        results.append(
            run_task(
                make_task(),
                model=model,
                model_name="slow",
                log_sink=MemoryLogSink(),
                config=CONFIG,
                registry=REGISTRY,
            )
        )

    workers = {"a": FakeWorker("l1", "a", ["a1"], on_handle=later_run)}
    executor = start({"l1": {"interval_seconds": 0.01, "workers": ["soc.test:a"]}}, workers)
    assert gate.wait(WAIT)
    assert executor.stop() == []
    assert [r.failure for r in results] == ["cancelled"]


def test_stop_reports_stage_that_did_not_finish_in_time() -> None:
    release = threading.Event()

    def blocking(subject_id: str) -> None:
        release.wait(WAIT)  # 이벤트 루프 밖에서 막혀 취소가 닿지 않는다

    workers = {"a": FakeWorker("l1", "a", ["a1"], on_handle=blocking)}
    executor = start(
        {"l1": {"interval_seconds": 0.01, "workers": ["soc.test:a"]}},
        workers,
        shutdown_timeout_seconds=0.3,
    )
    try:
        assert wait_until(lambda: workers["a"].handled == ["a1"])
        assert executor.stop() == ["l1"]
    finally:
        release.set()


@pytest.mark.parametrize(
    "path",
    [
        "tests.fake:build_worker",  # soc. 밖
        "soc.agent.runner",  # 함수 이름 없음
        "soc..agent:build_worker",
        "soc.agent:build-worker",
        "os:system",
    ],
)
def test_resolve_rejects_paths_outside_soc_or_malformed(path: str) -> None:
    with pytest.raises(ExecutorConfigError):
        resolve_factory(path)


def test_resolve_rejects_missing_module_or_function() -> None:
    with pytest.raises(ExecutorConfigError):
        resolve_factory("soc.no_such_module:build_worker")
    with pytest.raises(ExecutorConfigError):
        resolve_factory("soc.agent.runner:no_such_function")
    with pytest.raises(ExecutorConfigError):
        resolve_factory("soc.agent.config:SECTIONS")  # 함수가 아니다


def test_resolve_returns_function() -> None:
    from soc.agent.runner import run_agent

    assert resolve_factory("soc.agent.runner:run_agent") is run_agent


def test_factory_gets_whole_config() -> None:
    seen: list[dict[str, Any]] = []
    worker = FakeWorker("l1", "a")

    def resolve(path: str) -> Callable[[dict[str, Any]], Any]:
        def build(config: dict[str, Any]) -> Any:
            seen.append(config)
            return worker

        return build

    config = executor_config({"l1": {"interval_seconds": 1, "workers": ["soc.test:a"]}})
    config["l1"] = {"own": True}
    Executor(config, resolve=resolve)
    assert seen == [config]


@pytest.mark.parametrize(
    ("stages", "workers"),
    [
        # 등록한 단계와 워커의 stage가 다르다
        ({"l1": {"interval_seconds": 1, "workers": ["soc.test:a"]}}, {"a": FakeWorker("l2", "a")}),
        # 같은 단계에 name이 겹친다
        (
            {"l1": {"interval_seconds": 1, "workers": ["soc.test:a", "soc.test:b"]}},
            {"a": FakeWorker("l1", "same"), "b": FakeWorker("l1", "same")},
        ),
        # 워커 모양이 아니다
        ({"l1": {"interval_seconds": 1, "workers": ["soc.test:a"]}}, {"a": object()}),
        ({"l1": {"interval_seconds": 1, "workers": ["soc.test:a"]}}, {"a": FakeWorker("l1", "")}),
    ],
)
def test_bad_workers_are_rejected_at_start(
    stages: dict[str, dict[str, Any]], workers: dict[str, Any]
) -> None:
    with pytest.raises(ExecutorConfigError):
        Executor(executor_config(stages), resolve=resolver(workers))


def test_factory_exception_is_config_error() -> None:
    def resolve(path: str) -> Callable[[dict[str, Any]], Any]:
        def build(config: dict[str, Any]) -> Any:
            raise RuntimeError("설정 없음")

        return build

    config = executor_config({"l1": {"interval_seconds": 1, "workers": ["soc.test:a"]}})
    with pytest.raises(ExecutorConfigError):
        Executor(config, resolve=resolve)


@pytest.mark.parametrize(
    "change",
    [
        {"interval_seconds": -1},
        {"interval_seconds": "10"},
        {"interval_seconds": True},
        {"poll_limit": 0},
        {"poll_limit": 1.5},
        {"workers": "soc.test:a"},
        {"workers": [1]},
    ],
)
def test_bad_stage_settings_are_rejected(change: dict[str, Any]) -> None:
    with pytest.raises(ExecutorConfigError):
        Executor(executor_config({"l1": change}), resolve=resolver({}))


def test_bad_executor_section_is_rejected() -> None:
    with pytest.raises(ExecutorConfigError):
        Executor({}, resolve=resolver({}))  # [executor] 없음
    config = executor_config({})
    config["executor"]["l4"] = {"interval_seconds": 1, "poll_limit": 1, "workers": []}
    with pytest.raises(ExecutorConfigError):
        Executor(config, resolve=resolver({}))
    config = executor_config({}, shutdown_timeout_seconds=0)
    with pytest.raises(ExecutorConfigError):
        Executor(config, resolve=resolver({}))


def test_default_config_executor_values(default_config_dir: Path) -> None:
    section = load_full_config(default_config_dir)["executor"]
    assert section["shutdown_timeout_seconds"] == 30
    assert [section[s]["interval_seconds"] for s in ("l1", "l2", "l3")] == [10, 10, 0]
    assert [section[s]["poll_limit"] for s in ("l1", "l2", "l3")] == [10, 10, 10]
    assert [section[s]["concurrency"] for s in ("l1", "l2")] == [1, 1]  # 기본은 지금처럼(#464)
    assert [section[s]["workers"] for s in ("l1", "l2", "l3")] == [
        ["soc.l1.judge:build_worker"],
        [
            "soc.l2.branch:build_worker",
            "soc.l2.analyze:build_worker",
            "soc.case_index:build_worker",
        ],
        # L3 워커(#245). 생성이 먼저라 같은 라운드에서 검증된다
        ["soc.l3.hunt.generate:build_worker", "soc.l3.hunt.verify:build_worker"],
    ]
    # Slack 알림(#489)은 기본으로 돈다
    assert section["notify"] == {
        "interval_seconds": 10,
        "poll_limit": 20,
        "workers": ["soc.notify.worker:build_worker"],
    }
    workers = {
        "soc.l1.judge:build_worker": FakeWorker("l1", "l1"),
        "soc.l2.branch:build_worker": FakeWorker("l2", "l2"),
        "soc.l2.analyze:build_worker": FakeWorker("l2", "l2_analyze"),
        "soc.case_index:build_worker": FakeWorker("l2", "case_index"),
        "soc.notify.worker:build_worker": FakeWorker("notify", "notify"),
    }
    executor = Executor(
        load_full_config(default_config_dir), resolve=lambda path: lambda _: workers[path]
    )
    # L3는 interval_seconds = 0이라 워커를 만들지 않고 띄우지도 않는다(workers에 L3가 없어도 된다)
    assert executor.stages == ["l1", "l2", "notify"]


def test_main_without_workers_exits_zero(
    default_config_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (default_config_dir / "local.toml").write_text(
        "[executor.l1]\nworkers = []\n[executor.l2]\nworkers = []\n"
        "[executor.notify]\nworkers = []\n",
        encoding="utf-8",
    )
    assert main([], config_dir=default_config_dir) == 0
    assert "등록된 워커가 없다" in capsys.readouterr().err


def test_main_runs_until_stop_event(tmp_path: Path) -> None:
    (tmp_path / "default.toml").write_text(
        "[executor]\nshutdown_timeout_seconds = 5\n"
        "[executor.l1]\ninterval_seconds = 0.01\npoll_limit = 1\nworkers = ['soc.test:a']\n"
        "[executor.l2]\ninterval_seconds = 0\npoll_limit = 1\nworkers = []\n"
        "[executor.l3]\ninterval_seconds = 0\npoll_limit = 1\nworkers = []\n"
        "[agent.l1]\nmax_tool_result_chars = 6000\n[agent.l2]\nmax_tool_result_chars = 8000\n"
        "[llm]\nstrict_mode = false\n",  # 기동 도구 설정 검사(#411)
        encoding="utf-8",
    )
    worker = FakeWorker("l1", "a", ["a1"])
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    code = main([], config_dir=tmp_path, stop_event=stop, resolve=resolver({"a": worker}))
    assert code == 0
    assert worker.handled == ["a1"]


def test_main_with_bad_config_exits_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "default.toml").write_text(
        "[executor]\nshutdown_timeout_seconds = 5\n"
        "[executor.l1]\ninterval_seconds = 1\npoll_limit = 1\nworkers = ['tests.x:build']\n"
        "[executor.l2]\ninterval_seconds = 0\npoll_limit = 1\nworkers = []\n"
        "[executor.l3]\ninterval_seconds = 0\npoll_limit = 1\nworkers = []\n"
        "[agent.l1]\nmax_tool_result_chars = 6000\n[agent.l2]\nmax_tool_result_chars = 8000\n"
        "[llm]\nstrict_mode = false\n",  # 기동 도구 설정 검사(#411)
        encoding="utf-8",
    )
    assert main([], config_dir=tmp_path) == 2
    assert "설정" in capsys.readouterr().err


# 종료 코드 3: 단계 스레드가 죽음(#280, D-056)


def write_two_stage_config(tmp_path: Path) -> None:
    (tmp_path / "default.toml").write_text(
        "[executor]\nshutdown_timeout_seconds = 5\n"
        "[executor.l1]\ninterval_seconds = 0.01\npoll_limit = 1\nworkers = ['soc.test:a']\n"
        "[executor.l2]\ninterval_seconds = 0.01\npoll_limit = 1\nworkers = ['soc.test:b']\n"
        "[executor.l3]\ninterval_seconds = 0\npoll_limit = 1\nworkers = []\n"
        "[agent.l1]\nmax_tool_result_chars = 6000\n[agent.l2]\nmax_tool_result_chars = 8000\n"
        "[llm]\nstrict_mode = false\n",  # 기동 도구 설정 검사(#411)
        encoding="utf-8",
    )


def test_main_exits_three_and_stops_the_other_stages_when_a_stage_dies(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threading, "excepthook", lambda args: None)
    write_two_stage_config(tmp_path)

    def die(subject_id: str) -> None:
        raise KeyboardInterrupt("공격자가 쓴 문장일 수 있는 메시지")

    dying = FakeWorker("l1", "a", ["a1"], on_handle=die)
    other = FakeWorker("l2", "b", [f"b{i}" for i in range(1000)])
    stop = threading.Event()  # 밖에서는 멈추라고 하지 않는다
    started = time.monotonic()
    code = main(
        [], config_dir=tmp_path, stop_event=stop, resolve=resolver({"a": dying, "b": other})
    )
    assert code == 3
    assert time.monotonic() - started < WAIT
    err = capsys.readouterr().err
    assert "단계 스레드가 죽었다: l1(KeyboardInterrupt)" in err
    assert "공격자가 쓴 문장일 수 있는 메시지" not in err
    handled = len(other.handled)
    time.sleep(0.1)
    assert len(other.handled) == handled  # 다른 단계도 정리됐다(더 처리하지 않는다)
    assert 0 < handled < 1000


def test_main_still_exits_zero_when_every_stage_stops_normally(tmp_path: Path) -> None:
    write_two_stage_config(tmp_path)
    workers = {"a": FakeWorker("l1", "a", ["a1"]), "b": FakeWorker("l2", "b", ["b1"])}
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    assert main([], config_dir=tmp_path, stop_event=stop, resolve=resolver(workers)) == 0


def test_main_installs_the_similar_service_before_the_workers_are_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L1 워커가 색인 함수를 받아 가려면 공유 객체가 먼저 있어야 한다(#313)."""
    from soc.tools import services

    monkeypatch.setenv("QDRANT_URL", "http://localhost:6333")
    (tmp_path / "default.toml").write_text(
        "[executor]\nshutdown_timeout_seconds = 5\n"
        "[executor.l1]\ninterval_seconds = 0.01\npoll_limit = 1\nworkers = ['soc.test:a']\n"
        "[executor.l2]\ninterval_seconds = 0\npoll_limit = 1\nworkers = []\n"
        "[executor.l3]\ninterval_seconds = 0\npoll_limit = 1\nworkers = []\n"
        "[tools.allowed]\nl1 = ['search_similar_cases']\n"
        # 기동 검사(#411)를 통과하는 도구 설정
        "[tools.similar_cases]\nlimit_default = 5\nlimit_max = 10\nmin_score = 0.6\n"
        "query_max_chars = 200\nreason_max_chars = 300\nentities_max = 5\n"
        "[agent.l1]\nmax_tool_result_chars = 6000\n[llm]\nstrict_mode = false\n"
        "[store.qdrant]\nurl_env = 'QDRANT_URL'\n"
        "[store.embedder]\nmodel_id = 'BAAI/bge-m3'\n"
        "revision = '5617a9f61b028005a4858fdac845db406aefb181'\n",
        encoding="utf-8",
    )
    seen: list[set[str]] = []
    worker = FakeWorker("l1", "a", [])

    def resolve(path: str) -> Any:
        def factory(_config: Any) -> FakeWorker:
            seen.append(set(services.snapshot()))
            return worker

        return factory

    stop = threading.Event()
    threading.Timer(0.1, stop.set).start()
    assert main([], config_dir=tmp_path, stop_event=stop, resolve=resolve) == 0
    assert seen == [{"similar"}]


# 기동할 때 하는 도구 설정 검사(#411)

TOOL_FIXTURES = Path(__file__).parent / "fixtures" / "tools"
DEFAULT_WORKERS = [
    "soc.l1.judge:build_worker",
    "soc.l2.branch:build_worker",
    "soc.l2.analyze:build_worker",
    "soc.case_index:build_worker",
    "soc.notify.worker:build_worker",  # Slack 알림(#489)
]


def default_resolver(built: list[str]) -> Callable[[str], Any]:
    names = {
        "soc.l1.judge:build_worker": ("l1", "l1"),
        "soc.l2.branch:build_worker": ("l2", "l2"),
        "soc.l2.analyze:build_worker": ("l2", "l2_analyze"),
        "soc.case_index:build_worker": ("l2", "case_index"),
        "soc.l3.hunt.generate:build_worker": ("l3", "l3_generate"),
        "soc.l3.hunt.verify:build_worker": ("l3", "l3_verify"),
        "soc.notify.worker:build_worker": ("notify", "notify"),
    }

    def resolve(path: str) -> Callable[[dict[str, Any]], Any]:
        built.append(path)
        return lambda _config: FakeWorker(*names[path])

    return resolve


def run_default(
    config_dir: Path, local: str, monkeypatch: pytest.MonkeyPatch, built: list[str]
) -> int:
    monkeypatch.delenv("QDRANT_URL", raising=False)  # 공유 객체가 없어도 검사한다
    (config_dir / "local.toml").write_text(local, encoding="utf-8")
    stop = threading.Event()
    threading.Timer(0.1, stop.set).start()
    return main([], config_dir=config_dir, stop_event=stop, resolve=default_resolver(built))


def test_main_with_wrong_tool_config_exits_two_without_workers(
    default_config_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    local = (TOOL_FIXTURES / "bad_similar_cases.toml").read_text(encoding="utf-8")
    built: list[str] = []
    assert run_default(default_config_dir, local, monkeypatch, built) == 2
    assert built == []
    err = capsys.readouterr().err
    assert "도구 설정 오류: search_similar_cases" in err
    assert "limit_max" not in err


def test_main_with_missing_result_limit_exits_two(
    default_config_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    built: list[str] = []
    local = '[agent.l1]\nmax_tool_result_chars = "x"\n'
    assert run_default(default_config_dir, local, monkeypatch, built) == 2
    assert built == []
    assert "도구 설정 오류: 도구 결과·건수 한도나 strict_mode" in capsys.readouterr().err


def test_main_with_default_config_starts_as_before(
    default_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[str] = []
    assert run_default(default_config_dir, "", monkeypatch, built) == 0
    assert built == DEFAULT_WORKERS


def test_main_checks_only_the_stages_that_run(
    default_config_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """get_attack_actor는 l3 태스크에만 있다. L3가 꺼져 있으면 보지 않고, 켜면 막는다."""
    bad = "[tools.local_intel]\nactor_techniques_max = 0\n"
    built: list[str] = []
    assert run_default(default_config_dir, bad, monkeypatch, built) == 0
    built.clear()
    on = bad + "[executor.l3]\ninterval_seconds = 600\n"
    assert run_default(default_config_dir, on, monkeypatch, built) == 2
    assert built == []
    assert "도구 설정 오류: get_attack_actor" in capsys.readouterr().err


def test_main_with_unknown_tool_name_exits_two_without_the_name(
    default_config_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    built: list[str] = []
    local = "[tools.allowed]\nl1_alert_triage = ['no_such_tool']\n"
    assert run_default(default_config_dir, local, monkeypatch, built) == 2
    assert built == []
    err = capsys.readouterr().err
    assert "도구 설정 오류: 허용 목록에 등록되지 않은 도구 이름이 있다" in err
    assert "no_such_tool" not in err


def test_main_with_infinite_result_limit_exits_two(
    default_config_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """int(inf)가 OverflowError로 traceback을 내던 값(#411 리뷰, QA 재현)."""
    built: list[str] = []
    assert (
        run_default(
            default_config_dir, "[agent.l1]\nmax_tool_result_chars = inf\n", monkeypatch, built
        )
        == 2
    )
    assert built == []
    assert "도구 설정 오류: 도구 결과" in capsys.readouterr().err


# 실행기와 수동 명령이 함께 쓰는 도구 준비(#466)


def record_installs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    for name in ("install_service", "install_case_service", "install_aws_service"):
        monkeypatch.setattr(executor_module, name, lambda _config, name=name: calls.append(name))
    return calls


def test_prepare_tools_installs_in_startup_order_for_the_given_stages(
    default_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_full_config(default_config_dir)
    del config["executor"]  # 단계를 주면 [executor]를 읽지 않는다
    calls = record_installs(monkeypatch)

    assert executor_module.prepare_tools(config, stages=("l3",)) is None
    assert calls == ["install_service", "install_case_service", "install_aws_service"]


def test_prepare_tools_installs_nothing_when_the_check_fails(
    default_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_full_config(default_config_dir)
    config["tools"]["allowed"]["l3_verify"] = ["no_such_tool"]
    calls = record_installs(monkeypatch)

    assert executor_module.prepare_tools(config, stages=("l3",)) is not None
    assert calls == []
