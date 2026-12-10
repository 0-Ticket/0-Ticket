"""DB에 둔 LLM 연결(#446, D-009·D-101): 키 암호화, base URL 검사, 읽기와 저장.

키와 주소는 예외 메시지에 넣지 않는다.
"""

import ipaddress
import os
import socket
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import psycopg
from cryptography.fernet import Fernet, InvalidToken
from psycopg.rows import dict_row

from soc.agent.types import TASK_NAMES

MASTER_KEY_ENV = "LLM_MASTER_KEY"
_CONNECT_TIMEOUT = 5

# 실행기 워커 -> (단계, 그 워커가 부르는 작업). 실행기의 대기 판단과 상태 API가 같이 쓴다
WORKERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "normalize": ("normalize", ()),
    "ticketing": ("ticketing", ()),
    "l1_judge": ("l1", ("l1_alert_triage", "l1_ticket_judgment")),
    "l2_ticket_index": ("l2", ()),
    "l2_branch": ("l2", ("l2_classify",)),
    "l2_analyze": ("l2", ("l2_investigate", "l2_report")),
    "case_index": ("l2", ()),
    "l3_hunt_hypothesize": ("l3", ("l3_hypothesize",)),
    "l3_hunt_verify": ("l3", ("l3_verify",)),
    "event_llm": ("norm", ("norm_event",)),  # 이벤트 LLM 정규화(#424)
}
# 워커 사이의 순서(앞, 뒤, 선 설명). 설정 화면의 순서도가 그린다(#447)
EDGES: tuple[tuple[str, str, str | None], ...] = (
    ("normalize", "ticketing", None),
    ("normalize", "event_llm", None),
    ("ticketing", "l1_judge", None),
    ("l1_judge", "l2_ticket_index", None),
    ("l2_ticket_index", "l2_branch", None),
    ("l2_branch", "l2_analyze", None),
    ("l2_analyze", "case_index", "사람 승인"),
    ("l3_hunt_hypothesize", "l3_hunt_verify", None),
    ("l3_hunt_verify", "l2_ticket_index", None),
)
# 작업 이름이 연결 키가 아닌 것(개발용 dev_l1)
_ALIASES = {"l1_e2e_probe": "l1_alert_triage"}


class LLMConfigError(Exception):
    """연결 설정이 없거나 쓸 수 없다. 메시지에 주소·키를 넣지 않는다."""


class NotConfigured(LLMConfigError):
    pass


class MasterKeyError(LLMConfigError):
    pass


class UrlNotAllowed(LLMConfigError):
    pass


class SettingsError(Exception):
    """저장 요청을 거부한다. API가 status와 {"error": code, ...}로 바꾼다."""

    def __init__(self, status: int, code: str, /, **extra: Any) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.extra = extra


@dataclass(frozen=True)
class LLMConnection:
    base_url: str
    model: str
    api_key: str | None = field(repr=False)


# 키


def _fernet(environ: Mapping[str, str] | None = None) -> Fernet:
    value = (os.environ if environ is None else environ).get(MASTER_KEY_ENV)
    try:
        return Fernet(value or "")
    except ValueError:
        raise MasterKeyError(f"환경변수 {MASTER_KEY_ENV}가 없거나 형식이 틀렸다") from None


def require_master_key() -> None:
    _fernet()


def encrypt(api_key: str, environ: Mapping[str, str] | None = None) -> str:
    return _fernet(environ).encrypt(api_key.encode()).decode()


def decrypt(stored: str, environ: Mapping[str, str] | None = None) -> str:
    try:
        return _fernet(environ).decrypt(stored.encode()).decode()
    except InvalidToken:
        raise MasterKeyError(f"{MASTER_KEY_ENV}로 저장한 키를 풀지 못했다") from None


def key_hint(api_key: str | None) -> str | None:
    """끝 4자. 짧은 키는 4자도 많아 내지 않는다."""
    return api_key[-4:] if api_key and len(api_key) >= 12 else None


# base URL


def _resolve(host: str, port: int) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def _split(url: str) -> tuple[str, str, int]:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise UrlNotAllowed("base URL 형식이 틀렸다") from None
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise UrlNotAllowed("base URL 형식이 틀렸다")
    return parts.scheme, parts.hostname, port or (443 if parts.scheme == "https" else 80)


def is_local(url: str, allowed: Iterable[str]) -> bool:
    """[llm] allowed_local_hosts의 host:port인가."""
    _, host, port = _split(url)
    return f"{host}:{port}" in {str(item).lower() for item in allowed}


