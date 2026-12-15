"""도구 레지스트리(도구 구현 방식, D-023, #211).

파이썬 함수 도구를 ToolSpec으로 모으고, 실행마다 stage의 허용 목록에 있는 것만 Agents SDK 함수 도구
(FunctionTool)로 감싸 붙인다. 도구 한 번 호출의 순서:

1. SDK가 on_tool_start를 부르고, 기록기(LogRecorder)가 tool_call_id별로 Agent Log 줄(agl_)을 연다.
2. invoke가 같은 tool_call_id로 그 agl_을 받는다. 레지스트리는 ID를 만들지 않는다.
3. 허용 확인(방어선) → 연속 실패 차단 확인 → 인자 검사 → 실행.
4. 결과 자르기 → call_id 붙이기 → 구분자로 감싸기 → 장부에 넣기.
5. 모델에게 보인 결과와 성공·실패를 기록기에 넘긴다(Agent Log output. records는 본문, #278).

도구 결과는 밖에서 온 문자열이다(docs/security.md). 예외 메시지·SQL·DB 주소는 모델에 보내지 않는다.
"""

import asyncio
import inspect
import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from agents import FunctionTool

from soc.unstorable import (
    escape_unstorable_preserving_collisions,
    escape_unstorable_text,
    escape_unstorable_values,
)

# 취소로 버려진 도구 스레드 경고는 운영자가 보는 실행기 로그 한 곳에 모은다(#280)
logger = logging.getLogger("soc.agent.executor")

ResultKind = Literal["records", "text", "aggregate"]
ArgType = Literal["string", "integer", "number"]
ErrorCode = Literal["not_allowed", "invalid_argument", "unavailable", "timeout", "failed"]

ERROR_CODES: tuple[str, ...] = (
    "not_allowed",
    "invalid_argument",
    "unavailable",
    "timeout",
    "failed",
)
RESULT_OPEN = "<tool_result>"
RESULT_CLOSE = "</tool_result>"
# 같은 도구가 이만큼 연속으로 실패하면 남은 턴에서는 실행하지 않는다
MAX_CONSECUTIVE_FAILURES = 2
# 자른 문자열 끝에 붙이는 표시
CUT_MARK = "…"
# 레코드 하나를 줄일 때 이보다 짧은 문자열은 줄이지 않는다
_MIN_SHORTEN = 16
# 모델 문구에 넣을 수 있는 사유 코드의 모양(#472)
_REASON_CODE = re.compile(r"[a-z][a-z0-9_]{0,39}")


class ToolError(Exception):
    """핸들러가 오류 코드로 실패를 알린다. 메시지는 모델과 detail에 보내지 않는다.

    reason은 짧은 사유 이름이다(예: auth, #212). Agent Log tool 줄의 details.reason에 남긴다.
    arg는 사유의 원인인 인자 이름이다. 도구에 정의된 이름만 쓴다(모델이 보낸 문자열은 안 된다).
    `invalid_argument`일 때만 reason과 arg가 모델 문구에 들어간다(#472). 다른 코드의 모델 문구는
    reason과 상관없이 같다. 비밀 값이나 응답 본문을 넣지 않는다.
    """

    def __init__(self, code: ErrorCode, reason: str | None = None, arg: str | None = None) -> None:
        if code not in ERROR_CODES:
            raise ValueError("알 수 없는 도구 오류 코드")
        if reason is not None and (not isinstance(reason, str) or not reason):
            raise ValueError("reason은 빈 값이 아닌 문자열이다")
        if arg is not None and (not isinstance(arg, str) or not arg):
            raise ValueError("arg는 빈 값이 아닌 문자열이다")
        super().__init__(code)
        self.code = code
        self.reason = reason
        self.arg = arg


class ToolConfigError(Exception):
    """레지스트리나 허용 목록 설정이 잘못됐다(이름 중복, 등록되지 않은 이름 등)."""


ToolConfigCode = Literal["unknown_tool", "tool_limits", "tool_config"]


@dataclass(frozen=True)
class ToolConfigFailure:
    """기동 검사(check_allowed)가 찾은 첫 설정 오류(#411). 설정 값과 예외 메시지는 담지 않는다.

    code
    - unknown_tool: 허용 목록에 등록되지 않은 이름이 있다. 그 이름은 사람이 설정에 쓴 값이라
      담지 않는다
    - tool_limits: [agent.<단계>] max_tool_result_chars, [llm] strict_mode, [tools] max_limit·
      default_limit 중 하나가 없거나 틀렸다
    - tool_config: tool(레지스트리의 도구 이름)의 check_config나 configure가 실패했다
    """

    code: ToolConfigCode
    tool: str | None = None


