"""L2 분석 운영 명령. 보류된 Incident를 사람이 되살린다.

uv run python -m soc.l2.analyze resume <incident_id>
"""

import argparse
import os
import sys
from datetime import UTC, datetime

from soc.contracts import to_epoch_ms
from soc.l2.analyze.store import resume_held


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L2 Incident 분석 관리")
    sub = parser.add_subparsers(dest="command", required=True)
    resume_cmd = sub.add_parser("resume", help="보류(held)된 Incident를 다시 분석 대기로 돌린다")
    resume_cmd.add_argument("incident_id")
    args = parser.parse_args(argv)
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL이 필요하다")
    try:
        resumed = resume_held(database_url, args.incident_id, to_epoch_ms(datetime.now(UTC)))
    except Exception as exc:
        print(f"분석 재개 명령 실패({type(exc).__name__})", file=sys.stderr)
        return 1
    print("resumed" if resumed else "not_held")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
