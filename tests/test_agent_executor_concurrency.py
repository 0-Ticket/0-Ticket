"""실행기 단계 안 동시 실행(#464, D-105). 가짜 워커와 가짜 모델로 DB 없이 본다."""

import asyncio
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fake_model import FakeModel
from test_agent_core import ALERT_ID, CONFIG, REGISTRY, make_task, no_sleep
from test_agent_executor import WAIT, FakeWorker, SlowModel, executor_config, resolver, wait_until

from soc.agent.agent_log import MemoryLogSink
from soc.agent.executor import Executor, ExecutorConfigError
from soc.agent.runner import run_task

RUNS = json.loads(
    (Path(__file__).parent / "fixtures" / "agent" / "concurrent_runs.json").read_text("utf-8")
)


class ConcurrentWorker(FakeWorker):
    """L1 판정·L2 분석처럼 동시 실행을 받는다고 표시한 가짜 워커."""

    concurrent = True


class Peak:
    """handle 안에 동시에 들어와 있는 수의 최댓값을 잰다."""

    def __init__(self, hold: float = 0.05) -> None:
        self.hold = hold
        self.now = self.max = 0
        self._lock = threading.Lock()

    def __call__(self, subject_id: str) -> None:
        with self._lock:
            self.now += 1
            self.max = max(self.max, self.now)
        time.sleep(self.hold)
        with self._lock:
            self.now -= 1


def start(stages: dict[str, dict[str, Any]], workers: dict[str, Any]) -> Executor:
    executor = Executor(executor_config(stages), resolve=resolver(workers))
    executor.start()
    return executor


def l2(concurrency: int, *names: str) -> dict[str, Any]:
    return {
        "interval_seconds": 0.01,
        "poll_limit": 5,
        "concurrency": concurrency,
        "workers": [f"soc.test:{n}" for n in names],
    }


def test_concurrency_defaults_to_one() -> None:
    executor = Executor(executor_config({}), resolve=resolver({}))
    assert executor  # 키가 없어도 설정 오류가 아니다
    peak = Peak()
    workers = {"a": ConcurrentWorker("l1", "a", ["a1", "a2", "a3"], on_handle=peak)}
    executor = start({"l1": {"interval_seconds": 0.01, "workers": ["soc.test:a"]}}, workers)
    try:
        assert wait_until(lambda: len(workers["a"].handled) == 3)
    finally:
        executor.stop()
    assert peak.max == 1
    assert workers["a"].handled == ["a1", "a2", "a3"]  # 기본값에서는 지금처럼 차례대로


@pytest.mark.parametrize("value", [0, -1, 1.5, "2", True, 11])
def test_bad_concurrency_is_a_config_error(value: Any) -> None:
    # 11은 poll_limit(10)보다 크다
    with pytest.raises(ExecutorConfigError, match="concurrency"):
        Executor(executor_config({"l1": {"concurrency": value}}), resolve=resolver({}))


def test_concurrent_worker_runs_in_parallel_but_classify_stays_one_at_a_time() -> None:
    """분석 동시 수를 올려도 같은 단계의 분류(표시 없는 워커)는 한 번에 1건이다."""
    classify, analyze = Peak(), Peak()
    meet = threading.Barrier(
        3, timeout=WAIT
    )  # 첫 세 건이 함께 들어와야 지나간다(시간에 기대지 않게)

    def analyze_together(subject_id: str) -> None:
        if subject_id in ("i0", "i1", "i2"):
            meet.wait()
        analyze(subject_id)

    workers = {
        "branch": FakeWorker("l2", "branch", [f"t{i}" for i in range(5)], on_handle=classify),
        "analyze": ConcurrentWorker(
            "l2", "analyze", [f"i{i}" for i in range(5)], on_handle=analyze_together
        ),
    }
    executor = start({"l2": l2(3, "branch", "analyze")}, workers)
    try:
        assert wait_until(
            lambda: len(workers["branch"].handled) == 5 and len(workers["analyze"].handled) == 5
        )
    finally:
        executor.stop()
    assert classify.max == 1
    assert analyze.max == 3
    assert sorted(workers["analyze"].handled) == [f"i{i}" for i in range(5)]  # 두 번 잡지 않는다


def test_round_waits_for_all_concurrent_work_before_the_next_worker() -> None:
    order: list[str] = []
    lock = threading.Lock()

    def note(subject_id: str) -> None:
        time.sleep(0.05 if subject_id == "i0" else 0)
        with lock:
            order.append(subject_id)

    workers = {
        "analyze": ConcurrentWorker("l2", "analyze", ["i0", "i1"], on_handle=note),
        "index": FakeWorker("l2", "case_index", ["c0"], on_handle=note),
    }
    executor = start({"l2": l2(2, "analyze", "index")}, workers)
    try:
        assert wait_until(lambda: len(order) == 3)
    finally:
        executor.stop()
    assert order[-1] == "c0"


