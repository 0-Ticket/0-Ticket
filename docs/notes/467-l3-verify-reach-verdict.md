---
issue: 467
date: 2026-12-14
owner: Interludeal
plan: 467-l3-verify-reach-verdict.md
supersedes: [423-event-normalize-restore.md]
---

# L3 검증 run의 어긋난 지시를 고치고, 문자열 "null"을 거부하고, provider_error 원인을 남긴다

`supersedes`는 일부만 바꾼다. 423의 "`l2_investigate.md` 문장은 바꾸지 않았다"만 해당한다.

## 한 일

- `base.md` 6번은 도구가 있는지에 따른 문장이고(수집 Event는 DB에서, 없거나 모자라면 SIEM에서), 4번은 인자 오류면 고쳐 다시 부를 수 있다고 말한다.
- 조회 순서·반증·레코드 근거 지시는 `l3.md`에서 `l3_verify.md`로 옮겨 가설 생성 run에는 들어가지 않는다. `l3_verify.md`에 종료 문장이 있고 예시 JSON에 `siem_refs`가 있다.
- `l2_investigate.md`도 수집 Event를 DB에서 먼저 읽는다(`query_siem` 1회 성공 의무는 그대로).
- 문자열 인자가 `"null"`(공백·대소문자 무시)이면 모든 도구가 `invalid_argument reason=null_string`으로 거부한다.
- 예외로 끝난 `provider_error` run은 Agent Log 종료 줄 `details`에 `error`(예외 클래스 이름)와 `status_code`(HTTP 상태가 있을 때)가 남는다. 메시지는 남기지 않는다(D-110).

## 계획과 달라진 점

- **범위를 줄였다(2026-12-14, 사람이 정함).** 도구 끄기(`tool_choice="none"`), 400 재호출, `max_turns` +1, 자동 층 문장, 손 확인을 빼고 #483에 맡겼다. #483이 같은 공용 실행기에 "마지막 턴 도구 제거"를 먼저 확정해 두 장치를 함께 둘 수 없었다. 계획 파일 본문과 "바뀐 점"에 반영했다. `runner.py`의 마무리 부분, `compose.py`, `[agent.*]`는 건드리지 않았다.
- `l3_verify.md`에 원래 있던 "가설과 맞지 않는 기록도 찾는다" 줄은 `l3.md`에서 옮긴 반증 줄과 겹쳐 그 줄로 바꿨다.

## 다음 사람이 알아야 할 것

- **L3 검증·가설 생성 run이 턴 한도에서 답을 받는 효과는 #483 머지 뒤에 생긴다.** 그 전까지는 지금처럼 `max_turns`를 넘으면 `budget_exceeded`다.
- **#483 장치에서는 마지막 턴 답이 형식·근거 위반이면 재요청할 턴이 없어 `budget_exceeded`다.**
- #483과 `runner.py`·`l2_investigate.md`가 겹친다. #467을 먼저 머지하고 #483의 L2 실모델 전·후 비교는 그 뒤 `main`에서 하자고 #483에 요청했다(`base.md` 변경이 모든 L2 run의 `prompt_version`을 바꾼다).
- 그 뒤 #483의 PR #484가 열렸고, 비교는 #467 변경 없이 이미 했다. PR 본문에는 변경 후 12턴 마감이 한 번도 발동하지 않았다고 적혀 있어, 도구를 뺀 마지막 턴 요청을 실모델이 받는지는 그 비교로 확인되지 않았다.
- #484(`db0911f`)와는 `runner.py`의 입력 가림 `except` 한 곳이 충돌한다. #484의 본문을 쓰고 `except Exception as exc`와 `cause=_cause(exc)`를 남기면 된다. 나중에 머지하는 쪽이 푼다. #484가 새로 만든 중단 경로는 `budget_exceeded`뿐이라 원인 기록이 빠지는 `provider_error`는 생기지 않는다.
- `provider_error`의 `error`는 시작 전 실패(설정, LLM 연결, 가림 준비, 도구 설정)에도 남는다. LLM 연결이 없으면 `LLMConfigError`다.
- Agent Log `details`의 새 키는 화면 API(`soc.api.routes.hunts`)가 읽지 않는다. 서버 DB에서 본다.
- `"null"`이라는 진짜 값은 검색할 수 없다. L2 조사에서 그런 조회는 오류로 끝나 보고의 `lookup_errors`에 센다. 전에는 `"null"` 필터가 든 조회도 성공한 evidence 조회였으므로, 모델이 고쳐 부르지 않으면 `missing_siem_query`가 늘 수 있다.
- L3 검증의 429가 시도로 세지는 것은 후속(L3 검증 rate_limited, 번호 확인 필요)이다.

