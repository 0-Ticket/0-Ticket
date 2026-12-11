---
issue: 472
date: 2026-12-11
owner: uptime-zero
plan: 472-tool-arg-budget.md
supersedes: []
---

# 인자 오류는 도구를 막지 않고 안내하며, 입력 예산이 도구 정의를 센다

## 한 일

- 모델이 도구 인자를 틀려도(`invalid_argument`) 그 도구가 run 끝까지 막히지 않는다. 연속 실패 차단은 `timeout`·`unavailable`·`failed`·`not_allowed`만 센다. 인자 오류는 카운터를 올리지도 되돌리지도 않고, 호출 수는 `max_turns`가 막는다.
- 인자 오류 문구가 어긴 규칙을 알려 준다: `TOOL_ERROR tool=query_siem code=invalid_argument reason=time_range arg=end_ms` 다음 줄에 고정 안내. 사유 코드는 Agent Log `details.reason`에도 남는다. 다른 오류 코드의 문구는 전과 글자까지 같다.
- 입력 예산 검사(`screen_input`)와 사전 측정(`first_call_size`)이 매 호출에 함께 나가는 도구 정의(Chat Completions 요청 모양 JSON)를 같은 함수 `tool_definition_chars`로 센다. 그만큼 `max_input_chars` 기본값을 올렸다(l1 40,000 / l2 78,000 / l3 78,000 / norm 60,000). 실제로 보내는 요청 크기는 전과 같다.
- 활성화 파이프 시작 점검 `probe_llm`이 토큰 제한 인자 없이 `"ping"`만 보낸다. 추론 모델에서 `max_tokens` 때문에 400으로 기동이 막히던 문제를 없앴다.

## 계획과 달라진 점

- 사유 코드 낱말(계획에서 개발 때 정하기로 함):
  - 스키마 검사: `bad_json`, `unknown_argument`(인자 이름 없음), `missing_required`, `type`, `range`, `length`, `pattern`, `enum`
  - internal: `time_range`, `entity_pair`, `kind_filter`, `severity_range`
  - siem: `time_range`, `target_not_configured`, `filter_not_allowed`, `too_many_filters`, `ip_format`, `field_not_allowed`. 모델 도구가 아닌 `fetch_document`에도 `index_format`·`doc_id`를 붙였다(모델 문구로는 나가지 않는다)
  - local_intel: `technique_id`, `cve_id`, `name_length` / confirmed_cases: `query_length` / similar_cases: `ticket_or_query`, `query_length` / threat_intel: `indicator_format`
  - ssh: `host_not_configured`, `host_check_not_allowed`, `check_argument`, `missing_required`, `type`, `value_format`
- `query_siem`은 "대상에 허용되지 않은 필터" 검사를 "필터 개수" 검사보다 먼저 한다. 둘 다 어기면 `filter_not_allowed`가 먼저 나온다. 원래는 한 조건으로 묶여 있었다.
- `first_call_size`는 도구를 고를 때 `default_registry().session(...)`에 아무것도 하지 않는 기록기(`runner._NoRecorder`)를 넘겨 run과 같은 선택 경로를 쓴다. 선택 로직을 따로 두지 않았다.

## 다음 사람이 알아야 할 것

