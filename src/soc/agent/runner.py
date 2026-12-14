"""run_agent: 파이프가 부르는 단 하나의 접점(에이전트 구조, D-024).

처리 순서: 작업 검사(AgentTask를 만들 때) → 프롬프트 5층 합성 → Runner.run_sync → JSON 파싱 →
decided_at 덮어쓰기 → validate_contract → 근거 장부·siem_ref 검사. 형식 위반과 근거 위반은
종류별로 1회씩 남은 max_turns 안에서 재요청한다(#465).
Agent Log는 호출이 끝날 때마다 쓰고, 끝나면 안 쓴 줄을 마저 쓴다(#278). 실행 시작 전에 실패해도
sent=false 줄을 남긴다. 모델 호출마다 입력 예산(call_model_input_filter)을 검사하고,
429는 RetryingModel이 다시 부른다.
도구는 레지스트리(soc.tools)가 stage의 허용 목록에 있는 것만 붙인다(#211).
어떤 실패에도 예외를 밖으로 내지 않고 AgentResult를 돌려준다.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import time
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import openai
from agents import (
    Agent,
    AgentHooks,
    MaxTurnsExceeded,
    ModelBehaviorError,
    ModelSettings,
    OpenAIChatCompletionsModel,
    RunConfig,
    Runner,
    set_tracing_disabled,
)
from agents.models.interface import Model
from agents.run_config import CallModelData, ModelInputData
from openai.types.shared import Reasoning

from soc.agent import llm_store
from soc.agent.agent_log import (
    LogRecorder,
    LogSink,
    PostgresLogSink,
    RowWriter,
    jsonable,
    log_timeouts,
)
from soc.agent.compose import compose_instructions, has_top_level_field
from soc.agent.config import load_config
from soc.agent.llm import (
    LLMConfigError,
    RetryingModel,
    Sleep,
    build_client,
    input_chars,
    tool_definition_chars,
)
from soc.agent.redact import build_redactor
from soc.agent.types import AgentResult, AgentTask
from soc.contracts import ContractError, validate_contract
from soc.ids import new_id
from soc.tools import ToolConfigError, ToolRegistry, ToolSession, default_registry
from soc.tools import services as tool_services
from soc.unstorable import escape_unstorable, escape_unstorable_text, escape_unstorable_values

logger = logging.getLogger(__name__)


class _Stop(Exception):
    """실행을 그 failure로 끝낸다. detail은 안전한 문장만 담는다."""

    def __init__(
        self,
        failure: str,
        detail: str,
        validation: str | None = None,
        cause: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.failure = failure
        self.detail = detail
        self.validation = validation
        self.cause = cause


def _cause(exc: BaseException) -> dict[str, Any]:
    """provider_error의 원인. 예외 클래스 이름과 HTTP 상태 코드만 남긴다(#467).

    예외 메시지와 제공자 오류 문구는 밖에서 온 문자열이라 남기지 않는다(docs/security.md).
    """
    cause: dict[str, Any] = {"error": type(exc).__name__}
    if isinstance(exc, openai.APIStatusError):
        cause["status_code"] = exc.status_code
    return cause


def run_agent(task: AgentTask) -> AgentResult:
    """설정의 모델과 DB 기록기로 작업 하나를 실행한다. 동기 함수다."""
    set_tracing_disabled(True)
    run_id = new_id("run")  # 시작 전에 실패해도 이 run_id의 줄을 남긴다
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        # 줄을 쓸 곳이 없다. 실행기 로그로만 남긴다.
        logger.warning("환경변수 DATABASE_URL이 없어 Agent Log를 쓰지 못한다(run=%s)", run_id)
        return _failed("log_error", "환경변수 DATABASE_URL이 없다", run_id)
    try:
        config = load_config()
    except Exception as exc:
        sink = PostgresLogSink(database_url)
        detail = "에이전트 설정을 읽지 못했다"
        return _before_start(task, run_id, sink, {}, "provider_error", detail, cause=_cause(exc))
    sink = _postgres_sink(database_url, config)
    try:
        connection = llm_store.load_connection(database_url, task.task)
        client, model_name = build_client(config, connection)
    except LLMConfigError as exc:  # 주소·키 없음
        return _before_start(
            task, run_id, sink, config, "provider_error", str(exc), cause=_cause(exc)
        )
    except Exception as exc:
        detail = f"LLM 연결을 만들지 못했다({type(exc).__name__})"
        return _before_start(
            task, run_id, sink, config, "provider_error", detail, cause=_cause(exc)
        )
    model = OpenAIChatCompletionsModel(model=model_name, openai_client=client)
    try:
        return run_task(
            task,
            model=model,
            model_name=model_name,
            log_sink=sink,
            config=config,
            run_id=run_id,
            secrets=(connection.api_key,) if connection.api_key else (),
        )
    finally:  # 어떻게 끝나든(시작 전 실패·취소 포함) 클라이언트를 닫는다(#280)
        _close_client(client)


def _close_client(client: Any) -> None:
    """클라이언트를 닫는다. Runner.run_sync가 쓴 스레드의 기본 이벤트 루프로 닫아야 한다.

    다른 루프(asyncio.run)로 닫으면 쓰던 연결을 닫지 못한다. run_agent는 예외를 내지 않으므로
    닫기 실패(종료 중 취소 포함)는 종류만 남기고 삼킨다.
    """
    try:
        policy = asyncio.get_event_loop_policy()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            try:
                loop = policy.get_event_loop()
            except RuntimeError:
                loop = policy.new_event_loop()
                policy.set_event_loop(loop)
        if loop.is_closed():
            loop = policy.new_event_loop()
            policy.set_event_loop(loop)
        loop.run_until_complete(client.close())
    except (Exception, asyncio.CancelledError) as exc:
        logger.warning("LLM 클라이언트를 닫지 못했다(%s)", type(exc).__name__)


def run_task(
    task: AgentTask,
    *,
    model: Model,
    model_name: str,
    log_sink: LogSink,
    config: dict[str, Any],
    registry: ToolRegistry | None = None,
    sleep: Sleep = asyncio.sleep,
    run_id: str | None = None,
    secrets: tuple[str, ...] = (),
) -> AgentResult:
    """run_agent의 본체. 테스트는 가짜 모델과 메모리 기록기, 기다리지 않는 sleep을 넣는다.

    도구는 registry(기본: 운영 레지스트리)에서 stage의 허용 목록([tools.allowed])에 있는 것만
    붙는다. 테스트의 가짜 도구도 ToolSpec으로 만들어 ToolRegistry에 넣고 여기로 넘긴다.
    run_id를 받으면 그 값을 쓴다(run_agent가 시작 전 실패의 줄과 같은 값을 쓰려고 넘긴다).
    """
    set_tracing_disabled(True)  # 환경변수에 맡기지 않는다(docs/security.md)
    run_id = run_id or new_id("run")
    started = time.perf_counter()
    try:
        redact = build_redactor(
            config, extra=secrets
        )  # 모델 입력 필터와 Agent Log 쓰기가 같은 함수를 쓴다(D-048)
    except Exception as exc:  # 가림을 준비하지 못하면 모델에 아무것도 보내지 않는다
        detail = "비밀 값 가림을 준비하지 못했다"
        return _before_start(
            task, run_id, log_sink, {}, "provider_error", detail, model_name, cause=_cause(exc)
        )
    try:
        writer = _writer(log_sink, config, redact)
    except Exception as exc:  # [agent]의 Agent Log 시간 제한이 틀렸다
        detail = "Agent Log 설정이 잘못됐다"
        return _before_start(
            task, run_id, log_sink, {}, "provider_error", detail, model_name, cause=_cause(exc)
        )
    try:
        max_turns = int(config["agent"][task.stage]["max_turns"])
        instructions = compose_instructions(task, max_turns=max_turns)
    except Exception as exc:  # 설정·프롬프트 파일 문제. 예외는 밖으로 내지 않는다
        detail = f"프롬프트를 만들지 못했다({type(exc).__name__})"
        return _before_start(
            task, run_id, log_sink, config, "provider_error", detail, model_name, cause=_cause(exc)
        )
    recorder = LogRecorder(
        run_id=run_id,
        stage=task.stage,
        subject_type=task.subject_type,
        subject_id=task.subject_id,
        model_name=model_name or "unknown",
        task=task.task,
        attempt=task.attempt,
        prompt_version=hashlib.sha256(instructions.encode("utf-8")).hexdigest(),
        writer=writer,
    )
    try:
        tools = (registry or default_registry()).session(
            stage=task.stage,
            task=task.task,  # 태스크별 허용 목록(#382, D-086)
            config=config,
            recorder=recorder,
            services=tool_services.snapshot(),  # 실행기가 시작할 때 만든 공유 객체(#313)
        )
    except ToolConfigError as exc:
        detail = "도구 설정 오류(허용 목록이나 도구 결과 한도)"
        return _stop_before_start(recorder, run_id, "provider_error", detail, _cause(exc))

    output: Any = None
    cited: list[str] = []
    cited_refs: dict[str, tuple[str, str]] = {}
    failure: str | None = None
    detail: str | None = None
    validation: str | None = None
    cause: dict[str, Any] | None = None
    try:
        output, cited, cited_refs = _execute(
            task, model, instructions, recorder, config, tools, sleep, redact
        )
        validation = "ok"
    except _Stop as stop:
        failure, detail, validation = stop.failure, stop.detail, stop.validation
        cause = stop.cause
    except asyncio.CancelledError:
        failure, detail = "cancelled", "실행이 중단됐다"
    except Exception as exc:  # 어떤 실패도 밖으로 내지 않는다. 메시지는 감춘다
        failure, detail = "provider_error", f"예상하지 못한 오류({type(exc).__name__})"
        cause = _cause(exc)

    failure, detail = _seal(recorder, run_id, failure, detail, validation, cause)

    ok = failure is None
    return AgentResult(
        ok=ok,
        output=output if ok else None,
        failure=failure,  # type: ignore[arg-type]
        detail=detail,
        run_id=run_id,
        usage=_usage(recorder.rows, started),
        cited_evidence_ids=cited if ok else [],
        cited_siem_refs=cited_refs if ok else {},
    )


def _postgres_sink(database_url: str, config: dict[str, Any]) -> PostgresLogSink:
    try:
        connect, statement = log_timeouts(config)
    except ValueError:  # run_task가 같은 설정 오류를 실패로 알린다
        return PostgresLogSink(database_url)
    return PostgresLogSink(
        database_url, connect_timeout_seconds=connect, statement_timeout_ms=statement
    )


def _writer(
    sink: LogSink, config: dict[str, Any], redact: Callable[[Any], Any] | None = None
) -> RowWriter:
    """줄을 쓰기 직전에 가리고 계약을 검사하는 쓰기 도구. 마감은 연결 + 문장 시간 제한이다."""
    connect, statement = log_timeouts(config)
    redact = redact or build_redactor(config)

    def prepare(row: dict[str, Any]) -> dict[str, Any]:
        out = escape_unstorable(_redacted(row, redact))
        validate_contract("agent_log", out)
        return out

    return RowWriter(sink, prepare, connect + statement / 1000)


def _seal(
    recorder: LogRecorder,
    run_id: str,
    failure: str | None,
    detail: str | None,
    validation: str | None,
    cause: dict[str, Any] | None = None,
) -> tuple[str | None, str | None]:
    """실행을 닫고 안 쓴 줄을 마저 쓴다. 쓰지 못하면 log_error로 바꾼다."""
    recorder.finalize(failure, validation, cause)
    try:
        recorder.flush()
    except Exception as exc:
        # 앞의 실패를 덮을 때는 그 종류만 남긴다. DB 주소·비밀 값·예외 메시지는 넣지 않는다.
        logger.warning("Agent Log를 쓰지 못했다(run=%s, %s)", run_id, type(exc).__name__)
        prior = f"; prior={failure}" if failure is not None else ""
        return "log_error", f"Agent Log를 쓰지 못했다({type(exc).__name__}){prior}"
    return failure, detail


def _before_start(
    task: AgentTask,
    run_id: str,
    sink: LogSink,
    config: dict[str, Any],
    failure: str,
    detail: str,
    model_name: str | None = None,
    cause: dict[str, Any] | None = None,
) -> AgentResult:
    """프롬프트를 만들기 전에 끝난 실행의 sent=false 줄을 남기고 결과를 돌려준다."""
    try:
        writer = _writer(sink, config)
    except Exception:
        writer = _writer(sink, {})  # 시간 제한 설정이 틀렸으면 코드 기본값으로 쓴다
    recorder = LogRecorder(
        run_id=run_id,
        stage=task.stage,
        subject_type=task.subject_type,
        subject_id=task.subject_id,
        model_name=model_name or "unknown",
        task=task.task,
        attempt=task.attempt,
        prompt_version=None,
        writer=writer,
    )
    return _stop_before_start(recorder, run_id, failure, detail, cause)


def _stop_before_start(
    recorder: LogRecorder,
    run_id: str,
    failure: str,
    detail: str,
    cause: dict[str, Any] | None = None,
) -> AgentResult:
    recorder.add_unsent(failure)["details"].update(cause or {})
    sealed_failure, sealed_detail = _seal(recorder, run_id, failure, detail, None)
    return AgentResult(
        ok=False,
        output=None,
        failure=sealed_failure,  # type: ignore[arg-type]
        detail=sealed_detail,
        run_id=run_id,  # type: ignore[arg-type]
    )


class _NoRecorder:
    """first_call_size가 도구 묶음을 만들 때 넘기는 빈 기록기. 도구를 안 부르므로 쓰이지 않는다."""

    def tool_log_id(self, tool_call_id: str) -> str | None:
        return None

    def report_tool(
        self,
        tool_call_id: str,
        output: Any,
        failure: str | None,
        blocked: bool,
        reason: str | None = None,
    ) -> None:
        return None


def _tool_chars(task: AgentTask, config: dict[str, Any]) -> int:
    """task의 첫 호출에 붙는 도구 정의 글자 수. run_task와 같은 session 경로로 고른다(#472).

    설정이 틀려 session이 ToolConfigError를 내면 0이다. 그 오류는 run이 provider_error로 끝낸다.
    session은 설정과 환경변수만 읽는다(네트워크·DB 접근 없음). 운영 레지스트리(default_registry)만
    쓴다. run_task에 주입한 registry는 알 수 없다.
    """
    try:
        session = default_registry().session(
            stage=task.stage,
            task=task.task,
            config=config,
            recorder=_NoRecorder(),
            services=tool_services.snapshot(),
        )
    except ToolConfigError:
        return 0
    return tool_definition_chars(session.function_tools())


_CLOSING_NOTICE = "마지막 턴이다. 도구 호출을 끝내고 지금까지 확인한 근거로 최종 JSON을 작성한다."


@dataclass
class _TurnContext:
    limit: int
    has_tools: bool
    completed: int = 0
    turn_input: Any = None
    turn_closing: bool = False
    closing_requested: bool = False

    @property
    def closing(self) -> bool:
        return self.has_tools and self.completed >= self.limit - 1


class _TurnHooks(AgentHooks[Any]):
    async def on_llm_end(self, context: Any, agent: Any, response: Any) -> None:
        context.context.completed += 1


def _tool_enabled(context: Any, agent: Any) -> bool:
    state = context.context
    # SDK가 응답 뒤 도구 실행 전에도 활성 여부를 다시 묻는다. 같은 턴은 같은 결정을 쓴다.
    if state.turn_input is not context.turn_input:
        state.turn_input = context.turn_input
        state.turn_closing = state.closing
    return not state.turn_closing


def first_call_size(task: AgentTask, config: dict[str, Any] | None = None) -> tuple[int, int]:
    """(첫 모델 호출의 입력 글자 수, 그 단계의 max_input_chars). 호출하지 않고 잰다(#382).

    run_task가 보내기 직전에 검사하는 것과 같은 길이다: system 지시 + 구분자로 감싸고 모델 입력
    필터(`screen_input`)를 거친 입력 항목 + 도구 정의(#472). 입력에 더할 값이 예산에 들어가는지
    미리 맞출 때 쓴다. 도구는 운영 레지스트리 기준이다(run_task에 주입한 registry는 모른다).
    """
    config = load_config() if config is None else config
    stage = config["agent"][task.stage]
    max_turns = int(stage["max_turns"])
    redact = build_redactor(config)
    instructions = compose_instructions(task, max_turns=max_turns)
    item = _screen_item({"role": "user", "content": wrap_data(task.data)}, redact)
    tool_chars = _tool_chars(task, config)
    items = [item]
    if _TurnContext(limit=max_turns, has_tools=bool(tool_chars)).closing:
        items.append(_screen_item({"role": "user", "content": _CLOSING_NOTICE}, redact))
        tool_chars = 0
    size = input_chars(instructions, items, tool_chars)
    return size, int(stage["max_input_chars"])


def wrap_data(data: Any) -> str:
    """입력 데이터를 구분자로 감싸고 D-049 치환·괄호 이스케이프로 본문을 안전하게 한다."""
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True)
    payload = escape_unstorable_text(payload)
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<data>\n{payload}\n</data>"


def _execute(
    task: AgentTask,
    model: Model,
    instructions: str,
    recorder: LogRecorder,
    config: dict[str, Any],
    tools: ToolSession,
    sleep: Sleep,
    redact: Callable[[Any], Any],
) -> tuple[Any, list[str], dict[str, tuple[str, str]]]:
    stage = config["agent"][task.stage]
    max_turns = int(stage["max_turns"])
    max_input_chars = int(stage["max_input_chars"])
    function_tools = list(tools.function_tools())
    tool_chars = tool_definition_chars(function_tools)  # 일반 턴의 도구 정의 크기(#472)
    for function_tool in function_tools:
        function_tool.is_enabled = _tool_enabled
    agent = Agent(
        hooks=_TurnHooks(),
        name=f"soc-{task.stage}",
        instructions=instructions,
        model=RetryingModel(
            model,
            retries=int(config["llm"]["rate_limit_retries"]),
            sleep=sleep,
            on_retry=recorder.note_retry,
        ),
        tools=function_tools,
        # retry는 켜지 않는다(None). 재시도는 RetryingModel 하나만 한다.
        model_settings=ModelSettings(
            parallel_tool_calls=False,
            reasoning=Reasoning(effort=stage["reasoning_effort"]),
        ),
    )

    def screen_input(data: CallModelData[Any]) -> ModelInputData:
        """모델에게 보내기 직전 입력을 가리고 D-049 치환 뒤 예산을 검사한다(D-048).

        항목마다 따로 가려서 같은 입력 이력은 같은 결과가 된다(D-036 input_from 접두 비교).
        SDK가 이 결과를 on_llm_start에 넘기므로 Agent Log의 model 줄은 보낸 입력과 같다.
        가리지 못하면 원문을 보내지 않는다. 예산에는 도구 정의 글자 수도 들어간다(#472).
        """
        try:
            input_items = list(data.model_data.input)
            if data.context.turn_closing:
                data.context.closing_requested = True
                input_items.append({"role": "user", "content": _CLOSING_NOTICE})
            items = [_screen_item(item, redact) for item in input_items]
        except Exception as exc:
            detail = "입력 가림에 실패해 보내지 않았다"
            raise _Stop("provider_error", detail, cause=_cause(exc)) from None
        chars = input_chars(
            data.model_data.instructions, items, 0 if data.context.turn_closing else tool_chars
        )
        if chars > max_input_chars:
            recorder.add_budget_exceeded(chars, max_input_chars)
            raise _Stop("budget_exceeded", "입력 예산(max_input_chars)을 넘어 보내지 않았다")
        return ModelInputData(input=items, instructions=data.model_data.instructions)

    run_config = RunConfig(tracing_disabled=True, call_model_input_filter=screen_input)

    def run(items: list[Any], turns: int) -> Any:
        context = _TurnContext(limit=turns, has_tools=bool(function_tools))
        try:
            return Runner.run_sync(
                agent,
                items,
                max_turns=turns,
                hooks=recorder,
                run_config=run_config,
                context=context,
            )
        except MaxTurnsExceeded:
            raise _Stop("budget_exceeded", "max_turns를 넘었다") from None
        except openai.RateLimitError:
            raise _Stop("rate_limited", "LLM 호출 한도를 넘었다(429)") from None
        except openai.OpenAIError as exc:
            detail = f"LLM 호출 실패({type(exc).__name__})"
            raise _Stop("provider_error", detail, cause=_cause(exc)) from None
        except ModelBehaviorError:
            if context.closing_requested:
                raise _Stop(
                    "budget_exceeded", "max_turns 마지막 턴에서 유효한 응답을 받지 못했다"
                ) from None
            raise _Stop("format_error", "모델이 허용되지 않은 형식으로 답했다") from None

    # 재요청은 종류별 1회(형식 1회 + 근거 1회)다. 실행마다 쓴 턴을 누적해 max_turns를 넘지 않는다.
    result = run([{"role": "user", "content": wrap_data(task.data)}], max_turns)
    used = len(result.raw_responses)
    format_retried = evidence_retried = False
    while True:
        output, violation = _check_output(task, result.final_output)
        if violation is not None:
            if format_retried:
                raise _Stop("format_error", f"재요청 뒤에도 계약 위반: {violation}", "format_error")
            format_retried = True
            kind, message = "format_error", f"형식 오류: {violation}"
        else:
            cited, cited_refs, message = _check_evidence(task, output, tools)
            if message is None:
                return output, cited, cited_refs
            if evidence_retried:
                raise _Stop(
                    "evidence_id_error", "재요청 뒤에도 근거 위반이 남았다", "evidence_id_error"
                )
            evidence_retried = True
            kind = "evidence_id_error"
        remaining = max_turns - used
        if remaining <= 0:
            what = "형식 오류" if kind == "format_error" else "근거 오류"
            raise _Stop("budget_exceeded", f"{what} 재요청에 남은 턴이 없다", kind)
        result = run(result.to_input_list() + [{"role": "user", "content": message}], remaining)
        used += len(result.raw_responses)


_FIELD_KEY = re.compile(r"^[a-z][a-z0-9_]*$")
_MAX_PATHS = 10
_EVIDENCE_RETRY = (
    "근거 오류(evidence_ids): 근거 장부에 없는 ID가 있다. "
    "입력과 도구 결과에 나온 alt_·evt_·agl_ ID만 정확히 복사해 다시 답하라."
)
_SIEM_RETRY = (
    "근거 오류(siem_refs): 도구 결과에 없는 siem_ref가 있다. "
    "도구 결과에 보인 siem_ref 값을 앞뒤 공백 없이 그대로 복사해 다시 답하라."
)


def _check_evidence(
    task: AgentTask, output: Any, tools: ToolSession
) -> tuple[list[str], dict[str, tuple[str, str]], str | None]:
    """(인용한 근거 ID, 인용한 siem_ref -> (_index, _id), 재요청 메시지).

    재요청 메시지는 위반이 없으면 None이다. 장부 검사와 siem_ref 검사를 둘 다 해서 위반을 한
    메시지에 합친다. 장부(`tools.evidence_ids`, `tools.siem_refs`)는 재요청 중 도구 호출로 늘 수
    있어서 검사할 때마다 그 시점 값으로 만든다. 추출 함수가 예외를 내면 재요청하지 않고 멈춘다.
    """
    # 장부: 입력의 근거 ID + 성공한 도구 호출의 agl_ + 모델에게 보인 레코드의 id(#211).
    # 오류·차단된 호출의 agl_과 결과 본문 속 ID 모양 문자열은 들어가지 않는다.
    ledger = set(task.allowed_evidence_ids) | tools.evidence_ids
    try:
        cited = list(dict.fromkeys(task.cited_ids(output)))
    except Exception:
        raise _Stop(
            "evidence_id_error", "출력에서 근거 ID를 꺼내지 못했다", "evidence_id_error"
        ) from None
    parts: list[str] = []
    if any(not isinstance(i, str) or i not in ledger for i in cited):
        parts.append(
            _with_paths(
                _EVIDENCE_RETRY,
                _bad_item_paths(
                    output, "evidence_ids", lambda item: isinstance(item, str) and item in ledger
                ),
            )
        )
    refs = _cited_refs(task, output, tools)
    if refs is None:
        known = tools.siem_refs
        parts.append(
            _with_paths(
                _SIEM_RETRY,
                _bad_item_paths(
                    output, "siem_refs", lambda item: isinstance(item, str) and item in known
                ),
            )
        )
        return cited, {}, "\n".join(parts)
    return cited, refs, "\n".join(parts) if parts else None


def _cited_refs(
    task: AgentTask, output: Any, tools: ToolSession
) -> dict[str, tuple[str, str]] | None:
    """인용한 SIEM 문서의 저장 키 -> (_index, _id)(#382). 장부에 없는 ref가 있으면 None.

    siem_ref는 밖에서 온 문자열이고 그 값이 ELK 요청 경로를 만든다(`docs/security.md` "밖에서 온
    문자열"). 그래서 이 run의 성공한 도구 결과에서 모델에게 실제로 보인 ref만 받고, 그 밖의 값을
    인용하면 근거 ID와 같은 위반으로 본다. 쌍은 저장 키로 되돌릴 수 없어 도구 세션이 모아 둔
    것을 쓴다(`soc.ids.siem_ref_key`). 값을 보정하지 않고 정확히 일치해야 한다.
    """
    if task.cited_refs is None:
        return {}
    try:
        refs = list(dict.fromkeys(task.cited_refs(output)))
    except Exception:
        raise _Stop(
            "evidence_id_error", "출력에서 siem_ref를 꺼내지 못했다", "evidence_id_error"
        ) from None
    if any(not isinstance(ref, str) or ref not in tools.siem_refs for ref in refs):
        return None
    return {ref: tools.siem_refs[ref] for ref in refs}


def _with_paths(sentence: str, paths: list[str]) -> str:
    """고정 문장 뒤에 위반 위치를 붙인다. 형식: ` 위치: a[0], b.c[2] 외 N건`. 경로 없으면 문장만."""
    if not paths:
        return sentence
    shown = ", ".join(paths[:_MAX_PATHS])
    more = len(paths) - _MAX_PATHS
    return f"{sentence} 위치: {shown}" + (f" 외 {more}건" if more > 0 else "")


def _bad_item_paths(output: Any, key: str, is_ok: Callable[[Any], bool]) -> list[str]:
    """출력에서 `key` 목록의 항목 중 is_ok가 거부한 것의 경로(예: `timeline[2].evidence_ids[0]`).

    위반 판정은 태스크가 하고 이 함수는 재요청 메시지의 위치에만 쓴다. 값은 경로에 넣지 않는다.
    계약 필드 이름 모양(`^[a-z][a-z0-9_]*$`)의 키와 정수 인덱스만 따라 내려간다. 그 밖의 키는
    모델이 정한 동적 키일 수 있어 통째로 건너뛴다. 탐색이 실패하면 빈 목록이다.
    """
    found: list[str] = []

    def walk(node: Any, prefix: str) -> None:
        if isinstance(node, dict):
            for name, value in node.items():
                if not isinstance(name, str) or not _FIELD_KEY.match(name):
                    continue
                path = f"{prefix}.{name}" if prefix else name
                if name == key and isinstance(value, list):
                    found.extend(f"{path}[{i}]" for i, item in enumerate(value) if not is_ok(item))
                elif isinstance(value, dict | list):
                    walk(value, path)
        elif isinstance(node, list):
            for i, item in enumerate(node):
                if isinstance(item, dict | list):
                    walk(item, f"{prefix}[{i}]")

    try:
        walk(output, "")
    except Exception:  # 경로는 안내일 뿐이다. 깊이 초과 같은 실패는 경로 없이 보낸다
        return []
    return found


def _check_output(task: AgentTask, final_output: Any) -> tuple[Any, str | None]:
    """(출력, 위반 설명). 위반 설명에는 경로와 규칙만 담고 값은 담지 않는다."""
    if not isinstance(final_output, str):
        return None, "(root): json"
    try:
        data = json.loads(final_output)
    except ValueError:
        return None, "(root): json"
    if isinstance(data, dict) and has_top_level_field(task.output_contract, "decided_at"):
        data["decided_at"] = time.time_ns() // 1_000_000  # 모델이 낸 시각은 쓰지 않는다
    try:
        validate_contract(task.output_contract, data)
    except ContractError as exc:
        return None, ", ".join(f"{v.path}: {v.rule}" for v in exc.violations)
    return data, None


def _as_json(item: Any) -> Any:
    """입력 항목이 SDK 객체(pydantic)면 JSON 값으로 바꾼다. dict는 그대로다."""
    return item if isinstance(item, dict) else jsonable(item)


# 입력 항목의 구조 필드. call_id가 환경변수 값과 우연히 같아도 도구 호출·결과의 짝이 깨지면 안 된다
_STRUCTURAL_KEYS = ("type", "role", "call_id", "id", "name", "status")


def _screen_item(item: Any, redact: Callable[[Any], Any]) -> Any:
    """구조 필드에는 비밀 가림을 건너뛰고, 나머지는 가린 뒤 값 문자열을 D-049 치환한다."""
    item = _as_json(item)
    if not isinstance(item, dict):
        return escape_unstorable_values(redact(item))
    body = escape_unstorable_values(
        redact({k: v for k, v in item.items() if k not in _STRUCTURAL_KEYS})
    )
    return {
        k: escape_unstorable_values(item[k]) if k in _STRUCTURAL_KEYS else body[k] for k in item
    }


def _redacted(row: dict[str, Any], redact: Any) -> dict[str, Any]:
    out = dict(row)
    for key in ("input", "output", "details"):
        out[key] = redact(row[key])
    return out


def _usage(rows: list[dict[str, Any]], started: float) -> dict[str, int]:
    # sent=false 줄(예산 초과, 시작 전 실패, 종료 줄)은 모델에 보낸 호출이 아니다
    models = [r for r in rows if r["kind"] == "model" and r["details"].get("sent") is not False]
    return {
        "turns": len(models),
        "tool_calls": sum(1 for r in rows if r["kind"] == "tool"),
        "tool_errors": sum(1 for r in rows if r["kind"] == "tool" and r["outcome"] == "error"),
        "tokens_in": sum(r["tokens_in"] or 0 for r in models),
        "tokens_out": sum(r["tokens_out"] or 0 for r in models),
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }


def _failed(failure: str, detail: str, run_id: str) -> AgentResult:
    return AgentResult(
        ok=False,
        output=None,
        failure=failure,
        detail=detail,
        run_id=run_id,  # type: ignore[arg-type]
    )
