"""AWS 관리형 원격 MCP 서버(또는 같은 도구를 주는 재생 서버)와 한 번 주고받는 클라이언트
(#414, D-092).

호출마다 새 이벤트 루프 안에서 새 MCP 세션을 열고(initialize) 도구 하나를 부른 뒤 닫는다.
호출 사이에 연결을 들고 있지 않는다(D-055 예외: MCP SDK는 비동기 전용이라 동기 핸들러의
데몬 스레드 안에서만 돈다).

서명을 켜면 요청마다 botocore SigV4로 서명한다(서비스 이름 aws-mcp). 자격증명은 AssumeRole 임시
자격증명만 받는다. SDK는 HTTP 상태 코드를 JSON-RPC 오류 하나로 뭉개므로, 전송 층을 감싸 상태 코드와
연결 오류를 따로 적어 두고 그것으로 오류 코드를 고른다.

서버 응답(도구 설명·스키마·결과·오류 문구)은 밖에서 온 문자열이다. 오류 문구는 ToolError에
넣지 않는다.
"""

import asyncio
import json
import threading
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import anyio
import httpx2
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from soc.tools.registry import ToolError

SCRIPT_TOOL = "aws___run_script"
TASKS_TOOL = "aws___get_tasks"
SIGNING_SERVICE = "aws-mcp"
# 서버에 조회 기본 리전을 알리는 요청 메타데이터 키
REGION_META = "AWS_REGION"

# get_tasks 응답이 기다릴 시간을 주지 않거나 이상한 값을 주면 이 범위로 맞춘다(초)
_WAIT_DEFAULT = 1.0
_WAIT_MIN = 0.2
_WAIT_MAX = 10.0
_WORKING = frozenset({"working", "pending", "running", "submitted", "in_progress"})
_DONE = frozenset({"completed", "complete", "succeeded", "success", "done"})
# 서명할 헤더. 전송 층이 나중에 바꿀 수 있는 헤더(connection, accept-encoding 등)는 넣지 않는다
_SIGNED_HEADERS = ("host", "content-type")
_SIGNED_PREFIXES = ("x-amz-", "mcp-")


@dataclass(frozen=True)
class Target:
    """연결 대상. 설정 [tools.aws]에서 만든다."""

    url: str
    sign: bool
    signing_region: str
    meta_region: str
    connect_timeout: float
    read_timeout: float


@dataclass(frozen=True)
class Keys:
    """서명에 쓰는 임시 자격증명. repr에 값이 나오지 않는다."""

    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)
    session_token: str = field(repr=False)


class _Sign(httpx2.Auth):
    """요청마다 SigV4 서명 헤더를 붙인다. 본문까지 서명하므로 본문을 먼저 읽는다."""

    requires_request_body = True

    def __init__(self, keys: Keys, region: str) -> None:
        self._credentials = Credentials(
            keys.access_key_id, keys.secret_access_key, keys.session_token
        )
        self._region = region

    def auth_flow(self, request: httpx2.Request) -> Iterator[httpx2.Request]:
        headers = {
            name: value
            for name, value in request.headers.items()
            if name.lower() in _SIGNED_HEADERS or name.lower().startswith(_SIGNED_PREFIXES)
        }
        aws_request = AWSRequest(
            method=request.method, url=str(request.url), data=request.content, headers=headers
        )
        SigV4Auth(self._credentials, SIGNING_SERVICE, self._region).add_auth(aws_request)
        for name in ("Authorization", "X-Amz-Date", "X-Amz-Security-Token"):
            if name in aws_request.headers:
                request.headers[name] = aws_request.headers[name]
        yield request


class _Recording(httpx2.AsyncBaseTransport):
    """응답 상태 코드와 전송 예외를 적어 둔다(SDK가 오류를 뭉개기 전에)."""

    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self._inner = inner
        self.statuses: list[int] = []
        self.errors: list[BaseException] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        try:
            response = await self._inner.handle_async_request(request)
        except BaseException as exc:
            self.errors.append(exc)
            raise
        # SDK가 여는 서버 알림용 GET 스트림을 서버가 지원하지 않으면 매번 405다(정상).
        # 적어 두면 뒤의 읽기 제한·연결 실패가 failed(server)로 가려진다(#438)
        if not (request.method == "GET" and response.status_code == 405):
            self.statuses.append(response.status_code)
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


