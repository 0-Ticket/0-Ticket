"""Slack 알림 설정(#489, D-113): 이벤트 종류, 운영 값 범위, 주소 검사, 훑는 쿼리, 설정 읽기·저장.

웹훅 URL은 암호문으로만 저장하고 응답·변경 기록·예외 메시지에 넣지 않는다(끝 4자만 응답에 낸다).
"""

import uuid
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import psycopg
from psycopg.rows import dict_row

from soc.agent.llm_store import SettingsError
from soc.notify import secret

AWAITING = "incident_awaiting_review"
HELD = "incident_held"
L3 = "l3_threat"
# 고정 목록. 순서는 응답 순서다. L3 Ticket은 Alert가 없어 심각도가 늘 0이라 하한을 받지 않는다
KINDS = (AWAITING, HELD, L3)
LABELS = {AWAITING: "Incident 승인 대기", HELD: "Incident 분석 보류", L3: "L3 위협 확인"}

# 운영 값: (기본, 하한, 상한). 화면은 이 범위 안에서만 바꾼다. 0314의 DEFAULT와 같다
LIMITS: dict[str, tuple[int, int, int]] = {
    "send_timeout_seconds": (5, 1, 30),
    "max_attempts": (5, 1, 10),
    "retry_first_seconds": (10, 1, 300),
    "retry_max_seconds": (600, 10, 3600),
    "expire_seconds": (1800, 300, 86400),
    "per_minute_limit": (10, 1, 60),
    "send_gap_seconds": (1, 1, 10),
}
WINDOW_SECONDS = 60  # 분당 한도와 요약 윈도우. 화면에서 바꾸지 않는다
_URL_MAX = 2000
_FORBIDDEN = set(" \t\r\n<>|\"'`\\")

__all__ = ["SettingsError"]


class UrlNotAllowed(ValueError):
    """주소를 받지 않는다. 메시지에 주소를 넣지 않는다."""


# 주소


def _parts(url: Any) -> Any:
    if not isinstance(url, str) or len(url) > _URL_MAX or _FORBIDDEN & set(url):
        raise UrlNotAllowed("주소 형식이 틀렸다")
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - 형식이 틀린 포트는 여기서 ValueError다
    except ValueError:
        raise UrlNotAllowed("주소 형식이 틀렸다") from None
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise UrlNotAllowed("주소 형식이 틀렸다")
    return parts


def check_webhook_url(url: Any) -> str:
    """Slack 수신 웹훅 주소(https://hooks.slack.com/services/…)만 받는다."""
    parts = _parts(url)
    if (
        parts.scheme != "https"
        or parts.hostname != "hooks.slack.com"
        or parts.port not in (None, 443)
        or not parts.path.startswith("/services/")
        or len(parts.path) <= len("/services/")
    ):
        raise UrlNotAllowed("Slack 수신 웹훅 주소가 아니다")
    return url


