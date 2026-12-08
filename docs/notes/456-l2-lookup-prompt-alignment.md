---
issue: 456
date: 2026-12-08
owner: uptime-zero
plan: 456-l2-lookup-prompt-alignment.md
supersedes: []
---

# L2 조사가 `null` 인자 조회로 실패하지 않고, 사건 구간 밖 조회는 인정·인용되지 않으며, L2 프롬프트의 도구 지시가 맞춰졌다

## 한 일

- `summarize_lookup(rows, *, window)`(`src/soc/l2/analyze/worker.py`)는 값이 `None`인 `query_siem` 인자를 빼고(`cleaned`) 남은 인자만 `evidence` 규칙으로 검증한다. 모르는 키는 값이 `None`이어도 거부한다. 보고 입력 `lookup[].query`는 `cleaned`다.
- 조회 구간이 사건 구간과 겹쳐야(`start_ms < window["to"]` 그리고 `end_ms > window["from"]`) 인정한다. 겹치지 않는 조회는 `lookup`에서 빠지고 `lookup_errors`에도 세지 않는다. 인정된 조회가 없으면 기존대로 `missing_siem_query`다. `handle()`은 `context.window`를 넘긴다.
- `l2.md`에는 분류 줄과 비슷한 사례 줄만 남겼다. 조사 전용 줄(엔티티 시간순, 확인된 근거까지만, `lookup_indicator`, KEV·CVE 영향 판단)은 `l2_investigate.md`로, 보고 전용 줄(기법↔근거, ATT&CK·CVE 도구 확인, 확정은 사람)은 `l2_report.md`로 옮겼다. 차단·성공 판정 줄은 두 작업 프롬프트에 이미 있어 지웠다.
- `l2_report.md` 첫 줄의 "도구는 부르지 않는다"를 "SIEM 조회와 원문 조회 도구는 없다. ATT&CK 기법과 CVE만 도구로 확인하고, 같은 기법 ID나 CVE는 한 번만 확인한다"로 고쳤다. `[tools.allowed]`와 D-086은 그대로다.
- `tests/test_l2_unanalyzed_candidate_llm.py`의 `null` 우회는 `_rejects_null_arguments()`가 합성 조회 한 줄로 확인해, `summarize_lookup()`이 그 줄을 버리는 옛 코드에서만 켠다.

## 계획과 달라진 점

- 유효 키 집합은 함수 안이 아니라 모듈 상수(`_QUERY_KEYS`, `_EVIDENCE_KEYS`)로 두었다. 둘 다 `TARGET_FILTERS`에서 만든다.
- `window`는 키워드 전용 필수 인자다. 옛 호출(`summarize_lookup(rows)`)은 `TypeError`가 난다. 부르는 곳은 `handle()`과 테스트뿐이라 모두 고쳤다.
- 사건 구간 밖 DB 테스트를 계획의 두 파일(`test_l2_branch_db.py`, `test_l2_report_evidence_db.py`)에 하나씩 두었다. 기존 DB 테스트의 조회 범위는 새 구간 검사와 이미 겹쳐 샘플을 바꿀 필요가 없었다.

## 다음 사람이 알아야 할 것

