"""LLM 설정 테스트 도우미(#446). 가짜 값만 쓴다."""

import json
import uuid
from pathlib import Path

import psycopg

from soc.agent.types import TASK_NAMES

SAMPLE = json.loads(
    (Path(__file__).parent / "fixtures" / "llm_settings" / "connection.json").read_text("utf-8")
)


def public_resolve(host: str, port: int) -> list[str]:
    return [SAMPLE["public_ip"]]


def connect_all(database_url: str) -> None:
    """키 없는 가짜 LLM 하나를 모든 작업에 연결한다. 가짜 모델로 파이프를 돌리는 테스트용."""
    llm_id = uuid.uuid4()
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO llm_connections (id, name, base_url, model) VALUES (%s, %s, %s, %s)",
            (llm_id, "fake", SAMPLE["base_url"], SAMPLE["model"]),
        )
        for task in TASK_NAMES:
            conn.execute("INSERT INTO llm_slots (slot, llm_id) VALUES (%s, %s)", (task, llm_id))


def copy_settings(source_url: str, target_url: str) -> bool:
    """개발 DB에 등록한 LLM(dev_llm_seed)을 임시 DB로 옮긴다. llm 마커 테스트용. 없으면 False."""
    with psycopg.connect(source_url) as source:
        llms = source.execute(
            "SELECT id, name, base_url, model, api_key_encrypted FROM llm_connections"
        ).fetchall()
        slots = source.execute("SELECT slot, llm_id FROM llm_slots").fetchall()
    with psycopg.connect(target_url, autocommit=True) as target:
        for row in llms:
            target.execute(
                "INSERT INTO llm_connections (id, name, base_url, model, api_key_encrypted)"
                " VALUES (%s, %s, %s, %s, %s)",
                row,
            )
        for row in slots:
            target.execute("INSERT INTO llm_slots (slot, llm_id) VALUES (%s, %s)", row)
    return bool(slots)
