"""실행기 단계 notify의 알림 워커(#489, D-113).

poll: 켠 종류의 대상을 훑어 대기 행을 만들고(UNIQUE로 중복 없음), 보낼 때가 된 알림(e:<id>)과
요약(s:<id>)을 돌려준다. NOTIFY_MASTER_KEY가 없으면 훑지도 보내지도 않는다.
handle: 한 트랜잭션에서 대기 행과 그 웹훅 행을 FOR UPDATE SKIP LOCKED로 잡는다. 웹훅 행을 잡은
프로세스만 그 웹훅으로 보내므로 soc.agent와 soc.pipeline을 함께 띄워도 같은 알림이 두 번 나가지 않고
전송 간격·분당 한도가 프로세스 사이에서도 지켜진다. 보내기 직전에 대상 상태를 다시 확인한다.
알림 실패는 대기 행에만 남고 대상(Incident·Ticket)은 건드리지 않는다.
로그에는 대기 행 ID와 오류 종류만 남긴다(URL·대상 문자열 없음).
"""

import logging
import os
import time
from collections.abc import Callable
from typing import Any

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from soc.notify import secret, send, store

logger = logging.getLogger("soc.notify")


class NotifyWorker:
    stage = "notify"
    name = "notify"

    def __init__(
        self,
        database_url: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._database_url = database_url
        self._transport = transport
        self._sleep = sleep
        self._warned = False

    def poll(self, limit: int) -> list[str]:
        try:
            secret.require_master_key()
        except secret.MasterKeyError:
            if not self._warned:
                logger.warning("notify: %s가 없어 알림을 보내지 않는다", secret.MASTER_KEY_ENV)
                self._warned = True
            return []
        self._warned = False
        with psycopg.connect(self._database_url, autocommit=True) as conn:
            store.scan(conn)
            rows = conn.execute(store.DUE, {"n": limit}).fetchall()
        return [row[0] for row in rows]

    def handle(self, subject_id: str) -> None:
        kind, _, raw = subject_id.partition(":")
        with psycopg.connect(self._database_url, row_factory=dict_row) as conn:
            with conn.transaction():
                if kind == "e":
                    self._event(conn, int(raw))
                elif kind == "s":
                    self._summary(conn, int(raw))
                else:
                    raise ValueError("알 수 없는 알림 subject다")

    def _lock(self, conn: psycopg.Connection, table: str, row_id: int) -> tuple[Any, Any]:
        row = conn.execute(
            f"SELECT *, clock_timestamp() AS now FROM {table} WHERE id = %s AND status = 'pending'"
            " AND next_attempt_at <= now() FOR UPDATE SKIP LOCKED",
            (row_id,),
        ).fetchone()
        if row is None:
            return None, None
        if table == "notify_events":
            # 감지 이후 A→B로 바뀌어도 같은 발생 키의 대기 행을 재사용한다.
            # skipped로 끝내면 UNIQUE 때문에 B에 새 행을 만들 수 없다.
            rule = conn.execute(
                "SELECT webhook_id FROM notify_rules WHERE kind = %s FOR SHARE SKIP LOCKED",
                (row["kind"],),
            ).fetchone()
            if rule is None:
                return row, None  # 설정 변경 중이면 다음 poll에서 다시 확인한다.
            if rule["webhook_id"] is not None and rule["webhook_id"] != row["webhook_id"]:
                conn.execute(
                    "UPDATE notify_events SET webhook_id = %s WHERE id = %s",
                    (rule["webhook_id"], row_id),
                )
                row["webhook_id"] = rule["webhook_id"]
        webhook = conn.execute(
            "SELECT * FROM notify_webhooks WHERE id = %s FOR UPDATE SKIP LOCKED",
            (row["webhook_id"],),
        ).fetchone()
        return row, webhook  # webhook이 None이면 다른 프로세스가 그 웹훅으로 보내는 중이다

    def _event(self, conn: psycopg.Connection, event_id: int) -> None:
        event, webhook = self._lock(conn, "notify_events", event_id)
        if webhook is None:
            return
        settings = store.read_settings(conn)
        if (event["now"] - event["created_at"]).total_seconds() >= settings["expire_seconds"]:
            return _finish(conn, "notify_events", event_id, "failed", "expired")
        if not store.is_current(conn, event["kind"], event["target_id"], event["occurrence"]):
            return _finish(conn, "notify_events", event_id, "skipped", None)
        sent = conn.execute(
            "SELECT count(*) AS n FROM notify_events WHERE webhook_id = %s AND status = 'sent'"
            " AND finished_at > clock_timestamp() - make_interval(secs => %s)",
            (webhook["id"], store.WINDOW_SECONDS),
        ).fetchone()["n"]
        if sent >= settings["per_minute_limit"]:
            return _summarize(conn, event)
        text = send.event_text(
            event["kind"],
            event["target_id"],
            event["severity"],
            event["occurred_at"],
            settings["ui_base_url"],
        )
        outcome = self._send(conn, webhook, settings, text)
        _record(conn, "notify_events", event, settings, outcome)

    def _summary(self, conn: psycopg.Connection, summary_id: int) -> None:
        summary, webhook = self._lock(conn, "notify_summaries", summary_id)
        if webhook is None:
            return
        settings = store.read_settings(conn)
        age = (summary["now"] - summary["window_start"]).total_seconds() - store.WINDOW_SECONDS
        if age >= settings["expire_seconds"]:
            return _finish(conn, "notify_summaries", summary_id, "failed", "expired")
        text = send.summary_text(
            summary["counts"], summary["window_start"], settings["ui_base_url"]
        )
        outcome = self._send(conn, webhook, settings, text)
        _record(conn, "notify_summaries", summary, settings, outcome)

    def _send(
        self, conn: psycopg.Connection, webhook: dict[str, Any], settings: dict[str, Any], text: str
    ) -> send.Outcome:
        if webhook["last_sent_at"] is not None:
            wait = conn.execute(
                "SELECT extract(epoch FROM %s + make_interval(secs => %s) - clock_timestamp())"
                " AS wait",
                (webhook["last_sent_at"], settings["send_gap_seconds"]),
            ).fetchone()["wait"]
            if wait > 0:
                self._sleep(float(wait))
        url = secret.decrypt(webhook["url_encrypted"])
        outcome = send.post(url, text, settings["send_timeout_seconds"], transport=self._transport)
        conn.execute(
            "UPDATE notify_webhooks SET last_sent_at = clock_timestamp() WHERE id = %s",
            (webhook["id"],),
        )
        return outcome


def _finish(
    conn: psycopg.Connection, table: str, row_id: int, status: str, error: str | None
) -> None:
    conn.execute(
        f"UPDATE {table} SET status = %s, last_error = COALESCE(%s, last_error),"
        " finished_at = clock_timestamp() WHERE id = %s",
        (status, error, row_id),
    )
    if status == "failed":
        logger.warning("notify %s id=%d 포기(%s)", table, row_id, error)


def _record(
    conn: psycopg.Connection,
    table: str,
    row: dict[str, Any],
    settings: dict[str, Any],
    outcome: send.Outcome,
) -> None:
    attempts = row["attempts"] + 1
    conn.execute(f"UPDATE {table} SET attempts = %s WHERE id = %s", (attempts, row["id"]))
    if outcome.ok:
        conn.execute(f"UPDATE {table} SET last_error = NULL WHERE id = %s", (row["id"],))
        return _finish(conn, table, row["id"], "sent", None)
    if not outcome.retry or attempts >= settings["max_attempts"]:
        return _finish(conn, table, row["id"], "failed", outcome.error)
    delay = (
        outcome.retry_after
        if outcome.retry_after is not None
        else send.backoff(attempts, settings["retry_first_seconds"], settings["retry_max_seconds"])
    )
    conn.execute(
        f"UPDATE {table} SET last_error = %s,"
        " next_attempt_at = clock_timestamp() + make_interval(secs => %s) WHERE id = %s",
        (outcome.error, delay, row["id"]),
    )


def _summarize(conn: psycopg.Connection, event: dict[str, Any]) -> None:
    """한도를 넘은 알림을 이 윈도우의 요약에 센다. 요약은 윈도우가 끝난 뒤 한 건 나간다."""
    summary = conn.execute(
        "INSERT INTO notify_summaries (webhook_id, window_start, counts, next_attempt_at)"
        " SELECT %(w)s, w, %(one)s, w + make_interval(secs => %(len)s)"
        " FROM date_trunc('minute', clock_timestamp()) AS w"
        " ON CONFLICT (webhook_id, window_start) DO UPDATE SET counts = notify_summaries.counts"
        " || jsonb_build_object(%(k)s::text,"
        " COALESCE((notify_summaries.counts ->> %(k)s::text)::int, 0) + 1)"
        " RETURNING id",
        {
            "w": event["webhook_id"],
            "one": Jsonb({event["kind"]: 1}),
            "len": store.WINDOW_SECONDS,
            "k": event["kind"],
        },
    ).fetchone()
    conn.execute(
        "UPDATE notify_events SET summary_id = %s WHERE id = %s", (summary["id"], event["id"])
    )
    _finish(conn, "notify_events", event["id"], "summarized", None)


def build_worker(config: dict[str, Any]) -> NotifyWorker:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise ValueError("DATABASE_URL이 필요하다")
    return NotifyWorker(database_url)
