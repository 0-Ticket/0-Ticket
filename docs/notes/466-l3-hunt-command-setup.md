---
issue: 466
date: 2026-12-11
owner: Interludeal
plan: 466-l3-hunt-command-setup.md
supersedes: [245-l3-hunt-executor.md]
---

# 수동 L3 헌팅 명령이 실행기와 같은 준비로 돌고, 검증 run 뒤 예외도 시도로 센다

## 한 일

- `uv run python -m soc.l3 hunt`가 실행기와 같은 `prepare_tools`(도구 설정 검사 → 유사 사례 → Case 검색 → AWS)를 거치고, 검증기를 `verify.build_worker` 한 곳에서 만든다. SIEM에서만 찾은 근거도 `evt_`로 발급되고, `QDRANT_URL`이 있으면 `search_confirmed_cases`가 붙는다.
- 도구 설정, `[tools.siem] evidence_siem_profile`, `[tools.confirmed_cases]`가 틀리면 수집·모델 호출 전에 종료 코드 2다. `[tools.confirmed_cases]`는 실행기도 L3 검증 워커를 만들 때 검사한다.
- 검증 run 결과를 저장하다 난 예외는 시도 1회로 세고 `details.verify_failures`에 `post_run_error`와 예외 클래스 이름만 남긴다. `max_attempts`에 닿으면 `failed`다.
- 수동 명령은 Hunt 하나가 실패해도 다음 Hunt를 검증하고 `검증 오류: N건(…)` 줄과 건수 줄을 낸 뒤 종료 코드 1이다.
- 245 기록의 "수동 명령은 그대로다"는 더는 맞지 않는다(준비, 종료 코드, 출력 줄이 바뀌었다).

## 계획과 달라진 점

- `prepare_tools` 테스트 2개는 `tests/test_agent_executor.py`에 뒀다(계획 "바꿀 곳"의 테스트 파일에는 없었다). 함수가 실행기에 있고, 커밋을 나눌 때 함수와 테스트가 함께 가게 하기 위해서다.
- `verify.handle`의 저장 부분을 `_save`와 `_count_error`로 나눴고, `_failed`는 `AgentResult` 대신 남길 칸(dict)을 받는다.
- **`db` 테스트의 실패 확인은 구현 뒤에 했다.** 테스트를 쓸 때 `postgres:17.6` 이미지가 없고 디스크 여유가 2.3GB라 컨테이너를 늦게 띄웠다. 고치기 전 소스(`a8d610d`의 `src`·`config`·`contracts`)를 레포 밖에 풀고, 테스트 사본의 호출 모양만 예전 인자로 바꿔 돌렸다. 기본 테스트는 구현 전에 실패를 확인했다.
- 결정 번호는 계획대로 D-107이다(2026-12-11 `origin/main`의 마지막은 D-106, 열린 PR 0건).

## 다음 사람이 알아야 할 것