def _client(
    target: Target, keys: Keys | None, transport: httpx2.AsyncBaseTransport | None
) -> tuple[httpx2.AsyncClient, _Recording]:
    if target.sign and keys is None:
        raise ToolError("unavailable", reason="no_credentials")
    recording = _Recording(transport or httpx2.AsyncHTTPTransport())
    timeout = httpx2.Timeout(
        connect=target.connect_timeout,
        read=target.read_timeout,
        write=target.read_timeout,
        pool=target.connect_timeout,
    )
    auth = _Sign(keys, target.signing_region) if target.sign and keys is not None else None
    client = httpx2.AsyncClient(
        transport=recording, timeout=timeout, auth=auth, follow_redirects=False
    )
    return client, recording


def _mapped(exc: BaseException, recording: _Recording) -> ToolError:
    """예외와 적어 둔 상태 코드로 도구 오류를 고른다. 메시지는 쓰지 않는다."""
    if isinstance(exc, ToolError):
        return exc
    if isinstance(exc, TimeoutError):
        return ToolError("timeout", reason="deadline")
    statuses = [status for status in recording.statuses if status >= 400]
    if statuses:
        status = statuses[-1]
        if status == 429:
            return ToolError("unavailable", reason="throttled")
        if status in (401, 403):
            return ToolError("failed", reason="auth")
        if status >= 500:
            return ToolError("unavailable", reason="server")
        return ToolError("failed", reason="server")
    for error in recording.errors:
        if isinstance(error, httpx2.TimeoutException):
            return ToolError("timeout", reason="network")
        if isinstance(error, httpx2.TransportError):
            return ToolError("unavailable", reason="connection")
    if isinstance(exc, httpx2.TimeoutException):
        return ToolError("timeout", reason="network")
    if isinstance(exc, httpx2.TransportError | OSError):
        return ToolError("unavailable", reason="connection")
    if isinstance(exc, MCPError):
        return ToolError("unavailable", reason="connection")
    return ToolError("failed", reason="server")


async def _with_session(
    target: Target,
    keys: Keys | None,
    seconds: float,
    work: Callable[[ClientSession], Awaitable[Any]],
    transport: httpx2.AsyncBaseTransport | None,
) -> Any:
    """새 세션 하나로 work를 하고 닫는다. 전체를 seconds 안에 끝낸다."""
    client, recording = _client(target, keys, transport)
    try:
        with anyio.fail_after(seconds):
            async with client:
                async with streamable_http_client(target.url, http_client=client) as streams:
                    read, write = streams
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        return await work(session)
    except BaseException as exc:
        if not isinstance(exc, Exception):
            raise
        # anyio 작업 그룹이 예외를 묶어 올리면 안의 첫 예외로 고른다
        inner = exc
        while isinstance(inner, BaseExceptionGroup) and inner.exceptions:
            inner = inner.exceptions[0]
        raise _mapped(inner, recording) from None


def payload(result: Any) -> Any:
    """CallToolResult에서 값을 꺼낸다. structured_content가 있으면 그것, 없으면 텍스트를 JSON으로
    풀고, JSON이 아니면 문자열 그대로다."""
    if result.structured_content is not None:
        return result.structured_content
    texts = [block.text for block in result.content if getattr(block, "type", None) == "text"]
    text = "\n".join(texts)
    try:
        return json.loads(text)
    except ValueError:
        return text


def _task(body: Any) -> tuple[str, str] | None:
    """작업이 아직 끝나지 않았다는 응답이면 (task_id, status)."""
    if isinstance(body, dict):
        task_id, status = body.get("task_id"), body.get("status")
        if isinstance(task_id, str) and isinstance(status, str) and status.lower() in _WORKING:
            return task_id, status
    return None


def _wait(*sources: Any) -> float:
    for source in sources:
        if isinstance(source, dict):
            value = source.get("recommended_wait_seconds")
            if isinstance(value, int | float) and not isinstance(value, bool):
                return min(max(float(value), _WAIT_MIN), _WAIT_MAX)
    return _WAIT_DEFAULT


