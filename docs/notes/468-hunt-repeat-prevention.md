---
issue: 468
date: 2026-12-17
owner: Pandyo
plan: 468-hunt-repeat-prevention.md
supersedes: []
---

# L3 반복 가설과 인용 Case 원본 근거의 재사용 방지

## 한 일

- 최신 `origin/main` 35a3421에서 `fix/468-hunt-repeat-prevention`을 만들고 확정 계획 0e8774c 첨부를 보존 반영했다. 이슈 댓글 재조회에서 확정 뒤 추가 변경은 없었다. 소유자 item40 e809~e811의 계획·공통 계약 영향 승인 전달을 반영했다.
- 모델 입력은 최근 failed 아닌 Hunt 5건으로 제한하고 가설 500자·목록 각각 10개와 필드별 truncated를 전달한다. 기존 data 경계·가림·전체 예산을 재사용한다.
- 유효 기법 → 허용 출처 정리 → 저장 잠금 아래 전체 최근 원본과 반복 비교 → 한도 순으로 저장한다. 같은 실행 후보는 서로 비교하지 않는다. repeated와 변경된 over_limit를 CLI/워커 출력에 넣었다.
- Case 입력은 기간 조건 뒤 case_limit를 적용한다. case_window_days 누락은 7일, 명시 잘못값·비유한 수는 ConfigError다. HuntSettings 끝에 기본값 필드를 추가해 기존 위치 인자를 보존했다.
- 검증 입력에 실제 실린 최대 5건만 최신 analysis_round Artifact의 원본 evidence_ids와 대조한다. 모두 포함되면 confirmed를 inconclusive로 낮춰 Ticket을 만들지 않는다. 일부 포함은 partial, 하나라도 원본 확인 불가이면 기존 판정을 유지한다.
- D-114 번호 충돌 없음 확인 후 승인 내용을 결정·보안 문서에 남겼다. D-113·#489 최신 변경은 보존했고 공통 최상위 계약·DB 구조·L2·알림·프런트 코드는 바꾸지 않았다.

## 계획과 달라진 점

범위 변경 없음. 세부 구현 선택:

- `details.case_coverage.status`는 no_cases / no_record_evidence / covered / partial / not_covered / unavailable이다. Case ID와 전체·포함 근거 수를 기록하고, missing_case_ids 또는 고정 error(permission_denied/db_error)를 기록한다. 기존 verify_failures와 분리한다.
- `case_evidence`는 Case 최대 5건을 순서대로 읽고 같은 Incident를 가리키는 경우도 합집합으로 처리한다. 기존 D-084 SQL 상수를 재사용한다.
- 조회/반복 비교 기간은 실행 시작 now와 lookback_days(기본 7일)로 고정한다. 잠금 대기 뒤 별도 SELECT로 최신 커밋을 보며 PostgreSQL 기본 READ COMMITTED를 전제로 한다.
- unknown_technique는 전체 후보의 무효 기법 수, dropped_refs는 유효 기법 후보에서 허용 밖 출처를 지운 수다(이후 반복·한도 제외 후보도 포함). repeated는 원본 비교에서 제외한 수이며 over_limit와 중복 집계하지 않는다. 실패·skip 경로의 repeated는 0이다.
- 테스트를 없애거나 건너뛰지 않고 승인된 기법 검사 순서·Case 기간에 맞춰 기존 기대값과 새 store 호출의 mock을 보완했다. 도구 오류 두 사례를 한 테스트에서 생성하던 곳은 사례별 과거 Hunt를 failed로 둬 각 도구 오류를 독립 검증한다.

## 다음 사람이 알아야 할 것

- 실모델 3회 측정과 운영 배포는 수행하지 않았다. 뉴스가 있는 날의 뉴스 인용·반복·Ticket 건수는 사람이 서버에서 측정해야 한다.
- 구버전 생성기를 모두 멈추고 같은 공통 잠금 버전으로 교체한다. 구버전 혼용 또는 비기본 트랜잭션 격리에서는 경합 방지를 보장하지 않는다. 검증기도 버전을 맞춘다.
- 과거 Hunt·Ticket·알림을 재분류하거나 취소하지 않는다. 같은 실행 후보끼리는 반복되어도 둘 다 저장될 수 있다.
- 최신 Artifact 기준은 confirmed 재분석이 없다는 현행 경로에 의존하며 DB가 불변을 강제하지 않는다. ID가 다른 동일 활동은 놓칠 수 있다.
- 프런트 전달: 최상위 Hunt/API 모양은 유지된다. details.case_coverage와 downgraded.rules의 covered_by_case가 추가되며 기존 JSON 텍스트 보기로 표시한다. 원본/LLM 출력의 마크다운·HTML 렌더링을 추가하면 안 된다. 화면 코드 변경과 화면 검사는 이번 범위가 아니다.
- 새 환경변수·도구·라이브러리·DB 테이블은 없다. 최소 reader 열 권한으로 원본 조회가 가능함을 테스트했고 실제 배포 DATABASE_URL 역할은 별도 확인 대상이다.

