---
issue: 411
date: 2026-11-30
owner: uptime-zero
supersedes: []
---

# 기동할 때 도구 설정 오류를 걸러 L1 대상이 held로 쌓이지 않게 하기

## 목표

`python -m soc.pipeline`과 `python -m soc.agent`가 기동할 때, run 시작 전에 하는 도구 설정 검사를 허용된 도구 전부에 대해 한 번 돌린다. 틀리면 워커를 띄우지 않고 끝난다. `[tools.<도구>]` 값이 틀린 채 기동해서 모든 run이 `provider_error`("도구 설정 오류")로 끝나고 L1 대상이 `held`로 쌓이는 일(D-025)을 막는다.

## 방법

1. **레지스트리 검사 함수를 하나 만든다**(`src/soc/tools/registry.py`). 이름과 모양은 개발할 때 정한다. `ToolRegistry.session()`이 시작 전에 하던 검사를 이 함수로 옮긴다. 검사 순서는 아래와 같다.
   1. 허용 목록에 레지스트리에 없는 이름이 있는지 본다.
   2. `[agent.<단계>].max_tool_result_chars`와 `[llm].strict_mode`를 읽을 수 있는지 본다.
   3. 도구마다 `check_config`를 부른 뒤 `configure`를 부른다.

   실패하면 무엇이 틀렸는지 종류를 알려 준다. 종류는 등록되지 않은 이름, 결과 한도, 그리고 도구 이름이 붙은 도구 설정 셋이다. 설정 값과 예외 메시지는 담지 않는다.
2. **`session()` 동작은 바꾸지 않는다.** `session()`은 지금처럼 공유 객체가 있는 도구만 위 함수에 넘긴다(`requires_service`). 실패하면 지금처럼 `ToolConfigError`를 내고, run은 지금처럼 `provider_error`("도구 설정 오류")로 끝난다.
3. **기동 검사는 허용된 도구를 모두 넘긴다.** 공유 객체가 있는지는 보지 않는다. 쓰일 도구는 runner 규칙으로 모은다(D-086). 단계마다 `soc.agent.types.TASK_NAMES` 중 그 단계 접두어(`l1_` 등)로 시작하는 태스크를 고르고, 태스크 키가 `[tools.allowed]`에 있으면 그 목록을, 없으면 단계 키의 목록을 쓴다. 결과 한도는 그 태스크의 단계 값을 본다.
4. **`soc.pipeline` 준비 점검**(`src/soc/pipeline/check.py`)
   - `run_checks`가 l3로 시작하지 않는 키를 전부 펼치던 방식을 버린다. 대신 3번 규칙으로 l1·l2 태스크의 도구를 모은다. `unknown_tool`, bundle(`agent_db`), `qdrant`·`embedder` SKIP 판단, 새 검사가 모두 이 목록을 쓴다.
   - `tools_config` 항목은 아래 순서로 보고 처음 찾은 하나만 낸다.
     1. 등록되지 않은 이름 → `FAIL tools_config (unknown_tool)` (지금과 같은 코드)
     2. 결과 한도·`strict_mode` → `FAIL tools_config (tool_limits)`
     3. 도구별 `check_config`·`configure` 실패 → `FAIL tools_config (tool_config:<도구 이름>)`
     4. SIEM 환경변수 → `siem_env` (지금과 같다)
     5. CA 인증서 → `ca_cert` (지금과 같다)
   - FAIL이 하나라도 있으면 지금처럼 종료 코드 4로 끝난다(D-054).
5. **`soc.agent` 기동**(`src/soc/agent/executor.py` `main`)
   - `load_full_config` 바로 뒤에 검사한다. `install_service`·`install_case_service`보다 앞이다.
   - 검사할 단계는 `read_settings`로 정한다. `interval_seconds > 0`이고 `workers`가 있는 단계를 모두 본다. `[executor]`가 틀리면 지금처럼 `ExecutorConfigError`로 끝난다.
   - 실패하면 stderr에 아래 중 하나를 쓰고 종료 코드 2로 끝난다(D-056).
     - `도구 설정 오류: 허용 목록에 등록되지 않은 도구 이름이 있다`
     - `도구 설정 오류: 도구 결과 한도나 strict_mode`
     - `도구 설정 오류: <도구 이름>`
