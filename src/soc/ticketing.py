"""Ticket 정책 설정과 PostgreSQL 활성 행(#246, 시나리오 #415), Ticket 제목 규칙(#343, D-070)."""

import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
POLICY_KEYS = frozenset({"mode", "scenarios"})
POLICY_MODES = frozenset({"default", "scenario"})
# 시나리오 정의(D-091). 묶음 키는 알럿 엔티티의 (type, role)로 값을 찾는다.
SCENARIO_KEYS = frozenset({"name", "rule_ids", "window_minutes", "group_by"})
GROUP_KEYS = {
    "src_ip": ("ip", "src"),
    "dst_ip": ("ip", "dst"),
    "user": ("user", "actor"),
    "host": ("host", "target"),
}
DEFAULT_WINDOW_MINUTES = 15
MAX_WINDOW_MINUTES = 1440
DEFAULT_GROUP_BY = "src_ip"
MAX_SCENARIO_ALERTS = 10  # 묶음 Ticket의 alert 수 상한(L1 입력 예산). 계약·DB CHECK와 같다

# 제목에서 공백으로 보는 8종: 탭·LF·VT·FF·CR·공백·U+00A0·U+3000. 계약 pattern(ticket.schema.json)과
# 마이그레이션 0109의 CHECK가 같은 목록이다. str.split()·strip()은 U+2003·U+0085·U+2028까지
# 공백으로 봐서 계약과 어긋나므로 쓰지 않는다.
# 어긋나면 run()이 같은 alert를 계속 다시 시도한다(D-059).
TITLE_SPACES = "\t\n\u000b\f\r \u00a0\u3000"
TITLE_MAX_LENGTH = 200
FALLBACK_TITLE = "(제목 없음)"
_SPACE_RUN = re.compile(f"[{TITLE_SPACES}]+")
_NON_SPACE = re.compile(f"[^{TITLE_SPACES}]")


class ConfigError(ValueError):
    """Ticket 정책 설정이 올바르지 않다."""


@dataclass(frozen=True)
class Scenario:
    """시나리오 하나. 창은 분, 묶음 키는 GROUP_KEYS의 이름이다."""

    name: str
    rule_ids: tuple[str, ...]
    window_minutes: int = DEFAULT_WINDOW_MINUTES
    group_by: str = DEFAULT_GROUP_BY

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "rule_ids": list(self.rule_ids),
            "window_minutes": self.window_minutes,
            "group_by": self.group_by,
        }


