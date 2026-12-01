---
issue: 411
date: 2026-11-30
owner: uptime-zero
plan: 411-startup-tool-config-check.md
supersedes: []
---

# 기동할 때 도구 설정 오류를 걸러 L1 대상이 held로 쌓이지 않게 했다

## 한 일

- 전에는 `config/local.toml`의 `[tools.<도구>]` 값이 틀려도 기동은 통과했다. 그 뒤 모든 run이 `provider_error`("도구 설정 오류")로 끝났고, L1 대상은 세 번째 실패에서 `held`로 갔다(D-025). 이제 `python -m soc.pipeline`과 `python -m soc.agent`가 기동할 때 이 오류를 걸러 워커를 띄우지 않는다.
- `ToolRegistry.check_allowed(config, stages=…)`를 더했다. run 시작 전 검사(`session`)가 보는 것을 기동할 때 한 번 본다. 등록되지 않은 이름, 결과 한도·`strict_mode`, 도구별 `check_config`, `configure`다. 찾은 첫 오류를 `ToolConfigFailure(code, tool)`로 돌려준다. `session`도 같은 검사 함수(`_known`·`_limits`·`_check`·`_configured`)를 쓴다.
- 기동 검사는 `session`보다 조금 더 본다. `session`은 통과하지만 run 안에서 실패하거나 모든 도구 결과를 막는 값이다(리뷰에서 찾음, 사람이 정함). 아래 중 하나면 `tool_limits`로 막는다.
  - 결과 한도가 1 미만이거나 불리언이다.
  - `strict_mode`가 불리언이 아니다(따옴표 친 `"false"`는 `bool()`에서 True가 된다).
  - limit 인자가 있는 도구가 허용됐는데 `[tools] max_limit`·`default_limit`이 정수로 읽히지 않거나, 1 미만이거나, `default_limit > max_limit`이다.
- 결과 한도는 켜진 단계마다 본다. `session`은 도구가 없는 run에서도 한도를 읽기 때문이다.
- 쓰일 도구는 runner 규칙(D-086)으로 모은다(`used_tools`·`allowed_names`). 공유 객체가 없어 run에서는 모델에게 보이지 않는 도구도 검사한다.
- **`soc.pipeline`:** 준비 점검의 `tools_config`가 l1·l2에 이 검사를 돌린다. 코드는 `unknown_tool`, `tool_limits`, `tool_config:<도구 이름>`, `siem_env`, `ca_cert` 중 하나이고, 실패하면 종료 코드 4다. 점검의 다른 항목(bundle, `qdrant`·`embedder` SKIP)도 같은 목록을 쓴다.
- **`soc.agent`:** `executor.main`이 설정을 읽은 바로 뒤, 공유 객체를 설치하기 전에 검사한다. 대상은 켜진 단계(`interval_seconds > 0`이고 `workers`가 있는 l1·l2·l3)다. 실패하면 `도구 설정 오류: <도구 이름 또는 종류>`를 출력하고 종료 코드 2로 끝난다. 종류 문구는 `허용 목록에 등록되지 않은 도구 이름이 있다`와 `도구 결과·건수 한도나 strict_mode` 둘이다.
- `_limits`가 `OverflowError`도 잡는다. TOML `inf` 한도는 기동에서 `tool_limits`가 된다. `session`에서도 잡히지 않는 예외 대신 `ToolConfigError`(→ `provider_error`)가 된다.

## 계획과 달라진 점