- **SSH 도구의 거부 반복이 더는 막히지 않는다.** 로그에 섞인 지시로 모델이 셸 특수문자·`-` 옵션 값을 계속 넣어 보면, 예전에는 2회 만에 도구가 막혔지만 이제는 `max_turns`까지 매번 `invalid_argument`로 거부된다. 값 검사는 그대로라 명령은 실행되지 않는다.
- **사유 코드·인자 이름은 레지스트리가 한 번 더 거른다.** 사유 코드는 `[a-z][a-z0-9_]{0,39}` 모양일 때만, 인자 이름은 그 도구에 정의된 인자일 때만 문구에 들어간다. 새 `check()`에서 인자 이름을 넘길 때는 모델이 보낸 dict 키가 아니라 코드 상수(`FILTERS`, `CHECK_ARGS` 등)에서 꺼낸 이름을 쓴다.
- **`first_call_size`는 운영 레지스트리 기준이다.** `run_task(registry=...)`로 가짜 레지스트리를 넣는 테스트에서는 두 값이 다를 수 있다. 테스트 설정의 허용 목록이 운영 레지스트리에 없는 이름이면 `ToolConfigError`로 도구 글자 수가 0이 된다(그래서 기존 `test_l2_*`·`test_l3_*`의 크기 비교는 바뀌지 않았다).
- **도구 정의 크기(기본 설정, 공유 객체 없음, 요청 모양):** l1 7,349 / `l2_investigate` 12,815 / `l3_verify` 13,645 / `norm_event` 2,764. 임베더가 있으면 `search_similar_cases`·`search_confirmed_cases`가 붙어 더 커지고, SSH·VT·AWS 도구를 켜도 커진다. 도구를 켠 배포는 `max_input_chars`를 다시 봐야 할 수 있다.
- **L2 체크포인트 상한(#458)도 78,000으로 커졌다.** `max_input_chars`를 따라간다.
- **Agent Log tool 줄 `input`에는 원래부터 모델이 보낸 인자가 그대로 남는다.** 이번 변경은 모델 문구·`output`·`details`에 값이 없게 한 것이다.
- **로컬 검사 환경.** Windows(cp949)에서는 `PYTHONUTF8=1` 없이 pytest 수집이 깨진다. 커밋되지 않는 `config/local.toml`이 있으면 `tests/ingest/unit/test_config.py`·`test_main_warnings.py` 56건이 실패한다(깨끗한 `origin/main` 작업 트리에서는 통과. 이 이슈와 무관).

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`: 통과
- `PYTHONUTF8=1 uv run pytest`: 3,944 통과, 56 실패(위 `config/local.toml` 원인의 ingest 테스트만), 1,095 deselected. 이 브랜치를 `config/local.toml` 없는 깨끗한 작업 트리로 꺼내 그 두 파일을 돌리면 58건 모두 통과
- 관련 테스트 묶음 563건 통과
- `uv run pytest -m "db or qdrant"`(로컬 PostgreSQL·Qdrant): 1,073 통과. `tests/test_l2_branch_db.py` 107건 포함
- 주요 테스트
  - `tests/test_tools_registry.py`: `test_invalid_arguments_do_not_block_the_tool`, `test_invalid_argument_from_handler_does_not_block_the_tool`, `test_invalid_argument_neither_raises_nor_resets_the_failure_count`, `test_invalid_argument_text_names_reason_and_defined_arg`(fixture `tests/fixtures/tools/invalid_arguments.json` 12건), `test_invalid_argument_text_never_echoes_model_values`, `test_invalid_argument_text_drops_undefined_arg_and_odd_reason`, `test_tool_error_text_other_codes_ignore_reason_and_arg`
  - `tests/test_tools_siem.py`: `test_siem_check_reports_reason_and_defined_arg`, `test_siem_too_many_filters_reports_reason`
  - `tests/test_agent_tool_budget.py`: `test_budget_includes_tool_definitions`, `test_first_call_size_matches_what_the_run_checks`, `test_first_call_size_with_broken_tool_config_counts_zero_tool_chars`, `test_first_call_size_makes_no_network_or_db_calls` 등 9건
  - `tests/test_pipeline_norm.py`: `test_the_llm_probe_sends_a_fixed_ping_without_any_token_limit`
- 실제 LLM 시작 점검(개발 DB에 등록된 연결, 단계는 띄우지 않고 `run_checks`만): 변경 전 코드(`origin/main`)는 `llm` FAIL(`BadRequestError`), 변경 후 `llm` OK. 같은 실행에서 `migrations`는 개발 DB에 #458 마이그레이션 1건이 적용되지 않아 FAIL이었다(이 이슈와 무관). 개발 DB에 그 마이그레이션을 적용한 뒤 다시 점검하니 8개 항목 모두 OK였다.
