"""SIEM 조회 도구(#212): query_siem, count_siem.

수집(#218)과 같은 ELK에 [tools.siem]의 url_env·api_key_env가 가리키는 환경변수
(ELK_URL·ELK_API_KEY)로 접속한다. SIEM 연결·프로필(D-021)이 생기면 그것으로 바꾼다.
키는 읽기 전용 API 키다(D-010).

- 도구가 부르는 API는 POST /<대상 index>/_search 하나다. PIT·scroll·쓰기 API는 부르지 않는다.
- 근거 발급 워커는 fetch_document로 GET /<index>/_doc/<id>를 하나 더 부른다(#382). 도구가 아니라서
  모델은 부를 수 없고, 접속·마감·크기 상한 규칙은 _request 한 곳을 도구와 함께 쓴다.
- 모델은 쿼리를 쓰지 않는다. 대상 이름·필터 인자만 고르고, 도구가 bool.filter(range + term) dict를
  만든다. 필드 이름은 아래 상수에서만 고르고, 모델이 준 값은 term 값 자리에만 들어간다.
- 대상 이름과 대상별 필터·반환 필드는 코드 상수다(도구 설명과 enum이 정적이라). 설정
  [[tools.siem.targets]]는 이름에 index·time_field만 붙인다.
- HTTP는 httpx(D-039). 리다이렉트는 따라가지 않고, 요청 단위 timeout과 별도로 전체 마감 시간을 본다.
  응답은 스트리밍으로 받으며 압축을 푼 바이트가 상한을 넘으면 끊는다.
- 결과는 ELK 원본 필드(ECS)다. OCSF로 정규화하지 않는다. result_kind는 aggregate다(핸들러가 모양과
  한도를 정하고, 인용은 call_id만). 응답 본문·주소·키·쿼리는 오류 문구와 details에 넣지 않는다.
- 핸들러는 동기 httpx로 부른다. 레지스트리가 호출마다 전용 데몬 스레드에서 돌려
  이벤트 루프를 막지 않는다(D-055).
"""

import ipaddress
import json
import os
import re
import ssl
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote

import httpx

from soc.ids import siem_ref_key
from soc.tools.internal import SORT_ARG, TIME_RANGE_ARGS, check_time_range
from soc.tools.registry import (
    CUT_MARK,
    Arg,
    CallContext,
    ToolConfigError,
    ToolError,
    ToolSpec,
    dumped_len,
    shorten_record,
)
from soc.unstorable import escape_unstorable_text, escape_unstorable_values

