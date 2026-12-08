---
issue: 458
date: 2026-12-08
owner: uptime-zero
supersedes: []
---

# L2 분석 실패·복구 안정화 (저장 예외 기록, 조사 결과 보존, 누락 Ticket 처리)

## 목표

L2 조사 뒤 보고·저장 경로의 실패가 분석 라운드와 연속 실패 횟수에 기록되게 한다. 보고만 다시 실행할 수 있도록 조사 산출물을 보존하고, 읽지 못한 Ticket도 진단에 남겨 전부 읽지 못한 Incident가 조용히 정체하지 않게 한다.

## 방법

### 1. 저장 계약 검사와 후속 예외 기록

- 조사 결과와 보고 결과를 합쳐 `incident_artifact` 계약을 검사한다. 취소를 제외한 모델 실행 뒤 문맥·보고 태스크 구성, Agent Log 조회와 조회 검증, 근거 발급, 발췌 조회, ATT&CK 이름 조회, 계약 검사, 성공 저장에서 발생한 처리 예외는 `save_failure()`로 기록한다. 예외 처리 경계 밖에서 `save_failure()`를 한 번만 호출해 실패 저장 예외를 다시 실패 저장으로 삼지 않는다. `save_failure()` 자체가 DB 접속 불가로 실패하는 경우는 완료 기준에서 제외한다.
- 실패 기록에는 안정된 실패 코드와 필요하면 예외 종류만 넣고 원문 메시지는 저장하지 않는다. 현재 시도에서 워커가 `self._run()`을 한 번도 호출하지 않았으면 `run_id`는 `null`로 둔다. `self._run()`을 호출한 결과에 `run_id`가 있으면 모델 입력 전 검사에서 멈춰 `sent=false` 로그만 남긴 경우에도 그 ID를 보존해 실패 기록과 Agent Log를 연결한다. 후속 예외에는 현재 시도에서 마지막으로 받은 run ID를 사용한다. 근거 문서별 발급 실패는 기존대로 `dropped_refs`에 반영하고 전체 실패로 바꾸지 않는다.
- 취소 결과는 기존 동작대로 실패 횟수에 넣지 않는다.
- `src/soc/l2/prompts/l2_report.md`에 조사 결과의 `timeline`이 비었거나 보고가 인용할 수 있는 근거 ID가 하나도 없으면 `verdict`를 `inconclusive`로 두라는 지침을 추가한다. 합친 저장 계약 검사는 이 지침을 따르지 않는 출력을 막는 코드 경계로 남긴다.

### 2. 조사 결과 체크포인트와 보고 재개

