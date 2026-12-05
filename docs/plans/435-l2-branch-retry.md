---
issue: 435
date: 2026-12-05
owner: uptime-zero
supersedes: [370-l2-ticket-candidates.md, 433-l2-branch-stability.md]
---

# L2 분류 장애 격리와 보류 일괄 재개

## 목표

연결 Ticket의 색인 실패나 공유 의존성 장애가 분류 대기 Ticket의 실패 한도를 소진하는 일을 막는다. 색인과 의존성이 복구되면 후보를 다시 확인해 분류한다. 이미 L2 분류 오류로 보류된 Ticket은 운영자가 일괄 재개할 수 있다.

## 방법

1. **연결 Ticket의 색인 실패.** #436이 머지된 `origin/main`을 기준으로 한다. `index_ready()`는 연결 Ticket의 전체·대기·실패 건수와 Qdrant의 `linked=True` point 수를 계속 확인한다(D-013). 현재 revision의 색인 실패를 `index_failed`로 구분해 대기한다. 필요한 point가 모두 준비될 때까지 후보 검색과 Incident 저장을 미룬다. 색인 워커는 기존대로 해당 revision을 다시 시도하고 성공하면 `failed_revision`을 지운다.
2. **공유 의존성 장애.** L2 분류에서 `provider_error`, `rate_limited`, `log_error`와 Qdrant 서비스 준비·조회 중의 `StoreError`를 재시도 대기로 처리한다(D-027). 기존 오류 코드를 사용하므로 이 코드에 포함된 설정·권한 오류도 운영자가 원인을 고칠 때까지 대기할 수 있다. `format_error`, `not_in_candidates`, 저장 경합 등 나머지 분류 실패에는 기존 실패 한도(기본 최초 포함 3회)와 운영자 재개를 적용한다. `cancelled`는 기존처럼 실패 횟수에 넣지 않는다.
3. **대기 기록과 진행.** `index_failed`와 의존성 장애로 대기하는 Ticket은 `escalated` 상태와 기존 `failures`를 유지한다. `details.l2_branch`에 `coverage = incomplete`, 사유, `next_retry_at`을 갱신한다. 다음 재시도 시각은 실패를 확인할 때 다시 읽은 `self.clock()`에 `failure_retry_delay_ms`(기본 5분)를 더해 기록한다. 실패 횟수에 넣는 기존 경로에도 같은 시각 기준을 적용한다. 대기를 기록할 때 사유 코드·Ticket ID·다음 재시도 시각을 경고로 남긴다. 시작과 묶음 처리 중에는 마지막으로 저장한 유효한 `progress`와 `snapshot`을 보존한다. `_finish()`의 색인 확인이나 후보 재조회에서 대기로 돌아가면 끝난 `progress`를 비워 복구 뒤 후보를 다시 검토한다.
4. **폴링 순서.** 예약 시각에 도달했거나 예약 시각이 없는 `escalated` Ticket을 대상으로 처리할 수 있게 된 시점이 앞선 건부터 고른다. 예약 시각이 없으면 `updated_at`을 기존 SQL 관례대로 밀리초로 내림 변환하고 동률은 `id`로 가른다.

   ```sql
   ORDER BY COALESCE(
       (details #>> '{l2_branch,next_retry_at}')::bigint,
       floor(extract(epoch FROM updated_at) * 1000)::bigint
   ), id
   ```

5. **일괄 재개.** `python -m soc.l2.branch.index resume --all [--reason REASON] [--dry-run]`을 추가한다. 단건과 일괄 모두 `status = 'held'`이고 `details.l2_branch.held_by = 'l2_branch'`인 행을 대상으로 한다. 일괄에서는 `--reason`을 쓰면 저장된 사유가 정확히 일치하는 행만 고른다. `--dry-run`은 같은 조건에 해당하는 Ticket ID와 건수를 출력한다. 실제 재개는 대상 조건을 UPDATE에도 적용해 `escalated`로 돌리고 `next_retry_at`·`progress`·`held_by`를 제거하며 `failures`를 0으로 초기화한다. 단건 명령의 인자와 결과는 유지한다.

## 바꿀 곳

