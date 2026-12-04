"""L3 설정 로더: config/default.toml 위에 config/local.toml을 덮어쓰고 [l3]만 돌려준다(#221)."""

from pathlib import Path

import pytest

from soc.l3.config import load_config
from soc.l3.intel.collect import ConfigError, read_settings

REPO_CONFIG = Path(__file__).resolve().parents[1] / "config"


def test_default_config_reads_into_settings(default_config_dir: Path) -> None:
    config = load_config(default_config_dir)
    assert set(config) == {"l3"}
    settings = read_settings(config["l3"])
    assert [(s.name, s.kind) for s in settings.sources] == [
        ("boannews", "rss"),
        ("thehackernews", "rss"),
        ("cisa_kev", "cisa_kev"),
    ]
    assert all(s.url.startswith("https://") for s in settings.sources)
    assert settings.attack.version == "20.0"
    assert settings.attack.url.endswith("/enterprise-attack-20.0.json")
    assert settings.summary_max_chars == 1000
    # 공개 피드라 비밀 값도 환경변수 이름도 없다
    text = (REPO_CONFIG / "default.toml").read_text(encoding="utf-8")
    l3_part = text[text.index("[l3") :]
    assert "_env" not in l3_part


def test_default_config_has_news_filters(default_config_dir: Path) -> None:
    sources = read_settings(load_config(default_config_dir)["l3"]).sources
    assert {s.name: (s.include_categories, s.exclude_title) for s in sources} == {
        "boannews": (("사건\u00b7사고",), ()),
        "thehackernews": (
            (),
            (
                "weekly recap",
                "threatsday",
                "[webinar]",
                "expert webinar",
                "watch this webinar",
                "join this webinar",
            ),
        ),
        "cisa_kev": ((), ()),
    }


def test_local_overrides_default_and_only_l3_is_returned(tmp_path: Path) -> None:
    (tmp_path / "default.toml").write_text(
        '[llm]\nmodel = "a"\n'
        "[l3.intel]\nsummary_max_chars = 1000\n"
        '[l3.intel.attack]\nversion = "20.0"\nurl = "https://a.example.com/20.json"\n',
        encoding="utf-8",
    )
    (tmp_path / "local.toml").write_text(
        '[l3.intel.attack]\nversion = "19.2"\n[other]\nx = 1\n', encoding="utf-8"
    )
    config = load_config(tmp_path)
    assert config == {
        "l3": {
            "intel": {
                "summary_max_chars": 1000,
                "attack": {"version": "19.2", "url": "https://a.example.com/20.json"},
            }
        }
    }


def test_missing_local_is_fine(tmp_path: Path) -> None:
    (tmp_path / "default.toml").write_text("[l3.intel]\nsummary_max_chars = 5\n", encoding="utf-8")
    assert load_config(tmp_path) == {"l3": {"intel": {"summary_max_chars": 5}}}


def test_missing_l3_section_gives_empty(tmp_path: Path) -> None:
    (tmp_path / "default.toml").write_text('[llm]\nmodel = "a"\n', encoding="utf-8")
    assert load_config(tmp_path) == {"l3": {}}


def read_l3(directory: Path) -> dict:
    return load_config(directory)["l3"]


@pytest.mark.parametrize(
    "change",
    [
        lambda c: c["intel"].pop("attack"),
        lambda c: c["intel"]["sources"][0].update(kind="atom"),
        lambda c: c["intel"]["sources"][0].update(url="http://feeds.example.com/x.xml"),
        lambda c: c["intel"]["sources"][1].update(name=c["intel"]["sources"][0]["name"]),
        lambda c: c["intel"]["sources"][0].update(name=""),
        lambda c: c["intel"].update(summary_max_chars=0),
        lambda c: c["intel"]["limits"]["rss"].update(max_bytes="5MB"),
        lambda c: c["intel"]["limits"].pop("cisa_kev"),
    ],
)
def test_bad_settings_are_rejected(change, default_config_dir: Path) -> None:
    l3 = read_l3(default_config_dir)
    change(l3)
    with pytest.raises(ConfigError):
        read_settings(l3)


# 저장 전 필터 설정(#417). sources[0]은 boannews(rss), sources[2]는 cisa_kev다
SECRET = "VALUE-MUST-NOT-APPEAR"


@pytest.mark.parametrize("key", ["include_categories", "exclude_title"])
@pytest.mark.parametrize(
    ("index", "value"),
    [
        (2, [SECRET]),  # cisa_kev에는 쓸 수 없다
        (0, SECRET),  # 목록이 아니다
        (0, []),
        (0, [SECRET, 5]),
        (0, [SECRET, ""]),
        (0, [SECRET, "   "]),
    ],
)
def test_bad_filter_settings_are_rejected_without_values(
    key: str, index: int, value: object, default_config_dir: Path
) -> None:
    l3 = read_l3(default_config_dir)
    l3["intel"]["sources"][index][key] = value
    with pytest.raises(ConfigError) as caught:
        read_settings(l3)
    assert key in str(caught.value)
    assert SECRET not in str(caught.value)


def test_unknown_source_key_is_rejected_with_names_only(default_config_dir: Path) -> None:
    l3 = read_l3(default_config_dir)
    l3["intel"]["sources"][0]["include_category"] = [SECRET]
    with pytest.raises(ConfigError) as caught:
        read_settings(l3)
    message = str(caught.value)
    assert "boannews" in message
    assert "include_category" in message
    assert SECRET not in message


def test_unknown_keys_outside_sources_are_ignored(default_config_dir: Path) -> None:
    l3 = read_l3(default_config_dir)
    l3["intel"]["extra"] = 1
    l3["intel"]["limits"]["rss"]["extra"] = 1
    l3["intel"]["attack"]["extra"] = 1
    read_settings(l3)


def test_category_setting_is_stripped(default_config_dir: Path) -> None:
    l3 = read_l3(default_config_dir)
    l3["intel"]["sources"][0]["include_categories"] = ["  사건\u00b7사고  "]
    assert read_settings(l3).sources[0].include_categories == ("사건\u00b7사고",)