class _Invalid(ToolConfigError):
    """session과 check_allowed가 함께 쓰는 검사의 실패. 밖에서는 ToolConfigError로 보인다."""

    def __init__(self, message: str, code: ToolConfigCode, tool: str | None = None) -> None:
        super().__init__(message)
        self.failure = ToolConfigFailure(code, tool)


@dataclass(frozen=True)
class Arg:
    """도구 인자 하나의 모양. 정의에 없는 인자나 범위 밖 값은 invalid_argument다."""

    name: str
    type: ArgType
    required: bool = False
    enum: tuple[str, ...] | None = None
    minimum: float | None = None  # integer·number 인자의 범위(양 끝 포함)
    maximum: float | None = None
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None  # 문자열 전체가 맞아야 한다(fullmatch)
    description: str = ""


@dataclass(frozen=True)
class CallContext:
    """핸들러가 받는 호출 정보."""

    call_id: str  # 이 호출의 agl_(Agent Log tool 줄 id)
    tools_config: Mapping[str, Any]  # 설정의 [tools]
    max_result_chars: int
    fits: Callable[[dict[str, Any]], bool]  # aggregate 결과가 한도 안인지(call_id 포함해 셈)
    # 실행기가 시작 때 한 번 만든 공유 객체(예: 임베더). 핸들러는 전역 대신 여기서 꺼낸다
    services: Mapping[str, Any] = field(default_factory=dict)
    # 이 호출이 모델에게 보인 SIEM 문서: 저장 키 -> (_index, _id)(#382). 핸들러가 채우고
    # 레지스트리가 호출이 성공했을 때만 세션 맵에 합친다. 실패한 호출의 값은 버린다.
    siem_docs: dict[str, tuple[str, str]] = field(default_factory=dict)


# 핸들러는 결과를 돌려주거나, 결과를 내는 awaitable(async def)을 돌려준다(#213)
Handler = Callable[[dict[str, Any], CallContext], Any]
Check = Callable[[dict[str, Any], Mapping[str, Any]], None]
CheckConfig = Callable[[Mapping[str, Any]], None]
Configure = Callable[[Mapping[str, Any]], "ToolSpec | None"]


@dataclass(frozen=True)
class ToolSpec:
    """도구 하나.

    result_kind
    - records: 핸들러가 레코드(dict) 목록을 돌려준다. id_fields 값이 장부에 들어간다.
      id_fields의 칸은 점으로 이은 경로(`details.id`)일 수 있고 줄이기에서도 지켜진다(D-066).
      뒤 레코드부터 빼서 한도에 맞춘다.
    - text: 핸들러가 문자열을 돌려준다. 글자 수로 자른다.
    - aggregate: 핸들러가 집계 객체(dict)를 돌려준다. 한도는 핸들러가 ctx.fits로 맞춘다.
      장부에는 call_id만 들어간다.
    limit_argument: 이름을 주면 그 정수 인자(기본 [tools] default_limit, 1~max_limit)를 더한다.
    check: 인자 사이의 조건을 실행 전에 검사한다. 맞지 않으면 ToolError("invalid_argument").
    check_config: 설정의 [tools]를 실행 시작 전에 검사한다(#212). 허용 목록에 있는 도구만 부르고,
      틀리면 ToolConfigError를 낸다. 실행은 provider_error("도구 설정 오류")로 끝난다.
    configure: 설정의 [tools]로 이 실행에서 쓸 ToolSpec을 만든다(#213). check_config 다음에 부른다.
      설정 값(예: 호스트 이름)을 인자 enum·설명에 넣을 때 쓴다. 이름은 바꿀 수 없다.
      None을 돌려주면 허용 목록에 있어도 이 실행에서는 등록하지 않는다(모델에게 보이지 않음).
    requires_service: 이름을 주면 session(services=…)에 그 이름의 객체가 있을 때만 등록한다(#313).
    handler가 awaitable을 돌려주면 레지스트리가 await한다(#213). `async def`가 아닌 핸들러는
    호출마다 전용 데몬 스레드에서 돈다(D-055). 핸들러는 ctx와 자기 인자만 쓴다.
    """

    name: str
    description: str
    handler: Handler
    bundle: str
    result_kind: ResultKind
    id_fields: tuple[str, ...] = ()
    limit_argument: str | None = None
    args: tuple[Arg, ...] = ()
    check: Check | None = None
    check_config: CheckConfig | None = None
    configure: Configure | None = None
    requires_service: str | None = None