def _find_task(body: Any, task_id: str) -> dict[str, Any] | None:
    if isinstance(body, dict):
        if body.get("task_id") == task_id:
            return body
        for key in ("tasks", "results", "items"):
            items = body.get(key)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and item.get("task_id") == task_id:
                        return item
    return None


async def _poll(session: ClientSession, task_id: str, first_wait: float) -> Any:
    """작업이 끝날 때까지 get_tasks로 기다린다. 마감은 바깥의 fail_after가 끊는다."""
    wait = first_wait
    iteration = 0
    while True:
        await anyio.sleep(wait)
        iteration += 1
        result = await session.call_tool(
            TASKS_TOOL, {"task_ids": [task_id], "poll_iteration": iteration}
        )
        if result.is_error:
            raise ToolError("failed", reason="task_error")
        body = payload(result)
        task = _find_task(body, task_id)
        if task is None:
            raise ToolError("failed", reason="task_error")
        status = str(task.get("status", "")).lower()
        if status in _DONE:
            for key in ("result", "output", "content"):
                if key in task:
                    return task[key]
            raise ToolError("failed", reason="task_error")
        if status not in _WORKING:
            raise ToolError("failed", reason="script_error")
        wait = _wait(task, body)


async def _run_script(
    target: Target,
    keys: Keys | None,
    code: str,
    seconds: float,
    transport: httpx2.AsyncBaseTransport | None,
) -> Any:
    async def work(session: ClientSession) -> Any:
        result = await session.call_tool(
            SCRIPT_TOOL, {"code": code}, meta={REGION_META: target.meta_region}
        )
        if result.is_error:
            raise ToolError("failed", reason="script_error")
        body = payload(result)
        task = _task(body)
        if task is None:
            return body
        return await _poll(session, task[0], _wait(body))

    return await _with_session(target, keys, seconds, work, transport)


async def _list_tools(
    target: Target,
    keys: Keys | None,
    seconds: float,
    transport: httpx2.AsyncBaseTransport | None,
) -> dict[str, Any]:
    async def work(session: ClientSession) -> dict[str, Any]:
        schemas: dict[str, Any] = {}
        cursor = None
        while True:
            listed = (
                await session.list_tools(cursor=cursor) if cursor else await session.list_tools()
            )
            for tool in listed.tools:
                schemas[tool.name] = tool.input_schema
            cursor = listed.next_cursor
            if not cursor:
                return schemas

    return await _with_session(target, keys, seconds, work, transport)


def _blocking(make: Callable[[], Awaitable[Any]]) -> Any:
    """코루틴을 새 이벤트 루프에서 끝까지 돌린다. 이미 루프가 도는 스레드면 새 데몬 스레드에서
    돌린다."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(make())
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["value"] = asyncio.run(make())
        except BaseException as exc:  # 결과를 호출한 스레드로 넘긴다
            box["error"] = exc

    thread = threading.Thread(target=run, name="soc-aws-mcp", daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["value"]


def run_script(
    target: Target,
    keys: Keys | None,
    code: str,
    seconds: float,
    *,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> Any:
    """aws___run_script를 한 번 부르고(작업이면 끝날 때까지 기다려) 서버 결과 값을 돌려준다.

    실패는 ToolError다: isError → failed(script_error), 429·5xx·연결 실패 → unavailable,
    401·403 → failed(auth), 마감 초과 → timeout.
    """
    return _blocking(lambda: _run_script(target, keys, code, seconds, transport))


def list_tools(
    target: Target,
    keys: Keys | None,
    seconds: float,
    *,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """서버 도구 이름 → inputSchema. 설명은 읽지 않는다(모델에 넣지 않는 밖의 문자열).

    transport는 테스트가 가짜 HTTP 응답을 넣을 때만 준다."""
    return _blocking(lambda: _list_tools(target, keys, seconds, transport))


def script_schema_ok(schema: Any) -> bool:
    """aws___run_script가 문자열 code 하나를 받는가(필수). 다른 필수 인자가 있으면 아니다."""
    if not isinstance(schema, dict):
        return False
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return False
    code = properties.get("code")
    if not isinstance(code, dict) or code.get("type") != "string":
        return False
    required = schema.get("required", [])
    return isinstance(required, list) and set(required) <= {"code"} and "code" in required
