"""/api/notify: Slack 알림 설정(#489, D-113). 조회는 notify.read, 변경은 notify.update 권한이다.

권한 검사 다음에 마스터 키를 본다. NOTIFY_MASTER_KEY가 없으면 모두 503
notify_master_key_missing이다. 변경은 쓰기 연결을 쓴다. 웹훅 URL은 응답에 끝 4자만 낸다.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from soc.agent.llm_store import SettingsError
from soc.api import db
from soc.api.auth import require_permission
from soc.api.errors import NotFound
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
from soc.auth.store import User
from soc.notify import secret, store


def _master_key() -> None:
    try:
        secret.require_master_key()
    except secret.MasterKeyError:
        raise SettingsError(503, "notify_master_key_missing") from None


_updater = require_permission("notify.update")
router = APIRouter(prefix="/notify")
READ = [Depends(require_permission("notify.read")), Depends(_master_key)]
UPDATE = [Depends(_updater), Depends(_master_key)]
Updater = Annotated[User, Depends(_updater)]


def _id(webhook_id: str) -> str:
    try:
        return str(uuid.UUID(webhook_id))
    except ValueError:
        raise NotFound from None


def _settings(conn) -> dict:
    values = store.read_settings(conn)
    return {
        "ui_base_url": values["ui_base_url"],
        "limits": [
            {"key": key, "value": values[key], "default": default, "min": low, "max": high}
            for key, (default, low, high) in store.LIMITS.items()
        ],
    }


def _webhook(conn, webhook_id: str) -> dict:
    return store.list_webhooks(conn, webhook_id)[0]


def _rule(conn, kind: str) -> dict:
    return next(item for item in store.list_rules(conn) if item["kind"] == kind)


@router.get("/settings", response_model=NotifySettings, dependencies=READ)
def get_settings(request: Request) -> dict:
    with db.connect(request.app.state.settings) as conn:
        return _settings(conn)


@router.put("/settings", response_model=NotifySettings, dependencies=UPDATE)
def put_settings(request: Request, user: Updater, body: NotifySettingsBody) -> dict:
    with db.connect_write(request.app.state.settings) as conn:
        store.save_settings(conn, user.id, body.model_dump())
        conn.commit()
        return _settings(conn)


@router.get("/webhooks", response_model=NotifyWebhookList, dependencies=READ)
def list_webhooks(request: Request) -> dict:
    with db.connect(request.app.state.settings) as conn:
        return {"items": store.list_webhooks(conn)}


@router.post("/webhooks", response_model=NotifyWebhookItem, status_code=201, dependencies=UPDATE)
def create_webhook(request: Request, user: Updater, body: NotifyWebhookCreateBody) -> dict:
    with db.connect_write(request.app.state.settings) as conn:
        webhook_id = store.create_webhook(conn, user.id, body.name, body.url.get_secret_value())
        conn.commit()
        return _webhook(conn, webhook_id)


@router.put("/webhooks/{webhook_id}", response_model=NotifyWebhookItem, dependencies=UPDATE)
def update_webhook(
    request: Request, user: Updater, webhook_id: str, body: NotifyWebhookUpdateBody
) -> dict:
    webhook_id = _id(webhook_id)
    url = body.url.get_secret_value() if body.url else None
    with db.connect_write(request.app.state.settings) as conn:
        store.update_webhook(conn, user.id, webhook_id, body.name, url)
        conn.commit()
        return _webhook(conn, webhook_id)


@router.delete("/webhooks/{webhook_id}", status_code=204, dependencies=UPDATE)
def delete_webhook(request: Request, user: Updater, webhook_id: str) -> Response:
    webhook_id = _id(webhook_id)
    with db.connect_write(request.app.state.settings) as conn:
        store.delete_webhook(conn, user.id, webhook_id)
        conn.commit()
    return Response(status_code=204)


@router.get("/rules", response_model=NotifyRuleList, dependencies=READ)
def list_rules(request: Request) -> dict:
    with db.connect(request.app.state.settings) as conn:
        return {"items": store.list_rules(conn)}


@router.put("/rules/{kind}", response_model=NotifyRuleItem, dependencies=UPDATE)
def put_rule(request: Request, user: Updater, kind: str, body: NotifyRuleBody) -> dict:
    with db.connect_write(request.app.state.settings) as conn:
        store.save_rule(
            conn,
            user.id,
            kind,
            enabled=body.enabled,
            min_severity=body.min_severity,
            webhook_id=body.webhook_id,
        )
        conn.commit()
        return _rule(conn, kind)


@router.get("/failures", response_model=NotifyFailures, dependencies=READ)
def failures(request: Request) -> dict:
    with db.connect(request.app.state.settings) as conn:
        return store.failures(conn)