def check_base_url(
    url: str,
    allowed: Iterable[str],
    *,
    resolve: Callable[[str, int], list[str]] | None = None,
) -> bool:
    """허용 목록의 로컬 주소면 True, 공인 IP로만 풀리는 https면 False. 그 밖에는 UrlNotAllowed."""
    if is_local(url, allowed):
        return True
    scheme, host, port = _split(url)
    if scheme != "https":
        raise UrlNotAllowed("https 주소만 쓴다")
    try:
        # shortcut: 접속할 때 이름을 다시 풀어 DNS 리바인딩은 못 막는다. 필요해지면 IP를 고정한다
        addresses = [ipaddress.ip_address(a) for a in (resolve or _resolve)(host, port)]
    except (OSError, ValueError):
        raise UrlNotAllowed("base URL의 주소를 확인하지 못했다") from None
    for address in addresses:
        address = getattr(address, "ipv4_mapped", None) or address
        if not address.is_global or address.is_multicast:
            raise UrlNotAllowed("공인 주소가 아니다")
    if not addresses:
        raise UrlNotAllowed("base URL의 주소를 확인하지 못했다")
    return False


# 읽기


def _connect(database_url: str) -> psycopg.Connection:
    return psycopg.connect(
        database_url, connect_timeout=_CONNECT_TIMEOUT, autocommit=True, row_factory=dict_row
    )


def _connection(row: Mapping[str, Any]) -> LLMConnection:
    stored = row["api_key_encrypted"]
    return LLMConnection(row["base_url"], row["model"], decrypt(stored) if stored else None)


def load_connection(database_url: str, task: str) -> LLMConnection:
    """작업에 연결된 LLM. run마다 읽고 캐시하지 않는다."""
    slot = _ALIASES.get(task, task)
    with _connect(database_url) as conn:
        row = conn.execute(
            "SELECT c.* FROM llm_slots s JOIN llm_connections c ON c.id = s.llm_id"
            " WHERE s.slot = %s",
            (slot,),
        ).fetchone()
    if row is None:
        raise NotConfigured(f"LLM 미설정: {slot}")
    return _connection(row)


def ready_slots(database_url: str) -> set[str]:
    """연결돼 있고 키를 풀 수 있는 작업."""
    with _connect(database_url) as conn:
        return ready_in(conn)


def ready_in(conn: psycopg.Connection) -> set[str]:
    """ready_slots와 같다. 모델은 부르지 않는다."""
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            "SELECT s.slot, c.api_key_encrypted FROM llm_slots s"
            " JOIN llm_connections c ON c.id = s.llm_id"
        ).fetchall()
    ready = set()
    for row in rows:
        try:
            if row["api_key_encrypted"]:
                decrypt(row["api_key_encrypted"])
        except MasterKeyError:
            continue
        ready.add(row["slot"])
    return ready


def slot_map(conn: psycopg.Connection) -> dict[str, str]:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute("SELECT slot, llm_id FROM llm_slots").fetchall()
    return {row["slot"]: str(row["llm_id"]) for row in rows}


def list_connections(conn: psycopg.Connection, llm_id: str | None = None) -> list[dict[str, Any]]:
    """API 응답 모양. 키는 끝자리만 낸다."""
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            "SELECT c.*, u.username AS updated_by_name FROM llm_connections c"
            " LEFT JOIN users u ON u.id = c.updated_by"
            " WHERE %(id)s::uuid IS NULL OR c.id = %(id)s::uuid ORDER BY c.name",
            {"id": llm_id},
        ).fetchall()
    slots = slot_map(conn)
    items = []
    for row in rows:
        try:
            hint = key_hint(_connection(row).api_key)
        except MasterKeyError:
            hint = None
        items.append(
            {
                "id": str(row["id"]),
                "name": row["name"],
                "base_url": row["base_url"],
                "model": row["model"],
                "key_hint": hint,
                "slots": [t for t in TASK_NAMES if slots.get(t) == str(row["id"])],
                "created_at": int(row["created_at"].timestamp() * 1000),
                "updated_at": int(row["updated_at"].timestamp() * 1000),
                "updated_by": row["updated_by_name"],
            }
        )
    return items


# 저장


def _row(conn: psycopg.Connection, llm_id: str, *, lock: bool = False) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            "SELECT * FROM llm_connections WHERE id = %s" + (" FOR UPDATE" if lock else ""),
            (llm_id,),
        ).fetchone()
    if row is None:
        raise SettingsError(404, "not_found")
    return row


def _refuse_taken(conn: psycopg.Connection, slots: set[str], llm_id: str | None) -> None:
    taken = sorted(s for s, owner in slot_map(conn).items() if s in slots and owner != llm_id)
    if taken:
        raise SettingsError(409, "llm_slot_taken", slots=taken)


def candidate(
    conn: psycopg.Connection,
    config: Mapping[str, Any],
    llm_id: str | None,
    base_url: str,
    model: str,
    api_key: str | None,
) -> LLMConnection:
    """확인·저장에 쓸 연결. 저장한 키는 base URL이 그대로일 때만 다시 쓴다."""
    allowed = config["llm"].get("allowed_local_hosts", ())
    try:
        if not api_key and llm_id:
            row = _row(conn, llm_id)
            if row["base_url"] == base_url and row["api_key_encrypted"]:
                api_key = decrypt(row["api_key_encrypted"])
        if not api_key and not is_local(base_url, allowed):
            raise SettingsError(422, "llm_key_required")
        check_base_url(base_url, allowed)
    except UrlNotAllowed:
        raise SettingsError(422, "llm_url_not_allowed") from None
    return LLMConnection(base_url, model, api_key or None)


