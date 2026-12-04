"""저장 전 필터(#417)가 생기기 전에 threat_news에 쌓인 rss 행을 지운다(#418).

    uv run python -m soc.l3.intel.purge --before <시각>            # 대상 건수만 출력
    uv run python -m soc.l3.intel.purge --before <시각> --apply    # 삭제

대상은 fetched_at이 --before보다 이른 rss 행 중, include_categories가 있는 출처의 행 전부(분류를
저장하지 않아 통과한 행을 고를 수 없다)와 exclude_title만 있는 출처의 제외 제목에 맞는 행이다.
cisa_kev 행, 규칙이 없는 출처와 설정에 없는 출처의 행, Hunt는 바꾸지 않는다. 수집은 부르지 않는다.
삭제는 되돌릴 수 없다. 출력은 출처 이름(설정 값)과 건수뿐이다.

DB 주소는 환경변수 DATABASE_URL이다.
종료 코드: 0 정상(대상 0건 포함), 1 DB 오류, 2 설정·인자 오류.
"""

import argparse
import os
import sys
from datetime import UTC, datetime

import psycopg

from soc.l3.config import load_config
from soc.l3.intel.collect import ConfigError, Settings, read_settings, title_excluded


def parse_before(value: str, *, now: datetime) -> datetime:
    """시간대가 있는 ISO 8601 시각. 아니거나 now보다 뒤면 ValueError(메시지에 받은 값은 없다)."""
    try:
        before = datetime.fromisoformat(value)
    except ValueError:
        before = None
    if before is None or before.utcoffset() is None:
        raise ValueError("--before는 시간대가 있는 ISO 8601 시각이어야 한다")
    if before > now:
        raise ValueError("--before는 지금보다 뒤일 수 없다")
    return before


def purge_news(
    settings: Settings, conn: psycopg.Connection, *, before: datetime, apply: bool
) -> list[str]:
    """출처마다 대상(apply면 삭제한) 건수 한 줄. conn은 autocommit 연결이고 전체가 트랜잭션 하나다.

    줄은 트랜잭션이 끝난 뒤에 돌려주므로, 커밋하지 못한 삭제 건수는 나가지 않는다.
    """
    sources = [s for s in settings.sources if s.kind == "rss"]
    lines = []
    with conn.transaction():
        for source in sources:
            if not (source.include_categories or source.exclude_title):
                lines.append(f"{source.name}: 규칙 없음")
                continue
            rows = conn.execute(
                "SELECT id, title FROM threat_news"
                " WHERE kind = 'rss' AND source = %s AND fetched_at < %s",
                (source.name, before),
            ).fetchall()
            # 제목 비교는 수집 필터와 같은 함수로 한다. SQL의 대소문자 무시와는 결과가 다를 수 있다
            ids = [
                news_id
                for news_id, title in rows
                if source.include_categories or title_excluded(title, source.exclude_title)
            ]
            if apply:
                deleted = conn.execute(
                    "DELETE FROM threat_news WHERE kind = 'rss' AND id = ANY(%s::bigint[])", (ids,)
                ).rowcount
                lines.append(f"{source.name}: 삭제 {deleted}")
            else:
                lines.append(f"{source.name}: 대상 {len(ids)}")
        others = conn.execute(
            "SELECT source, count(*) FROM threat_news"
            " WHERE kind = 'rss' AND source <> ALL(%s::text[]) AND fetched_at < %s"
            " GROUP BY source ORDER BY source",
            ([s.name for s in sources], before),
        ).fetchall()
        lines += [f"{name}: 설정에 없는 출처, 남김 {count}" for name, count in others]
    return lines


def main(argv: list[str] | None = None) -> int:
    # 지우는 명령이라 --app 같은 줄임 인자는 받지 않는다
    parser = argparse.ArgumentParser(
        prog="python -m soc.l3.intel.purge",
        description="필터가 생기기 전에 저장한 무관한 rss 뉴스를 지운다. 삭제는 되돌릴 수 없다",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--before",
        required=True,
        help="이 시각보다 먼저 받은 행만 대상이다. 시간대가 있는 ISO 8601"
        "(예: 2026-12-04T13:00:00+09:00)",
    )
    parser.add_argument("--apply", action="store_true", help="지운다. 없으면 건수만 낸다")
    args = parser.parse_args(argv)
    try:
        before = parse_before(args.before, now=datetime.now(UTC))
    except ValueError as exc:
        print(f"인자 오류: {exc}", file=sys.stderr)
        return 2
    try:
        settings = read_settings(load_config()["l3"])
    except ConfigError as exc:
        print(f"설정 오류: {exc}", file=sys.stderr)
        return 2
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("환경변수 DATABASE_URL이 없다. .env.example을 참고해 설정한다.", file=sys.stderr)
        return 2
    try:
        with psycopg.connect(database_url, autocommit=True) as conn:
            lines = purge_news(settings, conn, before=before, apply=args.apply)
    except psycopg.Error as exc:
        # 원래 예외 메시지에는 접속 대상 주소나 행의 내용이 들어 있을 수 있어 종류만 남긴다.
        print(
            f"DB 오류({type(exc).__name__}). DATABASE_URL과 마이그레이션을 확인한다",
            file=sys.stderr,
        )
        return 1
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
