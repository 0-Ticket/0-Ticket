"""재생 MCP 서버 테스트(#414).

스크립트를 실행하지 않고 call_boto3 호출만 읽어 기록된 응답을 돌려주는지 본다.
샘플은 tests/fixtures/aws_mcp/의 손으로 만든 파일이다. 네트워크는 127.0.0.1만 쓴다.
"""

import ast
import asyncio
import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from mcp.client import Client

from soc.tools import mcp_replay
from soc.tools.mcp_replay import (
    FORMAT,
    MAX_CODE_CHARS,
    ReplayData,
    ReplayDataError,
    ReplayError,
    build_server,
    load_data,
    replay,
)

FIXTURES = Path(__file__).parent / "fixtures" / "aws_mcp"
INSTANCE_ID = "i-0123456789abcdef0"
GROUP_ID = "sg-0123456789abcdef0"


@pytest.fixture(scope="module")
def data() -> ReplayData:
    return load_data(FIXTURES / "replay.json")


def _write(tmp_path: Path, payload: Any) -> Path:
    path = tmp_path / "data.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# 재생: 리터럴 호출


def test_literal_calls_replay_in_source_order(data: ReplayData) -> None:
    code = f"""
a = await call_boto3(service_name="iam", operation_name="GetUser",
                     region_name="us-east-1", params={{"UserName": "fake-user"}})
b = await call_boto3(service_name="ec2", operation_name="DescribeInstances",
                     region_name="ap-northeast-2", params={{"InstanceIds": ["{INSTANCE_ID}"]}})
result = {{"a": a, "b": b}}
"""
    out = replay(code, data, "us-east-1")
    assert out["api_calls"] == [
        {"service": "iam", "operation": "GetUser", "region": "us-east-1", "status": "ok"},
        {
            "service": "ec2",
            "operation": "DescribeInstances",
            "region": "ap-northeast-2",
            "status": "ok",
        },
    ]
    assert out["return_value"][0]["User"]["UserName"] == "fake-user"
    ec2 = out["return_value"][1]
    assert ec2["Reservations"][0]["Instances"][0]["InstanceId"] == INSTANCE_ID


def test_region_defaults_to_default_region(data: ReplayData) -> None:
    code = 'await call_boto3(service_name="sts", operation_name="GetCallerIdentity")'
    out = replay(code, data, "eu-west-1")
    assert out["api_calls"] == [
        {"service": "sts", "operation": "GetCallerIdentity", "region": "eu-west-1", "status": "ok"}
    ]
    assert out["return_value"][0]["Account"] == "111122223333"


def test_entry_without_region_matches_only_default_region(tmp_path: Path) -> None:
    payload = {
        "format": FORMAT,
        "responses": [{"service": "sts", "operation": "GetCallerIdentity", "response": {"ok": 1}}],
    }
    data = load_data(_write(tmp_path, payload))
    code = (
        'await call_boto3(service_name="sts", operation_name="GetCallerIdentity",'
        ' region_name="us-east-1")'
    )
    assert replay(code, data, "us-east-1")["return_value"] == [{"ok": 1}]
    assert replay(code, data, "ap-northeast-2")["api_calls"][0]["status"] == "not_recorded"
    other = code.replace("us-east-1", "eu-west-1")
    assert replay(other, data, "us-east-1")["api_calls"][0]["status"] == "not_recorded"


def test_params_must_match_exactly(data: ReplayData) -> None:
    code = (
        'await call_boto3(service_name="ec2", operation_name="DescribeInstances",'
        ' region_name="ap-northeast-2", params={"InstanceIds": ["i-0aaaaaaaaaaaaaaaa"]})'
    )
    out = replay(code, data, "us-east-1")
    assert out["api_calls"][0]["status"] == "not_recorded"
    assert out["return_value"] == [{"error": "not_recorded"}]


def test_not_recorded_keeps_position(data: ReplayData) -> None:
    code = """
await call_boto3(service_name="s3", operation_name="ListBuckets")
await call_boto3(service_name="sts", operation_name="GetCallerIdentity")
"""
    out = replay(code, data, "us-east-1")
    assert [c["status"] for c in out["api_calls"]] == ["not_recorded", "ok"]
    assert out["return_value"][0] == {"error": "not_recorded"}
    assert out["return_value"][1]["Account"] == "111122223333"


def test_params_none_missing_and_region_none(data: ReplayData) -> None:
    code = """
await call_boto3(service_name="sts", operation_name="GetCallerIdentity", params=None)
await call_boto3(service_name="sts", operation_name="GetCallerIdentity", region_name=None)
await call_boto3(service_name="sts", operation_name="GetCallerIdentity", params={})
"""
    out = replay(code, data, "us-east-1")
    assert [c["status"] for c in out["api_calls"]] == ["ok", "ok", "ok"]
    assert all(c["region"] == "us-east-1" for c in out["api_calls"])