class ToolRecorder(Protocol):
    """레지스트리가 쓰는 기록기 쪽 함수(LogRecorder가 구현한다)."""

    def tool_log_id(self, tool_call_id: str) -> str | None: ...

    def report_tool(
        self,
        tool_call_id: str,
        output: Any,
        failure: str | None,
        blocked: bool,
        reason: str | None = None,
    ) -> None: ...


class ToolRegistry:
    """ToolSpec을 이름으로 모은다. 실행마다 session()으로 허용 목록만 묶는다."""

    def __init__(self, specs: Iterable[ToolSpec] = ()) -> None:
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs:
            self.add(spec)

    def add(self, spec: ToolSpec) -> None:
        if spec.name in self._specs:
            raise ToolConfigError(f"같은 이름의 도구가 있다: {spec.name}")
        names = [a.name for a in spec.args] + ([spec.limit_argument] if spec.limit_argument else [])
        if len(names) != len(set(names)):
            raise ToolConfigError(f"인자 이름이 겹친다: {spec.name}")
        self._specs[spec.name] = spec

    def names(self) -> list[str]:
        return list(self._specs)

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def session(
        self,
        *,
        stage: str,
        config: Mapping[str, Any],
        recorder: ToolRecorder,
        services: Mapping[str, Any] | None = None,
        task: str | None = None,
    ) -> "ToolSession":
        """허용 목록으로 실행 하나의 도구 묶음을 만든다. 설정이 잘못되면 ToolConfigError.

        목록은 task의 키를 먼저 보고, 그 키가 없으면 stage의 키를 본다(#382, D-086). 배포 설정은
        태스크 이름만 키로 두므로(`soc.agent.types.TASK_NAMES`) 등록되지 않은 태스크는 도구가
        하나도 붙지 않는다. 단계 키만 둔 설정은 그대로 동작한다.

        결과 길이 한도와 strict_mode는 태스크가 아니라 stage의 값을 쓴다.
        """
        tools = config.get("tools", {})
        allowed = allowed_names(tools.get("allowed", {}), stage=stage, task=task)
        self._known(allowed)
        max_chars, strict = _limits(config, stage)
        services = dict(services or {})
        # 필요한 공유 객체가 없는 도구는 이 실행에서 모델에게 보이지 않는다(설정 검사도 하지 않는다)
        specs = [
            self._specs[name]
            for name in dict.fromkeys(allowed)
            if self._specs[name].requires_service in (None, *services)
        ]
        for spec in specs:
            _check(spec, tools)
        specs = [shaped for spec in specs if (shaped := _configured(spec, tools)) is not None]
        return ToolSession(
            specs=specs,
            tools_config=tools,
            max_chars=max_chars,
            strict=strict,
            recorder=recorder,
            services=services,
        )

    def check_allowed(
        self, config: Mapping[str, Any], *, stages: Iterable[str]
    ) -> ToolConfigFailure | None:
        """기동할 때 session과 같은 검사를 한 번 한다(#411). 찾은 첫 오류, 없으면 None.

        stages의 태스크(`soc.agent.types.TASK_NAMES`)마다 session과 같은 규칙(D-086)으로
        목록을 고른다. session과 달리 공유 객체가 없는 도구도 본다. 나중에 공유 객체가 생기면 그
        도구가 run마다 실패하기 때문이다. 순서: 등록되지 않은 이름 → 단계마다 결과 한도·strict_mode
        → [tools] 건수 한도(limit 인자가 있는 도구가 있을 때) → 도구별 check_config → configure.
        쓰이지 않는 키(태스크 키 옆의 단계 키 등)는 보지 않는다.

        session()보다 엄격한 곳이 있다(#411 리뷰). 결과 한도는 1 이상, strict_mode는 불리언이어야
        하고, [tools] max_limit·default_limit은 정수로 읽혀 1 이상이고 default_limit ≤ max_limit
        이어야 한다(불리언은 받지 않는다). 이 값들은 session()은
        통과하지만 run 안에서 실패하거나 모든 도구 결과를 막는다.
        """
        stages = list(dict.fromkeys(stages))
        tools = config.get("tools", {})
        uses = used_tools(tools.get("allowed", {}), stages=stages)
        names = list(dict.fromkeys(name for _, allowed in uses for name in allowed))
        try:
            self._known(names)
            for stage in stages:  # session()은 도구가 없는 run에서도 한도를 읽는다
                _startup_limits(config, stage)
            specs = [self._specs[name] for name in names]
            if any(spec.limit_argument for spec in specs):
                _count_limits(tools)
            for spec in specs:
                _check(spec, tools)
            for spec in specs:
                _configured(spec, tools)
        except _Invalid as exc:
            return exc.failure
        return None

    def _known(self, names: Iterable[str]) -> None:
        if any(name not in self._specs for name in names):
            raise _Invalid("허용 목록에 등록되지 않은 도구 이름이 있다", "unknown_tool")


