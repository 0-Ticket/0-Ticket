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

### 코디네이터 결정과 재검사 인계

2026-12-18 · 코디네이터 지시에 따라 현재 환경 제약을 명시하고 작업을 마무리한다. 추가 컨테이너 재생성·재검사나 외부 정리 프로세스 변경은 하지 않는다. 전체 DB 통과 또는 검토 준비 완료로 판정하지 않는다. 안정 환경 확보는 코디네이터가 팀장에게 요청한다. 작업 브랜치와 커밋은 재검사·검토용으로 보존한다.

필요 환경은 승인된 PostgreSQL 17.6과 Qdrant v1.19.2의 지속적으로 살아 있는 전용 테스트 서비스다. `DATABASE_URL`은 테스트 fixture가 임시 DB를 생성·제거할 수 있는 로컬 테스트 관리자 연결이어야 하며 `QDRANT_URL`은 해당 전용 테스트 Qdrant를 가리켜야 한다. 운영 데이터·실제 모델 연결은 필요하지 않다. 서비스 종료 주체와 안정성은 아직 확인되지 않았다.

환경변수 값을 안전하게 제공한 뒤 레포 루트에서 실행한다:

```bash
uv run ruff format --check .
uv run ruff check .
uv run pytest
uv run pytest -m db
```

복구 대상을 먼저 확인하려면 아래를 실행한다. 전체 DB 검사 완료를 대신하지 않는다.

```bash
uv run pytest -m db tests/test_l3_hunt_db.py tests/test_l3_hunt_repeat_db.py tests/test_l3_hunt_worker_db.py
```

API 전달 사항: 최상위 Hunt 계약·DB 구조·typed API 모델은 변경하지 않았다. 공개 Hunt 상세의 자유 객체 `details`에 `case_coverage`가 추가되며 `downgraded.rules`에 `covered_by_case`가 들어갈 수 있다. `case_coverage.status`와 누락·고정 오류 코드는 위 구현 기록을 따른다. 기존 데이터에는 새 키가 없어도 정상이다. confirmed가 inconclusive로 낮아지면 새 Ticket이 생성되지 않아 L2 유입·알림이 줄 수 있으며 기존 Ticket·알림은 변경하지 않는다. 화면은 기존 JSON 텍스트 표시를 유지하고 프런트·L2·알림 직접 코드는 수정하지 않았다. 생성의 repeated와 over_limit는 내부 반환값 및 CLI/워커 출력 변경이다.

기준별 최종 상태: 구현 및 관련 단위·DB 검사에는 통과 근거가 있으나 전체 DB 완료 기준은 환경 중단으로 미충족이다. 실모델 3회 측정과 실제 배포 역할 확인도 미수행이다. 따라서 이 결과는 재검사와 코드 검토를 위한 인계이며 최종 완료/검토 준비 승인을 뜻하지 않는다.

### 새 승인에 따른 격리 환경 전체 DB 검사 1회 (2026-12-18 KST)

앞 절의 중단 결정을 내린 뒤, 코디네이터가 팀장 회신을 전달하며 고유 이름·포트의 전용 격리 환경에서 전체 DB 검사 1회를 승인했다. 회신에는 소유자가 실수로 Docker 컨테이너를 삭제했다는 확인이 있으나 두 SIGKILL 모두 같은 원인이라고 단정하지 않는다. 기존 기록과 검사 근거는 보존하며, 다시 종료되면 재생성·재시도하지 않는다.

- 검사 기준 HEAD: `d3507cc`(구현 `0658a69`, 예약 워커 검사 `15e5f0e` 포함).
- PostgreSQL: `soc-468-eafc2a11-pg-20261218`, 컨테이너 `8f446f4f7e06`, `postgres:17.6`, `127.0.0.1:55469` → 5432, `/var/lib/postgresql/data` 전용 tmpfs 최대 2 GiB.
- Qdrant: `soc-468-eafc2a11-qdrant-20261218`, 컨테이너 `be3e070ba561`, `qdrant/qdrant:v1.19.2`, `127.0.0.1:56469` → 6333, `/qdrant/storage` 전용 tmpfs 최대 512 MiB.
- 두 컨테이너 모두 `--rm`이며 named volume/기존 데이터/기존 컨테이너를 사용하지 않았다. inspect에서 Mounts는 빈 목록이며 HostConfig.Tmpfs만 지정됨을 확인했다. PostgreSQL pg_isready와 Qdrant readyz 200을 확인한 후 시작했다.
- 실행 명령은 전용 테스트 연결 환경변수를 지정한 `uv run pytest -m db -q` 한 차례다. 실행 로그는 `/tmp/soc-468-approved-db-tests.log`, 시작·종료 시각/종료코드 메타데이터는 `/tmp/soc-468-approved-db-result.json`에 둔다. 비밀 값은 기록하지 않는다.


#### 승인된 1회 검사 결과와 종료

- 전체 DB 검사: **1,175 통과 / 4,314 deselected / 실패·오류 0**, pytest 보고 시간 524.59초, 프로세스 **종료코드 0**.
- 시작 UTC `2026-12-17T15:06:08.788959+00:00`, 종료 UTC `2026-12-17T15:15:19.730257+00:00`(KST 2026-12-18 00:06~00:15). 부모 프로세스가 종료를 확인한 전체 시간은 550.88초다.
- 검사가 끝난 뒤 위 고유 이름 두 개만 `docker stop --time 10`으로 정상 종료했다(종료코드 0). `--rm` 자동 제거 후 해당 이름 필터의 `docker ps -a` 결과가 비어 있음을 확인했다. 추가 컨테이너는 남아 있지 않고 기존 컨테이너·named volume·데이터는 건드리지 않았으며 prune도 하지 않았다.
- 이번 승인은 전체 DB 검사 1회였으며 실제로 한 차례만 실행했다. 새 환경에서는 SIGKILL·서비스 종료·재생성·검사 재시도가 없었다.
- 앞 절의 전체 DB 미완료 항목은 이번 통과로 해소됐다. 이전 기대값 실패 1건과 두 환경 중단, 그때 발생한 연결 fixture 오류의 기록은 그대로 보존한다. 현재 코드의 자동 검사 통과 근거는 포맷·린트, 기본 4,266건, 전체 DB 1,175건이다.
- 여전히 미수행: 실모델 3회 측정, 운영 배포 및 실제 배포 역할 확인. 실제 모델·운영·GitHub 쓰기는 하지 않았고 프런트·L2·알림 직접 코드와 최상위 계약·DB 테이블 변경도 없다. 코드 검토를 위한 인계이며 모든 인간 실측 완료 기준 또는 사람의 검토 승인이 완료됐다는 뜻은 아니다.