### 사람이 할 것

- **실측(계획 8절):** #483 머지 뒤 `main`에서 한다. 시나리오를 심는 방법은 #462 때와 같다(담당 확인). 건수와 코드만 적는다.

| 표의 열 | 보는 곳 |
|---|---|
| 시나리오 | 시나리오를 심은 사람이 적음 |
| 가설 Case 인용 | 서버 SOC 화면 |
| 검증 결과 | 서버 SOC 화면 |
| 실패 코드 | 서버 SOC 화면 |
| 실패 종류 | `agent_logs` 조회 |
| provider `error`·`status_code` | `agent_logs` 조회 |
| 도구 호출 수·인자 오류 수 | `agent_logs` 조회 |
| 입력 토큰 | 서버 SOC 화면 |
| 시간 | 서버 SOC 화면 |

## 확인 방법

2026-12-14, 기준 `b64c0d9`, Windows 11. `config/local.toml`은 없다.

- 처음에는 이 PC의 `uv run pytest`가 `uv trampoline failed to canonicalize script path`로 끝났다. `uv sync --reinstall` 뒤로 된다.
- `uv run ruff format --check .`(679개 파일), `uv run ruff check .`: 통과
- `PYTHONUTF8=1 uv run pytest`: 4,131개 통과, 실패 0(`db` 등 1,120개 제외)
- 임시 PostgreSQL 17.6 컨테이너의 빈 DB에 마이그레이션 41개를 처음부터 적용하고 `PYTHONUTF8=1 uv run pytest -m "db and not qdrant"`: 1,064개 통과, 실패 0(4,187개 제외, 1시간 6분). 컨테이너는 지웠다. `qdrant` 테스트는 돌리지 않았다.
- 이 이슈와 닿는 db 테스트 파일(모두 통과, 괄호는 개수)

| 바꾼 것 | 파일 |
|---|---|
| `null_string` 거부(도구) | `test_tools_db.py`(43), `test_tools_case_search_db.py`(36), `test_tools_local_intel_db.py`(24), `test_tools_similar_cases_db.py`(21) |
| 원인 기록(실행기·Agent Log) | `test_agent_log_db.py`(5), `test_agent_log_durability_db.py`(3), `test_agent_log_norm_db.py`(3), `test_agent_dev_l1_db.py`(6) |
| 프롬프트(L3·L2 run) | `test_l3_hunt_db.py`(59), `test_l3_hunt_worker_db.py`(19), `test_l3_attempts_db.py`(2), `test_l2_scenarios_db.py`(41), `test_l2_branch_db.py`(112) |

- 새 테스트는 고치기 전 코드에서 실패하는 것을 확인했다(`null_string` 5개, 원인 기록 12개, 프롬프트 13개, `db` 1개).
- 주요 테스트
  - `tests/test_tools_registry.py`(`null_string` 3건, `test_only_the_exact_null_word_is_rejected`), `tests/test_tools_siem.py`
  - `tests/test_agent_core.py`: `test_provider_error_leaves_only_the_error_class_and_status`, `test_unexpected_exception_leaves_its_class_name`, `test_other_outcomes_have_no_error_class`
  - `tests/test_agent_log_db.py::test_provider_error_class_and_status_are_stored`
  - `tests/test_agent_prompts.py`: `test_every_task_gets_the_log_rule_that_depends_on_its_tools`, `test_only_the_verify_run_is_told_the_lookup_order`, `test_l2_investigate_reads_collected_events_from_the_db_first`, `test_verify_prompt_example_answer_passes_the_contract`
- #484(`db0911f`)와 위처럼 합친 임시 복사본에서 기본 `pytest`: 4,138개 통과, 실패 0. 합친 상태의 `db` 테스트는 돌리지 않았다.
- 실제 모델 API, ELK, 공용·개발 DB, 서버 화면은 쓰지 않았다. 다만 합친 복사본을 처음 돌릴 때 `-m`을 잘못 줘 `embedder` 테스트가 돌면서 BGE-M3(약 2.2GB)를 이 PC에 내려받았다. `llm`·`elk`·`ssh`·`virustotal` 테스트는 환경변수·설정이 없는 상태라 실패·오류로 끝났다.
