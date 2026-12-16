"""Slack 웹훅 URL의 Fernet 암호화(#489, D-113). 마스터 키는 NOTIFY_MASTER_KEY로만 받는다.

LLM 키 모듈(agent/llm_store.py)과 키를 나누지 않는다. 키와 URL은 예외 메시지에 넣지 않는다.
"""

import os

from cryptography.fernet import Fernet, InvalidToken

MASTER_KEY_ENV = "NOTIFY_MASTER_KEY"


class MasterKeyError(Exception):
    pass


def _fernet() -> Fernet:
    try:
        return Fernet(os.environ.get(MASTER_KEY_ENV) or "")
    except ValueError:
        raise MasterKeyError(f"환경변수 {MASTER_KEY_ENV}가 없거나 형식이 틀렸다") from None


def require_master_key() -> None:
    _fernet()


def encrypt(url: str) -> str:
    return _fernet().encrypt(url.encode()).decode()


def decrypt(stored: str) -> str:
    try:
        return _fernet().decrypt(stored.encode()).decode()
    except InvalidToken:
        raise MasterKeyError(f"{MASTER_KEY_ENV}로 저장한 웹훅을 풀지 못했다") from None


def url_hint(url: str) -> str:
    """끝 4자. 화면이 어느 웹훅인지 알아보는 데만 쓴다."""
    return url[-4:]