def _record(
    conn: psycopg.Connection,
    actor: str | None,
    action: str,
    llm_id: str,
    name: str,
    *,
    slot: str | None = None,
    fields: Iterable[str] = (),
) -> None:
    conn.execute(
        "INSERT INTO llm_changes (changed_by, action, llm_id, llm_name, slot, fields)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        (actor, action, llm_id, name, slot, list(fields)),
    )


def save(
    conn: psycopg.Connection,
    config: Mapping[str, Any],
    actor: str | None,
    llm_id: str | None,
    *,
    name: str,
    base_url: str,
    model: str,
    api_key: str | None,
    slots: Iterable[str],
    check: Callable[..., Any],
    take: bool = False,
) -> str:
    """등록(llm_id=None)·수정. 소목차까지 한 트랜잭션이다. take는 개발용 시드만 쓴다.

    주소·모델·키가 바뀌거나 소목차가 늘 때만 연결을 확인한다. 확인은 트랜잭션 밖에서 한다.
    """
    wanted = set(slots)
    if wanted - set(TASK_NAMES):
        raise SettingsError(422, "invalid_body", fields=["slots"])
    with conn.transaction():
        old = _row(conn, llm_id) if llm_id else None
        had = {s for s, owner in slot_map(conn).items() if owner == llm_id}
        if not take:
            _refuse_taken(conn, wanted, llm_id)
    changed = (
        ["base_url", "model", "api_key"]
        if old is None
        else [
            field_name
            for field_name, differs in (
                ("base_url", base_url != old["base_url"]),
                ("model", model != old["model"]),
                ("api_key", bool(api_key)),
            )
            if differs
        ]
    )
    if changed or wanted - had:
        with conn.transaction():
            connection = candidate(conn, config, llm_id, base_url, model, api_key)
        result = check(config, connection, sorted(wanted))
        if result.failure:
            raise SettingsError(
                422,
                "llm_check_failed",
                failure=result.failure,
                status=result.status,
                message=result.message,
            )
    if api_key:
        stored = encrypt(api_key)
    else:  # 주소가 바뀌면 옛 키를 남기지 않는다
        stored = old["api_key_encrypted"] if old and old["base_url"] == base_url else None
    try:
        with conn.transaction():
            if old is None:
                llm_id = str(
                    conn.cursor(row_factory=dict_row)
                    .execute(
                        "INSERT INTO llm_connections (name, base_url, model, api_key_encrypted,"
                        " created_by, updated_by) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                        (name, base_url, model, stored, actor, actor),
                    )
                    .fetchone()["id"]
                )
                _record(conn, actor, "create", llm_id, name, fields=changed)
            else:
                if _row(conn, llm_id, lock=True)["updated_at"] != old["updated_at"]:
                    raise SettingsError(409, "llm_changed")
                conn.execute(
                    "UPDATE llm_connections SET name = %s, base_url = %s, model = %s,"
                    " api_key_encrypted = %s, updated_at = clock_timestamp(), updated_by = %s"
                    " WHERE id = %s",
                    (name, base_url, model, stored, actor, llm_id),
                )
                fields = (["name"] if name != old["name"] else []) + changed
                if fields:
                    _record(conn, actor, "update", llm_id, name, fields=fields)
            if take:
                for slot, owner in slot_map(conn).items():
                    if slot in wanted and owner != llm_id:
                        conn.execute("DELETE FROM llm_slots WHERE slot = %s", (slot,))
                        owner_name = _row(conn, owner)["name"]
                        _record(conn, actor, "unassign", owner, owner_name, slot=slot)
            for slot in sorted(had - wanted):
                conn.execute("DELETE FROM llm_slots WHERE slot = %s", (slot,))
                _record(conn, actor, "unassign", llm_id, name, slot=slot)
            for slot in sorted(wanted - had):
                conn.execute("INSERT INTO llm_slots (slot, llm_id) VALUES (%s, %s)", (slot, llm_id))
                _record(conn, actor, "assign", llm_id, name, slot=slot)
    except psycopg.errors.UniqueViolation as exc:
        if exc.diag.table_name == "llm_slots":
            raise SettingsError(409, "llm_slot_taken", slots=sorted(wanted - had)) from None
        raise SettingsError(409, "llm_name_taken") from None
    return llm_id


def delete(conn: psycopg.Connection, actor: str, llm_id: str) -> None:
    try:
        with conn.transaction():
            row = _row(conn, llm_id, lock=True)
            conn.execute("DELETE FROM llm_connections WHERE id = %s", (llm_id,))
            _record(conn, actor, "delete", llm_id, row["name"])
    except psycopg.errors.ForeignKeyViolation:
        raise SettingsError(409, "llm_in_use") from None
