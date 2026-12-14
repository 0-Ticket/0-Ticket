---
issue: 467
date: 2026-12-14
owner: Interludeal
plan: 467-l3-verify-reach-verdict.md
supersedes: []
---

# L3 검증 run의 어긋난 지시, 문자열 "null", 원인 없는 provider_error를 고쳤다(일부 진행 중)

## 한 일

- `base.md` 6번은 도구가 있는지에 따른 문장이고(수집 Event는 DB에서, 없거나 모자라면 SIEM에서), 4번은 인자 오류면 고쳐 다시 부를 수 있다고 말한다.
- 조회 순서·반증·레코드 근거 지시는 `l3.md`에서 `l3_verify.md`로 옮겨 가설 생성 run에는 들어가지 않는다. `l3_verify.md`에 종료 문장이 있고 예시 JSON에 `siem_refs`가 있다.
- `l2_investigate.md`도 수집 Event를 DB에서 먼저 읽게 고쳤다(`query_siem` 1회 성공 의무는 그대로).
- 문자열 인자가 `"null"`(공백·대소문자 무시)이면 모든 도구가 `invalid_argument reason=null_string`으로 거부한다.
- 예외로 끝난 `provider_error` run은 Agent Log 종료 줄 `details`에 `error`(예외 클래스 이름)와 `status_code`(HTTP 상태가 있을 때)가 남는다. 메시지는 남기지 않는다.

**아직 안 한 것(계획의 ③과 그에 딸린 것):** 끝에서 두 번째 턴부터 도구 끄기, 400 재호출, `max_turns` +1, 자동 층 문장, D-110. 아래 "다음 사람이 알아야 할 것"의 #483 때문이다.

## 계획과 달라진 점

- `l3_verify.md`에 원래 있던 "가설과 맞지 않는 기록도 찾는다" 줄은 `l3.md`에서 옮긴 반증 줄과 겹쳐 그 줄로 바꿨다.

## 다음 사람이 알아야 할 것

- **#483과 겹친다(uptime-zero, 2026-12-14 확정).** #483 확정 댓글은 L2 `max_turns` 12를 유지하고, 공용 실행기가 도구 있는 run의 마지막 턴에서 도구를 제거하고 마감 안내를 붙인다고 한다. #467 계획의 ③은 `tool_choice="none"`과 `max_turns` 13이다. 두 장치를 함께 넣으면 안 된다. `l2_investigate.md`도 양쪽이 고친다(#467은 수집 Event 문장, #483은 종료 기준). `base.md` 변경은 모든 L2 run의 `prompt_version`을 바꾸므로 #483의 실모델 전·후 비교에 섞인다. 2026-12-14 현재 #483 브랜치는 원격에 없다.
- `provider_error`의 `error`는 시작 전 실패(설정, LLM 연결, 가림 준비, 도구 설정)에도 남는다. LLM 연결이 없으면 `LLMConfigError`다.
- Agent Log `details`의 새 키는 화면 API(`soc.api.routes.hunts`)가 읽지 않는다. 서버 DB에서 본다.
- `"null"`이라는 진짜 값은 검색할 수 없다. L2 조사에서 그런 조회는 오류로 끝나 보고의 `lookup_errors`에 센다. 전에는 `"null"` 필터가 든 조회도 성공한 evidence 조회였으므로, 모델이 고쳐 부르지 않으면 `missing_siem_query`가 늘 수 있다.
- L3 검증의 429가 시도로 세지는 것은 후속(L3 검증 rate_limited, 번호 확인 필요)이다.

### 사람이 할 것

- **손 확인(계획 7절):** ③이 정해진 뒤에 한다. 아직 안 했다.
- **실측(계획 8절):** 아직 안 했다. 시나리오를 심는 방법은 #462 때와 같다(담당 확인). 건수와 코드만 적는다.

| 표의 열 | 보는 곳 |
|---|---|
| 시나리오 | 시나리오를 심은 사람이 적음 |
| 가설 Case 인용 | 서버 SOC 화면 |
| 검증 결과 | 서버 SOC 화면 |
| 실패 코드 | 서버 SOC 화면 |
| 실패 종류 | `agent_logs` 조회 |
| provider `error`·`status_code` | `agent_logs` 조회 |
| 도구 호출 수·인자 오류 수 | `agent_logs` 조회 |
| 도구를 끈 턴·400 거부 | `agent_logs` 조회 |
| 입력 토큰 | 서버 SOC 화면 |
| 시간 | 서버 SOC 화면 |

## 확인 방법

2026-12-14, 기준 `b64c0d9`, Windows 11. `config/local.toml`은 없다.

- 이 PC에서는 `uv run pytest`가 `uv trampoline failed to canonicalize script path`로 끝나 `.venv/Scripts/python.exe -m pytest`로 돌렸다. CI는 `uv run pytest` 그대로다.

- `uv run ruff format --check .`(678개 파일), `uv run ruff check .`: 통과
- `PYTHONUTF8=1 .venv/Scripts/python.exe -m pytest`: 4,130개 통과, 실패 0(`db` 등 1,120개 제외)
- 새 테스트는 고치기 전 코드에서 실패하는 것을 확인했다(`null_string` 5개, 원인 기록 12개, 프롬프트 13개). 새 `db` 테스트는 고치기 전 코드에서 확인하지 않았다.
- **`db` 테스트는 아직 돌리지 않았다.** Docker 엔진이 꺼져 있었다. 새 `db` 테스트 `test_provider_error_class_and_status_are_stored`도 안 돌렸다.
- 주요 테스트
  - `tests/test_tools_registry.py`(`null_string` 3건, `test_only_the_exact_null_word_is_rejected`), `tests/test_tools_siem.py`
  - `tests/test_agent_core.py`: `test_provider_error_leaves_only_the_error_class_and_status`, `test_unexpected_exception_leaves_its_class_name`, `test_other_outcomes_have_no_error_class`
  - `tests/test_agent_prompts.py`: `test_every_task_gets_the_log_rule_that_depends_on_its_tools`, `test_only_the_verify_run_is_told_the_lookup_order`, `test_verify_prompt_example_answer_passes_the_contract`
- 실제 모델, ELK, 공용·개발 DB, 서버 화면은 쓰지 않았다.
