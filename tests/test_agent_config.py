"""에이전트 설정 로더: config/default.toml 위에 config/local.toml을 덮어쓴다(#209)."""

from pathlib import Path

from soc.agent.config import load_config
from soc.agent.types import TASK_NAMES

REPO_CONFIG = Path(__file__).resolve().parents[1] / "config"


def test_default_config_has_only_known_sections_and_no_secrets(default_config_dir: Path) -> None:
    config = load_config(default_config_dir)
    assert {"llm", "agent", "tools"} <= set(config)
    assert not {"base_url", "model", "api_key_env"} & set(config["llm"])  # DB에 둔다(#446)
    for stage in ("l1", "l2", "l3"):
        assert isinstance(config["agent"][stage]["max_turns"], int)


def test_default_llm_and_budget_values(default_config_dir: Path) -> None:
    config = load_config(default_config_dir)
    llm = config["llm"]
    assert llm["allowed_local_hosts"] == []
    # Foundry는 도구 정의에 strict를 켜면 최종 답이 빈 문자열로 온다(#224 실측).
    # #215에서 기본값을 바꿨다
    assert llm["strict_mode"] is False
    assert llm["timeout_seconds"] == 60
    assert llm["rate_limit_retries"] == 3
    assert "api_version" not in llm
    agent = config["agent"]
    assert agent["l1"]["max_turns"] == 7
    assert [agent[s]["max_input_chars"] for s in ("l1", "l2", "l3")] == [40_000, 78_000, 78_000]
    assert [agent[s]["reasoning_effort"] for s in ("l1", "l2", "l3")] == ["low", "medium", "medium"]
    tool_chars = [agent[s]["max_tool_result_chars"] for s in ("l1", "l2", "l3")]
    assert tool_chars == [6_000, 8_000, 8_000]  # #211


def test_default_tools_config(default_config_dir: Path) -> None:
    """도구 설정과 단계별 허용 목록(#211, #212, #213).

    비밀 값은 없고, 환경변수 이름은 [tools.siem]·[tools.ssh]·[tools.threat_intel]에만 있다.
    """
    tools = load_config(default_config_dir)["tools"]
    assert tools["statement_timeout_ms"] == 5000
    assert tools["connect_timeout_seconds"] == 5
    assert tools["max_range_days"] == 7
    assert tools["default_limit"] == 20
    assert tools["max_limit"] == 100
    expected = [
        "get_alert",
        "get_event",
        "query_records",
    ]
    # #382: 발급한 원문을 읽는 도구. query_siem 뒤에 온다
    with_raw = [*expected, "query_siem", "get_raw"]
    # 키는 태스크 이름이다(#382, D-086). 단계 키는 두지 않는다 — 등록되지 않은 태스크는 기본 거부다.
    # query_siem은 근거를 발급하는 태스크에만 있고 l2_classify·l2_report에는 없다.
    local_intel = ["get_attack_technique", "search_attack_techniques", "get_cve"]
    # AWS 스크립트 도구(#414, D-092)는 기본으로 어느 태스크에도 없다(배포에서 켠다)
    allowed = tools["allowed"]
    assert sorted(allowed) == sorted(TASK_NAMES)
    l1_tools = [*with_raw, "lookup_indicator", "search_similar_cases"]
    assert allowed["l1_alert_triage"] == l1_tools
    assert allowed["l1_ticket_judgment"] == l1_tools
    # l2_classify는 공격자 측 엔티티로 후보를 찾아 유사 사례 검색을 쓰지 않는다(#453, D-103)
    assert allowed["l2_classify"] == expected
    assert allowed["l2_investigate"] == [
        *expected,
        "query_siem",
        "count_siem",
        "get_raw",
        "run_host_check",
        "lookup_indicator",
        *local_intel,
        "search_similar_cases",
    ]
    assert allowed["l2_report"] == local_intel
    # 행위자 조회(#389)는 l3만이다. 단계 키 l3가 태스크 키 둘로 갈렸으므로 둘 다에 있다
    l3_tools = [
        *expected,
        "query_siem",
        "count_siem",
        "get_raw",
        "run_host_check",
        *local_intel,
        "get_attack_actor",
        "search_confirmed_cases",  # Case 검색(#392)도 둘 다에 있다
    ]
    # 가설 생성은 데이터를 조회하지 않는다. 조회는 검증이 한다(#462, D-104)
    assert allowed["l3_hypothesize"] == [*local_intel, "get_attack_actor", "search_confirmed_cases"]
    assert allowed["l3_verify"] == l3_tools
    assert tools["local_intel"] == {
        "attack_version": "20.0",
        "description_max_chars": 600,
        "list_max_items": 20,
        "log_data_components": [
            "Network Traffic Content",
            "Network Traffic Flow",
            "Network Connection Creation",
            "Application Log Content",
            "Response Content",
        ],
        "actor_techniques_max": 20,
    }
    assert tools["similar_cases"] == {
        "limit_default": 5,
        "limit_max": 10,
        "min_score": 0.6,
        "query_max_chars": 200,
        "reason_max_chars": 300,
        "entities_max": 5,
    }
    # 모두 초안값이다(#392, D-087). min_score는 실모델로 재지 못했다
    assert tools["confirmed_cases"] == {
        "limit_default": 2,
        "limit_max": 3,
        "min_score": 0.5,
        "query_max_chars": 200,
        "text_max_chars": 600,
        "list_max_items": 10,
        "result_max_chars": 4000,
    }


def test_local_overrides_default(tmp_path: Path) -> None:
    (tmp_path / "default.toml").write_text(
        '[llm]\nbase_url = ""\nmodel = "a"\napi_key_env = "SAMPLE_API_KEY"\n'
        "[agent.l1]\nmax_turns = 6\n[agent.l2]\nmax_turns = 12\n[tools]\n"
        "[other]\nignored = 1\n",
        encoding="utf-8",
    )
    (tmp_path / "local.toml").write_text(
        '[llm]\nmodel = "b"\n[agent.l1]\nmax_turns = 2\n', encoding="utf-8"
    )
    config = load_config(tmp_path)
    assert config["llm"] == {"base_url": "", "model": "b", "api_key_env": "SAMPLE_API_KEY"}
    assert config["agent"]["l1"]["max_turns"] == 2
    assert config["agent"]["l2"]["max_turns"] == 12
    assert "other" not in config  # [llm]·[agent]·[tools]만 읽는다


def test_missing_local_is_fine(tmp_path: Path) -> None:
    (tmp_path / "default.toml").write_text('[llm]\nmodel = "a"\n', encoding="utf-8")
    assert load_config(tmp_path)["llm"]["model"] == "a"