# evidence는 소스를 가리지 않는 대상이다(#382). ECS 공통 필드만 쓰고 event.module로 좁힌다.
TARGET_NAMES = ("alerts", "web_access", "cloudtrail", "evidence")
# 필터 인자 이름 → ELK 필드. keyword·숫자·ip 타입 필드만 둔다(term·terms가 그대로 맞는다).
FILTERS: dict[str, str] = {
    "source_ip": "source.ip",
    "destination_ip": "destination.ip",
    "user_name": "user.name",
    "host_name": "host.name",
    "url_path": "url.path",
    "http_method": "http.request.method",
    "status_code": "http.response.status_code",
    "event_action": "event.action",
    "cloud_account_id": "cloud.account.id",
    # Elastic Security 알럿 필드(ECS 아님). 실제 매핑 확정은 #208
    "rule_name": "kibana.alert.rule.name",
    "alert_severity": "kibana.alert.severity",
    # 소스 구분 없는 대상에서 소스를 좁히는 ECS 필드(#382)
    "event_module": "event.module",
    "event_dataset": "event.dataset",
}
IP_FILTERS = ("source_ip", "destination_ip")
TARGET_FILTERS: dict[str, tuple[str, ...]] = {
    "alerts": (
        "rule_name",
        "alert_severity",
        "source_ip",
        "destination_ip",
        "user_name",
        "host_name",
    ),
    "web_access": (
        "source_ip",
        "destination_ip",
        "url_path",
        "http_method",
        "status_code",
        "user_name",
        "host_name",
    ),
    "cloudtrail": ("source_ip", "user_name", "event_action", "cloud_account_id"),
    # 소스 고유 필드는 두지 않는다. 소스는 event_module·event_dataset로 좁힌다(#382)
    "evidence": (
        "source_ip",
        "destination_ip",
        "user_name",
        "host_name",
        "url_path",
        "http_method",
        "status_code",
        "event_module",
        "event_dataset",
    ),
}
# query_siem이 돌려주는 _source 필드(시각 필드는 설정의 time_field를 앞에 더한다)
TARGET_FIELDS: dict[str, tuple[str, ...]] = {
    "alerts": (
        "kibana.alert.rule.name",
        "kibana.alert.severity",
        "kibana.alert.risk_score",
        "kibana.alert.reason",
        "kibana.alert.workflow_status",
        "source.ip",
        "destination.ip",
        "user.name",
        "host.name",
        "event.action",
    ),
    "web_access": (
        "source.ip",
        "destination.ip",
        "url.path",
        "url.query",
        "http.request.method",
        "http.response.status_code",
        "http.response.body.bytes",
        "user_agent.original",
        "user.name",
        "host.name",
    ),
    "cloudtrail": (
        "event.action",
        "event.provider",
        "event.outcome",
        "source.ip",
        "user.name",
        "user_agent.original",
        "cloud.account.id",
        "cloud.region",
    ),
    # 소스에 관계없이 ECS에 있는 것만. 소스 고유 필드는 발급한 원문(get_raw)에서 본다(#382)
    "evidence": (
        "event.module",
        "event.dataset",
        "event.action",
        "event.outcome",
        "source.ip",
        "destination.ip",
        "user.name",
        "host.name",
        "url.path",
        "url.query",
        "http.request.method",
        "http.response.status_code",
        "user_agent.original",
        "message",
    ),
}
MAX_FILTERS = 5
TOP_N = 10
# query_siem 결과의 문자열 값 하나. 모델에게 가는 직렬화 길이(양쪽 따옴표와 자른 표시 포함)다(#281)
FIELD_MAX_CHARS = 300
FIELD_MAX_ITEMS = 10  # query_siem 결과의 목록 값 하나의 원소 수
# 히트 하나의 몫 = (결과 한도 - 빈 본문) / min(히트 수, HIT_SHARE_MAX). 몫을 넘는 히트는 먼저 줄인다
HIT_SHARE_MAX = 3
VALUE_MAX_CHARS = 120  # count_siem 결과의 값 하나
TRACK_TOTAL_HITS = 10_000
SOURCE_NAME = "siem"
SCHEMA_NAME = "ecs"
SEARCH_MAX = 200

# 조회 대상 index는 URL 경로(/<index>/_search)에 들어간다. 경로·질의를 바꾸는 /, ?, #, 공백을
# 받지 않고 _로 시작하는 이름(_all 등 API 이름)도 받지 않는다(#218과 같은 규칙). 여러 대상은 쉼표.
_INDEX = re.compile(r"[A-Za-z0-9.*,:+-][A-Za-z0-9._*,:+-]*")
_FIELD = re.compile(r"[A-Za-z0-9@_][A-Za-z0-9@._-]*")
_TIMEOUT_KEYS = ("connect_timeout_seconds", "read_timeout_seconds", "deadline_seconds")


def _filter_args() -> tuple[Arg, ...]:
    args = []
    for name, field in FILTERS.items():
        if name in IP_FILTERS:
            arg = Arg(
                name,
                "string",
                min_length=1,
                max_length=64,
                pattern=r"[0-9A-Fa-f:./]+",
                description=f"{field}: IP 주소 또는 CIDR(정확히 일치)",
            )
        elif name == "status_code":
            arg = Arg(
                name, "integer", minimum=100, maximum=599, description=f"{field}: HTTP 응답 코드"
            )
        elif name == "http_method":
            arg = Arg(
                name,
                "string",
                min_length=1,
                max_length=16,
                pattern="[A-Za-z]+",
                description=f"{field}: HTTP 메서드(정확히 일치, 예: GET)",
            )
        elif name == "alert_severity":
            arg = Arg(
                name,
                "string",
                enum=("low", "medium", "high", "critical"),
                description=f"{field}: 알럿 심각도",
            )
        else:
            arg = Arg(
                name,
                "string",
                min_length=1,
                max_length=SEARCH_MAX,
                description=f"{field}: 정확히 일치",
            )
        args.append(arg)
    return tuple(args)