- `src/soc/db/migrations/0203_l2_analysis_checkpoints.sql`에 `l2_analysis_checkpoints`를 추가한다. Incident당 한 행으로 두고 `incident_id`를 키로 삼는다. 행에는 체크포인트 JSON과 동시성 확인용 `resume_round`를 둔다. `soc_agent_reader` 권한은 부여하지 않는다. 새 DB에서 마이그레이션 순서에 기대지 않도록 이 파일은 0200대보다 큰 마이그레이션의 테이블을 참조하지 않는다.
- `issue()`가 끝난 직후, `l2_report`를 실행하기 전에 현재 Incident 입력 기준을 확인하고 체크포인트를 UPSERT한다. 체크포인트에는 보고 재개에 필요한 `findings`(보고 입력 형태로 저장하고 `siem_refs`는 제외), `lookup`, `lookup_errors`, `issued_ids`, `dropped_refs`, 재사용 기준 키를 둔다. 보고의 근거 허용 목록에 쓰이는 `context_evidence_ids`는 조사 때의 목록 지문을 저장하고, 재개할 때 DB에서 재구성한 목록과 비교한다.
- 발췌 본문, 자산, Incident 전체, 이전 Artifact 본문은 저장하지 않는다. 재개할 때 DB에서 다시 읽는다. 체크포인트에는 `previous_artifact_id`를 기준 키로 둔다.
- 체크포인트 재사용 키는 Incident의 전체 `ticket_ids`, 실제로 읽힌 Ticket ID 집합, 조사 입력 예산에 들어간 Ticket ID 집합, 조사 당시 `context_evidence_ids` 지문, 반려 상태(`review_round`와 최신 반려 행 ID 또는 없음), `previous_artifact_id`를 포함한다. 각 검토 기록은 변경하지 않으므로 반려 사유 원문을 체크포인트에 복제하지 않는다. `analysis_round`는 실패마다 증가하므로 재사용 키에 넣지 않는다.
- 직렬화한 체크포인트 길이가 `[agent.l2].max_input_chars`를 넘으면 저장만 건너뛰고 보고 실행은 계속한다. 기본 상한은 64,000자다.
- 보고가 `cancelled`로 끝나면 체크포인트를 유지해 다음 실행에서 조사 없이 보고부터 재개한다. `save_success()` 성공, `held` 진입, 재사용 키 불일치 때 체크포인트를 삭제한다. 키 불일치로 재조사하는 경우 새 조사가 발급한 상태를 체크포인트에 덮어쓴다.
- UPSERT와 삭제는 Incident 행을 잠그고 워커가 처음 읽은 `analysis_round`, 상태, 현재 입력 키를 다시 확인해 처리한다. 보고 재개 시 체크포인트의 `resume_round`가 현재 `analysis_round`와 같은지도 확인한다. 불일치한 체크포인트는 지우고 재조사한다. 예상 라운드 확인이 실패한 오래된 워커는 보고·실패 기록을 더 진행하지 않는다. 같은 라운드·같은 키로 유효한 체크포인트가 이미 있으면 뒤 워커는 기존 행을 덮어쓰지 않고 종료한다. `cancelled`에서는 `resume_round`를 유지한다. 보고 실패로 `save_failure()`가 라운드를 올릴 때는 체크포인트가 유지되는 경우 같은 트랜잭션에서 `resume_round`도 새 라운드로 갱신한다. `resume_round`는 이미 진행된 라운드의 stale 쓰기를 막는 값이며 같은 라운드의 중복 실행 자체를 막는 잠금은 아니다.
- 성공 저장·실패 저장·`held` 전환과 체크포인트 수명 변경은 각각 같은 트랜잭션에서 원자적으로 처리한다. stale 워커의 성공·실패 저장이나 체크포인트 UPSERT·삭제가 다른 워커의 최신 상태를 덮지 않는 DB 테스트를 둔다. 재개 시 `l2_report`의 `attempt`는 현재 `analysis_round + 1`을 쓰고 조사 run은 다시 만들지 않는다. 보고 중 Ticket이 추가되면 기존 동작대로 현재 보고 결과를 저장하고 Incident를 `analyzing`에 두며, 체크포인트를 지운 뒤 다음 라운드에서 새 입력을 조사한다.

### 3. 읽지 못한 Ticket 기록

- `read_context()`는 실패한 `read_branch_data()` 횟수와 ID를 추적한다. 일부 Ticket만 읽힌 문맥은 `unreadable_tickets`를 포함한다.
- `read_context()`가 현재 반환하는 `None`과, Incident가 존재하지만 읽을 Ticket이 전혀 없는 경우를 구분한다. 전부 읽지 못한 분석 시도는 runner를 부르지 않고 실패를 저장하며, `run_id`는 `null`로 둔다.
- 저장되는 모든 성공·실패 결과에 현재 시도의 `unreadable_tickets`를 기록한다. 누락이 없으면 `0`으로 덮어써 이전 시도의 값이 남지 않게 한다. 전부 누락된 시도는 실패 저장에 기록하고 기존 `max_failures`에 따라 `held`로 전환한다.

### 4. 테스트

