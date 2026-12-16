"""/api/notify: Slack 알림 설정(#489, D-113). 조회는 notify.read, 변경은 notify.update 권한이다.

권한 검사 다음에 마스터 키를 본다. NOTIFY_MASTER_KEY가 없으면 모두 503
notify_master_key_missing이다.

골격: 경로·메서드·권한·요청·응답 모양만 있고 본문은 다음 커밋이 채운다(501).
"""

from fastapi import APIRouter, Depends, Request, Response

from soc.agent.llm_store import SettingsError
from soc.api.auth import require_permission
from soc.api.notify_models import (
    NotifyFailures,
    NotifyRuleBody,
    NotifyRuleItem,
    NotifyRuleList,
    NotifySettings,
    NotifySettingsBody,
    NotifyWebhookCreateBody,
    NotifyWebhookItem,
    NotifyWebhookList,
    NotifyWebhookUpdateBody,
)
from soc.notify import secret


def _master_key() -> None:
    try:
        secret.require_master_key()
    except secret.MasterKeyError:
        raise SettingsError(503, "notify_master_key_missing") from None


router = APIRouter(prefix="/notify")
READ = [Depends(require_permission("notify.read")), Depends(_master_key)]
UPDATE = [Depends(require_permission("notify.update")), Depends(_master_key)]


def _todo() -> SettingsError:
    return SettingsError(501, "not_implemented")


@router.get("/settings", response_model=NotifySettings, dependencies=READ)
def get_settings(request: Request) -> dict:
    raise _todo()


@router.put("/settings", response_model=NotifySettings, dependencies=UPDATE)
def put_settings(request: Request, body: NotifySettingsBody) -> dict:
    raise _todo()


@router.get("/webhooks", response_model=NotifyWebhookList, dependencies=READ)
def list_webhooks(request: Request) -> dict:
    raise _todo()


@router.post("/webhooks", response_model=NotifyWebhookItem, status_code=201, dependencies=UPDATE)
def create_webhook(request: Request, body: NotifyWebhookCreateBody) -> dict:
    raise _todo()


@router.put("/webhooks/{webhook_id}", response_model=NotifyWebhookItem, dependencies=UPDATE)
def update_webhook(request: Request, webhook_id: str, body: NotifyWebhookUpdateBody) -> dict:
    raise _todo()


@router.delete("/webhooks/{webhook_id}", status_code=204, dependencies=UPDATE)
def delete_webhook(request: Request, webhook_id: str) -> Response:
    raise _todo()


@router.get("/rules", response_model=NotifyRuleList, dependencies=READ)
def list_rules(request: Request) -> dict:
    raise _todo()


@router.put("/rules/{kind}", response_model=NotifyRuleItem, dependencies=UPDATE)
def put_rule(request: Request, kind: str, body: NotifyRuleBody) -> dict:
    raise _todo()


@router.get("/failures", response_model=NotifyFailures, dependencies=READ)
def failures(request: Request) -> dict:
    raise _todo()
