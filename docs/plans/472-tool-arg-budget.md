---
issue: 472
date: 2026-12-11
owner: uptime-zero
supersedes: []
---

# 공용 에이전트·도구·시작 점검 보완 (인자 오류 차단 제외·안내, 도구 정의 예산 반영, probe_llm 호환)

## 목표

모델이 도구 인자를 두 번 틀려도 도구가 run 끝까지 막히지 않고, 어긴 규칙을 안전하게 알려 받아 고쳐 다시 부른다. 입력 예산(`max_input_chars`)이 매 호출에 함께 나가는 도구 정의를 세어 실제 요청 크기와 맞는다. 활성화 파이프 시작 점검(`probe_llm`)이 추론 모델에서도 통과한다.

## 방법

### 1. `invalid_argument`를 연속 실패 차단에서 빼고 규칙 안내 (`src/soc/tools/registry.py`, 도구별 `check()`)

- `ToolSession._fail()`은 `code != "invalid_argument"`일 때만 `self._failures[name]`을 올린다. `_parse_arguments`·`check()`뿐 아니라 핸들러 안에서 난 `ToolError("invalid_argument")`(예: `ssh.build_command`)도 같다.
- `invalid_argument`는 카운터를 올리지도 0으로 되돌리지도 않는다. `timeout` → `invalid_argument` → `timeout`은 2회 연속으로 보고 차단한다. 성공은 지금처럼 0으로 되돌린다.
- 인자 오류에는 따로 상한을 두지 않는다. `parallel_tool_calls=False`라 호출 수는 단계의 `max_turns`(L1 6, L2·L3 12, norm 10)가 막는다.
- `ToolError(code, reason=None, arg=None)`: 선택 인자 `arg`(도구에 정의된 인자 이름)를 더한다. 기존 호출은 그대로 동작한다. docstring의 "모델에게 가는 문구는 reason과 상관없이 같다"를 "`invalid_argument`일 때만 사유 코드와 인자 이름이 문구에 들어간다"로 고친다.
- `tool_error_text(name, code, *, reason=None, arg=None)`: 기존 두 인자 호출과 호환된다. `invalid_argument`가 아닌 코드의 문구는 지금과 글자까지 같다. `invalid_argument`이면 `reason=<사유 코드>`, 있으면 `arg=<인자 이름>`, 그리고 "인자를 고쳐 다시 호출하라"는 고정 안내를 넣는다.
- 레지스트리가 문구에 넣기 전에 거른다. 인자 이름은 그 도구의 정의된 인자(`_all_args`)에 있을 때만, 사유 코드는 소문자·밑줄 모양의 정해진 코드일 때만 넣는다. 맞지 않으면 뺀다. 인자 값 원문, 정의에 없는 인자 이름(모델이 보낸 문자열), 예외 메시지, 설정 값(예: `max_range_days`), 주소는 넣지 않는다. 설정 상한은 "도구 설명 참고"로만 안내한다.
- 같은 사유 코드를 Agent Log tool 줄 `details.reason`에 남긴다(기존 `reason` 경로).
- 사유 코드를 붙일 곳:
  - 스키마 검사 `_parse_arguments`·`_check_value`: 인자 JSON이 아님·객체가 아님, 정의에 없는 인자(이름 없이), 필수 누락, 타입, 범위, 길이, 패턴, enum.
  - 도구별 `check()`: `internal.py`(시간 범위, 엔티티 짝, kind와 맞지 않는 필터, 심각도 범위), `siem.py`(시간 범위, 설정에서 뺀 대상, 대상에 없는 필터, 필터 개수, IP 형식, `field`), `local_intel.py`(기법 ID, CVE ID, 이름 길이), `confirmed_cases.py`(검색 문장 길이), `similar_cases.py`(`ticket_id`·`query` 둘 중 하나, 문장 길이), `ssh.py`(설정에 없는 호스트·점검, 점검에 맞지 않는 인자, 값 형식), `threat_intel.py`(지표 형식).
  - 사유 코드의 낱말은 개발 때 정하고 기록에 남긴다.

### 2. 도구 정의를 입력 예산에 반영 (`src/soc/agent/llm.py`, `src/soc/agent/runner.py`, `src/soc/tools`)