- `tests/fixtures/l2/`에 빈 `timeline`, 근거 누락, 부분·전부 Ticket 누락, 재사용 기준 일치·불일치와 체크포인트 크기 초과 사례를 추가한다.
- `tests/test_l2_analyze.py`에서 보고 프롬프트 지침, 합친 Artifact 계약 오류, 실패 코드 기록, 읽기 문맥의 누락 수를 확인한다. `tests/test_agent_prompts.py`에서 `l2_report.md`의 `inconclusive` 지침을 고정한다.
- `tests/test_l2_branch_db.py`, `tests/test_l2_report_evidence_db.py`에서 저장 예외 기록, runner를 부르지 않은 실패의 `run_id: null`, 모델 입력 전 실패에서 runner가 발급한 ID 보존, 부분·전부 누락과 `held`, 보고 실패·취소 뒤 조사 재실행 없이 보고 재개, 새 Ticket·반려·이전 Artifact·근거 ID 기준 변경 시 재조사, 성공·`held` 뒤 체크포인트 삭제를 확인한다.
- 체크포인트 크기 초과 시 저장만 생략하고 보고가 실행되는 것, 체크포인트가 없는 상태에서도 보고 실패가 정상 기록되는 것을 확인한다. 크기 초과로 체크포인트가 없으면 이후 취소·보고 실패에서 보고만 재개할 수 없고, 다음 분석 시도는 조사부터 다시 한다.
- `tests/test_db_tables.py`와 체크포인트 DB 테스트에서 0203 마이그레이션, 신규 DB의 적용 순서, 기존 0313 적용 DB에서의 늦은 0203 적용, Incident당 한 행, 같은 라운드 체크포인트 선점·stale 라운드 쓰기 경쟁, `soc_agent_reader`가 체크포인트를 읽지 못하는 것을 확인한다.

## 바꿀 곳

- `src/soc/l2/analyze/worker.py`: 체크포인트 읽기·유효성 검사·UPSERT, 보고 재개, 후속 예외 기록
- `src/soc/l2/analyze/store.py`: 실패·성공·`held` 경로에서 체크포인트와 상태를 원자적으로 갱신
- `src/soc/l2/analyze/context.py`: 읽기 실패 ID·건수와 전부 누락 상태 전달
- `src/soc/l2/analyze/tasks.py`: 저장된 조사 산출물로 보고 태스크 구성
- `src/soc/l2/prompts/l2_report.md`: 빈 타임라인·인용 근거 없음에 대한 `inconclusive` 지침
- `src/soc/db/migrations/0203_l2_analysis_checkpoints.sql`: L2 전용 체크포인트 테이블
- `tests/fixtures/l2/`, `tests/test_l2_analyze.py`, `tests/test_l2_branch_db.py`, `tests/test_l2_report_evidence_db.py`, `tests/test_agent_prompts.py`, `tests/test_db_tables.py`: 샘플·단위·DB 회귀 테스트

## 다른 코드와 맞물리는 곳

- `save_failure()`가 호출되면 `analysis_round`와 `failure_streak`가 증가하고, 기존 설정 `max_failures`에 이르면 Incident가 `held`로 바뀐다. `held` 진입과 체크포인트 삭제를 같은 트랜잭션으로 처리한다.
- 새 체크포인트 테이블은 L2 워커만 읽고 쓴다. `soc_agent_reader`와 Incident 상세 API에 체크포인트 데이터를 노출하지 않는다.
- `details.l2_analyze.unreadable_tickets`는 Incident의 기존 자유 형식 `details`에 더하는 진단 값이다. 공유 Incident 계약의 필드는 바꾸지 않는다.
- 0203은 D-035의 L2 대역에 속한다. 현재 가장 큰 마이그레이션 번호는 0313이므로 기존 DB에 적용할 때 실행기 경고가 난다. 새 DB에서는 0200대 순서로 적용된다.

## 범위 밖