- **수동 명령이 준비하는 것(순서):** LLM 설정 확인 → `load_full_config()`로 전체 설정 → `prepare_tools(config, stages=("l3",))`(`[executor]`와 관계없이 `l3` 기동 도구 검사 → 공유 서비스 셋: 유사 사례, Case 검색, AWS) → `build_worker`(근거 발급 프로필, `[tools.confirmed_cases]`) → 수집·가설 생성·검증.
- **`prepare_tools`는 `soc.agent.executor`에 있다.** `prepare_tools(config, stages=None)`는 검사에 실패하면 설치하지 않고 문구를 돌려주고, `None`이면 설치까지 끝난 것이다. 설치 중 설정 오류는 `ToolConfigError`다. `stages`를 주면 `[executor]`를 읽지 않는다. `run_hunt`는 공유 서비스를 만들지 않으므로, 실행기 밖에서 워커를 돌리는 진입점은 이 함수를 먼저 부른다.
- **`[tools.confirmed_cases]`는 시작할 때 검사한다.** `verify.build_worker`가 `search_confirmed_cases`의 `check_config`를 부른다. 도구를 L3 허용 목록에서 빼면 기동 도구 검사는 지나치지만 검증 입력의 인용 Case는 이 표를 읽기 때문이다. L3를 켠 실행기도 틀리면 종료 코드 2다.
- **수동 명령 종료 코드:** 0 정상(일반 run 실패, `failed` Hunt 포함), 1 가설 생성 run 실패·Hunt 검증 중 예외·DB 오류, 2 설정 오류(LLM 미설정 포함). 검증 중 예외는 stderr에 `검증 오류: N건(예외 종류 건수)` 한 줄이고 Hunt ID와 예외 메시지는 없다.
- **`post_run_error` 기록:** `details.verify_failures`에 `{attempt, failure: "post_run_error", error: 예외 클래스 이름, run_id}`가 쌓인다. 세는 범위는 `cancelled`가 아닌 run 결과를 받은 뒤부터 Hunt·Ticket 저장 트랜잭션 끝까지의 `Exception`이다. `cancelled`, run 전 예외, `BaseException`은 세지 않는다. 에이전트 `FAILURES`에는 없는 L3 값이다.
- **실행기에도 적용된다.** 기록은 `HuntVerifier.handle` 안에서 하고 원래 예외를 다시 올린다. 실행기는 그 예외를 `handle 실패`(종류만) 로그로 남기고 다음 건으로 간다.
- **후속: `failed` Hunt를 `pending`으로 되돌리는 길이 없다.** 코드 버그가 원인이면 두 번 뒤 영구히 `failed`가 된다(245 기록의 일시 오류 문제와 같은 뿌리).
- 성공한 run에서 `post_run_error`가 나면 Agent Log에는 `validation = ok`로 남고 Hunt에만 실패가 남는다. `verify_failures`의 `run_id`로 대조한다. 예외 메시지는 어디에도 남지 않아, 원인은 종류와 재현으로 찾는다.
- 실패 기록까지 실패하면(DB 장애 등) 세지 않는다. 다음 실행에서 같은 Hunt를 다시 LLM으로 검증한다.
- 예외 전에 발급한 `evt_` 행은 남고 다음 시도가 같은 행을 쓴다.
- run 전 예외(Hunt·Case 읽기 등)는 시도로 세지 않는다. LLM 비용은 없지만 원인이 그대로면 매번 다시 집는다.
- **운영 메모:** `QDRANT_URL`이 있는 PC에서는 수동 명령도 Case 검색을 처음 쓸 때 bge-m3(약 2.27GB)를 올리고, 없으면 내려받는다.
- 수동 명령은 `[tools.aws] accounts`가 설정돼 있으면 시작할 때 AWS 점검을 한다. 설정이 없으면 아무것도 부르지 않는다.
- `QDRANT_URL`이 없는 PC에서는 수동 명령이 `유사 사례 검색을 쓰지 않는다(StoreError)`·`Case 검색을 쓰지 않는다(StoreError)` 경고 두 줄을 stderr에 낸다. 종류만 담는다. `soc.l3.__main__`이 로깅을 설정하지 않아 Python 기본 처리기가 출력한다.
- 일반 실패(`provider_error` 등)를 저장하다 DB 오류가 나면, 그 시도는 원래 실패 대신 `post_run_error`/`OperationalError`로 남는다. `run_id`로 Agent Log의 원래 실패를 찾는다.
- 테스트 함정: `issue()`의 `fetch`, `HuntVerifier`·`build_worker`의 `run` 기본값은 함수를 정의할 때 묶인다. `soc.l3.hunt.verify.issue`를 감싸고, `run`은 인자로 넘긴다.
- #462 실측을 `soc.l3 hunt`와 `soc.agent` 중 어느 쪽으로 했는지는 아직 답이 없다.
- **전체 `db` 테스트는 디스크 여유를 보고 돌린다.** 이 PC에서는 테스트 뒤 C: 여유가 크게 줄었다(경위는 "확인 방법").
- **서버 손 확인(사람, 아직 안 함):** SIEM 환경변수, `QDRANT_URL`, LLM 연결이 있는 서버에서 `uv run python -m soc.l3 hunt`를 돌린다. 실제 모델 비용이 들고 `pending` Hunt를 전부 검증한다.
  - `Case 검색을 쓰지 않는다` 경고가 없어야 한다. 도구 호출은 모델이 고르므로 0건일 수 있다.
  - `evt_` 발급은 모델이 SIEM 문서를 인용해야 생긴다. SIEM에서 찾을 활동이 있는 환경에서 본다.
  - 아래 건수와 종료 코드만 기록한다. 가설·이유·로그 원문은 적지 않는다.

  ```sql
  -- evt_ 근거가 있는 검증 Hunt
  SELECT count(*) FROM hunts WHERE verified_at >= now() - interval '1 hour'
    AND EXISTS (SELECT 1 FROM unnest(evidence_ids) AS e WHERE e LIKE 'evt\_%');
  -- 새로 발급한 원본(이미 수집한 문서를 인용하면 늘지 않는다)
  SELECT count(*) FROM raw_records
    WHERE siem_profile = 'elk-evidence' AND fetched_at >= now() - interval '1 hour';
  -- Case 검색 도구 호출
  SELECT count(*) FROM agent_logs WHERE stage = 'l3' AND kind = 'tool'
    AND name = 'search_confirmed_cases' AND started_at >= now() - interval '1 hour';
  ```

