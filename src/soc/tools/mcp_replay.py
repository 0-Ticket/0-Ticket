"""AWS 관리형 MCP 서버를 흉내 내는 재생 서버(#414, D-094).

실제 서버의 도구 aws___run_script는 LLM이 쓴 파이썬을 샌드박스에서 돌린다. 이 서버는 그 스크립트를
돌리지 않는다. ast.parse로 파싱만 하고 call_boto3(...) 호출을 찾아, 인자가 모두 리터럴이면
데이터 파일에 기록된 같은 호출의 응답을 돌려준다. 스크립트의 가공 로직(필터, 합치기,
반복)은 재현하지 않는다.

- 스크립트를 실행·평가·가져오지 않는다. 읽는 것은 call_boto3 호출의 키워드 인자뿐이다.
- 리터럴이 아닌 인자, 위치 인자, *args·**kwargs, 파싱 실패, 길이 상한 초과, 깊은 중첩은
  모두 거절한다.
- 오류 메시지는 고정 문자열이다. 받은 코드나 데이터 파일 내용을 담지 않는다.
- 127.0.0.1에만 열고 인증은 없다. 호스트는 설정할 수 없다.

실행: uv run python -m soc.tools.mcp_replay --data <JSON 파일> [--port N] [--region R]
주소: http://127.0.0.1:<port>/mcp (Streamable HTTP)

데이터 파일 형식(FORMAT):
{"format": "soc-aws-replay/1", "responses": [
  {"service": "ec2", "operation": "DescribeInstances", "region": "ap-northeast-2",
   "params": {...}, "response": {...}}]}
region이 없으면 서버의 기본 리전과 맞춘다. params가 없으면 {}이다.
"""

import argparse
import ast
import json
import math
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

FORMAT = "soc-aws-replay/1"
MAX_CODE_CHARS = 20000
DEFAULT_REGION = "us-east-1"
DEFAULT_PORT = 8765
HOST = "127.0.0.1"
ENDPOINT_PATH = "/mcp"

# params 리터럴의 중첩 상한. AWS 요청 인자는 이보다 깊지 않다
MAX_PARAMS_DEPTH = 32
# 호출 하나의 service·operation·region 문자열 길이 상한
MAX_NAME_CHARS = 128

REGION_PATTERN = re.compile(r"[a-z]{2}(?:-[a-z]+)+-[0-9]{1,2}")
CALL_NAME = "call_boto3"
CALL_KEYWORDS = frozenset({"service_name", "operation_name", "region_name", "params"})

NOT_RECORDED = {"error": "not_recorded"}

# 도구 설명과 오류 메시지는 고정 문자열이다
RUN_SCRIPT_DESCRIPTION = (
    "Replay recorded AWS API responses for call_boto3 calls in a script. "
    "The script is parsed, never executed."
)
GET_TASKS_DESCRIPTION = "Get the status of tasks. The replay server never creates tasks."
MSG_REPLAY_FAILED = "replay failed: the script is not supported"
MSG_UNKNOWN_TASK = "unknown task"

Key = tuple[str, str, str, str]


class ReplayError(Exception):
    """스크립트를 재생할 수 없다. 메시지는 고정 문자열이고 코드를 담지 않는다."""


class ReplayDataError(Exception):
    """데이터 파일이 형식에 맞지 않는다. 메시지는 파일 내용을 담지 않는다."""


@dataclass(frozen=True)
class ReplayData:
    """기록된 응답. 키는 (service, operation, region, params의 정렬된 JSON)이다."""

    responses: dict[Key, Any]


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _key(service: str, operation: str, region: str, params: dict[str, Any]) -> Key:
    return (service, operation, region, _canonical(params))


