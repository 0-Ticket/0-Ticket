"""LLM 연결 확인(#446): 가짜 도구 두 개를 이어 부르고 최종 답까지 받는지 본다.

입력은 고정 문장뿐이다. 결과는 실패 종류와 HTTP 코드, 그리고 HTTP 오류면 제공자의 오류 문구(#459)다.
문구는 키를 가리고 200자로 자른다. admin 응답에만 담고 로그·DB에는 남기지 않는다.
"""

import asyncio
import json
import secrets
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx2
import openai
from agents import (
    Agent,
    MaxTurnsExceeded,
    ModelBehaviorError,
    ModelSettings,
    OpenAIChatCompletionsModel,
    RunConfig,
    Runner,
    function_tool,
    set_tracing_disabled,
)
from openai.types.shared import Reasoning

from soc.agent.llm import build_client
from soc.agent.llm_store import LLMConfigError, LLMConnection
from soc.agent.redact import REDACTED, build_redactor
from soc.unstorable import escape_unstorable_text

PROMPT = (
    "Call get_check_code. Then call confirm_check_code with the code it returned."
    " Then answer with the single word done."
)


@dataclass(frozen=True)
class CheckResult:
    # None(성공) | auth_failed | rate_limited | timeout | http_error | connection_failed |
    # tool_call_failed | url_not_allowed
    failure: str | None
    status: int | None = None
    message: str | None = field(default=None, repr=False)  # 밖에서 온 문자열. 로그에 남기지 않는다


MESSAGE_LIMIT = 200


def _error_message(
    config: Mapping[str, Any], key: str | None, exc: openai.APIStatusError
) -> str | None:
    """제공자 오류 문구. 키를 먼저 가리고 자른다. 가리지 못하면 내지 않는다."""
    try:
        body = exc.body
        if isinstance(body, list) and body:  # Gemini는 [{"error": {...}}]로 준다
            body = body[0]
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            body = body["error"]
        if isinstance(body, dict):
            body = body.get("message") or body
        if body is None:
            return None
        text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        if key:  # build_redactor는 8자 미만 값을 가리지 않는다
            text = text.replace(key, REDACTED)
        text = build_redactor(config, extra=(key,) if key else ())(text)
        return escape_unstorable_text(text).strip()[:MESSAGE_LIMIT] or None
    except Exception:
        return None


def check_connection(
    config: Mapping[str, Any],
    connection: LLMConnection,
    slots: Iterable[str],
    *,
    http_client: Callable[[], httpx2.AsyncClient] | None = None,
) -> CheckResult:
    """실제 run과 같은 strict_mode·병렬 호출 끔·단계별 reasoning_effort로 부른다. 동기 함수다."""
    set_tracing_disabled(True)  # API 프로세스에서도 끈다(D-022)
    stages = sorted({slot.split("_")[0] for slot in slots}) or ["l1"]
    efforts = sorted({config["agent"][stage]["reasoning_effort"] for stage in stages})

    async def all_efforts() -> CheckResult:
        for effort in efforts:
            result = await _once(config, connection, effort, http_client)
            if result.failure:
                return result
        return CheckResult(None)

    async def bounded() -> CheckResult:
        return await asyncio.wait_for(all_efforts(), float(config["llm"]["timeout_seconds"]))

    try:
        return asyncio.run(bounded())
    except TimeoutError:
        return CheckResult("timeout")


async def _once(
    config: Mapping[str, Any],
    connection: LLMConnection,
    effort: str,
    http_client: Callable[[], httpx2.AsyncClient] | None,
) -> CheckResult:
    code = secrets.token_hex(4)
    confirmed: list[str] = []
    strict = bool(config["llm"]["strict_mode"])

    @function_tool(strict_mode=strict)
    def get_check_code() -> str:
        """Return the check code."""
        return code

    @function_tool(strict_mode=strict)
    def confirm_check_code(code: str) -> str:
        """Confirm the check code."""
        confirmed.append(code)
        return "ok"

    try:
        client, model = build_client(config, connection, http_client() if http_client else None)
    except LLMConfigError:
        return CheckResult("url_not_allowed")
    try:
        agent = Agent(
            name="soc-llm-check",
            model=OpenAIChatCompletionsModel(model=model, openai_client=client),
            tools=[get_check_code, confirm_check_code],
            model_settings=ModelSettings(
                parallel_tool_calls=False, reasoning=Reasoning(effort=effort)
            ),
        )
        result = await Runner.run(
            agent, PROMPT, max_turns=5, run_config=RunConfig(tracing_disabled=True)
        )
    except openai.APITimeoutError:
        return CheckResult("timeout")
    except openai.APIStatusError as exc:
        if isinstance(exc, openai.RateLimitError):
            failure = "rate_limited"
        elif isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError):
            failure = "auth_failed"
        else:
            failure = "http_error"
        message = _error_message(config, connection.api_key, exc)
        return CheckResult(failure, exc.status_code, message)
    except openai.OpenAIError:
        return CheckResult("connection_failed")
    except (MaxTurnsExceeded, ModelBehaviorError):
        return CheckResult("tool_call_failed")
    except Exception:  # 응답 모양이 달라 SDK가 읽지 못한 경우. 메시지는 밖에서 온 문자열이다
        return CheckResult("tool_call_failed")
    finally:
        await client.close()
    if code not in confirmed or not str(result.final_output or "").strip():
        return CheckResult("tool_call_failed")
    return CheckResult(None)
