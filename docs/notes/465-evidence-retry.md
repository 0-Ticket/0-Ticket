---
issue: 465
date: 2026-12-11
owner: uptime-zero
plan: 465-evidence-retry.md
supersedes: []
---

# 근거 ID·siem_ref 위반에 수정 재요청을 보낸다

## 한 일

공용 실행기(`src/soc/agent/runner.py`의 `_execute()`)가 응답마다 형식 검사 → 근거 장부 검사 → `siem_ref` 검사를 차례로 하고, 위반이 있으면 남은 `max_turns` 안에서 고쳐 달라는 재요청을 보낸다. 재요청은 종류별 1회(형식 1회 + 근거 1회, 최대 2회)다. 장부 위반과 `siem_ref` 위반은 둘 다 검사한 뒤 메시지 하나에 합친다. 재요청 뒤에도 근거 위반이면 지금처럼 `evidence_id_error`, 재요청할 턴이 없으면 모델을 부르지 않고 `budget_exceeded`(`validation="evidence_id_error"`)로 끝난다. 재요청 메시지에는 고정 문장과 위반 위치(예: `timeline[2].evidence_ids[0]`, 종류별 최대 10개, 넘으면 `외 N건`)만 들어가고 모델이 낸 값은 들어가지 않는다. `siem_ref` 대조는 보정 없이 정확히 일치해야 한다. L1·L2·L3·norm의 `run_task`를 쓰는 모든 태스크에 적용된다.

## 계획과 달라진 점

- 경로 탐색 함수는 `_bad_item_paths`(비공개)로 두고 테스트가 직접 가져다 쓴다. 기존 `_as_json`·`_screen_item`과 같은 관례다.
- `_cited_refs`는 위반이면 예외 대신 `None`을 돌려준다. 장부 위반과 합쳐 재요청하려고 바꿨다. 추출 함수 예외는 지금처럼 바로 멈춘다. 이 함수는 `runner.py` 안에서만 쓴다.
- 턴 부족 `detail`은 `형식 오류 재요청에 남은 턴이 없다` / `근거 오류 재요청에 남은 턴이 없다`다. 재요청 뒤 근거 위반의 `detail`은 `재요청 뒤에도 근거 위반이 남았다`다(종류별 문장은 넣지 않았다).
- 재요청 메시지 형식: `<고정 문장> 위치: <경로>, <경로>[ 외 N건]`. 두 종류가 함께면 근거 ID 문장 → 줄바꿈 → `siem_ref` 문장 순이다.

## 다음 사람이 알아야 할 것

- **실패 코드가 바뀌는 경우가 있다.** 남은 턴이 없을 때 근거 위반은 예전엔 `evidence_id_error`였고 이제는 `budget_exceeded`다(`validation`은 `evidence_id_error`). 호출자(L1 판정, L2 분석 워커, L3 검증, 이벤트 LLM 정규화)는 두 코드를 모두 재시도하지 않는 실패로 다뤄 흐름은 같다. 실패 통계를 낼 때는 `details.validation`도 함께 본다.
- **`FakeModel` 시나리오는 재요청 횟수만큼 step이 있어야 한다.** step이 모자라면 `FakeModel`이 `AssertionError`를 내고 실행기는 이를 `provider_error`로 바꾼다. 근거 위반으로 끝나는 테스트는 같은 잘못된 답을 두 번 넣는다(이번에 `test_tools_registry.py`, `test_tools_ssh.py`, `test_tools_siem.py`, `tests/l1/test_l1_judge_db.py`, `test_l3_hunt_db.py`의 시나리오를 그렇게 고쳤다). `FakeModel`은 남은 step을 검사하지 않아 step이 남아도 실패하지 않는다.
- **위치 경로는 안내일 뿐이다.** 판정은 태스크의 `cited_ids`·`cited_refs`가 하고, 경로는 `evidence_ids`·`siem_refs` 키 아래 목록만 본다. 새 태스크가 다른 키에서 근거를 꺼내면 경로가 비어 문장만 간다. 그때는 재요청 효과가 떨어지므로 그 태스크의 근거 키 이름을 맞추는 편이 낫다.
- **재요청 1회의 비용.** 재요청은 앞 대화 전체를 다시 보낸다. 긴 조사 run에서는 재요청 호출이 `max_input_chars`를 넘어 `budget_exceeded`가 날 수 있다(형식 재요청과 같은 한계, `docs/notes/382-siem-direct-evidence.md`).
- **로컬 전용 실패.** 이 PC의 `config/local.toml`(git 무시)이 수집 설정을 덮어써 `tests/ingest/unit/test_config.py`·`test_main_warnings.py` 56건이 로컬에서만 실패한다. 깨끗한 작업 트리에서는 통과한다. 이번 변경과 무관하다.
- **L1 `l1_ticket_judgment`는 실모델로 재지 않았다.** 이 태스크를 실제 LLM으로 돌리는 측정 테스트가 없고, 개발 DB 기준 위반 비율이 1.9%(8/418)라 변화를 보려면 수백 run이 필요하다. 재요청은 L2와 같은 실행기 코드를 타고, L1 동작은 `tests/l1/test_l1_judge_db.py`와 실행기 단위 테스트로 확인했다. 배포 뒤 `agent_logs`에서 근거 재요청 건수를 보면 된다.