## 확인 방법

결과는 2026-12-11, 기준 커밋 `a8d610d`, Windows 11이다. `config/local.toml`은 없다.

- `uv run ruff format --check .`, `uv run ruff check .`: 통과
- `PYTHONUTF8=1 uv run pytest`: 4010개 통과
- 일회용 `postgres:17.6` 컨테이너의 빈 DB에 `python -m soc.db.migrate`: 마이그레이션 41개 적용
- `PYTHONUTF8=1 uv run pytest -m "db and not qdrant"`: 1048개 통과, 실패 0
- `qdrant` 마커 테스트, 실제 모델·ELK·AWS는 돌리지 않았다. CI가 `-m "db or qdrant"`를 돌린다.
- 로컬 `db` 1048개 통과는 `a8d610d` 기준이다. #470(`936e07a`) 위로 rebase한 뒤의 `db`는 CI(`postgres:17.6`, `-m "db or qdrant"`)에서 확인한다. rebase 뒤 로컬에서는 포맷·린트·기본 테스트(4010개)만 다시 통과했다.
- 중간 코드 커밋 둘도 각각 포맷·린트·기본 테스트를 통과했다(4002개, 4010개). `db` 테스트는 중간 커밋에서 돌리지 않았다.
- `db` 테스트 직후 C: 여유가 2GB 아래로 줄어(255MB까지) 작업을 멈췄다. `soc466-pg` 컨테이너는 정리했고, 사람이 `wsl --shutdown`을 한 뒤 회복했다.

이 이슈 관련 `db` 테스트(파일별, 모두 통과. 개수는 전체 실행과 같은 코드에서 센 것이다):

| 파일 | 개수 | 이번에 더한 것 |
|---|---|---|
| `tests/test_l3_hunt_db.py` | 59 | 9 |
| `tests/test_l3_hunt_worker_db.py` | 19 | 0 |
| `tests/test_l3_attempts_db.py` | 2 | 0 |
| `tests/test_llm_settings_db.py` | 12 | 0 |
| `tests/test_l3_dev_seed_db.py` | 10 | 0 |
| `tests/test_evidence_issue_db.py` | 26 | 0 |
| `tests/test_lab_cycle_db.py` | 2 | 0 |

주요 테스트:

- 새 `db` 테스트(`tests/test_l3_hunt_db.py`)
  - `test_command_issues_cited_siem_documents_and_finishes`
  - `test_a_post_run_error_counts_as_an_attempt_without_the_message`(`build_worker` 검증기, 실행기 경로)
  - `test_a_failed_ticket_insert_rolls_back_the_result_and_counts`
  - `test_when_the_failure_record_fails_too_nothing_is_counted`
  - `test_a_post_run_error_does_not_overwrite_another_runs_result`
  - `test_command_goes_on_to_the_next_hunt_after_an_error`
  - `test_command_ordinary_verify_failure_keeps_exit_0`
- `cancelled`를 세지 않는 것은 기존 `test_l3_hunt_worker_db.py::test_cancelled_verify_run_leaves_hunt_unchanged`가 본다.
- 새 기본 테스트
  - `tests/test_l3_hunt_command.py`: 설정 오류 5가지 → 2, `search_confirmed_cases`가 붙고 빠짐, L3를 켠 실행기의 Case 설정 오류 → 2
  - `tests/test_agent_executor.py`: `prepare_tools`의 설치 순서, 검사 실패 때 설치 안 함
- 실행기 종료 코드는 기존 `test_main_*` 테스트가 그대로 통과한다.
- 고치기 전 코드: 새 기본 테스트 10개 중 9개 실패(나머지 1개는 "Qdrant가 없으면 지금처럼 빠진다"), 새 `db` 테스트 9개 중 6개 실패(나머지 3개는 예전과 같아야 하는 확인). SIEM 근거 테스트는 `ContractError … siem_profile: minLength`였다.