6. **출력**: 도구 이름은 레지스트리에 있는 코드 상수라서 낸다. 설정 값, 사람이 설정에 쓴 이름(등록되지 않은 이름), 예외 메시지는 내지 않는다(`docs/security.md`).
7. **테스트를 먼저 쓴다.** `tests/fixtures/tools/`에 `[tools.similar_cases] limit_max = 0`을 덮어쓰는 `local.toml` 샘플을 손으로 만들어 둔다. 테스트는 임시 설정 폴더에 `config/default.toml`과 이 샘플을 넣고 두 진입점을 부른다.

## 바꿀 곳

- `src/soc/tools/registry.py`: 시작 전 검사 함수 추가, `session()`이 그 함수를 부르게 함(동작 불변)
- `src/soc/pipeline/check.py`: runner 규칙으로 쓰일 도구 모으기, `tools_config` 항목에 새 검사와 코드
- `src/soc/agent/executor.py`: `main`에 기동 검사, 종료 코드 2
- `src/soc/pipeline/__main__.py`: docstring에 맞지 않는 곳이 있으면 고친다(동작은 `check.py`로 바뀐다)
- `tests/fixtures/tools/`: 틀린 `[tools.similar_cases]` 샘플
- `tests/test_tools_registry.py`, `tests/test_pipeline_check.py`, `tests/test_pipeline_main.py`, `tests/test_agent_executor.py`: 새 검사, 코드·메시지, 기본 설정 통과, 출력에 값과 메시지가 없음. 기존 테스트는 지우거나 건너뛰지 않고, 바뀐 목록 규칙 때문에 달라지는 기대값만 고친다
- `docs/notes/411-startup-tool-config-check.md`: 개발 기록

## 다른 코드와 맞물리는 곳

- `ToolRegistry`에 공개 함수가 하나 늘어난다. `session()`의 인자, 반환값, 예외, 동작은 그대로다. 공유 객체가 없는 도구는 run에서 계속 검사하지 않는다.
- `soc.pipeline` 준비 점검은 l1·l2에서 실제로 쓰이는 키만 본다. 태스크 키 옆에 남은 단계 키(`l1`·`l2`)처럼 runner가 쓰지 않는 목록은 더는 `unknown_tool`, `agent_db`, `qdrant`·`embedder` 판단에 들어가지 않는다. 기본 설정에서는 결과가 같다.
- `tools_config` FAIL 코드에 `tool_limits`와 `tool_config:<도구 이름>`이 새로 생긴다. 이 출력을 기계로 읽는 곳은 없다(사람이 읽는 줄).
- `soc.agent`는 공유 객체가 없어 run에서 쓰이지 않는 도구도 설정이 틀리면 기동하지 않는다. 예: `QDRANT_URL`이 없는데 `[tools.similar_cases]`가 틀린 경우.
- 설정 키, DB, 계약은 바꾸지 않는다. 종료 코드는 D-054(4)와 D-056(2)를 그대로 쓴다. `docs/decisions.md`에 더할 행은 없다.

## 범위 밖

- 이미 `held`가 된 대상을 자동으로 되살리기
- 도구별 설정 검사 규칙(`check_config`·`configure`의 내용) 바꾸기
- #409(유사 사례 공유 객체 설치) 고치기. 이 브랜치는 #409와 따로 간다
- 쓰이지 않는 `[tools.allowed]` 키(오타 등)를 경고하기

## 완료 기준