- 계획을 확정할 때 브랜치를 만든 `origin/main`에는 이미 #409(PR #412)와 #397(PR #410, AWS 상태 조회 도구 3개)이 머지돼 있었다. 계획 파일의 "#409의 코드는 `main`에 없다"는 사실과 다르고, 이슈 본문의 "#409에서 … 다시 run마다 돌게 됐다"가 이제 맞다.
- AWS 도구 3개(`get_ec2_instance`·`get_security_group`·`get_iam_principal`)는 `check_config`가 없고 `configure`만 있다. 계획대로 `configure`도 기동 검사에 들어간다. `configure`는 `[tools.aws]`를 읽기만 하고 네트워크·환경변수를 보지 않는다(`tools/aws.py` `_regions`). 자격증명 시작 점검은 지금처럼 `install_aws_service`가 한다.
- 목록 규칙 함수(`allowed_names`·`used_tools`)는 `soc.tools.registry`의 모듈 함수로 뒀다. `used_tools`는 `soc.agent.types.TASK_NAMES`를 함수 안에서 import한다. `soc.agent`가 `soc.tools`를 import하므로, 모듈 맨 위에서 import하면 순환이 생긴다.
- `session`의 검사 순서(이름 → 한도 → 모든 도구의 `check_config` → 모든 도구의 `configure`)와 예외 메시지는 그대로다. 예외가 `ToolConfigError`의 하위 클래스(`_Invalid`)가 됐을 뿐이다. 다른 하위 클래스는 없어서 잃는 처리도 없다. 달라진 것은 `inf` 한도 하나다(위 "한 일").
- 리뷰(`/review`)에서 찾은 것을 사람이 정해 고쳤다. 계획 파일 "바뀐 점"에 적었다.
  - 값 조건(0·음수·불리언 한도, 문자열 `strict_mode`)
  - `[tools]` 건수 한도
  - `inf`
  - 켜진 단계마다 한도를 보는 것
- 처음 개발에서는 "결과 한도는 도구가 있는 태스크의 단계만 본다"로 했다. 리뷰에서 `session`과 어긋난다는 것이 드러나 켜진 단계마다 보게 바꿨다. 그래서 최소 설정으로 실행기를 띄우는 테스트 다섯 곳에 `[agent.l1]`(필요하면 `[agent.l2]`)과 `[llm] strict_mode`를 더했다. 대상은 `test_agent_executor.py` 네 곳(`write_two_stage_config` 포함)과 `test_case_index_runtime.py`·`test_tools_aws.py` 각 한 곳이다. 기대값은 그대로다.
- `soc.agent`의 `tool_limits` 문구를 `도구 결과 한도나 strict_mode`에서 `도구 결과·건수 한도나 strict_mode`로 바꿨다. `[tools]` 건수 한도도 이 종류에 들어오기 때문이다.

## 다음 사람이 알아야 할 것

- **`config/local.toml`에서 도구를 허용하면 그 도구의 `[tools.<도구>]`도 맞아야 기동한다.** 전에는 공유 객체가 없으면(`QDRANT_URL` 없음 등) 틀린 설정이 드러나지 않았다. 이제는 `soc.agent`·`soc.pipeline` 모두 기동 단계에서 멈춘다. 켜진 단계의 `[agent.<단계>] max_tool_result_chars`와 `[llm] strict_mode`(불리언)도 있어야 한다.
- **리뷰에서 찾았지만 사람이 이번에는 고치지 않기로 한 것.** 모두 이 브랜치 전부터 있었다. 후속 이슈로 다룬다.
  - **`[tools.allowed]` 모양이 틀린 경우.** 표가 아님, 숫자, `[{a=1}]` 같은 해시할 수 없는 항목이면 기동이 traceback으로 끝난다. `soc.agent`는 종료 코드 1인데, 이 코드는 원래 "종료 대기 초과"를 뜻한다. 표 `l2_report = { get_raw = false }`는 키 목록으로 읽혀 오히려 `get_raw`를 허용한다(`session`의 `list()` 변환도 같다).
  - **AWS 시작 점검의 범위.** `install_aws_service`(`tools/aws.py` `_wanted`)는 꺼진 단계(l3)까지 본다. AWS 도구가 l3에만 있고 `[tools.aws]`가 틀리면, 파이프는 `OK   tools_config`를 찍은 뒤 종료 코드 2(`도구 설정 오류: …`)로 끝난다.
  - **기동 뒤 설정 변경.** `run_agent`는 run마다 설정 파일을 다시 읽는다. 기동 뒤 `local.toml`을 바꾸면 기동 검사를 거치지 않는다.
  - **D-086 규칙의 중복.** `tools/aws.py` `_wanted`, `similar/runtime.py`, `case_index/runtime.py`가 같은 규칙을 각자 구현한다. `registry.allowed_names`·`used_tools`로 합칠 수 있다.