## 확인 방법

| 검사 | 결과 |
|---|---:|
| `uv run ruff format --check .` | 통과, 656개 파일 |
| `uv run ruff check .` | 통과 |
| `PYTHONUTF8=1 uv run pytest` (이 PC, 로컬 설정 포함) | 3,893 통과, 56 실패(위 로컬 전용), 1,079 제외 |
| `PYTHONUTF8=1 uv run pytest` (HEAD의 깨끗한 작업 트리) | 3,949 통과, 0 실패, 1,079 제외 |
| `PYTHONUTF8=1 uv run pytest tests/test_agent_core.py tests/test_agent_siem_refs.py tests/test_tools_registry.py tests/test_tools_ssh.py tests/test_tools_siem.py` | 430 통과 |
| `PYTHONUTF8=1 uv run pytest -m db tests/test_l3_hunt_db.py tests/l1/test_l1_judge_db.py tests/test_l2_analyze.py` | 78 통과, 24 제외 |
| `PYTHONUTF8=1 uv run pytest -m "db and not qdrant"` | 1,023 통과, 0 실패, 4,005 제외, 692.70초 |

`-m db` 전체로 돌리면 Qdrant 마커가 함께 붙은 8건(`tests/test_case_index_qdrant.py`, `tests/test_tools_case_search_qdrant.py` 등)이 이 PC의 Qdrant 설정 때문에 실패·오류가 난다(#458 기록과 같다). 그 밖의 DB 테스트는 위 명령으로 모두 통과했다.

실모델 확인(2026-12-11, 사용자 요청으로 AI 도구가 실행): #445 측정 테스트 `tests/test_l2_unanalyzed_candidate_llm.py`(가짜 ELK, 실제 LLM `gpt-6-luna`)를 커밋 `54a95fd`에서 `UC445_RUNS=3`으로 돌렸다(2 passed, 265.85초, Q4·Q5 유효 3회씩). 레포 밖 pytest 플러그인이 회차마다 임시 DB `agent_logs`에서 재요청 문구 포함 여부와 최종 코드만 셌다.

| 태스크 | run | 근거 재요청 run (장부 / siem_ref) | 재요청 뒤 복구 | 최종 실패 |
|---|---:|---|---:|---:|
| `l2_investigate` | 24 | 2 (1 / 1) | 2 | 0 |
| `l2_report` | 24 | 1 (1 / 0) | 1 | 0 |
| `l2_classify` | 9 | 0 | — | 0 |

변경 전이라면 근거 위반으로 버려졌을 run 3건이 모두 재요청 1회로 복구됐다. 형식 재요청·턴 부족은 0건이다. 토큰은 입력 479,894, 출력 30,821이다. 비교: #456 방법 B(같은 테스트, 변경 전, 1회차씩)는 조사 9건 중 3건이 `evidence_id_error`였고, 개발 DB `agent_logs`는 조사 75건 중 12건이었다. 재요청이 3건뿐이라 복구율은 참고용이다.

주요 테스트:

- `tests/test_agent_core.py`: `test_evidence_typo_is_fixed_by_one_retry`, `test_retry_message_never_contains_the_model_values`, `test_evidence_retry_that_still_violates_ends_with_evidence_id_error`, `test_no_turns_left_for_evidence_retry_is_budget_exceeded`, `test_format_then_evidence_retry_uses_both_retries`, `test_evidence_violation_after_both_retries_ends`, `test_format_retry_is_still_available_after_an_evidence_retry`, `test_second_retry_without_remaining_turns_is_budget_exceeded`, `test_extraction_failure_is_not_retried`, `test_more_than_ten_bad_paths_are_capped`, `test_bad_paths_follow_contract_field_names_and_skip_dynamic_keys`, `test_no_path_found_sends_sentence_without_location`
- `tests/test_agent_siem_refs.py`: 선행 공백 `siem_ref` 재요청 복구(정확한 `(_index, _id)`), 두 위반 합침, 재요청 뒤 위반, 턴 부족, `cited_refs` 추출 실패 무재요청, 재요청 중 새로 본 ref 통과
- 손 샘플: `tests/fixtures/agent/evidence_id_retry_ok.json`, `evidence_id_error_once.json`, `evidence_id_error.json`(두 번 위반), `format_then_evidence_ok.json`, `format_then_evidence_twice.json`, `evidence_then_format_ok.json`, `evidence_ids_many_bad.json`