- `_RETRYABLE_REPORT_FAILURES`에서 `log_error` 제거(#287)
- `budget_exceeded`의 턴 누적 개선과 복구 불가 실패의 1시간 자동 재시도 정책 변경(H-10)
- `l2.md`의 잔여 문구 정리와 #453 후속 폐기 작업
- L1·L3 워커의 실패 기록 변경, 새 대응 기능, UI의 체크포인트 표시
- DB 전체 장애 중 실패 기록 보장

## 완료 기준

- [ ] 합친 저장 계약 위반과 모델 실행 후 처리 예외가 실패로 기록되고, 연속 실패 한도에 도달하면 Incident가 `held`가 된다.
- [ ] `l2_report.md`는 타임라인이 비거나 인용 가능한 근거 ID가 없을 때 `inconclusive`를 지시하고, 합친 계약 오류를 기록하는 검사가 별도로 동작한다.
- [ ] `issue()` 뒤 보고 전에 Incident당 하나의 체크포인트가 저장된다. 체크포인트가 `max_input_chars`를 넘으면 저장만 생략하고 보고 실행을 계속한다.
- [ ] 크기 제한 안에 저장된 체크포인트가 있고 재사용 키가 같으면 보고 실패 또는 `cancelled` 뒤 `l2_investigate` 없이 `l2_report`부터 재개한다. 크기 초과로 체크포인트를 저장하지 못한 경우는 조사 재실행 대상이다.
- [ ] 재사용 키가 달라지면 체크포인트를 지우고 조사를 다시 실행한다. 성공 또는 `held` 진입 시 체크포인트가 삭제된다.
- [ ] 보고 재개에 필요한 값만 체크포인트에 저장하고, DB에서 재구성할 수 있는 본문은 중복 저장하지 않는다. `soc_agent_reader`는 새 테이블을 읽지 못한다.
- [ ] 저장되는 성공·실패 결과에 현재 시도의 `unreadable_tickets` 수가 남고, 누락이 없는 다음 시도는 `0`으로 갱신한다. 전부 읽지 못하면 `run_id: null`과 실패 횟수가 기록되고, `max_failures` 도달 시 `held`가 된다.
- [ ] fixture와 단위·DB 테스트가 보고 재개, 취소, 저장 오류, 입력 변경, 크기 초과, Ticket 누락 및 마이그레이션 권한을 확인한다.
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, 관련 `-m db` 테스트가 통과한다.

## 토론으로 정한 것

- 저장 계약 검사는 조사·보고 결과를 합친 Artifact에 적용한다. 보고 프롬프트는 빈 타임라인 또는 인용 가능한 근거 ID가 없을 때 `inconclusive`를 지시한다. DB 전체 장애로 실패 기록 자체가 불가능한 경우는 완료 기준에서 제외한다.
- 조사 산출물은 Incident 상세 응답에 들어가는 `details` 대신 L2 전용 테이블에 저장한다. 마이그레이션 번호는 D-035 대역의 다음 번호 `0203`이고, `soc_agent_reader`에는 권한을 주지 않는다.
- 체크포인트는 `issue()` 직후 보고 전에 저장한다. 크기 상한은 `[agent.l2].max_input_chars`로 하고, 초과 시 보고 실행은 계속한다. `cancelled`는 체크포인트를 유지한다.
- 체크포인트는 성공·`held`·입력 기준 불일치 때 삭제한다. 재사용 기준에 전체 Ticket ID, 읽힌 Ticket ID, 조사 입력에 포함된 Ticket ID, 반려 상태, 이전 Artifact ID를 둔다. 저장 가능한 중간 결과만 보존하고 DB에서 읽을 수 있는 문맥은 재개 시 다시 읽는다.
- 모델 실행 전 전부 누락된 실패에는 `run_id: null`을 둔다. 일부 누락과 전부 누락의 수를 가능한 모든 저장 결과에 진단 값으로 남긴다.

## 바뀐 점

- 2026-12-08: runner가 모델 입력 전에 실패해 `sent=false` Agent Log와 `run_id`를 만들면 그 ID를 실패 진단에 보존한다. `run_id: null`은 워커가 runner를 호출하기 전에 실패한 경우에만 쓴다. 따라서 공용 `runner.py` 변경은 최종 변경에서 제거했다.
- 2026-12-08: `tasks.py`는 수정하지 않았다. 기존 `make_report_task()` 인자가 DB에서 재구성한 문맥과 체크포인트 조사 산출물을 이미 받을 수 있어, 재개 시 같은 함수를 `worker.py`에서 호출하면 충분하다.