def check_ui_base_url(url: Any) -> str | None:
    """화면 주소. 서버는 이 주소로 요청하지 않고 알림 링크에만 쓴다. 빈 값은 링크 없음이다."""
    if url is None or url == "":
        return None
    parts = _parts(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise UrlNotAllowed("화면 주소 형식이 틀렸다")
    return url.rstrip("/")


def check_limits(values: Mapping[str, Any]) -> None:
    bad = [
        key
        for key, (_, low, high) in LIMITS.items()
        if type(values.get(key)) is not int or not low <= values[key] <= high
    ]
    if bad:
        raise SettingsError(422, "notify_value_out_of_range", fields=bad)
    if values["retry_first_seconds"] > values["retry_max_seconds"]:
        raise SettingsError(
            422, "notify_value_out_of_range", fields=["retry_first_seconds", "retry_max_seconds"]
        )


# 훑는 쿼리. 열: kind, target_id, occurrence, webhook_id, severity, occurred_at.
# 켠 종류만, 하한 이상만 낸다. 보내기 직전 재확인도 같은 쿼리로 한다(is_current)

_SEVERITY = "COALESCE(i.assessed_severity, i.severity)"
_RULE = (
    "JOIN notify_rules r ON r.kind = '{kind}' AND r.enabled AND r.webhook_id IS NOT NULL"
    " AND (r.min_severity IS NULL OR {severity} >= r.min_severity)"
)
_HELD_AT = "i.details -> 'l2_analyze' -> 'held_at'"
SELECTS = {
    AWAITING: (
        f"SELECT r.kind, i.id AS target_id, i.analysis_round::text AS occurrence, r.webhook_id,"
        f" {_SEVERITY} AS severity, i.updated_at AS occurred_at FROM incidents i "
        + _RULE.format(kind=AWAITING, severity=_SEVERITY)
        + " WHERE i.status = 'awaiting_review'"
    ),
    HELD: (
        "SELECT r.kind, i.id AS target_id, (i.details -> 'l2_analyze' ->> 'held_at') AS occurrence,"
        " r.webhook_id,"
        f" {_SEVERITY} AS severity,"
        f" to_timestamp(({_HELD_AT})::text::numeric / 1000) AS occurred_at FROM incidents i "
        + _RULE.format(kind=HELD, severity=_SEVERITY)
        + f" WHERE i.status = 'held' AND jsonb_typeof({_HELD_AT}) = 'number'"
    ),
    # L3 Ticket은 상태로 범위가 좁혀지지 않아(곧 linked가 된다) 알림 만료 시간 안에 생긴 것만 본다
    L3: (
        "SELECT r.kind, t.id AS target_id, t.id AS occurrence, r.webhook_id,"
        " NULL::smallint AS severity, t.created_at AS occurred_at FROM tickets t "
        + _RULE.format(kind=L3, severity="0")
        + " WHERE t.origin = 'l3' AND t.status <> 'closed' AND t.created_at > now()"
        " - (SELECT make_interval(secs => expire_seconds) FROM notify_settings)"
    ),
}
SCAN = {
    kind: "INSERT INTO notify_events"
    " (kind, target_id, occurrence, webhook_id, severity, occurred_at) "
    + query
    + " ON CONFLICT (kind, target_id, occurrence) DO NOTHING"
    for kind, query in SELECTS.items()
}
DUE = (
    "(SELECT 'e:' || id AS subject, next_attempt_at FROM notify_events"
    " WHERE status = 'pending' AND next_attempt_at <= now() ORDER BY next_attempt_at LIMIT %(n)s)"
    " UNION ALL"
    " (SELECT 's:' || id, next_attempt_at FROM notify_summaries"
    " WHERE status = 'pending' AND next_attempt_at <= now() ORDER BY next_attempt_at LIMIT %(n)s)"
    " ORDER BY next_attempt_at LIMIT %(n)s"
)
# 실행 계획 확인용(tests/test_notify_db.py)
SCAN_PLANS = {
    **SELECTS,
    "due": "SELECT id FROM notify_events WHERE status = 'pending' AND next_attempt_at <= now()"
    " ORDER BY next_attempt_at LIMIT 20",
}


def scan(conn: psycopg.Connection) -> None:
    for query in SCAN.values():
        conn.execute(query)


def is_current(conn: psycopg.Connection, kind: str, target_id: str, occurrence: str) -> bool:
    """대상이 아직 같은 상태이고 그 종류가 켜져 있으며 하한 이상인가."""
    (row,) = _rows(
        conn,
        f"SELECT EXISTS (SELECT 1 FROM ({SELECTS[kind]}) c"
        " WHERE c.target_id = %s AND c.occurrence = %s) AS current",
        (target_id, occurrence),
    )
    return bool(row["current"])


# 읽기


def _ms(value: Any) -> int | None:
    return None if value is None else int(value.timestamp() * 1000)


def _rows(conn: psycopg.Connection, query: str, params: Any = ()) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(query, params).fetchall()


def read_settings(conn: psycopg.Connection) -> dict[str, Any]:
    (row,) = _rows(conn, f"SELECT ui_base_url, {', '.join(LIMITS)} FROM notify_settings")
    return dict(row)


def list_rules(conn: psycopg.Connection) -> list[dict[str, Any]]:
    rows = _rows(
        conn,
        "SELECT r.*, u.username AS updated_by_name FROM notify_rules r"
        " LEFT JOIN users u ON u.id = r.updated_by",
    )
    by_kind = {row["kind"]: row for row in rows}
    return [
        {
            "kind": kind,
            "enabled": by_kind[kind]["enabled"],
            "min_severity": by_kind[kind]["min_severity"],
            "webhook_id": _str(by_kind[kind]["webhook_id"]),
            "accepts_min_severity": kind != L3,
            "updated_at": _ms(by_kind[kind]["updated_at"]),
            "updated_by": by_kind[kind]["updated_by_name"],
        }
        for kind in KINDS
    ]


def list_webhooks(conn: psycopg.Connection, webhook_id: str | None = None) -> list[dict[str, Any]]:
    rows = _rows(
        conn,
        "SELECT w.*, u.username AS updated_by_name FROM notify_webhooks w"
        " LEFT JOIN users u ON u.id = w.updated_by"
        " WHERE %(id)s::uuid IS NULL OR w.id = %(id)s::uuid ORDER BY w.name",
        {"id": webhook_id},
    )
    items = []
    for row in rows:
        try:
            hint = secret.url_hint(secret.decrypt(row["url_encrypted"]))
        except secret.MasterKeyError:
            hint = None
        items.append(
            {
                "id": str(row["id"]),
                "name": row["name"],
                "url_hint": hint,
                "created_at": _ms(row["created_at"]),
                "updated_at": _ms(row["updated_at"]),
                "updated_by": row["updated_by_name"],
            }
        )
    return items


def failures(conn: psycopg.Connection) -> dict[str, Any]:
    """포기한 알림·요약 건수와 마지막 오류 종류(HTTP 상태나 예외 클래스 이름). 전체와 웹훅별."""
    rows = _rows(
        conn,
        "SELECT webhook_id, count(*) AS failed,"
        " (array_agg(last_error ORDER BY finished_at DESC))[1] AS last_error,"
        " max(finished_at) AS last_failed_at FROM ("
        " SELECT webhook_id, last_error, finished_at FROM notify_events WHERE status = 'failed'"
        " UNION ALL SELECT webhook_id, last_error, finished_at FROM notify_summaries"
        " WHERE status = 'failed') f GROUP BY GROUPING SETS ((), (webhook_id))"
        " ORDER BY webhook_id NULLS FIRST",
    )
    total, by_webhook = rows[0], rows[1:]

    def item(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "failed": row["failed"],
            "last_error": row["last_error"],
            "last_failed_at": _ms(row["last_failed_at"]),
        }

    return {
        **item(total),
        "by_webhook": [{"webhook_id": str(r["webhook_id"]), **item(r)} for r in by_webhook],
    }


# 저장


def _str(value: Any) -> str | None:
    return None if value is None else str(value)


def _record(
    conn: psycopg.Connection,
    actor: str | None,
    action: str,
    target: str | None,
    fields: list[str],
) -> None:
    conn.execute(
        "INSERT INTO notify_changes (changed_by, action, target, fields) VALUES (%s, %s, %s, %s)",
        (actor, action, target, fields),
    )


def _url_error() -> SettingsError:
    return SettingsError(422, "notify_url_not_allowed")


def save_settings(conn: psycopg.Connection, actor: str | None, values: Mapping[str, Any]) -> None:
    try:
        ui_base_url = check_ui_base_url(values.get("ui_base_url"))
    except UrlNotAllowed:
        raise _url_error() from None
    check_limits(values)
    new = {"ui_base_url": ui_base_url, **{key: values[key] for key in LIMITS}}
    with conn.transaction():
        old = read_settings(conn)
        changed = [key for key in new if new[key] != old[key]]
        if not changed:
            return
        conn.execute(
            "UPDATE notify_settings SET "
            + ", ".join(f"{key} = %({key})s" for key in new)
            + ", updated_at = clock_timestamp(), updated_by = %(actor)s",
            {**new, "actor": actor},
        )
        _record(conn, actor, "settings_update", None, changed)


def _uuid(value: Any) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def save_rule(
    conn: psycopg.Connection,
    actor: str | None,
    kind: str,
    *,
    enabled: bool,
    min_severity: int | None,
    webhook_id: str | None,
) -> None:
    if kind not in KINDS:
        raise SettingsError(404, "not_found")
    if kind == L3 and min_severity is not None:
        raise SettingsError(422, "notify_severity_not_supported")
    if min_severity is not None and (type(min_severity) is not int or not 0 <= min_severity <= 6):
        raise SettingsError(422, "invalid_body", fields=["min_severity"])
    if enabled and webhook_id is None:
        raise SettingsError(422, "notify_webhook_required")
    with conn.transaction():
        if webhook_id is not None:
            webhook_id = _uuid(webhook_id)
            if (
                webhook_id is None
                or conn.execute(
                    "SELECT 1 FROM notify_webhooks WHERE id = %s", (webhook_id,)
                ).fetchone()
                is None
            ):
                raise SettingsError(422, "notify_webhook_not_found")
        (old,) = _rows(conn, "SELECT * FROM notify_rules WHERE kind = %s FOR UPDATE", (kind,))
        new = {"enabled": enabled, "min_severity": min_severity, "webhook_id": webhook_id}
        changed = [key for key in new if new[key] != _str_or(old[key])]
        if not changed:
            return
        conn.execute(
            "UPDATE notify_rules SET enabled = %(enabled)s, min_severity = %(min_severity)s,"
            " webhook_id = %(webhook_id)s, updated_at = clock_timestamp(), updated_by = %(actor)s"
            " WHERE kind = %(kind)s",
            {**new, "actor": actor, "kind": kind},
        )
        _record(conn, actor, "rule_update", kind, changed)


def _str_or(value: Any) -> Any:
    return str(value) if isinstance(value, uuid.UUID) else value


def _encrypted(url: str) -> str:
    try:
        check_webhook_url(url)
    except UrlNotAllowed:
        raise _url_error() from None
    return secret.encrypt(url)


def create_webhook(conn: psycopg.Connection, actor: str | None, name: str, url: str) -> str:
    stored = _encrypted(url)
    try:
        with conn.transaction():
            (row,) = _rows(
                conn,
                "INSERT INTO notify_webhooks (name, url_encrypted, created_by, updated_by)"
                " VALUES (%s, %s, %s, %s) RETURNING id",
                (name, stored, actor, actor),
            )
            webhook_id = str(row["id"])
            _record(conn, actor, "webhook_create", webhook_id, ["name", "url"])
    except psycopg.errors.UniqueViolation:
        raise SettingsError(409, "notify_name_taken") from None
    return webhook_id


def _locked(conn: psycopg.Connection, webhook_id: str) -> dict[str, Any]:
    rows = _rows(conn, "SELECT * FROM notify_webhooks WHERE id = %s FOR UPDATE", (webhook_id,))
    if not rows:
        raise SettingsError(404, "not_found")
    return rows[0]


def update_webhook(
    conn: psycopg.Connection, actor: str | None, webhook_id: str, name: str, url: str | None
) -> None:
    """이름을 바꾸거나 URL을 새로 받는다. URL이 없으면 저장한 것을 그대로 둔다."""
    stored = _encrypted(url) if url is not None else None
    try:
        with conn.transaction():
            old = _locked(conn, webhook_id)
            changed = (["name"] if name != old["name"] else []) + (["url"] if stored else [])
            if not changed:
                return
            conn.execute(
                "UPDATE notify_webhooks SET name = %s, url_encrypted = %s,"
                " updated_at = clock_timestamp(), updated_by = %s WHERE id = %s",
                (name, stored or old["url_encrypted"], actor, webhook_id),
            )
            _record(conn, actor, "webhook_update", webhook_id, changed)
    except psycopg.errors.UniqueViolation:
        raise SettingsError(409, "notify_name_taken") from None


def delete_webhook(conn: psycopg.Connection, actor: str | None, webhook_id: str) -> None:
    """이벤트 줄이 가리키면 막는다(llm_in_use 선례). 지우면 그 웹훅의 대기 행·요약도 지워진다."""
    with conn.transaction():
        _locked(conn, webhook_id)
        used = {
            row["kind"]
            for row in _rows(
                conn,
                "SELECT kind FROM notify_rules WHERE webhook_id = %s FOR UPDATE",
                (webhook_id,),
            )
        }
        if used:
            kinds = [kind for kind in KINDS if kind in used]
            raise SettingsError(409, "notify_webhook_in_use", kinds=kinds)
        conn.execute("DELETE FROM notify_webhooks WHERE id = %s", (webhook_id,))
        _record(conn, actor, "webhook_delete", webhook_id, [])
