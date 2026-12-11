"""LLM 연결, 429 재시도 래퍼, 입력 글자 수(#210).

연결은 OpenAIChatCompletionsModel + AsyncOpenAI(base_url=...) 하나다(기본 LLM, D-009). 제공자는
DB에 등록한 base URL·모델·키(soc.agent.llm_store)로만 바뀌고, 제공자별 분기는 두지 않는다.
재시도는 RetryingModel 하나만 한다.
openai 자체 재시도(max_retries=0)와 SDK의 ModelSettings.retry는 끈다.
"""

import json
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from typing import Any

import httpx2
import openai
from agents import FunctionTool, OpenAIChatCompletionsModel
from agents.models.interface import Model

from soc.agent.agent_log import jsonable
from soc.agent.llm_store import LLMConfigError, LLMConnection, check_base_url

# 키가 없는 로컬 모델([llm] allowed_local_hosts)에 보내는 고정 값. 비밀이 아니다.
PLACEHOLDER_API_KEY = "no-key"
MAX_WAIT_SECONDS = 60.0

Sleep = Callable[[float], Awaitable[None]]


def build_client(
    config: Mapping[str, Any],
    connection: LLMConnection,
    http_client: httpx2.AsyncClient | None = None,
) -> tuple[openai.AsyncOpenAI, str]:
    """DB의 연결 하나와 [llm] 호출 설정으로 openai 클라이언트를 만든다. (클라이언트, 모델 이름).

    run_agent는 run마다 이것을 만들고 끝날 때 닫는다(#280). http_client는 테스트가 가짜 전송
    계층을 넣는 자리다. base URL의 DNS 결과를 여기서 다시 검사한다(#446).
    """
    llm = config["llm"]
    if not connection.base_url or not connection.model:
        raise LLMConfigError("LLM 연결 설정이 없다")
    check_base_url(connection.base_url, llm.get("allowed_local_hosts", ()))
    timeout = float(llm["timeout_seconds"])
    client = openai.AsyncOpenAI(
        base_url=connection.base_url,
        api_key=connection.api_key or PLACEHOLDER_API_KEY,
        timeout=timeout,
        max_retries=0,
        # openai 기본 클라이언트는 리다이렉트를 따라간다. 검사한 주소 밖으로 나가지 않게 끈다
        http_client=http_client or httpx2.AsyncClient(follow_redirects=False, timeout=timeout),
    )
    # SDK는 문자열 content만 읽는다. 블록 배열(Mistral의 thinking·text)은 읽기 전에 바꾼다(#459)
    create = client.chat.completions.create

    async def create_with_text_content(*args: Any, **kwargs: Any) -> Any:
        return _join_text_blocks(await create(*args, **kwargs))

    client.chat.completions.create = create_with_text_content  # type: ignore[method-assign]
    return client, connection.model


def _join_text_blocks(completion: Any) -> Any:
    """배열 content를 맨 위 text 블록의 글자로 바꾼다. thinking 안의 text는 쓰지 않는다."""
    for choice in getattr(completion, "choices", None) or []:
        content = getattr(choice.message, "content", None)
        if isinstance(content, list):
            texts = (
                b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"
            )
            choice.message.content = "".join(t for t in texts if isinstance(t, str)) or None
    return completion


def build_model(
    config: Mapping[str, Any],
    connection: LLMConnection,
    http_client: httpx2.AsyncClient | None = None,
) -> tuple[Model, str]:
    """(모델, Agent Log에 쓸 모델 이름)을 돌려준다."""
    client, model_name = build_client(config, connection, http_client)
    return OpenAIChatCompletionsModel(model=model_name, openai_client=client), model_name


class RetryingModel(Model):
    """어떤 Model이든 감싸 429(RateLimitError)만 다시 부른다. 그 밖의 오류는 그대로 올린다.

    SDK 훅(on_llm_start·on_llm_end)은 이 래퍼 바깥에서 한 번씩 불리므로
    Agent Log는 한 호출에 한 줄이다.
    """

    def __init__(
        self, inner: Model, *, retries: int, sleep: Sleep, on_retry: Callable[[], None]
    ) -> None:
        self._inner = inner
        self._retries = retries
        self._sleep = sleep
        self._on_retry = on_retry

    async def get_response(self, *args: Any, **kwargs: Any) -> Any:
        attempt = 0
        while True:
            try:
                return await self._inner.get_response(*args, **kwargs)
            except openai.RateLimitError as exc:
                if attempt >= self._retries:
                    raise
                self._on_retry()
                await self._sleep(retry_delay(exc, attempt))
                attempt += 1

    def stream_response(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        raise NotImplementedError("스트리밍은 쓰지 않는다")


def retry_delay(exc: openai.RateLimitError, attempt: int) -> float:
    """Retry-After(초)가 있으면 그만큼, 없거나 읽지 못하면 1·2·4초…. 어느 쪽이든 60초까지."""
    delay = _retry_after_seconds(exc)
    if delay is None:
        delay = float(2**attempt)
    return min(delay, MAX_WAIT_SECONDS)


def _retry_after_seconds(exc: openai.RateLimitError) -> float | None:
    response = getattr(exc, "response", None)
    value = response.headers.get("retry-after") if response is not None else None
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return seconds


def tool_definition_chars(tools: Iterable[FunctionTool]) -> int:
    """모델에게 보내는 도구 정의(`tools`)를 JSON으로 바꾼 글자 수. 도구가 없으면 0이다(#472).

    Agents SDK가 Chat Completions로 보내는 모양(type·function.name·description·parameters·strict)을
    그대로 직렬화한다. 도구가 없으면 요청에 `tools` 키 자체가 없으므로 빈 목록도 0이다.
    실행 검사(runner._execute)와 사전 측정(runner.first_call_size)이 이 함수 하나를 함께 쓴다.
    """
    definitions = [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.params_json_schema,
                "strict": tool.strict_json_schema,
            },
        }
        for tool in tools
    ]
    return len(json.dumps(definitions, ensure_ascii=False)) if definitions else 0


def input_chars(instructions: str | None, items: Any, tool_chars: int = 0) -> int:
    """그 호출에 보내는 system 지시 + 입력 항목(JSON) + 도구 정의(tool_chars) 글자 수."""
    payload = json.dumps(jsonable(items), ensure_ascii=False)
    return len(instructions or "") + len(payload) + tool_chars