def allowed_names(table: Mapping[str, Any], *, stage: str, task: str | None) -> list[str]:
    """[tools.allowed]에서 한 run이 쓰는 목록. 태스크 키가 있으면 그것, 없으면 단계 키(D-086)."""
    key = task if task is not None and task in table else stage
    return list(table.get(key, []))


def used_tools(table: Mapping[str, Any], *, stages: Iterable[str]) -> list[tuple[str, list[str]]]:
    """stages의 태스크마다 (단계, 그 태스크의 목록). 태스크의 단계는 이름의 접두어다(l1_… → l1)."""
    from soc.agent.types import TASK_NAMES  # soc.agent가 soc.tools를 import하므로 부를 때 읽는다

    wanted = set(stages)
    out = []
    for task in TASK_NAMES:
        stage = task.split("_", 1)[0]
        if stage in wanted:
            out.append((stage, allowed_names(table, stage=stage, task=task)))
    return out


def _limits(config: Mapping[str, Any], stage: str) -> tuple[int, bool]:
    try:
        max_chars = int(config["agent"][stage]["max_tool_result_chars"])
        strict = bool(config["llm"]["strict_mode"])
    except (KeyError, TypeError, ValueError, OverflowError):  # OverflowError: TOML inf
        raise _Invalid("도구 결과 한도나 strict_mode 설정이 없다", "tool_limits") from None
    return max_chars, strict


def _startup_limits(config: Mapping[str, Any], stage: str) -> None:
    """기동 검사만 보는 값 조건(#411 리뷰). 0 이하 한도는 모든 도구 결과를 막고, 따옴표 친
    "false"는 bool()에서 True가 된다. session()은 이 조건을 보지 않는다(동작 불변)."""
    max_chars, _ = _limits(config, stage)
    raw = config["agent"][stage]["max_tool_result_chars"]
    if isinstance(raw, bool) or max_chars < 1 or not isinstance(config["llm"]["strict_mode"], bool):
        raise _Invalid("도구 결과 한도나 strict_mode 값이 틀렸다", "tool_limits")


def _count_limits(tools: Mapping[str, Any]) -> None:
    """[tools] max_limit·default_limit을 _all_args·_parse_arguments처럼 읽어 본다(#411 리뷰).
    run 안에서 도구 모양을 만들 때만 읽히는 값이라 session()은 검사하지 않는다. limit을 생략한
    호출은 default_limit을 max_limit 검사 없이 받으므로 default_limit ≤ max_limit이어야 한다."""
    values = []
    for key, default in (("max_limit", 100), ("default_limit", 20)):
        raw = tools.get(key, default)
        try:
            value = int(raw)
        except (TypeError, ValueError, OverflowError):
            raise _Invalid("[tools] 건수 한도가 틀렸다", "tool_limits") from None
        if isinstance(raw, bool) or value < 1:
            raise _Invalid("[tools] 건수 한도가 틀렸다", "tool_limits")
        values.append(value)
    max_limit, default_limit = values
    if default_limit > max_limit:
        raise _Invalid("[tools] default_limit이 max_limit보다 크다", "tool_limits")


def _check(spec: ToolSpec, tools: Mapping[str, Any]) -> None:
    if spec.check_config is None:
        return
    try:
        spec.check_config(tools)
    except ToolConfigError as exc:
        raise _Invalid(str(exc), "tool_config", spec.name) from None
    except Exception:  # 검사 코드의 예외도 설정 오류로 본다. 메시지는 남기지 않는다
        raise _Invalid("도구 설정을 검사하지 못했다", "tool_config", spec.name) from None