def test_calls_inside_loops_and_functions_are_read_once(data: ReplayData) -> None:
    code = """
async def f():
    return await call_boto3(service_name="sts", operation_name="GetCallerIdentity")
for _ in range(3):
    await f()
"""
    out = replay(code, data, "us-east-1")
    assert len(out["api_calls"]) == 1


def test_nested_call_boto3_in_arguments_is_not_literal(data: ReplayData) -> None:
    code = """
await call_boto3(service_name="ec2", operation_name="DescribeInstances",
                 params={"A": [(await call_boto3(service_name="sts", operation_name="X"))]})
"""
    with pytest.raises(ReplayError):
        replay(code, data, "us-east-1")


def test_result_is_json_serializable(data: ReplayData) -> None:
    code = 'await call_boto3(service_name="sts", operation_name="GetCallerIdentity")'
    json.dumps(replay(code, data, "us-east-1"))


# 재생: 거절


@pytest.mark.parametrize(
    "code",
    [
        'svc = "sts"\nawait call_boto3(service_name=svc, operation_name="GetCallerIdentity")',
        'await call_boto3(service_name=f"s{1}ts", operation_name="GetCallerIdentity")',
        'await call_boto3(service_name="sts", operation_name="Get" + "CallerIdentity")',
        'await call_boto3(service_name=str("sts"), operation_name="GetCallerIdentity")',
        'await call_boto3(service_name="sts", operation_name="Get", params=dict(a=1))',
        'await call_boto3("sts", "GetCallerIdentity")',
        'await call_boto3(**{"service_name": "sts", "operation_name": "GetCallerIdentity"})',
        'await call_boto3(*["sts"], operation_name="GetCallerIdentity")',
        'await call_boto3(service_name="sts", operation_name="GetCallerIdentity", extra=1)',
        'await call_boto3(service_name="sts")',
        'await call_boto3(operation_name="GetCallerIdentity")',
        'await call_boto3(service_name=1, operation_name="GetCallerIdentity")',
        'await call_boto3(service_name="sts", operation_name="GetCallerIdentity", region_name=5)',
        'await call_boto3(service_name="sts", operation_name="GetCallerIdentity", params=[1])',
        'await call_boto3(service_name="sts", operation_name="GetCallerIdentity", params={1: 2})',
        'await call_boto3(service_name="sts", operation_name="Get", params={"a": {1, 2}})',
    ],
)
def test_non_literal_or_malformed_call_is_rejected(data: ReplayData, code: str) -> None:
    with pytest.raises(ReplayError) as info:
        replay(code, data, "us-east-1")
    assert "sts" not in str(info.value)


@pytest.mark.parametrize("code", ["def (:", "await call_boto3(", "x = 1\n  y = 2"])
def test_syntax_error_is_rejected(data: ReplayData, code: str) -> None:
    with pytest.raises(ReplayError):
        replay(code, data, "us-east-1")


def test_too_long_code_is_rejected(data: ReplayData) -> None:
    code = 'await call_boto3(service_name="sts", operation_name="GetCallerIdentity")\n'
    code += "#" * MAX_CODE_CHARS
    with pytest.raises(ReplayError):
        replay(code, data, "us-east-1")


def test_code_at_the_limit_is_accepted(data: ReplayData) -> None:
    head = 'await call_boto3(service_name="sts", operation_name="GetCallerIdentity")\n#'
    code = head + "x" * (MAX_CODE_CHARS - len(head))
    assert len(code) == MAX_CODE_CHARS
    assert replay(code, data, "us-east-1")["api_calls"][0]["status"] == "ok"


@pytest.mark.parametrize(
    "code", ["x = 1", "print('hi')", "call_boto3", "obj.call_boto3(service_name='a')", ""]
)
def test_no_call_boto3_is_rejected(data: ReplayData, code: str) -> None:
    with pytest.raises(ReplayError):
        replay(code, data, "us-east-1")


def test_null_byte_is_rejected(data: ReplayData) -> None:
    with pytest.raises(ReplayError):
        replay(
            'x = 1\x00\nawait call_boto3(service_name="sts", operation_name="X")', data, "us-east-1"
        )


@pytest.mark.parametrize(
    "code",
    ["(" * 100000, "[" * 100000, "-" * 100000 + "1", "x = " + "(" * 50000 + "1" + ")" * 50000],
)
def test_deeply_nested_code_does_not_crash(data: ReplayData, code: str) -> None:
    with pytest.raises(ReplayError):
        replay(code, data, "us-east-1")