@dataclass(frozen=True)
class TicketingPolicy:
    """정규화 Alert를 Ticket으로 분기하는 현재 정책."""

    mode: str
    scenarios: tuple[Scenario, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """API 요청·응답과 같은 JSON 모양으로 돌려준다."""
        return {"mode": self.mode, "scenarios": [s.as_dict() for s in self.scenarios]}

    def scenario_for(self, rule_id: str | None) -> Scenario | None:
        """룰 ID가 든 시나리오. 한 룰은 시나리오 하나에만 있다(parse_policy가 보장)."""
        return next((s for s in self.scenarios if rule_id in s.rule_ids), None)


def load_policy(directory: Path | None = None) -> TicketingPolicy:
    """default.toml 위에 local.toml을 덮어쓴 Ticket 정책."""
    directory = CONFIG_DIR if directory is None else directory
    merged = _read(directory / "default.toml")
    local = directory / "local.toml"
    if local.exists():
        merged = _merge(merged, _read(local))
    return parse_policy(merged.get("ticketing"))


def parse_policy(value: object) -> TicketingPolicy:
    """정책 표의 키와 값 형식을 확인한다. 룰 ID는 저장된 문자열 그대로 비교한다.

    오류 문구는 값을 담지 않는 고정 문장이다.
    """
    if isinstance(value, Mapping) and "scenario_rule_ids" in value:
        raise ConfigError("[ticketing] scenario_rule_ids는 scenarios로 바꾼다")
    if not isinstance(value, Mapping) or set(value) != POLICY_KEYS:
        raise ConfigError("[ticketing] 키가 올바르지 않다")
    mode = value["mode"]
    if not isinstance(mode, str) or mode not in POLICY_MODES:
        raise ConfigError(
            "[ticketing] mode는 default 또는 scenario여야 한다(옛 값 auto는 default로 바꾼다)"
        )
    items = value["scenarios"]
    if not isinstance(items, list | tuple):
        raise ConfigError("[ticketing] scenarios는 목록이어야 한다")
    scenarios = tuple(_parse_scenario(item) for item in items)
    if len({s.name for s in scenarios}) != len(scenarios):
        raise ConfigError("[ticketing] 시나리오 name이 중복된다")
    rule_ids = [rule for s in scenarios for rule in set(s.rule_ids)]
    if len(set(rule_ids)) != len(rule_ids):
        raise ConfigError("[ticketing] 한 룰 ID가 여러 시나리오에 있다")
    return TicketingPolicy(mode, scenarios)


def _parse_scenario(item: object) -> Scenario:
    if not isinstance(item, Mapping) or not {"name", "rule_ids"} <= set(item) <= SCENARIO_KEYS:
        raise ConfigError("[ticketing] 시나리오 키가 올바르지 않다")
    name = item["name"]
    if not isinstance(name, str) or not name.strip():
        raise ConfigError("[ticketing] 시나리오 name은 비어 있지 않은 문자열이어야 한다")
    rule_ids = item["rule_ids"]
    if (
        not isinstance(rule_ids, list | tuple)
        or not rule_ids
        or any(not isinstance(rule, str) for rule in rule_ids)
    ):
        raise ConfigError("[ticketing] 시나리오 rule_ids는 비어 있지 않은 문자열 목록이어야 한다")
    window = item.get("window_minutes", DEFAULT_WINDOW_MINUTES)
    if type(window) is not int or not 1 <= window <= MAX_WINDOW_MINUTES:
        raise ConfigError("[ticketing] 시나리오 window_minutes는 1~1440 정수여야 한다")
    group_by = item.get("group_by", DEFAULT_GROUP_BY)
    if not isinstance(group_by, str) or group_by not in GROUP_KEYS:
        raise ConfigError("[ticketing] 시나리오 group_by는 src_ip, dst_ip, user, host 중 하나다")
    return Scenario(name, tuple(rule_ids), window, group_by)


def read_active_policy(conn: psycopg.Connection) -> TicketingPolicy | None:
    """활성 DB 정책을 읽는다. 행이 없으면 None을 돌려준다."""
    row = conn.execute("SELECT mode, scenarios FROM ticketing_policy WHERE id = 1").fetchone()
    if row is None:
        return None
    if isinstance(row, Mapping):
        values = {"mode": row["mode"], "scenarios": row["scenarios"]}
    else:
        values = {"mode": row[0], "scenarios": row[1]}
    return parse_policy(values)


def replace_active_policy(conn: psycopg.Connection, policy: TicketingPolicy) -> None:
    """활성 정책 행 하나를 삽입하거나 전체 교체한다. 호출자가 트랜잭션을 연다."""
    conn.execute(
        "INSERT INTO ticketing_policy (id, mode, scenarios) VALUES (1, %s, %s)"
        " ON CONFLICT (id) DO UPDATE SET mode = EXCLUDED.mode, scenarios = EXCLUDED.scenarios",
        (policy.mode, Jsonb(policy.as_dict()["scenarios"])),
    )


def _read(path: Path) -> dict[str, Any]:
    with path.open("rb") as f:
        return tomllib.load(f)


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def clean_title(text: str) -> str:
    """제목 규칙(D-070): 공백 연속은 한 칸, 앞뒤 공백 제거, 200자(코드포인트) 초과는 199자 + `…`.

    공백 목록 밖 글자가 하나도 없으면 FALLBACK_TITLE이다.
    결과는 항상 Ticket 계약의 title을 통과한다.
    """
    normalized = _SPACE_RUN.sub(" ", text).strip(" ")
    if _NON_SPACE.search(normalized) is None:
        return FALLBACK_TITLE
    if len(normalized) > TITLE_MAX_LENGTH:
        return normalized[: TITLE_MAX_LENGTH - 1] + "…"
    return normalized


def ticket_title(alerts: Iterable[Mapping[str, Any]]) -> str:
    """소속 Alert들의 제목으로 Ticket 제목을 만든다. 심각도가 가장 높은 Alert의 제목을 쓴다.

    심각도가 같으면 time이 이른 것, 그것도 같으면 id가 작은 것이다. Alert가 없으면 FALLBACK_TITLE.
    auto·l1 Ticket은 Alert가 하나이고, scenario 묶음 Ticket은 alert가 붙을 때마다 다시
    부른다(D-091).
    """
    ordered = sorted(alerts, key=lambda a: (-a["severity"], a["time"], a["id"]))
    return clean_title(ordered[0]["title"]) if ordered else FALLBACK_TITLE