class ToolSession:
    """실행 하나의 도구 묶음. 연속 실패 수와 근거 장부(evidence_ids), SIEM 문서 맵을 가진다."""

    def __init__(
        self,
        *,
        specs: list[ToolSpec],
        tools_config: Mapping[str, Any],
        max_chars: int,
        strict: bool,
        recorder: ToolRecorder,
        services: Mapping[str, Any] | None = None,
    ) -> None:
        self._specs = {spec.name: spec for spec in specs}
        self._services: Mapping[str, Any] = services or {}
        self._tools_config = tools_config
        self._max_chars = max_chars
        self._strict = strict
        self._recorder = recorder
        self._failures: dict[str, int] = {}
        self.evidence_ids: set[str] = set()
        # 성공한 조회가 모델에게 보인 SIEM 문서: 저장 키 -> (_index, _id)(#382).
        # 저장 키는 _index/_id로 되돌릴 수 없어(soc.ids.siem_ref_key) 쌍을 따로 들고 있는다.
        # 모델이 적은 siem_ref를 이 키 집합과 대조하고, 워커가 값으로 원문을 가져온다.
        self.siem_refs: dict[str, tuple[str, str]] = {}

    def function_tools(self) -> list[FunctionTool]:
        """허용 목록의 도구만 SDK 함수 도구로 감싼다. 목록 밖 도구는 모델에게 보이지 않는다."""
        return [self._function_tool(spec) for spec in self._specs.values()]

    def _function_tool(self, spec: ToolSpec) -> FunctionTool:
        async def on_invoke(ctx: Any, arguments: str) -> str:
            return await self.invoke(spec.name, arguments, getattr(ctx, "tool_call_id", ""))

        return FunctionTool(
            name=spec.name,
            description=spec.description,
            params_json_schema=_json_schema(spec, self._tools_config),
            on_invoke_tool=on_invoke,
            strict_json_schema=self._strict,
        )

    async def invoke(self, name: str, arguments: str, tool_call_id: str) -> str:
        """레지스트리 함수. 모델에게 보낼 문자열을 돌려주고, 예외를 밖으로 내지 않는다."""
        spec = self._specs.get(name)
        if spec is None:
            # 허용 목록 밖에서 불렸다(방어선). SDK에는 등록하지 않으므로 보통은 오지 않는다.
            return self._fail(name, tool_call_id, "not_allowed")
        if self._failures.get(name, 0) >= MAX_CONSECUTIVE_FAILURES:
            return self._fail(name, tool_call_id, "not_allowed", blocked=True)
        call_id = self._recorder.tool_log_id(tool_call_id)
        if call_id is None:
            # 기록기에 이 호출의 줄이 없다(빈·중복 tool_call_id). call_id를 줄 수 없으므로 실패다.
            return self._fail(name, tool_call_id, "failed")
        try:
            args = _parse_arguments(spec, arguments, self._tools_config)
            if spec.check is not None:
                spec.check(args, self._tools_config)
        except ToolError as exc:
            return self._fail(name, tool_call_id, exc.code, reason=exc.reason, arg=exc.arg)
        ctx = CallContext(
            call_id=call_id,
            tools_config=self._tools_config,
            max_result_chars=self._max_chars,
            fits=lambda body: self._fits({"call_id": call_id, **body}),
            services=self._services,
        )
        try:
            raw = await _call_handler(spec, args, ctx)
            body, shown_ids = self._shape(spec, call_id, raw)
        except ToolError as exc:
            return self._fail(name, tool_call_id, exc.code, reason=exc.reason, arg=exc.arg)
        except Exception:  # 메시지에 SQL·주소가 들어 있을 수 있어 종류도 남기지 않는다
            return self._fail(name, tool_call_id, "failed")
        self._failures[name] = 0
        self.evidence_ids.add(call_id)
        self.evidence_ids.update(shown_ids)
        self.siem_refs.update(ctx.siem_docs)
        # Agent Log에는 모델에게 보인 결과를 남긴다. records는 본문(뺀 건수 포함, #278)이고,
        # aggregate는 핸들러가 이미 줄인 결과다.
        self._recorder.report_tool(
            tool_call_id, body if spec.result_kind == "records" else raw, None, False
        )
        return _wrap(_dump(body, escape_keys=spec.result_kind == "records"))

    def _fail(
        self,
        name: str,
        tool_call_id: str,
        code: str,
        *,
        blocked: bool = False,
        reason: str | None = None,
        arg: str | None = None,
    ) -> str:
        spec = self._specs.get(name)
        if code == "invalid_argument":
            # 모델 문구에는 정해진 모양의 사유 코드와 정의된 인자 이름만 넣는다(#472)
            if reason is not None and not _REASON_CODE.fullmatch(reason):
                reason = None
            defined = {a.name for a in _all_args(spec, self._tools_config)} if spec else set()
            if arg not in defined:
                arg = None
            text = tool_error_text(name, code, reason=reason, arg=arg)
        else:
            text = tool_error_text(name, code)
        # 인자 오류는 연속 실패로 세지 않는다. 카운터를 올리지도 되돌리지도 않는다(#472)
        if spec is not None and code != "invalid_argument":
            self._failures[name] = self._failures.get(name, 0) + 1
        self._recorder.report_tool(tool_call_id, text, code, blocked, reason)
        return text

    def _fits(self, body: dict[str, Any], *, escape_keys: bool = False) -> bool:
        return len(_dump(body, escape_keys=escape_keys)) <= self._max_chars

    def _shape(self, spec: ToolSpec, call_id: str, raw: Any) -> tuple[dict[str, Any], list[str]]:
        """(모델에게 보낼 본문, 장부에 넣을 레코드 ID)."""
        if spec.result_kind == "records":
            if not isinstance(raw, list) or not all(isinstance(r, dict) for r in raw):
                raise TypeError("records 도구는 dict 목록을 돌려준다")
            return self._shape_records(spec, call_id, raw)
        if spec.result_kind == "text":
            if not isinstance(raw, str):
                raise TypeError("text 도구는 문자열을 돌려준다")
            return self._shape_text(call_id, raw), []
        if not isinstance(raw, dict) or "call_id" in raw:
            raise TypeError("aggregate 도구는 call_id 없는 dict를 돌려준다")
        body = {"call_id": call_id, **raw}
        if not self._fits(body):
            raise ToolError("failed")  # 핸들러가 ctx.fits로 맞추지 못했다
        return body, []

    def _shape_records(
        self, spec: ToolSpec, call_id: str, records: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], list[str]]:
        total = len(records)
        shown = list(records)
        body: dict[str, Any] = {"call_id": call_id, "records": shown, "truncated": False}
        body["omitted"] = 0
        # JSON 중간은 자르지 않는다. 뒤 레코드부터 뺀다.
        while shown and not self._fits(body, escape_keys=True):
            shown.pop()
            body["truncated"] = True
            body["omitted"] = total - len(shown)
        if not shown and total:
            first, paths = shorten_record(
                records[0], spec.id_fields, self._fits_record(call_id, total)
            )
            if first is not None:
                shown.append(first)
                body["omitted"] = total - 1
                body["truncated_fields"] = paths
        ids = [i for r in shown for f in spec.id_fields if isinstance(i := _id_at(r, f), str)]
        return body, ids

    def _fits_record(self, call_id: str, total: int) -> Callable[[dict[str, Any], list[str]], bool]:
        def fits(record: dict[str, Any], paths: list[str]) -> bool:
            body = {
                "call_id": call_id,
                "records": [record],
                "truncated": True,
                "omitted": total - 1,
                "truncated_fields": paths,
            }
            return self._fits(body, escape_keys=True)

        return fits

    def _shape_text(self, call_id: str, text: str) -> dict[str, Any]:
        body: dict[str, Any] = {"call_id": call_id, "text": text, "truncated": False}
        if self._fits(body):
            return body
        body["truncated"] = True
        low, high = 0, len(text)
        # 본문이 한도에 맞는 가장 긴 앞부분을 찾는다(이스케이프로 글자 수가 늘 수 있다)
        while low < high:
            mid = (low + high + 1) // 2
            body["text"] = text[:mid] + CUT_MARK
            if self._fits(body):
                low = mid
            else:
                high = mid - 1
        body["text"] = text[:low] + CUT_MARK
        return body