- **하한 기준.** 결과 한도의 실용 하한은 정하지 않았다. 1~3처럼 작은 값도 기동은 통과하지만 거의 모든 도구 결과가 빠진다. 기준을 정하려면 새 안건이 필요하다.
- **`TASK_NAMES` 의존.** 기동 검사는 `TASK_NAMES`의 태스크만 본다. `TASK_NAMES`에 없는 태스크 이름으로 run을 만드는 워커가 생기면, 그 run이 쓰는 단계 키 목록은 기동에서 검사되지 않는다. 지금 운영 워커의 태스크는 모두 `TASK_NAMES`에 있다. `dev_l1`의 `l1_e2e_probe`는 실행기 밖이다.
- **기존 테스트 손 설정.** `test_agent_executor.py::test_main_installs_the_similar_service_before_the_workers_are_built`에 `[tools.similar_cases]`, `[agent.l1] max_tool_result_chars`, `[llm] strict_mode`를 더했다. 기동 검사를 통과해야 원래 보려던 것(공유 객체가 워커보다 먼저 설치되는지)을 볼 수 있다.
- **멈추지 않는 테스트.** `tests/test_pipeline_main.py`의 새 테스트는 미리 set한 `stop_event`를 넘긴다. 검사가 회귀해서 통과해 버려도 신호를 기다리며 멈추지 않고 실패한다.
- **쓰이지 않는 단계 키.** `pipeline/check.py`는 이제 태스크 키 옆에 남은 단계 키(`l1`·`l2`)를 보지 않는다. 그 목록에만 있는 오타 이름은 더는 `unknown_tool`이 되지 않는다(runner도 쓰지 않는 목록이다).
- **`db` 마커 테스트.** `tests/test_pipeline_db.py` 등은 로컬에서 돌리지 않았다. 바뀐 경로는 DB 없는 테스트(`test_pipeline_main.py`)가 같은 기본 설정으로 본다. CI의 `-m db` 단계에서 확인한다.

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`: 통과
- `uv run pytest`: 3012 passed, 889 deselected(`db`·`qdrant`·`llm` 마커)
- 주요 테스트
  - `tests/test_tools_registry.py`
    - `test_startup_check_*`(9개)
    - `test_enabled_stage_needs_result_limits_even_without_tools`
    - `test_infinite_result_limit_is_a_tool_config_error_in_session`
    - `test_session_still_accepts_values_only_the_startup_check_rejects`
    - `test_default_count_limit_above_max_limit_fails_startup`
    - `test_default_config_passes_the_startup_check`
  - `tests/test_pipeline_check.py`
    - `test_wrong_tool_config_fails_with_the_tool_name`
    - `test_wrong_tool_config_fails_even_without_qdrant`
    - `test_missing_result_limit_fails_as_tool_limits`
    - `test_l3_only_tool_config_is_not_checked_by_the_pipe`
    - `test_stage_key_*`(2개)
  - `tests/test_pipeline_main.py::test_wrong_tool_config_starts_no_stage_and_exits_4`
  - `tests/test_agent_executor.py`
    - `test_main_with_wrong_tool_config_exits_two_without_workers`
    - `test_main_with_missing_result_limit_exits_two`
    - `test_main_with_unknown_tool_name_exits_two_without_the_name`
    - `test_main_with_infinite_result_limit_exits_two`
    - `test_main_with_default_config_starts_as_before`
    - `test_main_checks_only_the_stages_that_run`
- 샘플: `tests/fixtures/tools/bad_similar_cases.toml`(`[tools.similar_cases] limit_max = 0`)
- 손으로 확인한 것: 두 진입점을 임시 설정 폴더로 4가지 경우 실행했다(가짜 워커·가짜 점검, DB·LLM 없음). 리뷰 수정 뒤 다시 실행해 4건 모두 기대대로였다.
  - 기본 설정: 종료 0
  - 틀린 샘플: `soc.agent` 2, 파이프 4. 출력은 도구 이름만이고 값은 없었다
  - `inf` 한도: 수정 전 `OverflowError` 크래시(2회 재현), 수정 뒤 종료 2
- 리뷰: `/review`. 전문 리뷰 5개와 red-team, Claude 적대 리뷰, Codex 적대·구조 리뷰를 돌렸다. 2회차는 Claude·Codex 적대 리뷰만 다시 돌렸다. 마지막 수정(건수 한도 대소, 불리언 거부) 뒤의 3회차 전체 리뷰는 돌리지 않았다.
