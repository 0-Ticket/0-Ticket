"""uv run python -m soc.agent.dev_llm_seed: 개발 DB 전용. LLM 하나를 등록하고 작업에 연결한다(#446).

키는 환경변수에서 읽고 출력하지 않는다. 운영 DB에서는 API(/api/llm)를 쓴다.
"""

import argparse
import os
import sys

import psycopg

from soc.agent import llm_store
from soc.agent.check import check_connection
from soc.agent.config import load_config
from soc.agent.types import TASK_NAMES


def main(argv: list[str] | None = None) -> int:
    """종료 코드: 0 정상, 1 DB 오류 또는 연결 확인 실패, 2 환경변수·인자 오류."""
    parser = argparse.ArgumentParser(
        prog="python -m soc.agent.dev_llm_seed",
        description="개발 DB 전용. LLM 하나를 등록·갱신하고 작업에 연결한다. 운영 DB에 쓰지 않는다",
    )
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--name", default="dev-seed")
    parser.add_argument("--key-env", default="LLM_DEV_API_KEY", help="API 키를 담은 환경변수 이름")
    parser.add_argument(
        "--slot", action="append", choices=TASK_NAMES, help="연결할 작업(여러 번). 기본: 전부"
    )
    args = parser.parse_args(argv)
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("환경변수 DATABASE_URL이 없다.", file=sys.stderr)
        return 2
    try:
        llm_store.require_master_key()
        with psycopg.connect(database_url, autocommit=True) as conn:
            row = conn.execute(
                "SELECT id FROM llm_connections WHERE name = %s", (args.name,)
            ).fetchone()
            llm_store.save(
                conn,
                load_config(),
                None,
                str(row[0]) if row else None,
                name=args.name,
                base_url=args.base_url,
                model=args.model,
                api_key=os.environ.get(args.key_env) or None,
                slots=args.slot or TASK_NAMES,
                check=check_connection,
                take=True,
            )
    except llm_store.MasterKeyError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except llm_store.SettingsError as exc:
        print(f"저장하지 않았다: {exc.code} {exc.extra.get('failure') or ''}", file=sys.stderr)
        return 1
    except psycopg.Error as exc:
        print(f"DB 오류({type(exc).__name__}). 마이그레이션을 확인한다", file=sys.stderr)
        return 1
    print(f"등록했다: {args.name}, 작업 {len(args.slot or TASK_NAMES)}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