async def _call_handler(spec: ToolSpec, args: dict[str, Any], ctx: CallContext) -> Any:
    """async def 핸들러는 루프에서 await하고, 나머지는 전용 데몬 스레드에서 부른다(D-055)."""
    if inspect.iscoroutinefunction(spec.handler):
        return await spec.handler(args, ctx)
    raw = await _in_daemon_thread(spec.name, lambda: spec.handler(args, ctx))
    return await raw if inspect.isawaitable(raw) else raw


async def _in_daemon_thread(name: str, call: Callable[[], Any]) -> Any:
    """call을 새 데몬 스레드에서 돌리고 기다린다(agent_log.RowWriter._spawn과 같은 방식).

    취소는 기다림만 끊는다. 스레드는 끝까지 돌고 결과는 버려진다. 데몬이라 프로세스 종료를
    막지 않는다. asyncio.to_thread는 기본 실행기 스레드가 종료 때 합류돼 쓰지 않는다(#278).
    shortcut: 버려진 스레드는 못 멈춘다(DB·SIEM 자체 시간 제한까지 돎), 서버 쪽 취소는 필요할 때.
    """
    future: Future[Any] = Future()

    def work() -> None:
        if not future.set_running_or_notify_cancel():
            return
        try:
            result = call()
        except BaseException as exc:  # 루프 쪽에서 다시 낸다
            future.set_exception(exc)
        else:
            future.set_result(result)

    started = time.monotonic()
    threading.Thread(target=work, name=f"soc-tool-{name}", daemon=True).start()
    try:
        return await asyncio.wrap_future(future)
    except asyncio.CancelledError:
        if not future.done():  # 도구 이름과 경과 시간만 남긴다(인자·예외 메시지 없음)
            logger.warning(
                "취소로 버려진 도구 스레드: tool=%s elapsed=%.1fs", name, time.monotonic() - started
            )
        raise