def test_deeply_nested_literal_param_is_rejected(data: ReplayData) -> None:
    nested = "[" * 5000 + "]" * 5000
    code = f'await call_boto3(service_name="sts", operation_name="Get", params={{"a": {nested}}})'
    with pytest.raises(ReplayError):
        replay(code, data, "us-east-1")


def test_error_messages_do_not_echo_code(data: ReplayData) -> None:
    secret = "SECRET-TOKEN-xyz"
    for code in [
        f'await call_boto3(service_name="{secret}" + "a", operation_name="X")',
        f"def {secret}(:",
    ]:
        with pytest.raises(ReplayError) as info:
            replay(code, data, "us-east-1")
        assert secret not in str(info.value)


# 실행하지 않는다


def test_script_is_never_executed(data: ReplayData, tmp_path: Path) -> None:
    marker = tmp_path / "pwned"
    code = f"""
open(r"{marker}", "w").write("x")
__import__("os").system(r"touch {marker}")
import os
os.makedirs(r"{marker}.dir")
exec(r"open(r'{marker}', 'w')")
await call_boto3(service_name="sts", operation_name="GetCallerIdentity")
"""
    out = replay(code, data, "us-east-1")
    assert out["api_calls"][0]["status"] == "ok"
    assert not marker.exists()
    assert not (tmp_path / "pwned.dir").exists()


def test_names_used_in_code_are_not_defined_or_imported(data: ReplayData) -> None:
    code = """
import not_a_real_module_414
await call_boto3(service_name="sts", operation_name="GetCallerIdentity")
raise RuntimeError("boom")
"""
    assert replay(code, data, "us-east-1")["api_calls"][0]["status"] == "ok"


def test_module_has_no_dynamic_execution() -> None:
    tree = ast.parse(Path(mcp_replay.__file__).read_text(encoding="utf-8"))
    banned = {"exec", "eval", "compile", "__import__", "import_module", "run_path"}
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not names & banned
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not attrs & {"exec", "eval", "import_module", "run_path"}
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not imported & {"importlib", "runpy", "subprocess", "os"}


# 데이터 파일


def test_load_data_reads_fixture(data: ReplayData) -> None:
    assert isinstance(data, ReplayData)


@pytest.mark.parametrize(
    "name", ["replay_bad_format.json", "replay_unknown_key.json", "replay_duplicate.json"]
)
def test_load_data_rejects_bad_fixture(name: str) -> None:
    with pytest.raises(ReplayDataError):
        load_data(FIXTURES / name)


def test_duplicate_means_same_service_operation_region_params(tmp_path: Path) -> None:
    entry = {
        "service": "sts",
        "operation": "GetCallerIdentity",
        "region": "us-east-1",
        "response": 1,
    }
    other = {**entry, "params": {"a": 1}}
    load_data(_write(tmp_path, {"format": FORMAT, "responses": [entry, other]}))
    with pytest.raises(ReplayDataError):
        load_data(_write(tmp_path, {"format": FORMAT, "responses": [entry, dict(entry)]}))


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"format": FORMAT},
        {"format": FORMAT, "responses": {}},
        {"format": FORMAT, "responses": [], "extra": 1},
        {"format": FORMAT, "responses": [1]},
        {"format": FORMAT, "responses": [{"service": "a", "operation": "B"}]},
        {"format": FORMAT, "responses": [{"service": 1, "operation": "B", "response": {}}]},
        {"format": FORMAT, "responses": [{"service": "a", "operation": 1, "response": {}}]},
        {
            "format": FORMAT,
            "responses": [{"service": "a", "operation": "B", "region": 1, "response": {}}],
        },
        {
            "format": FORMAT,
            "responses": [{"service": "a", "operation": "B", "params": [], "response": {}}],
        },
        {"format": FORMAT, "responses": [{"service": "", "operation": "B", "response": {}}]},
    ],
)
def test_load_data_rejects_wrong_shapes(tmp_path: Path, payload: Any) -> None:
    with pytest.raises(ReplayDataError):
        load_data(_write(tmp_path, payload))


def test_load_data_rejects_missing_and_broken_files(tmp_path: Path) -> None:
    with pytest.raises(ReplayDataError):
        load_data(tmp_path / "missing.json")
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(ReplayDataError):
        load_data(broken)


def test_load_data_error_does_not_echo_contents(tmp_path: Path) -> None:
    secret = "SECRET-VALUE-414"
    path = _write(tmp_path, {"format": secret, "responses": []})
    with pytest.raises(ReplayDataError) as info:
        load_data(path)
    assert secret not in str(info.value)