TARGET_ARG = Arg(
    "target",
    "string",
    required=True,
    enum=TARGET_NAMES,
    description="조회 대상 이름. 대상마다 쓸 수 있는 필터가 다르다(도구 설명 참고)",
)
FILTER_ARGS = _filter_args()
FIELD_ARG = Arg(
    "field",
    "string",
    required=True,
    enum=tuple(FILTERS),
    description="건수를 셀 필드(필터 인자 이름). 고른 대상에서 쓸 수 있는 것만",
)


def _target_lines() -> str:
    return "\n".join(f"- {name}: 필터 {', '.join(TARGET_FILTERS[name])}" for name in TARGET_NAMES)


_COMMON_DESCRIPTION = (
    "결과는 SIEM(ELK)의 원본 필드 이름(ECS)이다. OCSF로 정규화하지 않았다. "
    "kibana.alert.*는 ECS가 아니라 Elastic Security 필드다. "
    "필터는 한 번에 최대 5개이고 모두 정확히 일치(AND)다. 시간은 start_ms 이상 end_ms 미만이다. "
    "결과는 이 호출의 call_id로만 인용한다(siem_ref는 인용할 수 없다).\n"
    "대상과 쓸 수 있는 필터:\n"
)


# 설정


def _check_config(tools_config: Mapping[str, Any]) -> None:
    """[[tools.siem.targets]]의 이름을 검사한다. 틀리면 실행이 provider_error로 끝난다.

    index·time_field 형식과 접속 설정은 호출할 때 검사한다(failed, reason=config).
    """
    siem = tools_config.get("siem", {})
    if not isinstance(siem, Mapping):
        raise ToolConfigError("[tools.siem]이 표가 아니다")
    targets = siem.get("targets", [])
    if not isinstance(targets, list):
        raise ToolConfigError("[[tools.siem.targets]]가 목록이 아니다")
    names = []
    for target in targets:
        if not isinstance(target, Mapping) or target.get("name") not in TARGET_NAMES:
            raise ToolConfigError("[[tools.siem.targets]]에 코드에 없는 대상 이름이 있다")
        names.append(target["name"])
    if len(names) != len(set(names)):
        raise ToolConfigError("[[tools.siem.targets]]에 같은 이름이 두 번 있다")