def _configured(spec: ToolSpec, tools: Mapping[str, Any]) -> ToolSpec | None:
    """configure가 있으면 설정으로 모양을 정한 ToolSpec(없으면 None). 틀리면 ToolConfigError."""
    if spec.configure is None:
        return spec
    try:
        shaped = spec.configure(tools)
    except ToolConfigError as exc:
        raise _Invalid(str(exc), "tool_config", spec.name) from None
    except Exception:  # 메시지는 남기지 않는다(check_config와 같다)
        raise _Invalid("도구 모양을 설정으로 정하지 못했다", "tool_config", spec.name) from None
    if shaped is None:
        return None
    if not isinstance(shaped, ToolSpec) or shaped.name != spec.name:
        raise _Invalid("configure가 다른 도구를 돌려줬다", "tool_config", spec.name)
    return shaped


def tool_error_text(
    name: str, code: str, *, reason: str | None = None, arg: str | None = None
) -> str:
    """모델에게 보내는 오류 문구. 예외 메시지·SQL·DB 주소·call_id는 넣지 않는다.

    reason과 arg는 `invalid_argument`일 때만 쓴다. 다른 코드의 문구는 둘과 상관없이 같다(#472).
    호출하는 쪽이 reason은 정해진 사유 코드, arg는 도구에 정의된 인자 이름인지 먼저 거른다.
    """
    if code != "invalid_argument":
        return f"TOOL_ERROR tool={name} code={code}\n다른 도구를 쓰거나 지금까지의 근거로 답하라"
    head = f"TOOL_ERROR tool={name} code={code}"
    if reason is not None:
        head += f" reason={reason}"
    if arg is not None:
        head += f" arg={arg}"
    return f"{head}\n인자가 도구 규칙에 맞지 않는다. 도구 설명을 보고 인자를 고쳐 다시 호출하라"


def dumped_len(value: Any) -> int:
    """value를 모델에게 보내는 JSON으로 직렬화한 길이(max_tool_result_chars로 세는 값, #281).

    글자 수가 아니다. 큰따옴표·역슬래시·제어 문자·'<'·'>'는 이스케이프로 늘어난다. 문자열이면
    양쪽 따옴표를 포함한다.
    """
    return len(_dump(value))


def _dump(body: Any, *, escape_keys: bool = False) -> str:
    """모델에게 보낼 JSON 본문. '<'·'>'를 바꿔 구분자를 닫지 못하게 한다(wrap_data와 같다)."""
    safe = (
        escape_unstorable_preserving_collisions(body)
        if escape_keys
        else escape_unstorable_values(body)
    )
    text = json.dumps(safe, ensure_ascii=False)
    text = escape_unstorable_text(text)
    return text.replace("<", "\\u003c").replace(">", "\\u003e")


def _wrap(body: str) -> str:
    return f"{RESULT_OPEN}\n{body}\n{RESULT_CLOSE}"