- 공용 헬퍼 하나가 도구 정의 글자 수를 센다. 세는 모양은 Chat Completions 요청에 실리는 `[{"type":"function","function":{"name","description","parameters","strict"}}]`의 JSON 길이(`ensure_ascii=False`)다.
- `input_chars(instructions, items, tool_chars=0)`: 도구 정의 글자 수를 더한다. 기본값 0이라 기존 호출은 그대로다.
- `screen_input()`: run 시작 때 그 run의 `ToolSession.function_tools()`로 한 번 계산한 값을 쓴다.
- `first_call_size(task, config=None)`: 시그니처는 그대로다. `session()`과 같은 선택 규칙(운영 레지스트리, 태스크별 허용 목록, `tool_services.snapshot()`의 공유 객체, `check_config`·`configure`)으로 고른 도구를 같은 헬퍼로 센다. 선택 로직은 복사하지 않고 레지스트리의 같은 경로를 쓴다. 네트워크·DB에 접속하지 않으므로 `fit_to_budget`에서 여러 번 불려도 된다. 도구 설정 오류(`ToolConfigError`)면 도구 글자 수를 0으로 둔다(실제 run은 시작 전에 `provider_error`로 끝난다).
- `config/default.toml` `max_input_chars`를 도구 정의 분량만큼 올린다. 실제로 보내는 요청 크기는 지금과 같고 계산만 바로잡는다.

  | 단계 | 지금 | 바꾼 뒤 | 도구 정의(요청 모양, 실측) |
  |---|---|---|---|
  | l1 | 32,000 | 40,000 | 7,349 |
  | l2 | 64,000 | 78,000 | 최대 12,815 (`l2_investigate`) |
  | l3 | 64,000 | 78,000 | 최대 13,645 (`l3_verify`) |
  | norm | 56,000 | 60,000 | 2,764 |