# MCP 수준


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_server_lists_exactly_two_tools(data: ReplayData) -> None:
    async def go() -> Any:
        async with Client(build_server(data, "us-east-1")) as client:
            return (await client.list_tools()).tools

    tools = {tool.name: tool for tool in _run(go())}
    assert set(tools) == {"aws___run_script", "aws___get_tasks"}
    run_schema = tools["aws___run_script"].input_schema
    assert run_schema["required"] == ["code"]
    assert run_schema["properties"]["code"]["type"] == "string"
    tasks_schema = tools["aws___get_tasks"].input_schema
    assert tasks_schema["required"] == ["task_ids"]
    assert tasks_schema["properties"]["task_ids"]["type"] == "array"
    assert "poll_iteration" in tasks_schema["properties"]
    assert all(tool.description for tool in tools.values())


def test_run_script_returns_json_text_and_structured_content(data: ReplayData) -> None:
    code = 'await call_boto3(service_name="sts", operation_name="GetCallerIdentity")'

    async def go() -> Any:
        async with Client(build_server(data, "us-east-1")) as client:
            return await client.call_tool("aws___run_script", {"code": code})

    result = _run(go())
    assert not result.is_error
    body = json.loads(result.content[0].text)
    assert body["api_calls"] == [
        {"service": "sts", "operation": "GetCallerIdentity", "region": "us-east-1", "status": "ok"}
    ]
    assert body["return_value"][0]["Account"] == "111122223333"
    assert result.structured_content == body


def test_run_script_error_is_is_error_with_fixed_message(data: ReplayData) -> None:
    secret = "SECRET-TOKEN-xyz"
    code = f'v = "{secret}"\nawait call_boto3(service_name=v, operation_name="X")'

    async def go() -> Any:
        async with Client(build_server(data, "us-east-1")) as client:
            return await client.call_tool("aws___run_script", {"code": code})

    result = _run(go())
    assert result.is_error
    assert secret not in result.content[0].text
    assert len(result.content[0].text) < 200


def test_run_script_without_code_is_error(data: ReplayData) -> None:
    async def go() -> Any:
        async with Client(build_server(data, "us-east-1")) as client:
            return await client.call_tool("aws___run_script", {})

    assert _run(go()).is_error


def test_get_tasks_is_always_unknown_task(data: ReplayData) -> None:
    async def go() -> Any:
        async with Client(build_server(data, "us-east-1")) as client:
            first = await client.call_tool("aws___get_tasks", {"task_ids": ["t-1"]})
            second = await client.call_tool(
                "aws___get_tasks", {"task_ids": ["t-1"], "poll_iteration": 2}
            )
            return first, second

    for result in _run(go()):
        assert result.is_error
        assert "unknown task" in result.content[0].text


def test_meta_aws_region_overrides_default(data: ReplayData) -> None:
    code = 'await call_boto3(service_name="sts", operation_name="GetCallerIdentity")'

    async def go(meta: dict[str, Any] | None) -> Any:
        async with Client(build_server(data, "us-east-1")) as client:
            result = await client.call_tool("aws___run_script", {"code": code}, meta=meta)
            return json.loads(result.content[0].text)

    assert _run(go({"AWS_REGION": "ap-northeast-2"}))["api_calls"][0]["region"] == "ap-northeast-2"
    assert _run(go(None))["api_calls"][0]["region"] == "us-east-1"
    # 형식이 맞지 않는 값은 무시하고 기본 리전을 쓴다
    for bad in ("../etc", "", 5, "us east 1", "x" * 100):
        assert _run(go({"AWS_REGION": bad}))["api_calls"][0]["region"] == "us-east-1"


# 실행


def test_main_with_bad_data_returns_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert mcp_replay.main(["--data", str(tmp_path / "missing.json")]) == 2
    assert "data file error" in capsys.readouterr().err


def test_main_with_invalid_format_returns_2() -> None:
    assert mcp_replay.main(["--data", str(FIXTURES / "replay_bad_format.json")]) == 2


def test_main_requires_data_option() -> None:
    with pytest.raises(SystemExit) as info:
        mcp_replay.main([])
    assert info.value.code == 2


def test_main_has_no_host_option() -> None:
    with pytest.raises(SystemExit):
        mcp_replay.main(["--data", str(FIXTURES / "replay.json"), "--host", "0.0.0.0"])


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_streamable_http_serves_on_loopback(data: ReplayData) -> None:
    import uvicorn

    port = _free_port()
    config = mcp_replay.server_config(build_server(data, "us-east-1"), port)
    assert config.host == "127.0.0.1"
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 4
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        code = 'await call_boto3(service_name="sts", operation_name="GetCallerIdentity")'

        async def go() -> Any:
            async with Client(f"http://127.0.0.1:{port}/mcp") as client:
                return await client.call_tool("aws___run_script", {"code": code})

        result = _run(go())
        assert json.loads(result.content[0].text)["return_value"][0]["Account"] == "111122223333"
    finally:
        server.should_exit = True
        thread.join(timeout=4)