def _configured_targets(tools_config: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    siem = tools_config.get("siem", {})
    targets = siem.get("targets", []) if isinstance(siem, Mapping) else []
    return {t["name"]: t for t in targets if isinstance(t, Mapping) and "name" in t}


def _target(args: Mapping[str, Any], tools_config: Mapping[str, Any]) -> tuple[str, str]:
    """(index, time_field). 형식이 틀리면 failed(config)."""
    target = _configured_targets(tools_config)[args["target"]]
    index, time_field = target.get("index"), target.get("time_field")
    if not isinstance(index, str) or not _INDEX.fullmatch(index):
        raise ToolError("failed", reason="config")
    if not isinstance(time_field, str) or not _FIELD.fullmatch(time_field):
        raise ToolError("failed", reason="config")
    return index, time_field


def _positive(siem: Mapping[str, Any], key: str) -> float:
    value = siem.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise ToolError("failed", reason="config")
    return value


def _connection(siem: Mapping[str, Any]) -> tuple[str, str]:
    """(ELK 주소, API 키). 없거나 주소가 틀리면 unavailable(config)."""
    url_env, key_env = siem.get("url_env"), siem.get("api_key_env")
    url = os.environ.get(url_env) if isinstance(url_env, str) and url_env else None
    key = os.environ.get(key_env) if isinstance(key_env, str) and key_env else None
    if not url or not key:
        raise ToolError("unavailable", reason="config")
    try:
        parsed = httpx.URL(url)
    except Exception:  # 주소 모양이 아니다. 메시지에 주소가 들어 있을 수 있어 남기지 않는다
        raise ToolError("unavailable", reason="config") from None
    if parsed.scheme not in ("http", "https") or not parsed.host or parsed.userinfo:
        raise ToolError("unavailable", reason="config")
    return url, key


def _verify(siem: Mapping[str, Any]) -> ssl.SSLContext | bool:
    """httpx.Client의 verify 값(#264). ca_cert_path가 비었거나 없으면 True(기본 신뢰 저장소).

    값이 있으면 그 CA 파일만 믿는 SSLContext다. 문자열이 아니거나 파일을 PEM 인증서로 읽지 못하면
    failed(config)이고 요청은 나가지 않는다. 경로는 details에 넣지 않는다.
    """
    path = siem.get("ca_cert_path", "")
    if not isinstance(path, str):
        raise ToolError("failed", reason="config")
    if not path:
        return True
    try:
        return ssl.create_default_context(cafile=path)
    except OSError:  # FileNotFoundError, IsADirectoryError, ssl.SSLError(PEM 아님)
        raise ToolError("failed", reason="config") from None


# 인자 검사


def _used_filters(args: Mapping[str, Any]) -> list[str]:
    return [name for name in FILTERS if args.get(name) is not None]


def _check(args: dict[str, Any], tools_config: Mapping[str, Any]) -> None:
    check_time_range(args, tools_config)
    if args["target"] not in _configured_targets(tools_config):
        raise ToolError("invalid_argument", "target_not_configured", "target")  # 설정에서 뺀 대상
    allowed = TARGET_FILTERS[args["target"]]
    used = _used_filters(args)  # FILTERS 상수의 이름만 담긴다(모델이 보낸 키가 아니다)
    for name in used:
        if name not in allowed:
            raise ToolError("invalid_argument", "filter_not_allowed", name)
    if len(used) > MAX_FILTERS:
        raise ToolError("invalid_argument", "too_many_filters")
    for name in IP_FILTERS:
        if args.get(name) is not None:
            try:
                ipaddress.ip_network(args[name], strict=False)
            except ValueError:
                raise ToolError("invalid_argument", "ip_format", name) from None
    if "field" in args and args["field"] not in allowed:
        raise ToolError("invalid_argument", "field_not_allowed", "field")


# 쿼리


def _query(args: Mapping[str, Any], time_field: str) -> dict[str, Any]:
    time_range = {"gte": args["start_ms"], "lt": args["end_ms"], "format": "epoch_millis"}
    filters: list[dict[str, Any]] = [{"range": {time_field: time_range}}]
    for name in _used_filters(args):
        filters.append({"term": {FILTERS[name]: args[name]}})
    return {"bool": {"filter": filters}}


# HTTP


Clock = Callable[[], float]


def _search(
    ctx: CallContext,
    index: str,
    body: dict[str, Any],
    transport: httpx.BaseTransport | None,
    clock: Clock,
) -> dict[str, Any]:
    """POST /<index>/_search 한 번. JSON 객체를 돌려주거나 ToolError를 낸다."""
    siem = ctx.tools_config.get("siem", {})
    if not isinstance(siem, Mapping):
        raise ToolError("failed", reason="config")
    return _request(siem, "POST", f"/{index}/_search", body, transport, clock)


def _request(
    siem: Mapping[str, Any],
    method: str,
    path: str,
    body: dict[str, Any] | None,
    transport: httpx.BaseTransport | None,
    clock: Clock,
) -> dict[str, Any]:
    """요청 한 번. JSON 객체를 돌려주거나 ToolError를 낸다.

    도구(POST _search)와 근거 발급 워커(GET _doc)가 같이 쓴다(#382). 리다이렉트를 따라가지 않고,
    요청 단위 timeout과 별도로 전체 마감 시간을 보며, 압축을 푼 바이트가 상한을 넘으면 끊는다.
    오류 문구와 reason에는 주소·키·응답 본문을 넣지 않는다.
    """
    connect, read, deadline = (_positive(siem, key) for key in _TIMEOUT_KEYS)
    max_bytes = _positive(siem, "max_bytes")
    url, key = _connection(siem)
    verify = _verify(siem)
    timeout = httpx.Timeout(read, connect=connect)
    data = bytearray()
    started = clock()
    try:
        with httpx.Client(
            base_url=url,
            headers={"Authorization": f"ApiKey {key}"},
            timeout=timeout,
            follow_redirects=False,
            verify=verify,
            transport=transport,
        ) as client:
            sent = {} if body is None else {"json": body}
            with client.stream(method, path, follow_redirects=False, **sent) as response:
                if response.status_code in (401, 403):
                    raise ToolError("failed", reason="auth")
                if not 200 <= response.status_code < 300:
                    raise ToolError("failed", reason="http_status")
                for chunk in response.iter_bytes():
                    data += chunk
                    if len(data) > max_bytes:
                        raise ToolError("failed", reason="too_large")
                    if clock() - started > deadline:
                        raise ToolError("timeout")
    except httpx.TimeoutException:
        raise ToolError("timeout") from None
    except httpx.HTTPError:
        # 연결 실패, 프로토콜 오류, 압축 해제 오류. 메시지에 주소가 들어 있을 수 있어 남기지 않는다
        raise ToolError("unavailable", reason="network") from None
    try:
        parsed = json.loads(data)
    except (ValueError, RecursionError):
        raise ToolError("failed", reason="response_shape") from None
    if not isinstance(parsed, dict):
        raise ToolError("failed", reason="response_shape")
    return parsed


def fetch_document(
    siem: Mapping[str, Any],
    index: str,
    doc_id: str,
    *,
    transport: httpx.BaseTransport | None = None,
    clock: Clock = time.monotonic,
) -> dict[str, Any]:
    """문서 한 건을 통째로 가져온다(#382). 도구가 아니라 근거 발급 워커가 부른다.

    인덱스와 문서 ID는 도구 세션이 모은 맵(`ToolSession.siem_refs`)의 값이다. 저장 키
    `siem_ref`는 `_index`·`_id`로 되돌릴 수 없어(`soc.ids.siem_ref_key`) 쌍을 받아야 한다.

    도구와 달리 값을 자르지 않는다. 불변 사본을 만드는 것이 목적이다.

    Args:
        siem: 설정의 [tools.siem].
        index: 문서가 든 실제 인덱스 이름(별칭·패턴이 아니다).
        doc_id: ELK가 준 원래 `_id`. 저장 키가 아니다. 경로에 넣을 때 퍼센트 인코딩한다.

    Returns:
        `{"_index", "_id", "_source"}`. 수집이 `raw_records.original_text`에 넣는 모양과 같아
        `soc.ingest.quarantine.serialize_original`을 그대로 쓸 수 있다.

    Raises:
        ToolError: 설정·인자 오류, 접속 실패, 404, `found: false`, 모양이 다른 응답.
    """
    if not isinstance(siem, Mapping):
        raise ToolError("failed", reason="config")
    # 맵의 값은 히트 하나의 _index라 늘 구체 이름이다. 쉼표·와일드카드는 _doc 경로에 쓸 수 없다.
    if not index or not _INDEX.fullmatch(index) or index.startswith("_"):
        raise ToolError("invalid_argument", "index_format")
    if "," in index or "*" in index:
        raise ToolError("invalid_argument", "index_format")
    if not doc_id:
        raise ToolError("invalid_argument", "doc_id")
    path = f"/{index}/_doc/{quote(doc_id, safe='')}"
    data = _request(siem, "GET", path, None, transport, clock)
    if data.get("found") is not True:
        raise ToolError("failed", reason="not_found")
    got_index, got_id, source = data.get("_index"), data.get("_id"), data.get("_source")
    if not isinstance(got_index, str) or not got_index or got_index.startswith("_"):
        raise _shape_error()
    if not isinstance(got_id, str) or not got_id or not isinstance(source, dict):
        raise _shape_error()
    return {"_index": got_index, "_id": got_id, "_source": source}


def _shape_error() -> ToolError:
    return ToolError("failed", reason="response_shape")


def _total(data: Mapping[str, Any]) -> tuple[int, str]:
    outer = data.get("hits")
    total = outer.get("total") if isinstance(outer, dict) else None
    if not isinstance(total, dict):
        raise _shape_error()
    value, relation = total.get("value"), total.get("relation")
    if isinstance(value, bool) or not isinstance(value, int) or relation not in ("eq", "gte"):
        raise _shape_error()
    return value, relation


# 결과 모양


_MISSING = object()


def _lookup(source: Any, parts: list[str]) -> Any:
    """점 경로 값을 찾는다.

    중첩된 키({"source": {"ip": …}})와 점이 든 키({"source.ip": …})를 함께 본다.
    """
    if not parts:
        return source
    if not isinstance(source, dict):
        return _MISSING
    for size in range(len(parts), 0, -1):
        key = ".".join(parts[:size])
        if key in source:
            found = _lookup(source[key], parts[size:])
            if found is not _MISSING:
                return found
    return _MISSING


def _cut_string(value: str) -> str:
    """직렬화 길이(자른 표시 포함)가 FIELD_MAX_CHARS 이하인 가장 긴 앞부분에 표시를 붙인다."""
    low, high = 0, min(len(value), FIELD_MAX_CHARS)  # 한 글자는 직렬화해도 1자 이상이다
    while low < high:
        mid = (low + high + 1) // 2
        if dumped_len(value[:mid] + CUT_MARK) <= FIELD_MAX_CHARS:
            low = mid
        else:
            high = mid - 1
    return value[:low] + CUT_MARK


def _cap(value: Any, path: str, cut: list[str]) -> Any:
    """문자열은 직렬화 길이 FIELD_MAX_CHARS, 목록은 FIELD_MAX_ITEMS개로 자르고 경로를 cut에 적는다.

    글자 수가 아니라 dumped_len으로 잰다. 큰따옴표·<·>·제어 문자의 이스케이프가 늘리는 길이를
    여기서 막는다. 경로만 적고 값은 적지 않는다.
    """
    if isinstance(value, str):
        value = escape_unstorable_text(value)
        # 글자 수가 한도를 넘으면 따옴표 2자를 더해 항상 넘으므로 긴 값은 직렬화하지 않는다
        if len(value) <= FIELD_MAX_CHARS and dumped_len(value) <= FIELD_MAX_CHARS:
            return value
        cut.append(path)
        return _cut_string(value)
    if isinstance(value, list):
        if len(value) > FIELD_MAX_ITEMS:
            cut.append(path)
        return [_cap(item, f"{path}[{i}]", cut) for i, item in enumerate(value[:FIELD_MAX_ITEMS])]
    if isinstance(value, dict):
        return {k: _cap(v, f"{path}.{k}", cut) for k, v in value.items()}
    return value


def _hit(hit: Any, fields: tuple[str, ...]) -> tuple[dict[str, Any], tuple[str, str]]:
    """(모델에게 보일 히트, (_index, _id)). 쌍은 원문 한 건을 가져올 때 쓴다(#382)."""
    if not isinstance(hit, dict):
        raise _shape_error()
    index, doc_id = hit.get("_index"), hit.get("_id")
    if not isinstance(index, str) or not index or not isinstance(doc_id, str) or not doc_id:
        raise _shape_error()
    source = hit.get("_source", {})
    if not isinstance(source, dict):
        raise _shape_error()
    picked: dict[str, Any] = {}
    cut: list[str] = []
    for field in fields:
        value = _lookup(source, field.split("."))
        if value is not _MISSING:
            picked[field] = _cap(value, field, cut)
    shaped: dict[str, Any] = {"siem_ref": siem_ref_key(f"{index}/{doc_id}"), "fields": picked}
    if cut:
        shaped["truncated_fields"] = cut
    return shaped, (index, doc_id)


def _query_siem(
    args: dict[str, Any], ctx: CallContext, transport: httpx.BaseTransport | None, clock: Clock
) -> dict[str, Any]:
    index, time_field = _target(args, ctx.tools_config)
    fields = (time_field, *(f for f in TARGET_FIELDS[args["target"]] if f != time_field))
    order = "asc" if args.get("sort") == "time_asc" else "desc"
    request = {
        "size": args["limit"],
        "query": _query(args, time_field),
        "sort": [{time_field: {"order": order, "unmapped_type": "date"}}],
        "_source": list(fields),
        "track_total_hits": TRACK_TOTAL_HITS,
    }
    data = _search(ctx, index, request, transport, clock)
    total, relation = _total(data)
    raw_hits = data["hits"].get("hits")
    if not isinstance(raw_hits, list):
        raise _shape_error()
    shaped_hits = [_hit(hit, fields) for hit in raw_hits]
    hits = [shaped for shaped, _ in shaped_hits]
    # 저장 키 -> (_index, _id). 아래에서 실제로 보인 히트만 ctx.siem_docs에 넣는다.
    pairs = {shaped["siem_ref"]: pair for shaped, pair in shaped_hits}
    shown: list[dict[str, Any]] = []
    body: dict[str, Any] = {
        "source": SOURCE_NAME,
        "schema": SCHEMA_NAME,
        "target": args["target"],
        "total": total,
        "total_relation": relation,
        "hits": shown,
        "truncated": False,
        "omitted": 0,
    }
    if not hits:
        return body
    # 1. 몫을 넘는 히트는 뒤에서 빼기 전에 줄인다. 긴 히트 하나 때문에 한도에 들어갈 다른 히트가
    #    빠지지 않게 한다. 줄이지 못하면 siem_ref만 남긴다(문서가 있었음을 알린다).
    budget = _hit_budget(ctx, body, len(hits))
    for hit in hits:
        fitted, changed = _fit_to_share(hit, budget)
        shown.append(fitted)
        body["truncated"] = body["truncated"] or changed
    # 2. JSON 중간은 자르지 않는다. 뒤 히트부터 뺀다.
    while shown and not ctx.fits(body):
        shown.pop()
        body["truncated"] = True
        body["omitted"] = len(hits) - len(shown)
    # 3. 하나도 못 남았으면 첫 히트의 siem_ref만이라도 보인다. 그것도 안 들어가면 0건이다.
    if not shown:
        shown.append(_siem_ref_only(hits[0]))
        body["omitted"] = len(hits) - 1
        if not ctx.fits(body):
            shown.clear()
            body["omitted"] = len(hits)
    # 모델에게 보인 히트만 적는다. 뒤에서 빠진 히트는 인용할 수 없다.
    ctx.siem_docs.update({hit["siem_ref"]: pairs[hit["siem_ref"]] for hit in shown})
    return body


def _hit_budget(ctx: CallContext, body: dict[str, Any], count: int) -> int:
    """히트 하나가 쓸 수 있는 직렬화 길이. (한도 - 빈 본문) / min(히트 수, HIT_SHARE_MAX)다.

    빈 본문은 call_id와 머리 칸, hits: [], truncated: true, omitted: <히트 수>다. 히트 사이
    쉼표 한 자를 뺀다. 히트가 하나면 한도 전체가 몫이다.
    """
    empty = {"call_id": ctx.call_id, **body, "hits": [], "truncated": True, "omitted": count}
    return (ctx.max_result_chars - dumped_len(empty)) // min(count, HIT_SHARE_MAX) - 1


def _siem_ref_only(hit: dict[str, Any]) -> dict[str, Any]:
    """내용을 볼 수 없는 히트. 값은 하나도 없고 siem_ref와 fields_omitted 표시만 있다."""
    return {"siem_ref": hit["siem_ref"], "fields": {}, "fields_omitted": True}


def _fit_to_share(hit: dict[str, Any], budget: int) -> tuple[dict[str, Any], bool]:
    """(몫 안에 든 히트, 몫 때문에 바꿨는지). 긴 문자열부터 줄이고 안 되면 siem_ref만 남긴다."""
    if dumped_len(hit) <= budget:
        return hit, False
    already = hit.get("truncated_fields", [])

    def fits(fields: dict[str, Any], paths: list[str]) -> bool:
        merged = already + [p for p in paths if p not in already]
        return dumped_len({**hit, "fields": fields, "truncated_fields": merged}) <= budget

    shortened, paths = shorten_record(hit["fields"], (), fits)
    if shortened is None:
        return _siem_ref_only(hit), True
    merged = already + [p for p in paths if p not in already]
    return {**hit, "fields": shortened, "truncated_fields": merged}, True


def _bucket(bucket: Any) -> dict[str, Any]:
    if not isinstance(bucket, dict):
        raise _shape_error()
    value, count = bucket.get("key"), bucket.get("doc_count")
    if isinstance(count, bool) or not isinstance(count, int):
        raise _shape_error()
    value = escape_unstorable_values(value)
    entry: dict[str, Any] = {"value": value, "count": count}
    if isinstance(value, str) and len(value) > VALUE_MAX_CHARS:
        entry["value"] = value[:VALUE_MAX_CHARS] + CUT_MARK
        entry["value_truncated"] = True
    return entry


def _count_siem(
    args: dict[str, Any], ctx: CallContext, transport: httpx.BaseTransport | None, clock: Clock
) -> dict[str, Any]:
    index, time_field = _target(args, ctx.tools_config)
    request = {
        "size": 0,
        "query": _query(args, time_field),
        "aggs": {"top": {"terms": {"field": FILTERS[args["field"]], "size": TOP_N}}},
        "track_total_hits": True,
    }
    data = _search(ctx, index, request, transport, clock)
    total, _ = _total(data)
    aggs = data.get("aggregations")
    top = aggs.get("top") if isinstance(aggs, dict) else None
    if not isinstance(top, dict) or not isinstance(top.get("buckets"), list):
        raise _shape_error()
    other = top.get("sum_other_doc_count", 0)
    if isinstance(other, bool) or not isinstance(other, int):
        raise _shape_error()
    buckets = [_bucket(b) for b in top["buckets"][:TOP_N]]
    body: dict[str, Any] = {
        "source": SOURCE_NAME,
        "schema": SCHEMA_NAME,
        "target": args["target"],
        "field": args["field"],
        "total": total,
        "buckets": buckets,
        "other_count": other,
        "truncated": False,
    }
    # 건수가 가장 적은(마지막) 항목부터 빼고, 뺀 건수는 other_count에 더한다.
    while buckets and not ctx.fits(body):
        body["other_count"] += buckets.pop()["count"]
        body["truncated"] = True
    return body


def siem_tools(
    transport: httpx.BaseTransport | None = None, clock: Clock = time.monotonic
) -> tuple[ToolSpec, ToolSpec]:
    """(query_siem, count_siem).

    transport·clock은 테스트가 바꿔 끼운다(기본: 실제 네트워크와 time.monotonic).
    """

    def query_handler(args: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        return _query_siem(args, ctx, transport, clock)

    def count_handler(args: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        return _count_siem(args, ctx, transport, clock)

    query_siem = ToolSpec(
        name="query_siem",
        description=(
            "SIEM(ELK)에서 시간 범위 안의 문서를 찾는다. 대상마다 정해진 필드만 돌려준다. "
            "히트마다 siem_ref(저장 키: <_index>/<_id>를 JSON 이스케이프한 값)와 fields가 있다. "
            "긴 값은 줄이고 줄인 필드 경로를 truncated_fields에 적는다. 히트가 너무 커서 값을 "
            "보일 수 없으면 siem_ref와 fields_omitted: true만 있다. 문서는 있었지만 내용을 "
            "볼 수 없었다는 뜻이다. omitted는 한도 때문에 빠진 히트 수다. "
            + _COMMON_DESCRIPTION
            + _target_lines()
        ),
        handler=query_handler,
        bundle="siem",
        result_kind="aggregate",
        limit_argument="limit",
        args=(TARGET_ARG, *TIME_RANGE_ARGS, *FILTER_ARGS, SORT_ARG),
        check=_check,
        check_config=_check_config,
    )
    count_siem = ToolSpec(
        name="count_siem",
        description=(
            "SIEM(ELK)에서 시간 범위 안의 문서를 field 값별로 세어 상위 10개와 건수, 전체 건수, "
            "나머지 건수(other_count)를 돌려준다. " + _COMMON_DESCRIPTION + _target_lines()
        ),
        handler=count_handler,
        bundle="siem",
        result_kind="aggregate",
        args=(TARGET_ARG, *TIME_RANGE_ARGS, FIELD_ARG, *FILTER_ARGS),
        check=_check,
        check_config=_check_config,
    )
    return query_siem, count_siem