def shorten_record(
    record: dict[str, Any],
    id_fields: tuple[str, ...],
    fits: Callable[[dict[str, Any], list[str]], bool],
) -> tuple[dict[str, Any] | None, list[str]]:
    """레코드 하나를 긴 문자열 값부터 줄여 한도에 맞춘다. 못 맞추면 (None, [])."""
    current = json.loads(json.dumps(record))  # 원본(Agent Log에 쓸 전체)은 바꾸지 않는다
    paths: list[str] = []
    while not fits(current, paths):
        leaves = [
            (len(value), path, keys)
            for path, keys, value in _string_leaves(current)
            # 이미 최소 길이까지 줄인 값(_MIN_SHORTEN + 표시)은 더 줄이지 않는다
            if len(value) > _MIN_SHORTEN + len(CUT_MARK) and path not in id_fields
        ]
        if not leaves:
            return None, []
        _, path, keys = max(leaves, key=lambda leaf: leaf[0])
        value = _get(current, keys)
        keep = max(_MIN_SHORTEN, len(value.rstrip(CUT_MARK)) // 2)
        _set(current, keys, value[:keep].rstrip(CUT_MARK) + CUT_MARK)
        if path not in paths:
            paths.append(path)
    return current, paths


def _string_leaves(value: Any, path: str = "", keys: tuple[Any, ...] = ()) -> Iterable[Any]:
    if isinstance(value, str):
        yield path, keys, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _string_leaves(item, f"{path}.{key}" if path else str(key), (*keys, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _string_leaves(item, f"{path}[{index}]", (*keys, index))


def _id_at(record: dict[str, Any], field: str) -> Any:
    """id_fields의 한 칸 값. 점으로 이은 경로(`details.id`)면 안쪽까지 따라간다. 없으면 None."""
    value: Any = record
    for key in field.split("."):
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def _get(value: Any, keys: tuple[Any, ...]) -> Any:
    for key in keys:
        value = value[key]
    return value


def _set(value: Any, keys: tuple[Any, ...], new: Any) -> None:
    for key in keys[:-1]:
        value = value[key]
    value[keys[-1]] = new


# 인자


def _all_args(spec: ToolSpec, tools_config: Mapping[str, Any]) -> list[Arg]:
    args = list(spec.args)
    if spec.limit_argument:
        args.append(
            Arg(
                spec.limit_argument,
                "integer",
                minimum=1,
                maximum=int(tools_config.get("max_limit", 100)),
                description="돌려받을 최대 건수",
            )
        )
    return args


def _json_schema(spec: ToolSpec, tools_config: Mapping[str, Any]) -> dict[str, Any]:
    """strict 모드 모양: 모든 속성이 required이고, 선택 인자는 null을 허용한다."""
    properties: dict[str, Any] = {}
    for arg in _all_args(spec, tools_config):
        prop: dict[str, Any] = {"type": arg.type if arg.required else [arg.type, "null"]}
        if arg.description:
            prop["description"] = arg.description
        if arg.enum is not None:
            prop["enum"] = list(arg.enum) if arg.required else [*arg.enum, None]
        if arg.minimum is not None:
            prop["minimum"] = arg.minimum
        if arg.maximum is not None:
            prop["maximum"] = arg.maximum
        if arg.min_length is not None:
            prop["minLength"] = arg.min_length
        if arg.max_length is not None:
            prop["maxLength"] = arg.max_length
        if arg.pattern is not None:
            prop["pattern"] = arg.pattern
        properties[arg.name] = prop
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _parse_arguments(
    spec: ToolSpec, arguments: str, tools_config: Mapping[str, Any]
) -> dict[str, Any]:
    """인자 JSON을 읽고 모양을 검사한다. 선택 인자가 없거나 null이면 None(limit은 기본값)."""
    try:
        data = json.loads(arguments) if arguments else {}
    except ValueError:
        raise ToolError("invalid_argument", "bad_json") from None
    if not isinstance(data, dict):
        raise ToolError("invalid_argument", "bad_json")
    defined = {arg.name: arg for arg in _all_args(spec, tools_config)}
    if set(data) - set(defined):
        raise ToolError(
            "invalid_argument", "unknown_argument"
        )  # 이름은 모델이 보낸 문자열이라 뺀다
    out: dict[str, Any] = {}
    for name, arg in defined.items():
        value = data.get(name)
        if value is None:
            if arg.required:
                raise ToolError("invalid_argument", "missing_required", arg.name)
            out[name] = None
            continue
        _check_value(arg, value)
        out[name] = value
    if spec.limit_argument and out[spec.limit_argument] is None:
        out[spec.limit_argument] = int(tools_config.get("default_limit", 20))
    return out


def _check_value(arg: Arg, value: Any) -> None:
    if arg.type in ("integer", "number"):
        # bool·문자열 숫자는 받지 않는다. integer는 float도, number는 NaN·무한대도 받지 않는다
        if arg.type == "integer" and type(value) is not int:
            raise ToolError("invalid_argument", "type", arg.name)
        if arg.type == "number" and (type(value) not in (int, float) or not math.isfinite(value)):
            raise ToolError("invalid_argument", "type", arg.name)
        if arg.minimum is not None and value < arg.minimum:
            raise ToolError("invalid_argument", "range", arg.name)
        if arg.maximum is not None and value > arg.maximum:
            raise ToolError("invalid_argument", "range", arg.name)
    else:
        if not isinstance(value, str):
            raise ToolError("invalid_argument", "type", arg.name)
        # 모델이 "값 없음"을 글자로 보낸 것이다. 검색 조건이 되면 오류 없이 0건이 된다(#467)
        if value.strip().casefold() == "null":
            raise ToolError("invalid_argument", "null_string", arg.name)
        if arg.min_length is not None and len(value) < arg.min_length:
            raise ToolError("invalid_argument", "length", arg.name)
        if arg.max_length is not None and len(value) > arg.max_length:
            raise ToolError("invalid_argument", "length", arg.name)
        if arg.pattern is not None and not re.fullmatch(arg.pattern, value):
            raise ToolError("invalid_argument", "pattern", arg.name)
    if arg.enum is not None and value not in arg.enum:
        raise ToolError("invalid_argument", "enum", arg.name)
