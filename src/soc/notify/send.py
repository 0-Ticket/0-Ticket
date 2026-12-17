"""Slack 수신 웹훅 전송과 알림 본문(#489, D-113).

본문은 종류·대상 ID·심각도·시각·화면 링크만 담는다. 로그·LLM에서 온 문자열은 받지 않는다.
요청 라이브러리의 오류 문구(URL이 들어 있다)는 쓰지 않고 HTTP 상태나 예외 클래스 이름만 낸다.
응답 본문은 읽어도 남기지 않는다. 리다이렉트는 따라가지 않는다(D-039).
"""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from soc.notify.store import KINDS, L3, LABELS, UrlNotAllowed, check_webhook_url

_WEBHOOK_LOG_URL = re.compile(
    r"https://hooks\.slack\.com(?::443)?/services/[^\s\"'<>]+", re.IGNORECASE
)


class _WebhookLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        safe = _WEBHOOK_LOG_URL.sub("https://hooks.slack.com/services/[REDACTED]", message)
        if safe != message:
            # handler에 도달하기 전에 원래 URL을 args에서도 없앤다.
            record.msg, record.args = safe, ()
        return True


# httpx는 요청 URL을 INFO로 직접 기록한다. 레벨을 잠시 바꾸면 다른 워커와 경합하므로
# Slack 주소만 영구 필터링한다. 다른 요청 로그와 프로세스의 로깅 수준은 그대로 둔다.
logging.getLogger("httpx").addFilter(_WebhookLogFilter())


@dataclass(frozen=True)
class Outcome:
    ok: bool = False
    error: str | None = None  # http_<상태> | 예외 클래스 이름 | url_not_allowed
    retry: bool = False
    retry_after: int | None = None  # 429의 Retry-After(초). 없으면 지수 백오프


def backoff(attempts: int, first: int, maximum: int) -> int:
    """실패 n번째 뒤 대기(초). first에서 두 배씩 늘고 maximum을 넘지 않는다."""
    return min(first * 2 ** min(max(attempts, 1) - 1, 20), maximum)


def _time(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def event_text(
    kind: str, target_id: str, severity: int | None, occurred_at: datetime, base: str | None
) -> str:
    lines = [f"[0-Ticket] {LABELS[kind]}", f"ID: {target_id}"]
    if kind != L3 and severity is not None:
        lines.append(f"심각도: {severity}")
    lines.append(f"발생: {_time(occurred_at)}")
    if base:
        path = f"/tickets?selected={target_id}" if kind == L3 else f"/incidents/{target_id}"
        lines.append(f"링크: {base}{path}")
    return "\n".join(lines)


def summary_text(counts: Mapping[str, int], window_start: datetime, base: str | None) -> str:
    lines = [
        "[0-Ticket] 알림 한도 초과 요약",
        f"윈도우: {_time(window_start)}부터 1분",
        ", ".join(f"{LABELS[k]} {counts[k]}건" for k in KINDS if counts.get(k)),
    ]
    if base:
        lines.append(f"링크: {base}/incidents")
    return "\n".join(lines)


def _retry_after(value: str | None) -> int | None:
    return int(value) if value is not None and value.strip().isdigit() else None


def post(
    url: str, text: str, timeout: float, *, transport: httpx.BaseTransport | None = None
) -> Outcome:
    try:
        check_webhook_url(url)
    except UrlNotAllowed:
        return Outcome(error="url_not_allowed")
    try:
        with httpx.Client(
            transport=transport, timeout=timeout, follow_redirects=False, trust_env=False
        ) as client:
            response = client.post(url, json={"text": text})
    except httpx.HTTPError as exc:
        return Outcome(error=type(exc).__name__, retry=True)
    status = response.status_code
    if 200 <= status < 300:
        return Outcome(ok=True)
    error = f"http_{status}"
    if status == 429:
        return Outcome(
            error=error, retry=True, retry_after=_retry_after(response.headers.get("Retry-After"))
        )
    # 5xx만 다시 한다. 404·410과 그 밖의 3xx·4xx는 다시 보내도 같아 바로 포기한다
    return Outcome(error=error, retry=status >= 500)
