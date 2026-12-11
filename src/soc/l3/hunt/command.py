"""uv run python -m soc.l3 hunt의 본체: 수집 → 가설 생성 run 1회 → pending Hunt 전부 검증.

출력은 건수와 실패 종류만이다. 가설·이유·뉴스 같은 본문과 DB 주소는 출력하지 않는다.
Hunt 하나를 검증하다 예외가 나면 다음 Hunt로 가고, 끝에 "검증 오류: N건(예외 종류 건수)" 줄을 낸다.
종료 코드: 0 정상(가설 0건, 일부 Hunt failed 포함), 1 가설 생성 run 실패, Hunt 검증 중 예외 또는
DB 오류, 2 설정 오류(도구·근거 발급·인용 Case 설정 포함).
"""

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import psycopg

from soc.agent import run_agent
from soc.l3.hunt import store
from soc.l3.hunt.generate import collect_and_hypothesize, format_hypothesize
from soc.l3.hunt.hypothesize import Run
from soc.l3.hunt.settings import ConfigError, read_hunt_settings
from soc.l3.hunt.verify import build_worker as build_verifier
from soc.l3.intel import collect as intel
from soc.tools import ToolConfigError

STATUSES = ("confirmed", "rejected", "inconclusive", "pending", "failed")


def _utcnow() -> datetime:
    return datetime.now(UTC)


def run_hunt(
    config: dict[str, Any],
    database_url: str | None,
    *,
    run: Run = run_agent,
    client_factory: Callable[[intel.Settings], httpx.Client] = intel.make_client,
    clock: Callable[[], datetime] = _utcnow,
    out: Callable[[str], None] = print,
    err: Callable[[str], None] = print,
) -> int:
    """config는 설정 전체다. 도구 공유 서비스는 부르는 쪽(soc.l3.__main__)이 먼저 준비한다."""
    l3 = config.get("l3", {})
    try:
        settings = read_hunt_settings(l3)
        intel_settings = intel.read_settings(l3) if settings.collect_before else None
    except (ConfigError, intel.ConfigError) as exc:
        err(f"설정 오류: {exc}")
        return 2
    if not database_url:
        err("환경변수 DATABASE_URL이 없다. .env.example을 참고해 설정한다.")
        return 2
    # 실행기와 같은 곳에서 만든다. 설정이 틀리면 수집·모델 호출 전에 끝난다(#466)
    try:
        verifier = build_verifier(config, database_url=database_url, run=run, clock=clock)
    except ConfigError as exc:
        err(f"설정 오류: {exc}")
        return 2
    except ToolConfigError as exc:
        err(f"도구 설정 오류: {exc}")
        return 2

    try:
        with psycopg.connect(database_url, autocommit=True) as conn:
            # 실패한 출처가 있어도 저장된 뉴스로 계속한다. 생성 워커와 같은 함수다(#245)
            made = collect_and_hypothesize(
                conn,
                settings,
                intel_settings,
                run=run,
                client_factory=client_factory,
                clock=clock,
                out=out,
            )
            out(format_hypothesize(made, settings.attack_version))
            hunt_ids = verifier.poll(None)
            errors: Counter[str] = Counter()
            for hunt_id in hunt_ids:
                try:
                    verifier.handle(hunt_id)
                except Exception as exc:  # 한 건이 다음 Hunt를 막지 않는다. 종류만 남긴다
                    errors[type(exc).__name__] += 1
            if errors:
                kinds = ", ".join(f"{name} {count}" for name, count in sorted(errors.items()))
                err(f"검증 오류: {errors.total()}건({kinds})")
            counts = store.status_counts(conn, hunt_ids)
    except psycopg.Error as exc:
        # 원래 예외 메시지에는 접속 대상 주소가 들어 있을 수 있어 종류만 남긴다.
        err(f"DB 오류({type(exc).__name__}). DATABASE_URL과 마이그레이션을 확인한다")
        return 1
    summary = ", ".join(f"{s} {counts.get(s, 0)}" for s in STATUSES)
    out(f"검증: Hunt {len(hunt_ids)}건 / {summary}")
    return 1 if made.failure or errors else 0
