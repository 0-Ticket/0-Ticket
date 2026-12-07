"""정규화 설정 로더. [normalize]와 [asset_lookup]을 읽는다.

config/default.toml(커밋함) 위에 config/local.toml(커밋 안 함)을 덮어쓴다(설정 파일 TOML, D-002).
덮어쓰기 규칙은 다른 패키지의 로더와 같다. 공통 설정 로더가 생기면 그것으로 바꾼다.
"""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CONFIG_DIR = Path(__file__).resolve().parents[3] / "config"


class ConfigError(Exception):
    """설정 값이 틀렸다. 메시지에는 키 이름과 허용 범위만 넣는다."""


@dataclass(frozen=True)
class Settings:
    """정규화 실행 설정.

    Attributes:
        batch_size: 한 번 실행에서 맡는 원본 수.
        lease_seconds: 작업자가 한 묶음을 맡는 시간(초). 묶음을 다 처리하는 시간보다 길어야 하고,
            넘으면 다음 작업자가 아직 처리하지 못한 원본을 다시 맡을 수 있다.
        connect_timeout_seconds: 결과를 저장하는 DB의 접속 시간 상한(초).
        asset_statement_timeout_ms: 자산 조회 문장 하나의 시간 상한(밀리초).
    """

    batch_size: int
    lease_seconds: int
    connect_timeout_seconds: int
    asset_statement_timeout_ms: int
    # 저장한 LLM 매핑의 재사용 검증이 이만큼 연속으로 실패하면 자동 폐기한다(#424, [normalize.llm])
    retire_after_failures: int = 5


@dataclass(frozen=True)
class LlmSettings:
    """룰이 못 다룬 이벤트의 LLM 정규화 설정([normalize.llm], #424).

    Attributes:
        max_attempts: 원본 하나에 모델을 실행하는 최대 횟수. 이만큼 해도 못 하면 gave_up이다.
        block_after_failures: 같은 서명이 연속으로 이만큼 실패하면 blocked로 두고 사람이 푼다.
        retire_after_failures: 저장한 매핑의 재사용 검증이 연속으로 이만큼 실패하면 자동 폐기한다.
        max_runs_per_day: 하루(24시간)에 모델을 실행하는 최대 횟수.
        sample_max_chars: 모델에 보내는 원문 샘플의 글자 수 상한.
        retry_delay_seconds: 일시 오류(rate limit 등)나 재시도 뒤 다음 시도까지 기다리는 시간.
        lease_seconds: 원본 하나를 맡는 임대 시간.
    """

    max_attempts: int
    block_after_failures: int
    retire_after_failures: int
    max_runs_per_day: int
    sample_max_chars: int
    retry_delay_seconds: int
    lease_seconds: int


def load_llm_settings(directory: Path | None = None) -> LlmSettings:
    """[normalize.llm]을 읽어 검사한다.

    Raises:
        ConfigError: 값이 없거나 범위를 벗어났다.
    """
    section = _llm_section(_merged(directory))
    return LlmSettings(
        max_attempts=_int(section, "normalize.llm", "max_attempts", 1, 10),
        block_after_failures=_int(section, "normalize.llm", "block_after_failures", 1, 100),
        retire_after_failures=_int(section, "normalize.llm", "retire_after_failures", 1, 1000),
        max_runs_per_day=_int(section, "normalize.llm", "max_runs_per_day", 1, 1_000_000),
        sample_max_chars=_int(section, "normalize.llm", "sample_max_chars", 500, 20_000),
        retry_delay_seconds=_int(section, "normalize.llm", "retry_delay_seconds", 1, 86_400),
        lease_seconds=_int(section, "normalize.llm", "lease_seconds", 1, 86_400),
    )


def _llm_section(merged: dict[str, Any]) -> dict[str, Any]:
    section = merged.get("normalize", {}).get("llm", {})
    return section if isinstance(section, dict) else {}


def _merged(directory: Path | None) -> dict[str, Any]:
    directory = CONFIG_DIR if directory is None else directory
    merged = _read(directory / "default.toml")
    local = directory / "local.toml"
    return _merge(merged, _read(local)) if local.exists() else merged


def load_settings(directory: Path | None = None) -> Settings:
    """설정 파일을 읽어 검사한 Settings를 돌려준다.

    Args:
        directory: default.toml과 local.toml이 있는 폴더. 없으면 저장소 config/.

    Raises:
        ConfigError: 값이 없거나 범위를 벗어났다.
    """
    merged = _merged(directory)
    normalize = merged.get("normalize", {})
    asset_lookup = merged.get("asset_lookup", {})
    llm = _llm_section(merged)
    return Settings(
        batch_size=_int(normalize, "normalize", "batch_size", 1, 10_000),
        lease_seconds=_int(normalize, "normalize", "lease_seconds", 1, 86_400),
        connect_timeout_seconds=_int(normalize, "normalize", "connect_timeout_seconds", 1, 3600),
        asset_statement_timeout_ms=_int(
            asset_lookup, "asset_lookup", "statement_timeout_ms", 1, 2_147_483_647
        ),
        retire_after_failures=(
            _int(llm, "normalize.llm", "retire_after_failures", 1, 1000)
            if "retire_after_failures" in llm
            else 5
        ),
    )


def _int(table: dict[str, Any], section: str, key: str, low: int, high: int) -> int:
    """설정 값 하나를 low~high 정수로 읽는다.

    Args:
        table: 값이 든 설정 표.
        section: 오류 메시지에 쓸 표 이름.
        key: 읽을 키.
        low: 허용하는 최솟값.
        high: 허용하는 최댓값.

    Raises:
        ConfigError: 값이 없거나 정수가 아니거나 범위를 벗어났다.
    """
    value = table.get(key)
    if type(value) is not int or not low <= value <= high:
        raise ConfigError(f"[{section}] {key}는 {low}~{high} 정수여야 한다")
    return value


def _read(path: Path) -> dict[str, Any]:
    """TOML 파일 하나를 읽는다.

    Args:
        path: 읽을 파일.
    """
    with path.open("rb") as f:
        return tomllib.load(f)


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """표 안쪽까지 재귀로 합친다. 같은 키는 over가 이긴다.

    Args:
        base: 기본 설정.
        over: 덮어쓸 설정.
    """
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out