def test_exception_in_one_task_does_not_stop_the_others_or_other_stages(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="soc.agent.executor")

    def boom(subject_id: str) -> None:
        if subject_id == "i1":
            raise RuntimeError("밖에서 온 문자열(테스트)")
        time.sleep(0.02)

    workers = {
        "analyze": ConcurrentWorker("l2", "analyze", ["i0", "i1", "i2", "i3"], on_handle=boom),
        "judge": ConcurrentWorker("l1", "judge", ["a0", "a1"]),
    }
    executor = start(
        {"l1": {**l2(2, "judge")}, "l2": l2(2, "analyze")},
        workers,
    )
    try:
        assert wait_until(
            lambda: len(workers["analyze"].handled) == 4 and len(workers["judge"].handled) == 2
        )
        assert executor.dead_stages() == {}
    finally:
        executor.stop()
    assert "handle 실패 subject='i1' (RuntimeError)" in caplog.text
    assert "밖에서 온 문자열" not in caplog.text
    assert "handled=3 failed=1" in caplog.text


def test_base_exception_in_a_task_marks_the_stage_dead() -> None:
    def interrupt(subject_id: str) -> None:
        if subject_id == "i0":
            raise KeyboardInterrupt

    workers = {"analyze": ConcurrentWorker("l2", "analyze", ["i0", "i1"], on_handle=interrupt)}
    executor = start({"l2": l2(2, "analyze")}, workers)
    try:
        assert wait_until(lambda: executor.dead_stages() != {})
    finally:
        executor.stop()
    assert executor.dead_stages() == {"l2": "KeyboardInterrupt"}


def test_stop_cancels_every_concurrent_run_and_takes_no_new_items() -> None:
    models = [SlowModel() for _ in range(3)]
    results: dict[str, Any] = {}

    def run_one(subject_id: str) -> None:
        model = models[int(subject_id[1])]
        results[subject_id] = run_task_with(model, MemoryLogSink())

    items = [f"i{i}" for i in range(5)]
    workers = {"analyze": ConcurrentWorker("l2", "analyze", items, on_handle=run_one)}
    executor = start({"l2": l2(3, "analyze")}, workers)
    assert all(m.called.wait(WAIT) for m in models)
    assert executor.stop() == []
    assert {k: r.failure for k, r in results.items()} == {
        "i0": "cancelled",
        "i1": "cancelled",
        "i2": "cancelled",
    }
    assert sorted(workers["analyze"].handled) == [
        "i0",
        "i1",
        "i2",
    ]  # 종료 뒤 i3·i4는 시작하지 않는다


def run_task_with(model: Any, sink: Any, **task: Any) -> Any:
    return run_task(
        make_task(**task),
        model=model,
        model_name="fake",
        log_sink=sink,
        config=CONFIG,
        registry=REGISTRY,
        sleep=no_sleep,
    )


class MeetingModel(FakeModel):
    """두 run이 모두 첫 모델 호출에 들어온 뒤에야 답한다(동시에 돌고 있음을 보장)."""

    def __init__(self, scenario: dict[str, Any], barrier: threading.Barrier) -> None:
        super().__init__(scenario)
        self.barrier = barrier

    async def get_response(self, *args: Any, **kwargs: Any) -> Any:
        if not self.calls:
            await asyncio.to_thread(self.barrier.wait)
        return await super().get_response(*args, **kwargs)


def test_two_concurrent_runs_keep_their_agent_logs_and_usage_apart() -> None:
    barrier = threading.Barrier(2, timeout=WAIT)
    sink = MemoryLogSink()
    results: dict[str, Any] = {}
    subjects = {"a": "alt_01a19f93-1150-7000-8000-00000000000a", "b": ALERT_ID}

    def run_one(key: str) -> None:
        model = MeetingModel(RUNS[key], barrier)
        results[key] = run_task_with(model, sink, subject_id=subjects[key])

    workers = {"judge": ConcurrentWorker("l1", "judge", ["a", "b"], on_handle=run_one)}
    executor = start({"l1": {**l2(2, "judge")}}, workers)
    try:
        assert wait_until(lambda: len(results) == 2)
    finally:
        executor.stop()
    assert [results[k].ok for k in "ab"] == [True, True]
    assert results["a"].run_id != results["b"].run_id
    for key, expected in (("a", [(101, 11), (102, 12)]), ("b", [(201, 21)])):
        rows = [r for r in sink.rows if r["run_id"] == results[key].run_id]
        assert {r["subject_id"] for r in rows} == {subjects[key]}
        model_rows = [r for r in rows if r["kind"] == "model"]
        assert [(r["tokens_in"], r["tokens_out"]) for r in model_rows] == expected
    assert {r["run_id"] for r in sink.rows} == {results["a"].run_id, results["b"].run_id}