- **알려진 위험(계획 "알려진 위험")은 배포 뒤 사람이 본다.** 이 수정으로 보고 → 근거 발급 → 분석 요약 → 다음 분류 경로가 운영에서 처음 돈다. 같은 공격의 분리(#445 측정 6/10. #445는 #453 전 코드에서 쟀으므로, #453의 엔티티 후보 방식(이 브랜치의 기반 `05d0484`에 이미 들어 있음)에서 다시 재야 한다), `evidence_id_error` 같은 보고 실패, 비용·쓰기 증가가 나타날 수 있다.
- **`missing_siem_query`의 원인 가리기.** 이제 다음 세 경우가 모두 같은 실패다: 조회를 안 했음, 조회가 오류로 끝났음, 조회가 사건 구간 밖이었음(초 단위 `start_ms` 같은 단위 오류 포함). 그 run의 Agent Log(`agent_logs` `kind='tool'`, `name='query_siem'`)에서 `outcome`과 `input`의 `start_ms`·`end_ms`를, 실패 기록의 시각과 Incident 근거 시각 − `[l2.analyze] lookback_ms`와 비교하면 가려진다.
- 사건 구간 `to`는 `handle()` 시작 시각이다. 조사가 그 뒤 시각까지 조회해도 `start_ms`가 `to`보다 앞이면 인정된다(포함이 아니라 겹침).
- `l2.md`가 바뀌어 `l2_classify`·`l2_investigate`·`l2_report`의 `prompt_version`이 모두 바뀌었다. 분류에 들어가는 분류 지시는 그대로이고, 분류 합성 텍스트에서 ATT&CK·평판 줄이 빠졌다.
- **후속 정리 후보(이 이슈 범위 밖).** `l2.md`에 남은 두 줄을 옮길지 따로 정한다.
  - 분류 줄: `l2_classify.md`로 옮길지.
  - `search_similar_cases` 줄: #453(D-103)이 `l2_classify`의 허용 도구에서 이 도구를 뺐으므로, 지금은 `l2_investigate`만 쓰는 도구의 설명이다. `l2_investigate.md`로 옮길지.
  - 확정 계획은 #453이 열려 있던 때 기준이라 두 줄을 남겼다. `test_l2_classify_instructions_leave_out_task_only_lines`가 분류 합성 텍스트에 `search_similar_cases`가 있는지 보는 것도 그 때문이다. 옮기면 이 검사도 함께 바꾼다.
- 이 브랜치는 #453(PR #455, `05d0484`)이 머지된 `origin/main`에서 분기했다. `05d0484`는 `tests/test_agent_prompts.py`를 건드리지 않아 그쪽과 겹치는 곳은 없다. 계획 파일의 "#455와 함께 고친다"는 확정 시점 기준 문구다.
- 로컬에 `config/local.toml`이 있으면 `tests/ingest/unit/test_config.py`·`test_main_warnings.py` 56건이 실패한다. 이 변경과 무관하다(아래 "확인 방법").

## 확인 방법

- 테스트를 먼저 쓰고, 옛 판정 로직에 `window` 인자만 붙인 코드로 돌려 새 동작 테스트가 실패하는 것을 확인했다. 단위 테스트 2건(`test_lookup_drops_null_arguments_from_query`, `test_lookup_requires_overlap_with_incident_window`)과 DB 테스트 3건(`test_lookup_outside_the_incident_window_never_reports`, `test_null_optional_arguments_reach_the_report_without_none`, `test_a_lookup_outside_the_incident_window_is_missing_siem_query`)이 실패했고, 새 코드에서는 모두 통과한다.
- 추가한 샘플: `tests/fixtures/l2/lookup.json`의 `nulls`, `unknown_null`, `outside`, `straddle`.
- 프롬프트: `tests/test_agent_prompts.py`에 4건을 추가했다. 보고에 도구 금지 문구가 없고 ATT&CK·CVE 확인이 있는지, 분류 합성 텍스트에 조사·보고 전용 줄이 없는지, 조사에 `lookup_indicator`·KEV 해석이 있는지, 보고에 기법 근거 규칙이 있는지를 본다. `test_l2_stage_prompt_checks_blocked_or_succeeded_in_analysis`는 지우지 않고, 옮긴 문구를 새 위치에서 검사하도록 바꿨다. `[tools.allowed].l2_report`는 기존 `tests/test_agent_config.py`가 이미 검사한다.
- `PYTHONUTF8=1`로 실행:
  - `uv run ruff format --check .`: 646 files already formatted
  - `uv run ruff check .`: 통과
  - `uv run pytest`: 3856 통과, 56 실패. 실패는 모두 `tests/ingest/unit/test_config.py`(52)·`test_main_warnings.py`(4)이고, `config/local.toml`이 없는 worktree에서는 이 두 파일 58건이 통과한다.
  - `uv run pytest -m db tests/test_l2_branch_db.py tests/test_l2_report_evidence_db.py`: 82 통과
  - `uv run pytest -m db`(전체): 994 통과
- `uv run pytest -m llm --collect-only tests/test_l2_unanalyzed_candidate_llm.py`로 수집만 확인했다. 실제 LLM은 부르지 않았다. `_rejects_null_arguments()`는 가짜 함수 4종(옛·새 시그니처 × 버림·통과)으로 True·False를 확인했다.
- 실제 LLM 확인(계획 완료 기준의 사람 확인 항목)은 아직 하지 않았다.