## 확인 방법

- 손으로 만든 `tests/fixtures/l3_hunt/repeat_prevention.json`, 기존 합성 Hunt fixture와 가짜 모델만 사용했다.
- 새 단위 테스트는 구현 전 누락 함수로 실패하는 것을 확인한 뒤 통과시켰다. 새 DB 테스트는 구현 후 작성했으며 실제 PostgreSQL에서 실행했다. 이후 `origin/main`의 src/config/contracts를 레포 밖 임시 경로에 풀어 같은 동시 저장·기간·원본 포함 테스트를 실행했고 기대한 4건 실패를 확인했다(동시 두 실행 저장, since 인자 미지원, covered 판정/기록 없음). 테스트를 먼저 쓰라는 절차 중 DB 테스트 작성 순서는 지키지 못했으며, 사후 기준선 검증을 구분해 기록한다.
- 테스트용 PostgreSQL 17.6과 Qdrant v1.19.2를 별도 로컬 임시 컨테이너로 실행했다. 테스트 DB는 각 fixture가 생성·제거하며 운영 DB·실제 모델은 호출하지 않았다.
- `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, `uv run pytest -m db` 결과는 최종 실행 후 아래에 적는다.
- 초기 기본 검사는 새 recent_hunts/lock mock 누락 3건, 초기 Hunt DB 검사는 변경된 기존 기대값/독립 사례 설정 4건이 실패했다. 이를 보완한 표적 재검사에서는 72건이 통과했다.

### 완료 기준별 근거

| 기준 | 구현·검증 |
|---|---|
| 반복 제외·failed 제외·동시 저장·동일 실행 미비교 | `test_concurrent_generators_recheck_after_lock`, `test_failed_and_old_are_excluded_and_same_run_candidates_not_compared`, `test_rollback_releases_generation_lock` 통과 |
| 기법 → 반복 → 한도, 카운터 의미 | `test_invalid_then_repeat_then_limit` 및 갱신한 기존 생성 DB 회귀 통과 |
| 최근 5건·전체 원본 비교·잘림·기간 | `test_recent_hunts_period_status_and_five_projection`, `test_comparison_uses_all_original_hunts_and_removes_unallowed_refs`, 전송 500/501자·10/11개 단위 테스트 통과 |
| 설정 누락·구 default·dict·local 병합·명시 오류 | `test_old_default_file_without_new_key_loads`, `test_old_settings_default_to_seven_days`, `test_new_default_merges_old_local_without_case_window`, 잘못값 매개변수 테스트 통과 |
| 여러 Case 원본 합집합·신규 혼합·빈 근거·누락·오류 | `test_latest_artifact_union_controls_ticket_and_keeps_contract`, `test_missing_original_keeps_verdict_and_records_unavailable`, `test_real_query_error_keeps_verdict_and_saves_safe_record`, coverage 단위 테스트 통과 |
| 실제 검증 입력만 비교·검색 제외·최대 5건 | 기존 입력 순서/최대5건 테스트 및 `test_search_results_are_never_used_for_coverage` 통과. `_save`에는 실제 task.data.cases의 ID만 전달 |
| 외부 입력 가림·data 경계·예산 | `test_recent_input_uses_existing_mask_boundary_and_budget` 통과. 실모델 호출 없음 |
| 권한·API 호환·Ticket 억제 | `test_minimum_reader_columns_can_read_raw_case_evidence`, 실제 권한 오류 후 안전 저장, 기존 계약 검사 및 API Hunt 모델 직렬화, covered Hunt Ticket 0건 확인 |
| 실제 모델 3회 측정 | 미수행. 사람이 뉴스 있는 날 서버에서 확인할 완료 기준으로 남김 |
| 승인·기록·금지 범위 | 계획 보존·승인 전달 기록, D-114/보안/이 개발 기록 반영. push·PR·이슈 게시·main 커밋·실운영 변경·하위 작업자 없음 |

### 최종 검사 결과

- 포맷·린트: `uv run ruff format --check .`, `uv run ruff check .` 통과(713파일).
- 기본 검사: `uv run pytest -q` 4,266 통과 / 1,222 deselected. Qdrant 연결 경고 등 18 warnings(환경·기존 테스트); 실패 없음.
- 최종 추가 DB 검사: `uv run pytest -m db tests/test_l3_hunt_repeat_db.py -q` 14 통과. 전체 Hunt DB 회귀는 72 통과(추가 기간 경계 테스트 전 수집), 최종 추가 DB 검사는 그 경계 테스트도 포함한다.
- 전체 DB 검사 최초 실행: 993 통과 / 1 실패 / 178 errors / 4,312 deselected(780.92초). 1건 실패는 예약 워커가 같은 가설을 다음날 다시 저장한다고 기대한 기존 테스트였다. 승인된 반복 방지와 repeated 로그를 확인하도록 수정한 뒤 워커 DB 19건이 통과했다.
- 전체 DB 후반에서 전용 PostgreSQL·Qdrant 컨테이너가 제거되어 연결·fixture 오류가 났다. Docker 이벤트에는 이 PostgreSQL 컨테이너에 SIGKILL, exit 137, 실행 902초가 기록되며 OOM 이벤트는 없었다. 누가 종료했는지는 확인하지 못했다. 레포 테스트에 Docker 종료 명령은 없고 이 작업자는 제거 전 종료 명령을 실행하지 않았다.
- 제거 시점과 겹친 첫 L3 통합 재검사는 92건 모두 연결 fixture 오류였으며 코드 검증 결과로 취급하지 않는다. 전용 서비스를 다시 띄우고 전체 DB 오류가 난 12개 파일과 L3 생성·반복 방지 파일을 합쳐 복구 검사를 실행한다. 결과는 아래에 적는다.

## 변경 파일과 검토 순서

- `src/soc/l3/hunt/hypothesize.py`, `store.py`, `generate.py`: 제한된 모델 입력, 원본 반복 조건, 저장 직렬화와 카운터 출력.
- `src/soc/l3/hunt/verify.py`: 실제 입력 Case ID 전달, 원본 합집합 대조와 하향/부분 포함/확인 불가 기록.
- `src/soc/l3/hunt/settings.py`, `config/default.toml`: 새 Case 기간과 누락 호환.
- `src/soc/l3/prompts/l3_hypothesize.md`: 최근 Hunt가 외부 데이터이며 잘린 입력임을 안내.
- `tests/fixtures/l3_hunt/repeat_prevention.json`, `tests/test_l3_hunt_repeat.py`, `tests/test_l3_hunt_repeat_db.py`: 손으로 만든 작은 샘플과 단위·가짜 모델·DB 경합·권한·API 호환 검증.
- `tests/test_l3_case_ids.py`, `tests/test_l3_hunt_db.py`, `tests/test_l3_hunt_worker_db.py`: 새 조회 mock과 승인된 후보 순서·기간 기대값, 독립 도구 오류 사례, 예약 재실행의 반복 저장 억제와 로그 확인.
- `docs/plans/468-hunt-repeat-prevention.md`, `docs/decisions.md`, `docs/security.md`, 이 기록: 확정 첨부/승인/결정/외부 전송/실행 결과 보존.

구현 커밋은 `0658a69` (`feat(l3): prevent repeated hunts and covered evidence (#468)`)이다. 로컬 검토용이며 GitHub에 게시하지 않았다.


### 복구 검사 중단 (2026-12-18 KST)

- 재생성한 PostgreSQL 컨테이너도 실행 99초에 SIGKILL / exit 137로 제거됐고 Qdrant도 사라졌다. 이 작업자의 종료 명령은 없으며 종료 주체는 확인하지 못했다.
- 전체 오류 파일 12개와 L3 생성·반복 방지 파일을 합친 복구 검사는 17 통과 / 268 errors(42.20초)였다. 첫 오류는 fixture seed 중 PostgreSQL 연결 종료이고 이후 연결 fixture 오류이므로 이 오류 수를 코드 실패 수로 해석하지 않는다.
- 현재 통과 근거는 기본 4,266건, 새 반복 방지 DB 14건, 전체 Hunt DB 회귀 72건, 수정 후 예약 워커 DB 19건이다. 새 기법·반복·한도 및 동시성·원본/권한/API 경로는 서비스 제거 전에 통과했다. 전체 DB 명령은 환경 중단 때문에 완전한 통과 결과를 얻지 못했다.
- 미완료: 안정된 PostgreSQL·Qdrant 환경에서 전체 `uv run pytest -m db`를 다시 실행해야 한다. 실제 배포 역할과 실제 모델 3회 측정도 미수행이다. 운영·실모델·GitHub 쓰기는 수행하지 않았다.
