"""/api/llm: LLM 연결 설정(#446). admin 전용이고 마스터 키가 없으면 모두 거부한다."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from soc.agent import llm_store
from soc.agent.check import check_connection
from soc.agent.config import load_config
from soc.agent.types import TASK_NAMES
from soc.api import db
from soc.api.auth import require_role
from soc.api.errors import NotFound
from soc.api.llm_models import (
    LlmCheckBody,
    LlmCheckResult,
    LlmItem,
    LlmList,
    LlmSaveBody,
    LlmStatus,
)
from soc.auth.store import User

Admin = Annotated[User, Depends(require_role("admin"))]


def _admin_with_master_key(user: Admin) -> None:
    try:
        llm_store.require_master_key()
    except llm_store.MasterKeyError:
        raise llm_store.SettingsError(503, "llm_master_key_missing") from None


router = APIRouter(prefix="/llm", dependencies=[Depends(_admin_with_master_key)])


def _id(llm_id: str) -> str:
    try:
        return str(uuid.UUID(llm_id))
    except ValueError:
        raise NotFound from None


@router.get("/status", response_model=LlmStatus)
def status(request: Request) -> dict:
    with db.connect(request.app.state.settings) as conn:
        slots = llm_store.slot_map(conn)
        ready = llm_store.ready_in(conn)
    return {
        "slots": [
            {"key": t, "stage": t.split("_")[0], "llm_id": slots.get(t), "ready": t in ready}
            for t in TASK_NAMES
        ],
        "missing": [t for t in TASK_NAMES if t not in slots],
        "workers": [
            {"name": name, "stage": stage, "slots": list(needed)}
            for name, (stage, needed) in llm_store.WORKERS.items()
        ],
        "edges": [{"from": a, "to": b, "label": label} for a, b, label in llm_store.EDGES],
    }


@router.get("/connections", response_model=LlmList)
def list_llms(request: Request) -> dict:
    with db.connect(request.app.state.settings) as conn:
        return {"items": llm_store.list_connections(conn)}


def _save(request: Request, user: User, llm_id: str | None, body: LlmSaveBody) -> dict:
    with db.connect_write(request.app.state.settings) as conn:
        conn.autocommit = True  # 연결 확인 동안 트랜잭션을 열어 두지 않는다
        saved = llm_store.save(
            conn,
            load_config(),
            user.id,
            llm_id,
            name=body.name,
            base_url=body.base_url,
            model=body.model,
            api_key=body.api_key.get_secret_value() if body.api_key else None,
            slots=body.slots,
            check=check_connection,
        )
        return llm_store.list_connections(conn, saved)[0]


@router.post("/connections", response_model=LlmItem, status_code=201)
def create_llm(request: Request, user: Admin, body: LlmSaveBody) -> dict:
    return _save(request, user, None, body)


@router.put("/connections/{llm_id}", response_model=LlmItem)
def update_llm(request: Request, user: Admin, llm_id: str, body: LlmSaveBody) -> dict:
    return _save(request, user, _id(llm_id), body)


@router.delete("/connections/{llm_id}", status_code=204)
def delete_llm(request: Request, user: Admin, llm_id: str) -> Response:
    with db.connect_write(request.app.state.settings) as conn:
        conn.autocommit = True
        llm_store.delete(conn, user.id, _id(llm_id))
    return Response(status_code=204)


@router.post("/check", response_model=LlmCheckResult)
def check_llm(request: Request, body: LlmCheckBody) -> dict:
    config = load_config()
    llm_id = _id(body.llm_id) if body.llm_id else None
    if set(body.slots) - set(TASK_NAMES):
        raise llm_store.SettingsError(422, "invalid_body", fields=["slots"])
    with db.connect(request.app.state.settings) as conn:
        connection = llm_store.candidate(
            conn,
            config,
            llm_id,
            body.base_url,
            body.model,
            body.api_key.get_secret_value() if body.api_key else None,
        )
    result = check_connection(config, connection, body.slots)
    return {
        "ok": result.failure is None,
        "failure": result.failure,
        "status": result.status,
        "message": result.message,
    }
