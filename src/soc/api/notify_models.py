"""Slack 알림 설정 API의 요청·응답(#489, D-113). 웹훅 URL은 요청에만 있고 응답에는 끝 4자만 있다.

시각은 다른 API처럼 epoch 밀리초다. 화면(#490)이 이 모양을 생성 타입으로 읽는다.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, SecretStr, ValidationInfo

from soc.agent.llm_store import SettingsError


def _integer(value: object, info: ValidationInfo) -> int:
    # Pydantic의 기본 int 변환보다 먼저 검사한다. 문자열·실수·bool은 정수가 아니다.
    if type(value) is not int:
        raise SettingsError(422, "notify_value_out_of_range", fields=[info.field_name])
    return value


NotifyInteger = Annotated[int, BeforeValidator(_integer)]

Name = Annotated[str, Field(min_length=1, max_length=100)]
WebhookUrl = Annotated[SecretStr, Field(min_length=1, max_length=2000)]
NotifyKind = Literal["incident_awaiting_review", "incident_held", "l3_threat"]
NotifyLimitKey = Literal[
    "send_timeout_seconds",
    "max_attempts",
    "retry_first_seconds",
    "retry_max_seconds",
    "expire_seconds",
    "per_minute_limit",
    "send_gap_seconds",
]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NotifyWebhookCreateBody(_Model):
    name: Name
    url: WebhookUrl


class NotifyWebhookUpdateBody(_Model):
    name: Name
    url: WebhookUrl | None = None  # 없으면 저장한 URL을 그대로 둔다. 바꾸려면 새로 입력한다


class NotifyWebhookItem(_Model):
    id: str
    name: str
    url_hint: str | None  # URL 끝 4자. 마스터 키로 풀지 못하면 null
    created_at: int
    updated_at: int
    updated_by: str | None


class NotifyWebhookList(_Model):
    items: list[NotifyWebhookItem]


class NotifyRuleBody(_Model):
    enabled: bool
    min_severity: NotifyInteger | None = None  # 0~6, null은 하한 없음. L3는 null만 받는다
    webhook_id: str | None = None  # 켤 때는 필요하다


class NotifyRuleItem(_Model):
    kind: NotifyKind
    enabled: bool
    min_severity: int | None
    webhook_id: str | None
    accepts_min_severity: bool  # 심각도 하한을 받는 종류인가(l3_threat은 false)
    updated_at: int
    updated_by: str | None


class NotifyRuleList(_Model):
    items: list[NotifyRuleItem]


class NotifySettingsBody(_Model):
    """전체 교체. 운영 값은 bounds의 min~max 정수만 받는다."""

    ui_base_url: str | None  # 알림 링크의 화면 주소(http/https, 계정 정보 없음). null은 링크 없음
    send_timeout_seconds: NotifyInteger
    max_attempts: NotifyInteger
    retry_first_seconds: NotifyInteger
    retry_max_seconds: NotifyInteger
    expire_seconds: NotifyInteger
    per_minute_limit: NotifyInteger
    send_gap_seconds: NotifyInteger


class NotifyLimit(_Model):
    key: NotifyLimitKey
    value: int  # 현재 값
    default: int  # 아래 셋은 코드가 정한 상수다
    min: int
    max: int


class NotifySettings(_Model):
    ui_base_url: str | None
    limits: list[NotifyLimit]  # 운영 값 7개, 순서 고정


class NotifyWebhookFailures(_Model):
    webhook_id: str
    failed: int
    last_error: str | None
    last_failed_at: int | None


class NotifyFailures(_Model):
    """포기한(failed) 알림·요약. 전체와 웹훅별(실패가 있는 웹훅만). 응답 본문은 저장하지 않는다."""

    failed: int
    last_error: str | None  # http_<상태> | 예외 클래스 이름 | expired | url_not_allowed
    last_failed_at: int | None
    by_webhook: list[NotifyWebhookFailures]
