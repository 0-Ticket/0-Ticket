"""설정의 출처를 차례로 가져와 저장한다. 한 출처가 실패해도 나머지를 계속한다.

출처마다 트랜잭션 하나로 저장하고, 실패하면 그 출처만 되돌린다. DB 오류는 출처 실패가 아니라
환경 문제라 그대로 올린다. RSS 출처의 필터(include_categories, exclude_title)에 걸린 기사는
저장하지 않고, 이미 저장된 행도 지우거나 갱신하지 않는다(#417).
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
import psycopg

from soc.l3.intel import parse, store
from soc.l3.intel.errors import IntelError
from soc.l3.intel.fetch import fetch

KINDS = ("rss", "cisa_kev")
ATTACK_NAME = "attack"
# [[l3.intel.sources]] 표에 적을 수 있는 키. 오타로 필터가 조용히 꺼지지 않게 그 밖은 거부한다
SOURCE_KEYS = {"name", "kind", "url", "include_categories", "exclude_title"}


class ConfigError(Exception):
    """[l3.intel] 설정이 틀렸다."""


@dataclass(frozen=True)
class Limit:
    max_bytes: int
    deadline_seconds: float


@dataclass(frozen=True)
class Source:
    name: str
    kind: str
    url: str
    # 저장 전 필터(#417). rss 출처만 쓴다. 빈 값은 "규칙 없음"
    include_categories: tuple[str, ...] = ()
    exclude_title: tuple[str, ...] = ()


@dataclass(frozen=True)
class Attack:
    version: str
    url: str
    limit: Limit


@dataclass(frozen=True)
class Settings:
    sources: tuple[Source, ...]
    attack: Attack
    limits: dict[str, Limit]
    summary_max_chars: int
    connect_timeout_seconds: float
    read_timeout_seconds: float


@dataclass
class SourceResult:
    name: str
    fetched: int = 0
    filtered: int = 0
    inserted: int = 0
    updated: int = 0
    failure: str | None = None
    skipped: bool = False
    version: str | None = None


def _table(parent: dict[str, Any], key: str, where: str) -> dict[str, Any]:
    value = parent.get(key)
    if not isinstance(value, dict):
        raise ConfigError(f"{where}.{key}가 없거나 표가 아니다")
    return value


def _positive(parent: dict[str, Any], key: str, where: str) -> int | float:
    value = parent.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise ConfigError(f"{where}.{key}는 0보다 큰 수여야 한다")
    return value


def _text(parent: dict[str, Any], key: str, where: str) -> str:
    value = parent.get(key)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{where}.{key}는 빈 값이 아닌 문자열이어야 한다")
    return value


def _url(parent: dict[str, Any], where: str) -> str:
    url = _text(parent, "url", where)
    if not url.startswith("https://"):
        raise ConfigError(f"{where}.url은 https 주소여야 한다")
    return url


def _limit(table: dict[str, Any], where: str) -> Limit:
    return Limit(
        max_bytes=int(_positive(table, "max_bytes", where)),
        deadline_seconds=float(_positive(table, "deadline_seconds", where)),
    )


def _filter_values(source: dict[str, Any], key: str, kind: str, where: str) -> tuple[str, ...]:
    """선택 필터 키. 없으면 빈 값이다. 메시지에 설정 값을 넣지 않는다."""
    if key not in source:
        return ()
    if kind != "rss":
        raise ConfigError(f"{where}.{key}는 rss 출처에만 쓸 수 있다")
    values = source[key]
    if (
        not isinstance(values, list)
        or not values
        or not all(isinstance(v, str) and v.strip() for v in values)
    ):
        raise ConfigError(f"{where}.{key}는 빈 값이 아닌 문자열이 하나 이상 든 목록이어야 한다")
    return tuple(values)


def read_settings(l3: dict[str, Any]) -> Settings:
    """load_config()["l3"]을 검사해 Settings로 바꾼다. 틀리면 ConfigError."""
    intel = _table(l3, "intel", "l3")
    where = "l3.intel"
    limits_table = _table(intel, "limits", where)
    limits = {
        kind: _limit(_table(limits_table, kind, f"{where}.limits"), f"{where}.limits.{kind}")
        for kind in KINDS
    }

    raw_sources = intel.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ConfigError(f"{where}.sources가 없거나 비어 있다")
    sources = []
    for index, raw in enumerate(raw_sources):
        at = f"{where}.sources[{index}]"
        if not isinstance(raw, dict):
            raise ConfigError(f"{at}가 표가 아니다")
        name = _text(raw, "name", at)
        unknown = sorted(set(raw) - SOURCE_KEYS)
        if unknown:
            raise ConfigError(f"{at}({name})에 모르는 키가 있다: {', '.join(unknown)}")
        kind = _text(raw, "kind", at)
        if kind not in KINDS:
            raise ConfigError(f"{at}.kind는 {', '.join(KINDS)} 중 하나여야 한다")
        categories = _filter_values(raw, "include_categories", kind, at)
        sources.append(
            Source(
                name=name,
                kind=kind,
                url=_url(raw, at),
                include_categories=tuple(v.strip() for v in categories),
                exclude_title=_filter_values(raw, "exclude_title", kind, at),
            )
        )
    names = [s.name for s in sources] + [ATTACK_NAME]
    if len(set(names)) != len(names):
        raise ConfigError(f"{where}.sources의 name이 겹친다('{ATTACK_NAME}'은 ATT&CK이 쓴다)")

    attack = _table(intel, "attack", where)
    return Settings(
        sources=tuple(sources),
        attack=Attack(
            version=_text(attack, "version", f"{where}.attack"),
            url=_url(attack, f"{where}.attack"),
            limit=_limit(attack, f"{where}.attack"),
        ),
        limits=limits,
        summary_max_chars=int(_positive(intel, "summary_max_chars", where)),
        connect_timeout_seconds=float(_positive(intel, "connect_timeout_seconds", where)),
        read_timeout_seconds=float(_positive(intel, "read_timeout_seconds", where)),
    )


def make_client(settings: Settings) -> httpx.Client:
    timeout = httpx.Timeout(
        settings.read_timeout_seconds,
        connect=settings.connect_timeout_seconds,
    )
    return httpx.Client(timeout=timeout, follow_redirects=False)


def category_allowed(categories: tuple[str, ...], allowed: tuple[str, ...]) -> bool:
    """기사의 분류 중 하나라도 허용 값과 정확히 같다. 유니코드 정규화는 하지 않는다."""
    return any(category in allowed for category in categories)


def title_excluded(title: str, patterns: tuple[str, ...]) -> bool:
    """제목에 패턴 중 하나가 들어 있다(대소문자 무시, 정규식 아님)."""
    folded = title.casefold()
    return any(pattern.casefold() in folded for pattern in patterns)


def _wanted(source: Source, item: parse.NewsItem) -> bool:
    if source.include_categories and not category_allowed(
        item.categories, source.include_categories
    ):
        return False
    return not title_excluded(item.title, source.exclude_title)


def collect(
    settings: Settings,
    conn: psycopg.Connection,
    client: httpx.Client,
    *,
    now: datetime,
    clock: Callable[[], float] = time.monotonic,
) -> list[SourceResult]:
    """뉴스 출처를 설정 순서대로, 마지막에 ATT&CK을 처리한다. conn은 autocommit 연결이다."""
    results = []
    for source in settings.sources:
        result = SourceResult(name=source.name)
        limit = settings.limits[source.kind]
        try:
            data = fetch(
                client,
                source.url,
                max_bytes=limit.max_bytes,
                deadline_seconds=limit.deadline_seconds,
                clock=clock,
            )
            catalog = None
            if source.kind == "rss":
                items = parse.parse_rss(data, summary_max_chars=settings.summary_max_chars)
            else:
                catalog = parse.parse_kev_catalog(
                    data, summary_max_chars=settings.summary_max_chars
                )
                items = catalog.items
        except IntelError as exc:
            result.failure = exc.kind
        else:
            result.fetched = len(items)
            wanted = [item for item in items if _wanted(source, item)]
            result.filtered = len(items) - len(wanted)
            with conn.transaction():
                result.inserted, result.updated = store.save_news(
                    conn, source=source.name, kind=source.kind, items=wanted, now=now
                )
                if catalog is not None:
                    store.save_kev(conn, source=source.name, catalog=catalog, now=now)
        results.append(result)
    results.append(_collect_attack(settings, conn, client, clock, now))
    return results


def _collect_attack(
    settings: Settings,
    conn: psycopg.Connection,
    client: httpx.Client,
    clock: Callable[[], float],
    now: datetime,
) -> SourceResult:
    attack = settings.attack
    result = SourceResult(name=ATTACK_NAME, version=attack.version)
    if store.has_attack_version(conn, attack.version):
        result.skipped = True
        return result
    try:
        data = fetch(
            client,
            attack.url,
            max_bytes=attack.limit.max_bytes,
            deadline_seconds=attack.limit.deadline_seconds,
            clock=clock,
        )
        techniques, actors = parse.parse_attack_bundle(
            data, version=attack.version, description_max_chars=settings.summary_max_chars
        )
    except IntelError as exc:
        result.failure = exc.kind
        return result
    result.fetched = len(techniques)
    with conn.transaction():
        result.inserted, result.updated = store.save_attack(
            conn, attack.version, techniques, now=now
        )
        store.save_attack_actors(conn, attack.version, actors, now=now)
    return result


def format_results(results: list[SourceResult]) -> list[str]:
    """출처마다 한 줄. 건수와 실패 종류만 쓰고 본문·응답 내용은 쓰지 않는다."""
    lines = []
    for r in results:
        if r.skipped:
            lines.append(f"{r.name}: 버전 {r.version}이 이미 있어 건너뜀")
            continue
        lines.append(
            f"{r.name}: 가져옴 {r.fetched}, 걸러냄 {r.filtered}, 새로 저장 {r.inserted},"
            f" 갱신 {r.updated}, 실패 {r.failure or '없음'}"
        )
    return lines


def exit_code(results: list[SourceResult]) -> int:
    return 1 if any(r.failure for r in results) else 0