- [ ] 잘못된 `[tools.similar_cases]` 값이면 `soc.pipeline` 준비 점검이 `FAIL tools_config (tool_config:search_similar_cases)`를 내고 종료 코드 4로 끝난다
- [ ] 같은 설정이면 `soc.agent`가 워커를 띄우지 않고 `도구 설정 오류: search_similar_cases`를 출력하고 종료 코드 2로 끝난다
- [ ] 공유 객체가 없어도(`QDRANT_URL` 없음) 위 두 경우가 같게 실패한다
- [ ] 결과 한도·`strict_mode`가 없으면 파이프는 `tool_limits`로, `soc.agent`는 종료 코드 2로 끝난다. 등록되지 않은 이름이면 파이프는 지금처럼 `unknown_tool`로 끝난다
- [ ] 쓰일 도구는 runner 규칙(D-086)으로 모은다. 태스크 키가 있으면 같은 단계 키는 보지 않고, 태스크 키가 없으면 단계 키를 본다. `soc.agent`는 켜진 단계만 본다
- [ ] `session()` 동작이 바뀌지 않는다. 공유 객체가 없는 도구는 run에서 검사하지 않고, 실패는 지금처럼 `provider_error`("도구 설정 오류")다
- [ ] 기본 설정(`config/default.toml`)으로는 둘 다 지금처럼 기동한다
- [ ] 출력에 설정 값, 등록되지 않은 이름, 예외 메시지가 없다
- [ ] 위 동작을 `tests/fixtures/tools/`의 샘플로 확인하는 테스트가 있다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest` 통과

## 토론으로 정한 것

- **검사 범위를 넓혔다.** 이슈는 `check_config`만 보자고 했다. 하지만 `session()`은 등록되지 않은 이름, 결과 한도·`strict_mode`, `configure` 실패에서도 같은 "도구 설정 오류"를 낸다. 그래서 이것들도 기동할 때 본다. 두 곳이 어긋나지 않게 레지스트리 함수 하나로 모으고 `session()`도 그 함수를 부른다.
- **`check.py`가 도구를 모으는 규칙을 하나로 맞췄다.** 기존 항목(`unknown_tool`, bundle, `qdrant`·`embedder` SKIP)도 새 검사와 같은 runner 규칙을 쓴다. 한 파일에 규칙이 둘 있지 않게 하려는 것이다.
- **공유 객체가 없는 도구도 기동할 때 검사한다.** 그렇지 않으면 나중에 `QDRANT_URL`을 넣는 순간 다시 run마다 실패한다. run의 `session()`은 지금처럼 건너뛴다.
- **출력에 도구 이름을 넣는다.** 이슈는 종류 코드만 내자고 했다. 도구 이름은 설정 값이나 예외 메시지가 아니라 코드 상수이고, 이름이 없으면 9개 중 어느 도구가 틀렸는지 알 수 없다. 도구 이름이 없는 실패는 `unknown_tool`(기존 코드)과 `tool_limits`로 나눈다. 여러 개가 틀렸으면 처음 찾은 하나만 낸다.
- **`soc.agent`가 검사할 자리**: `load_full_config` 바로 뒤, 공유 객체 설치 전이다. Qdrant와 임베더를 준비하기 전에 끝난다.
- **이슈 본문을 바로잡는다.**
  - 검사가 있는 도구는 10개가 아니라 9개다: `query_siem`, `count_siem`, `run_host_check`, `get_attack_technique`, `search_attack_techniques`, `get_cve`, `get_attack_actor`, `search_similar_cases`, `search_confirmed_cases`. 기본 설정으로 9개 모두 통과한다(2026-11-30 확인).
  - "#409에서 유사 사례 공유 객체가 다시 설치되면서"는 #409가 머지된 뒤에야 맞다. 이 계획을 확정한 시점에 #409의 코드는 `main`에 없다. 기동 검사는 공유 객체와 상관없으므로 이 브랜치는 `origin/main`에서 따로 간다.

## 바뀐 점

- 2026-11-30 · 리뷰(`/review`)에서 찾은 것을 사람이 정했다(D1·D2·D3). 기동 검사는 `session()`보다 더 본다. `session()` 동작은 `inf` 한도가 `ToolConfigError`가 되는 것 말고는 그대로다.
  - 결과 한도는 1 이상(불리언 아님), `strict_mode`는 불리언이어야 `tool_limits`를 통과한다.
  - limit 인자가 있는 도구가 허용되면 `[tools] max_limit`·`default_limit`이 정수로 읽혀 1 이상이고 `default_limit ≤ max_limit`이어야 한다.
  - 결과 한도는 켜진 단계마다 본다(도구가 없는 태스크만 있는 단계도).
  - `inf` 한도는 `tool_limits`가 된다.
  - `soc.agent`의 `tool_limits` 문구는 `도구 결과·건수 한도나 strict_mode`다.
- 2026-11-30 · 리뷰에서 찾은 기존 문제는 고치지 않고 기록과 후속 이슈로 넘긴다(D4). 대상은 `[tools.allowed]` 모양 오류, 표 모양 allowlist 변환, AWS 시작 점검의 단계 범위, run마다 설정을 다시 읽는 것, D-086 규칙 중복이다.
