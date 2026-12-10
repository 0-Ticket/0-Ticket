"""LLM 설정 API의 요청·응답(#446). 응답에는 API 키를 담지 않는다."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, SecretStr

Name = Annotated[str, Field(min_length=1, max_length=100)]
BaseUrl = Annotated[str, Field(min_length=1, max_length=2000)]
ModelId = Annotated[str, Field(min_length=1, max_length=200)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LlmCheckBody(_Model):
    llm_id: str | None = None  # 저장한 키를 다시 쓸 때
    base_url: BaseUrl
    model: ModelId
    api_key: SecretStr | None = None
    slots: list[str] = []


class LlmSaveBody(_Model):
    name: Name
    base_url: BaseUrl
    model: ModelId
    api_key: SecretStr | None = None  # 수정 때 비면 기존 키를 유지한다
    slots: list[str] = []


class LlmCheckResult(_Model):
    ok: bool
    failure: str | None
    status: int | None
    message: str | None


class LlmItem(_Model):
    id: str
    name: str
    base_url: str
    model: str
    key_hint: str | None
    slots: list[str]
    created_at: int
    updated_at: int
    updated_by: str | None


class LlmList(_Model):
    items: list[LlmItem]


class LlmSlot(_Model):
    key: str
    stage: str
    llm_id: str | None
    ready: bool  # 연결돼 있고 저장한 키를 풀 수 있다


class LlmWorker(_Model):
    name: str
    stage: str
    slots: list[str]


class LlmEdge(_Model):
    source: str = Field(alias="from")
    to: str
    label: str | None


class LlmStatus(_Model):
    slots: list[LlmSlot]
    missing: list[str]
    workers: list[LlmWorker]
    edges: list[LlmEdge]