def load_data(path: str | Path) -> ReplayData:
    """데이터 파일을 읽고 엄격하게 검사한다. region이 없는 항목은 region 자리를 ""로 둔다."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ReplayDataError("cannot read the data file") from exc
    except (ValueError, RecursionError) as exc:
        raise ReplayDataError("the data file is not valid JSON") from exc
    if not isinstance(raw, dict) or set(raw) != {"format", "responses"}:
        raise ReplayDataError("the data file must have exactly 'format' and 'responses'")
    if raw["format"] != FORMAT:
        raise ReplayDataError(f"unsupported format (expected {FORMAT})")
    entries = raw["responses"]
    if not isinstance(entries, list):
        raise ReplayDataError("'responses' must be a list")
    responses: dict[Key, Any] = {}
    for entry in entries:
        key, response = _parse_entry(entry)
        if key in responses:
            raise ReplayDataError("duplicate response entry")
        responses[key] = response
    return ReplayData(responses)


def _parse_entry(entry: Any) -> tuple[Key, Any]:
    allowed = {"service", "operation", "region", "params", "response"}
    if (
        not isinstance(entry, dict)
        or not {"service", "operation", "response"} <= set(entry) <= allowed
    ):
        raise ReplayDataError("a response entry has missing or unknown keys")
    service, operation = entry["service"], entry["operation"]
    if (
        not isinstance(service, str)
        or not service
        or not isinstance(operation, str)
        or not operation
    ):
        raise ReplayDataError("'service' and 'operation' must be non-empty strings")
    region = entry.get("region")
    if region is not None and (not isinstance(region, str) or not region):
        raise ReplayDataError("'region' must be a non-empty string")
    params = entry.get("params", {})
    if not isinstance(params, dict):
        raise ReplayDataError("'params' must be an object")
    # region이 없는 항목은 기본 리전과 맞춘다. 기본 리전은 재생할 때 정해지므로 ""로 표시해 둔다
    return _key(service, operation, region or "", params), entry["response"]


def _check_json_value(value: Any, depth: int = 0) -> None:
    """params 리터럴이 JSON으로 표현되는 값인지 본다. 아니면 ValueError."""
    if depth > MAX_PARAMS_DEPTH:
        raise ValueError
    if value is None or isinstance(value, bool | int | str):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError
        return
    if isinstance(value, list):
        for item in value:
            _check_json_value(item, depth + 1)
        return
    if isinstance(value, dict):
        for name, item in value.items():
            if not isinstance(name, str):
                raise ValueError
            _check_json_value(item, depth + 1)
        return
    raise ValueError


@dataclass(frozen=True)
class _Call:
    service: str
    operation: str
    region: str | None
    params: dict[str, Any]


def _literal(node: ast.expr) -> Any:
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, RecursionError, MemoryError) as exc:
        raise ReplayError("the call has a non-literal argument") from exc


def _read_call(node: ast.Call) -> _Call:
    if node.args:
        raise ReplayError("the call has positional arguments")
    values: dict[str, Any] = {}
    for keyword in node.keywords:
        if keyword.arg is None or keyword.arg not in CALL_KEYWORDS or keyword.arg in values:
            raise ReplayError("the call has unsupported keyword arguments")
        values[keyword.arg] = _literal(keyword.value)
    service = values.get("service_name")
    operation = values.get("operation_name")
    region = values.get("region_name")
    params = values.get("params")
    for name in (service, operation):
        if not isinstance(name, str) or not name or len(name) > MAX_NAME_CHARS:
            raise ReplayError("service_name and operation_name must be strings")
    if region is not None and (
        not isinstance(region, str) or not region or len(region) > MAX_NAME_CHARS
    ):
        raise ReplayError("region_name must be a string")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ReplayError("params must be a dict")
    try:
        _check_json_value(params)
    except (ValueError, RecursionError) as exc:
        raise ReplayError("params must be a plain JSON-like dict") from exc
    return _Call(service, operation, region, params)


def _find_calls(code: str) -> list[ast.Call]:
    if len(code) > MAX_CODE_CHARS:
        raise ReplayError("the script is too long")
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise ReplayError("the script cannot be parsed") from exc
    calls: list[ast.Call] = []
    try:
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == CALL_NAME
            ):
                calls.append(node)
    except RecursionError as exc:
        raise ReplayError("the script cannot be parsed") from exc
    calls.sort(key=lambda call: (call.lineno, call.col_offset))
    return calls


def replay(code: str, data: ReplayData, default_region: str) -> dict[str, Any]:
    """call_boto3 호출을 소스 순서대로 읽어 기록된 응답을 돌려준다. 코드는 실행하지 않는다."""
    nodes = _find_calls(code)
    if not nodes:
        raise ReplayError("the script has no call_boto3 call")
    api_calls: list[dict[str, str]] = []
    return_value: list[Any] = []
    for node in nodes:
        call = _read_call(node)
        region = call.region or default_region
        key = _key(call.service, call.operation, region, call.params)
        if key not in data.responses and region == default_region:
            # region이 없는 항목은 기본 리전과 맞춘다
            key = _key(call.service, call.operation, "", call.params)
        found = key in data.responses
        api_calls.append(
            {
                "service": call.service,
                "operation": call.operation,
                "region": region,
                "status": "ok" if found else "not_recorded",
            }
        )
        return_value.append(data.responses[key] if found else dict(NOT_RECORDED))
    return {"api_calls": api_calls, "return_value": return_value}


def _request_region(ctx: Context, default_region: str) -> str:
    """요청 _meta의 AWS_REGION이 리전 형식이면 그 값, 아니면 기본 리전."""
    meta = ctx.request_context.meta
    value = meta.get("AWS_REGION") if meta else None
    if isinstance(value, str) and REGION_PATTERN.fullmatch(value):
        return value
    return default_region


def build_server(data: ReplayData, default_region: str) -> MCPServer:
    """도구 두 개(aws___run_script, aws___get_tasks)만 가진 MCP 서버를 만든다."""
    server = MCPServer("soc-aws-replay")

    @server.tool(name="aws___run_script", description=RUN_SCRIPT_DESCRIPTION)
    def run_script(code: str, ctx: Context) -> dict[str, Any]:
        try:
            return replay(code, data, _request_region(ctx, default_region))
        except ReplayError as exc:
            raise ToolError(f"{MSG_REPLAY_FAILED} ({exc})") from None

    @server.tool(name="aws___get_tasks", description=GET_TASKS_DESCRIPTION)
    def get_tasks(task_ids: list[str], poll_iteration: int | None = None) -> dict[str, Any]:
        raise ToolError(MSG_UNKNOWN_TASK)

    return server


def server_config(server: MCPServer, port: int) -> uvicorn.Config:
    """127.0.0.1에만 여는 uvicorn 설정. 상태 없는 HTTP와 JSON 응답으로 세션을 두지 않는다."""
    app = server.streamable_http_app(
        streamable_http_path=ENDPOINT_PATH,
        json_response=True,
        stateless_http=True,
        host=HOST,
    )
    return uvicorn.Config(app, host=HOST, port=port, log_level="warning")


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m soc.tools.mcp_replay", description=__doc__.split("\n")[0]
    )
    parser.add_argument("--data", required=True, help="재생할 응답 JSON 파일")
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help=f"기본 {DEFAULT_PORT}. 주소는 항상 {HOST}"
    )
    parser.add_argument(
        "--region", default=DEFAULT_REGION, help=f"기본 리전. 기본 {DEFAULT_REGION}"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if not REGION_PATTERN.fullmatch(args.region):
        print("invalid --region", file=sys.stderr)
        return 2
    try:
        data = load_data(args.data)
    except ReplayDataError as exc:
        print(f"data file error: {exc}", file=sys.stderr)
        return 2
    server = uvicorn.Server(server_config(build_server(data, args.region), args.port))
    print(f"serving http://{HOST}:{args.port}{ENDPOINT_PATH}", file=sys.stderr)
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