- `src/soc/l2/branch/candidates.py`에서 연결 Ticket의 색인 실패를 대기와 구분한다.
- `src/soc/l2/branch/worker.py`에서 대기 기록, 시작·저장 직전 처리, 실패 시각 계산, 폴링 순서를 고친다.
- `src/soc/l2/branch/index.py`에 일괄 재개를 추가한다.
- `tests/fixtures/l2/`, `tests/test_l2_branch_db.py`와 관련 L2 분류 테스트에서 손 샘플로 검증한다.
- 재시도 정책(D-027)은 `docs/decisions.md`에 기록하고 개발 후 `docs/notes/435-l2-branch-retry.md`를 남긴다.

## 다른 코드와 맞물리는 곳

- `index_ready()`가 연결 Ticket의 색인 실패를 전달하는 방식이 바뀐다. 시작과 `_finish()`의 두 호출부와 관련 테스트를 함께 맞춘다.
- `details.l2_branch`의 기존 `reason`과 `next_retry_at`에 대기 사유와 재시도 시각을 기록한다. 단건 `resume <ticket_id>`는 기존 호출을 유지하며 일괄 모드의 옵션은 `--all`에 붙인다.

## 범위 밖

- #436에서 고친 비연결 Ticket 검사, 후보 페이지 처리, 비교 로직의 재구현. 이 중 비연결 Ticket 검사는 회귀로 확인한다.
- 랜덤 지연, 별도 재시도 설정, 오류 분류용 공통 에이전트 API, 대기 상태 집계 CLI·API, L2 분석 재시도(D-028) 변경.

## 완료 기준

- [ ] 비연결 Ticket의 색인 실패·point 누락이 있어도 분류가 완료된다. 연결 Ticket의 현재 revision 색인 실패는 분류 시작과 저장 직전에 각각 확인한다. 장애 중에는 `failures`와 `escalated` 상태를 유지하고 Incident 저장을 미룬다. 복구 뒤에는 `empty_batch` 없이 분류가 끝난다.
- [ ] `provider_error`, `rate_limited`, `log_error`, Qdrant `StoreError`가 각각 3회 이상 반복돼도 `failures`와 유효한 진행을 유지하고, 복구 뒤 분류를 완료한다. Agent Log 실패는 분류 상태를 DB에 기록할 수 있는 조건에서 재현한다. 경고에 사유 코드·Ticket ID·다음 재시도 시각이 남는다.
- [ ] 처리 도중 시계를 기존 재시도 간격보다 많이 전진시켜도 실패 시점부터 간격이 적용된다. `format_error` 등 기존에 세던 오류는 실패 한도에 도달하면 `held_by = 'l2_branch'`로 보류된다.
- [ ] 폴링 한도를 넘는 대기열에서 예약 없는 건과 재시도 시각이 지난 건 모두 차례가 오고, 미래 시각에 예약된 건은 대기한다. 정렬용 `updated_at`·`next_retry_at`·테스트 `clock`은 같은 기준 시각에서 만든다. 워커가 `updated_at`을 DB 시각으로 갱신하는 경로까지 검증한다면 저장된 값을 기준으로 테스트 `clock`을 맞춘다.
- [ ] `resume --all`은 복수의 L2 분류 보류 Ticket만 재개한다. 사유 필터가 적용된 `--dry-run`과 실제 실행은 같은 대상을 고르고, 미리보기는 데이터를 쓰지 않는다. 기존 단건 동작을 회귀 검증한다.
- [ ] 손 샘플과 관련 DB 테스트로 위 조건을 확인하고 `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, 관련 `uv run pytest -m db` 테스트를 통과한다.

## 토론으로 정한 것

- #370과 #433의 연결 Ticket 색인 준비 조건은 이어 쓰고, 연결 Ticket 색인 실패를 분류 실패 횟수에 넣던 정책만 대기로 바꾼다. 비연결 Ticket 실패와 연결 Ticket 실패를 완료 기준에서 구분한다.
- 공유 의존성 장애는 `escalated` 상태에서 기존 간격으로 재시도한다. 분류 의존성 범위에 Qdrant와 Agent Log를 포함하고 기존 실패 코드가 포괄하는 설정 오류는 경고로 확인한다. 시작 시점 기준 재시도 계산과 ID순 폴링은 오래 걸린 실패와 반복 재시도에서 대기 간격과 순서를 보장하지 못하므로 고친다(D-027).
- 일괄 재개에 사유 필터와 미리보기를 포함한다. 장애 뒤 기존 보류 사유를 확인하고 필요한 Ticket만 운영자가 재개할 수 있다.

## 바뀐 점
