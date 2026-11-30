---
issue: 411
date: 2026-11-30
owner: uptime-zero
plan: 411-startup-tool-config-check.md
supersedes: []
---

# 기동할 때 도구 설정 오류를 걸러 L1 대상이 held로 쌓이지 않게 했다

## 한 일

- `ToolRegistry.check_allowed(config, stages=…)`를 더했다. run 시작 전 검사(`session`)와 같은 것을 기동할 때 한 번 한다. 보는 것은 등록되지 않은 이름, 결과 한도·`strict_mode`, 도구별 `check_config`, `configure`다. 찾은 첫 오류를 `ToolConfigFailure(code, tool)`로 돌려준다. `session`도 같은 검사 함수(`_known`·`_limits`·`_check`·`_configured`)를 쓴다.
- 쓰일 도구는 runner 규칙(D-086)으로 모은다(`used_tools`·`allowed_names`). 공유 객체가 없어 run에서는 보이지 않는 도구도 검사한다.
- `soc.pipeline` 준비 점검의 `tools_config`가 이 검사를 l1·l2에 돌린다. 실패 코드는 `unknown_tool`, `tool_limits`, `tool_config:<도구 이름>`, `siem_env`, `ca_cert`이고, 실패하면 종료 코드 4다. 점검의 다른 항목(bundle, `qdrant`·`embedder` SKIP)도 같은 목록을 쓴다.
- `soc.agent`(`executor.main`)는 설정을 읽은 바로 뒤, 공유 객체를 설치하기 전에 켜진 단계(`interval_seconds > 0`이고 `workers`가 있는 l1·l2·l3)를 검사한다. 실패하면 `도구 설정 오류: <도구 이름 또는 종류>`를 출력하고 종료 코드 2로 끝난다.

## 계획과 달라진 점

- 계획을 확정할 때 브랜치를 만든 `origin/main`에는 이미 #409(PR #412)와 #397(PR #410, AWS 상태 조회 도구 3개)이 머지돼 있었다. 계획 파일의 "#409의 코드는 `main`에 없다"는 사실과 다르고, 이슈 본문의 "#409에서 … 다시 run마다 돌게 됐다"가 이제 맞다. 계획의 방법·범위·완료 기준은 그대로다.
- AWS 도구 3개(`get_ec2_instance`·`get_security_group`·`get_iam_principal`)는 `check_config`가 없고 `configure`만 있다. 계획대로 `configure`도 기동 검사에 들어간다. `configure`는 `[tools.aws]`를 읽기만 하고 네트워크·환경변수를 보지 않는다(`tools/aws.py` `_regions`). 자격증명 시작 점검은 지금처럼 `install_aws_service`가 한다.
- **결과 한도는 도구가 하나라도 있는 태스크의 단계만 본다.** 도구가 없는 태스크는 `session`이 만들어도 한도를 쓰지 않는다. 그리고 `[agent]` 절이 없는 최소 설정으로 실행기를 띄우는 기존 테스트(`test_agent_executor.py`)가 그대로 돌아야 한다.
- 목록 규칙 함수(`allowed_names`·`used_tools`)는 `soc.tools.registry`의 모듈 함수로 뒀다. `used_tools`는 `soc.agent.types.TASK_NAMES`를 함수 안에서 import한다. `soc.agent`가 `soc.tools`를 import하므로, 모듈 맨 위에서 import하면 순환이 생긴다.
- `session`의 검사 순서(이름 → 한도 → 모든 도구의 `check_config` → 모든 도구의 `configure`)와 예외 메시지는 그대로다. 예외가 `ToolConfigError`의 하위 클래스(`_Invalid`)가 됐을 뿐이고, 부르는 쪽은 바뀌지 않는다.

## 다음 사람이 알아야 할 것

- **`config/local.toml`에서 도구를 허용하면 그 도구의 `[tools.<도구>]`도 맞아야 기동한다.** 전에는 공유 객체가 없으면(`QDRANT_URL` 없음 등) 틀린 설정이 드러나지 않았다. 이제는 `soc.agent`·`soc.pipeline` 모두 기동 단계에서 멈춘다.
- `test_agent_executor.py::test_main_installs_the_similar_service_before_the_workers_are_built`의 손 설정에 `[tools.similar_cases]`, `[agent.l1] max_tool_result_chars`, `[llm] strict_mode`를 더했다. 기동 검사를 통과해야 원래 보려던 것(공유 객체가 워커보다 먼저 설치되는지)을 볼 수 있다. 기대값은 그대로다.
- `tests/test_pipeline_main.py`의 새 테스트는 미리 set한 `stop_event`를 넘긴다. 검사가 회귀해서 통과해 버려도 테스트가 신호를 기다리며 멈추지 않고 실패한다.
- `pipeline/check.py`는 이제 태스크 키 옆에 남은 단계 키(`l1`·`l2`)를 보지 않는다. 그 목록에만 있는 오타 이름은 더는 `unknown_tool`이 되지 않는다(runner도 쓰지 않는 목록이다).
- `db` 마커 테스트(`tests/test_pipeline_db.py` 등)는 로컬에서 돌리지 않았다. 바뀐 경로는 DB 없는 테스트(`test_pipeline_main.py`)가 같은 기본 설정으로 본다. CI의 `-m db` 단계에서 확인한다.

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`: 통과
- `uv run pytest`: 2996 passed, 889 deselected(`db`·`qdrant`·`llm` 마커)
- 주요 테스트
  - `tests/test_tools_registry.py`: `test_startup_check_*`(8개), `test_task_without_tools_does_not_need_result_limits`, `test_default_config_passes_the_startup_check`
  - `tests/test_pipeline_check.py`: `test_wrong_tool_config_fails_with_the_tool_name`, `test_wrong_tool_config_fails_even_without_qdrant`, `test_missing_result_limit_fails_as_tool_limits`, `test_l3_only_tool_config_is_not_checked_by_the_pipe`, `test_stage_key_*`(2건)
  - `tests/test_pipeline_main.py::test_wrong_tool_config_starts_no_stage_and_exits_4`
  - `tests/test_agent_executor.py`: `test_main_with_wrong_tool_config_exits_two_without_workers`, `test_main_with_missing_result_limit_exits_two`, `test_main_with_default_config_starts_as_before`, `test_main_checks_only_the_stages_that_run`
- 샘플: `tests/fixtures/tools/bad_similar_cases.toml`(`[tools.similar_cases] limit_max = 0`)