- `src/soc/l2/analyze/worker.py`의 64,000 기본값 두 곳(`max_checkpoint_chars`, `.get("max_input_chars", ...)`)도 78,000으로 맞춘다. L2 체크포인트 크기 상한(#458)도 이 값을 따라 커진다.

### 3. `probe_llm` 호환 (`src/soc/pipeline/check.py`)

- `client.chat.completions.create(...)`에서 `max_tokens=16`을 빼고 토큰 제한 인자 없이 고정 문자열 `"ping"`만 보낸다(D-054). admin 연결 확인(`agent/check.py`의 `check_connection`)과 같은 방식이다.

### 4. 문서

- `docs/decisions.md` D-023 메모와 기록에 #472 규칙을 더한다(확정과 함께 커밋).

## 바꿀 곳

- `src/soc/tools/registry.py`: 차단 카운터 분기, `ToolError`의 `arg`·docstring, `tool_error_text` 확장, 스키마 검사 사유 코드, 문구 거르기, 도구 정의 선택 경로
- `src/soc/tools/internal.py`, `siem.py`, `local_intel.py`, `confirmed_cases.py`, `similar_cases.py`, `ssh.py`, `threat_intel.py`: `check()`·인자 검사의 사유 코드·인자 이름
- `src/soc/agent/llm.py`: 도구 정의 글자 수 헬퍼, `input_chars`
- `src/soc/agent/runner.py`: `screen_input`, `first_call_size`
- `src/soc/pipeline/check.py`: `probe_llm`
- `src/soc/l2/analyze/worker.py`: 64,000 기본값 두 곳
- `config/default.toml`: `[agent.l1|l2|l3|norm] max_input_chars`
- `docs/decisions.md`: D-023 메모, 기록
- `tests/fixtures/`: 손으로 만든 도구 인자 샘플
- `tests/test_tools_registry.py`(`test_success_resets_failure_count` 등 `invalid_argument`로 카운터를 건드리던 테스트 포함), `tests/test_tools_siem.py`, `tests/test_tools_ssh.py`, `tests/test_agent_core.py`, `tests/test_pipeline_norm.py`
- 기본 예산 값을 보는 테스트: `tests/test_agent_config.py`, `tests/test_agent_norm_stage.py`, `tests/test_l2_decide.py`, `tests/test_l2_branch_db.py`, `tests/test_l3_case_ids.py`. `tests/test_agent_redact.py`의 32,000은 문자열 길이라 그대로 둔다.

## 다른 코드와 맞물리는 곳

- `ToolError`: 선택 인자 `arg` 추가. 기존 호출은 그대로다. `invalid_argument`일 때 `reason`이 모델 문구에 들어간다.
- `tool_error_text`: 키워드 인자 `reason`·`arg` 추가. `invalid_argument`의 모델 문구가 바뀐다. 다른 코드의 문구는 그대로다.
- `input_chars`: 선택 인자 `tool_chars` 추가.
- `first_call_size`: 시그니처 그대로. 돌려주는 크기에 도구 정의가 더해진다(L2 워커 `fit_to_budget`이 쓴다).
- 설정 키 `[agent.*] max_input_chars`: 키는 그대로, 기본값이 바뀐다.
- Agent Log: tool 줄의 `invalid_argument` 오류에 `details.reason`이 생기고 `output` 문구가 바뀐다. 줄 형식은 그대로다.
- L1·L2·L3·norm 모두 동작이 바뀐다: 인자 오류로 도구가 막히지 않고, 예산 검사에 도구 정의가 들어간다.

## 범위 밖

- 턴 누적 `budget_exceeded` 줄이기(대화 안 `get_raw` 누적 처리 등)와 복구 불가 실패의 1시간 자동 재시도 중단(H-10)
- `l2.md` 잔여 정리, #453의 쓰지 않는 `ticket_branch` 색인 코드 폐기
- `probe_llm`을 `agent/check.py`의 도구 호출 검증으로 바꾸기
- `first_call_size(config=None)`가 부를 때마다 설정 파일을 다시 읽는 것(지금 동작 그대로 둔다)

## 완료 기준

- [ ] `invalid_argument`가 연속 2회 나도 도구가 차단(`blocked=True`)되지 않고 3회째 올바른 호출이 실행된다. 핸들러 안의 `invalid_argument`도 같다. `timeout`·`unavailable`·`failed` 2회 연속은 지금처럼 차단된다.
- [ ] `invalid_argument` 오류 문구에 사유 코드와 정의된 인자 이름이 들어가고, 인자 값 원문·정의에 없는 인자 이름·예외 메시지·비밀·주소는 들어가지 않는다. 같은 사유 코드가 `details.reason`에 남는다. 다른 오류 코드의 문구는 지금과 같다.
- [ ] `input_chars`·`screen_input`·`first_call_size`가 같은 헬퍼로 도구 정의 크기를 세고, 같은 태스크·설정에서 두 값이 같다. 합계가 `max_input_chars`를 넘으면 `budget_exceeded`로 보내지 않는다. `first_call_size`는 네트워크·DB에 접속하지 않는다.
- [ ] `max_input_chars` 기본값이 l1 40,000, l2 78,000, l3 78,000, norm 60,000이고, L2 워커 기본값도 78,000이다.
- [ ] `probe_llm`이 가짜 클라이언트에 `max_tokens`와 `max_completion_tokens`를 둘 다 보내지 않는다.
- [ ] `docs/decisions.md` D-023 메모와 기록이 갱신됐다.
- [ ] `tests/fixtures/`의 손 샘플과 단위 테스트로 위 동작을 확인한다.
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`가 통과한다.
- [ ] (사람 확인) 실제 LLM 연결 환경에서 `uv run python -m soc.pipeline` 시작 점검의 `llm` 항목이 `OK`다.

## 토론으로 정한 것

- 인자 오류 차단: 별도 상한 없이 연속 실패 차단에서 완전히 뺀다(이슈 1-A). `max_turns`가 호출 수를 막는다. `_fail()`에서 `code != "invalid_argument"`로 나눠 핸들러 안의 인자 오류도 뺀다. 카운터는 올리지도 되돌리지도 않는다.
- 규칙 안내 범위: 스키마 검사와 각 도구 `check()` 모두(이슈 1-B의 B). H-16의 원인(시간 범위·대상별 필터·필터 개수)이 `check()`에 있어서다. 문구에는 고정 사유 코드와 정의된 인자 이름만 넣고 설정 값은 넣지 않는다. 같은 코드를 `details.reason`에 남긴다.
- `tool_error_text`는 기존 시그니처와 호환되게 넓히고 `invalid_argument` 밖의 문구는 바꾸지 않는다. `ToolError` docstring을 함께 고친다.
- 도구 정의는 Chat Completions 요청 모양으로 직렬화해 세고, run마다 한 번 계산한다. `first_call_size`와 `screen_input`은 같은 헬퍼를 쓴다. `first_call_size`는 외부 I/O 없이 동작하고 도구 설정 오류면 0으로 둔다.
- `max_input_chars`는 도구 정의 분량만큼 올린다(이슈 2의 B). 그대로 두면 L2 조사에서 대화·도구 결과 여유가 약 20% 줄어서다. L2 워커의 64,000 기본값 두 곳도 78,000으로 맞춘다.
- `probe_llm`은 `max_completion_tokens=128` 대신 토큰 제한 인자를 빼기로 했다(이슈 3). admin 연결 확인과 같은 방식이고, `max_completion_tokens`를 모르는 OpenAI 호환 서버에서도 동작한다.
- `first_call_size(config=None)`의 설정 파일 재읽기는 이번에 바꾸지 않는다.
- D-023 메모에 인자 오류 규칙을 더했다. H-16·H-18·T-207·`l2-wip.patch`는 레포에 없고 이슈 본문을 기준으로 한다.

## 바뀐 점
