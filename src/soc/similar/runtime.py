"""실행기가 시작할 때 임베더와 유사 사례 저장소를 한 번 만든다(#313, D-053)."""

import logging
from dataclasses import dataclass
from typing import Any

from soc.agent.types import TASK_NAMES
from soc.similar.index import PURPOSE
from soc.store import BgeM3Embedder, ConfigError, Embedder, StoreError, VectorStore
from soc.store.config import read_settings
from soc.tools import services
from soc.tools.similar_cases import NAME as TOOL_NAME
from soc.tools.similar_cases import SERVICE as SERVICE_NAME

logger = logging.getLogger("soc.similar")

# 이 도구를 받을 수 있는 태스크(D-086). 이름의 접두어가 단계이고, 단계 키 l1·l2는 대체 키다
TASKS = tuple(task for task in TASK_NAMES if task.startswith(("l1_", "l2_")))


@dataclass(frozen=True)
class SimilarService:
    """도구와 L1 색인이 함께 쓰는 임베더와 `ticket_verdicts` 저장소."""

    embedder: Embedder
    store: VectorStore


def build_service(config: dict[str, Any]) -> SimilarService | None:
    """L1·L2 태스크 중 하나에 도구가 허용돼 있고 Qdrant 주소 환경변수가 있을 때만 만든다.
    모델은 처음 쓸 때 올라간다.

    허용 목록은 runner가 고르는 규칙과 같게 본다(D-086, #409): 태스크 키가 있으면 그것을, 없으면
    단계 키(`l1`·`l2`)를 본다. 아니면 None. 설정이 틀렸거나 Qdrant 주소를 쓸 수 없는 경우도
    None이고, 종류만 로그에 남긴다.
    """
    allowed = config.get("tools", {}).get("allowed", {})
    if not any(
        TOOL_NAME in allowed.get(task if task in allowed else task.split("_", 1)[0], [])
        for task in TASKS
    ):
        return None
    try:
        settings = read_settings(config["store"])
        embedder = BgeM3Embedder(settings.embedder)
        return SimilarService(embedder, VectorStore(PURPOSE, embedder, settings))
    except (ConfigError, StoreError, KeyError, ValueError) as exc:
        logger.warning("유사 사례 검색을 쓰지 않는다(%s)", type(exc).__name__)
        return None


def install_service(config: dict[str, Any]) -> SimilarService | None:
    """build_service로 만들어 도구 공유 객체로 등록한다."""
    service = build_service(config)
    if service is not None:
        services.install(SERVICE_NAME, service)
    return service
