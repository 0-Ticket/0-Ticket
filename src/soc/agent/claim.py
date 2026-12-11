"""L1 판정·L2 분석이 함께 쓰는 건 잡기(advisory lock)와 연속 429 횟수(#464, D-105·D-106).

- 잡기: handle이 쓰는 연결에서 `pg_try_advisory_lock(종류, hashtext(ID))`를 부른다.
  두 인자(int4) lock은 한 인자(bigint) lock과 키 공간이 달라 수집·마이그레이션 등 기존 lock과
  겹치지 않는다. 연결 풀을 쓰지 않고 건마다 연결을 닫으므로 정상 종료·취소·예외·프로세스 사망
  모두 연결이 닫히면서 풀린다. 연결 풀을 넣게 되면 반환 전에 pg_advisory_unlock을 불러야 한다.
- 429: 같은 건의 연속 rate_limited를 프로세스 메모리에 센다. RATE_LIMIT_CAP회째에 일반 실패
  1회로 센다.
"""

import logging
import threading

import psycopg
from psycopg.rows import tuple_row

logger = logging.getLogger("soc.agent.claim")

# 주체 종류 구분값(lock 첫째 키). 종류가 다르면 ID 해시가 같아도 충돌하지 않는다
ALERT = 46401
TICKET = 46402
INCIDENT = 46403

RATE_LIMIT_CAP = 10


def try_claim(conn: psycopg.Connection, kind: int, subject_id: str) -> bool:
    """conn 세션에서 (kind, hashtext(subject_id)) lock을 잡았으면 True. 연결이 닫히면 풀린다."""
    with conn.cursor(row_factory=tuple_row) as cursor:
        row = cursor.execute(
            "SELECT pg_try_advisory_lock(%s, hashtext(%s))", (kind, subject_id)
        ).fetchone()
    return bool(row and row[0])


class RateLimits:
    """건마다 연속 rate_limited 횟수. 워커 인스턴스 하나에 하나, 작업 스레드끼리 나눠 쓴다."""

    def __init__(self, cap: int = RATE_LIMIT_CAP) -> None:
        self._cap = cap
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def hit(self, worker: str, subject_id: str) -> bool:
        """rate_limited 1회를 센다. 상한이면 경고를 남기고 0으로 돌린 뒤 True(일반 실패로 센다)."""
        with self._lock:
            count = self._counts.get(subject_id, 0) + 1
            if count < self._cap:
                self._counts[subject_id] = count
                return False
            self._counts.pop(subject_id, None)
        logger.warning("%s 연속 rate_limited 상한 subject=%s count=%d", worker, subject_id, count)
        return True

    def reset(self, subject_id: str) -> None:
        """rate_limited가 아닌 결과(성공, 다른 실패, 예외)가 나왔다. 취소는 부르지 않는다."""
        with self._lock:
            self._counts.pop(subject_id, None)
