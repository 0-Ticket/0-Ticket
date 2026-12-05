---
issue: 433
date: 2026-12-05
owner: uptime-zero
supersedes: []
---

# L2 분류 핵심 버그 수정 (101건 KeyError, 색인 대기 상태 손상, 다주기 진행 유지)

## 목표

L2 분류 워커가 유사 `linked` Ticket 101건 이상, 색인 대기, 다주기 분류 중 후보 `updated_at` 변경에서 멈추거나 진행을 잃지 않는다. 색인 준비 검사는 D-013대로 연결 Ticket만 본다.

## 방법

1. **101건 페이지 변수.** `find_candidates()`(`candidates.py:72`)의 페이지별 dict 이름을 바꿔 58행의 `hits` 튜플 슬라이싱을 덮어쓰지 않게 한다.
2. **시작 시 색인 대기.** `handle()`(`worker.py:80-82`)이 `index_pending`을 기록할 때 `details.l2_branch`를 통째로 덮어쓰지 않는다. 기존 값을 유지한 채 `coverage: incomplete`, `reason: index_pending`만 바꾼다. `progress`·`snapshot`·`failures`는 그대로 남고 `failures`는 늘리지 않는다.
3. **끝난 진행의 색인 대기.** `_finish()`(`worker.py:242-246`)가 `index_ready() == False`를 만나면 `progress`를 비우고 `index_pending`을 기록한다. 다음 주기에 처음부터 다시 분류한다. `failures`는 늘리지 않는다.
4. **색인 준비 검사를 연결 Ticket 기준으로(`index_ready`, `candidates.py:28-41`).** 한 SQL 문에서 연결 Ticket(`tickets.status = 'linked'`)만 대상으로 다음을 센다.
   - 전체 수
   - 대기 수: job 행이 없거나 `revision > indexed_revision`
   - 실패 수: `failed_revision = revision`. 1건 이상이면 지금처럼 `RuntimeError("ticket_index_write_failed")`이고 분류 실패 횟수에 들어간다.

   대기가 있거나 컬렉션이 없으면 준비되지 않은 것이다. 마지막으로 Qdrant에서 payload `linked=True`인 point 수가 DB 연결 Ticket 수와 같은지 본다.
5. **`updated_at` 변경에 진행 유지.** 진행 유지 여부를 가르는 비교를 함수 하나로 모으고 `handle()`(`worker.py:131-133`)과 `_finish()`(`worker.py:255`)가 같이 쓴다. 비교 키는 후보별 `incident_id`·`ticket_id`·`score`이고 `updated_at`은 비교하지 않는다. 저장 형식(`details.l2_branch.candidates`·`snapshot`)은 바꾸지 않고 `updated_at`도 남긴다. 따라서 배포 전에 저장된 진행도 이어진다. 후보 추가·제거·점수·대표 Ticket 변경은 지금처럼 `candidates_changed`로 처음부터 다시 검토한다.
6. **`VectorStore.count`에 필터.** 생략 가능한 필터 인자를 더하고 `search`의 필터 조립을 재사용한다. 인자를 생략하면 지금과 같다.

## 바꿀 곳

- `src/soc/l2/branch/candidates.py`: 변수 이름, `index_ready` 연결 기준
- `src/soc/l2/branch/worker.py`: 시작·`_finish`의 색인 대기 기록, 후보 비교 함수
- `src/soc/store/qdrant.py`: `count`의 필터 인자
- `tests/fixtures/l2/`: 101건 복제용 손샘플 1건
- `tests/test_l2_branch_db.py`, `tests/test_l2_branch_batches.py`(필요하면 `tests/test_l2_worker.py`): 아래 완료 기준의 테스트
- 개발 후 `docs/notes/433-l2-branch-stability.md`

## 다른 코드와 맞물리는 곳

- `VectorStore.count(filter=None)`: 생략 가능한 인자만 더한다. 기존 호출(`candidates.py:113`의 전체 다시 읽기)은 바꾸지 않는다.
- `index_ready`: 시그니처와 반환 의미(준비됨 여부, 연결 Ticket 쓰기 실패 시 예외)는 그대로이고 대상만 연결 Ticket으로 좁힌다. 이것은 D-013 문구와 370 계획 §6에 코드를 맞추는 것이다.
- `details.l2_branch`: 키와 형식은 그대로다. `reason: index_pending`은 화면 문구(`frontend/src/incident/model.ts:145`)가 쓰므로 이름을 유지한다.

## 범위 밖

- 색인 실패 1건의 `RuntimeError` 격리, 일시적 LLM 장애를 실패 횟수에서 빼기(H-06)
- 한 바퀴 1건 분류, 연결 Ticket 즉시 색인(H-03·H-05)
- D-027 규칙 변경. `max_incident_tickets`를 모델 입력 예산에 맞추는 일은 별도 이슈로 다룬다(아래 "토론으로 정한 것").
- `ticket_branch`의 `linked` payload 색인 추가

## 완료 기준

- [ ] 유사 `linked` Ticket 101건 이상에서 `find_candidates()`와 `L2BranchWorker.handle()`이 `KeyError` 없이 후보를 낸다(DB 테스트, 손샘플 1건을 ID만 바꿔 복제, 가짜 embedder·store).
- [ ] `_finish()`에서 `index_pending`으로 미뤄진 Ticket이 색인 완료 뒤 `empty_batch` 실패나 `held` 없이 `linked`로 저장된다(DB 테스트, `l2_ticket_index_jobs` 행을 실제로 조작).
- [ ] `handle()` 시작의 `index_pending`이 기존 `progress`와 `failures`를 지우지 않는다(DB 테스트).
- [ ] 비연결 Ticket의 색인 대기·실패·point 없음이 준비 검사를 막지 않는다. 연결 Ticket의 대기·실패·point 없음은 막는다. 재색인 중 연결 Ticket이 모두 끝났으면 통과한다(DB 테스트 + Qdrant 마커 테스트로 `linked` 필터 개수 확인).
- [ ] 후보 12개 이상 다주기 분류에서 주기 사이에 후보 1건의 `updated_at`만 바뀌면 처음부터 다시 묻지 않고 이어서 완료한다. 후보 Incident가 종료되거나 Ticket 상한에 도달하면 처음부터 다시 검토한다(DB 테스트).
- [ ] 위 시나리오를 `tests/fixtures/`의 손샘플로 확인하는 테스트가 있다.
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, 관련 `-m db`·`-m qdrant` 테스트가 통과한다.
- [ ] `docs/notes/433-l2-branch-stability.md`에 개발 기록이 있다.

## 토론으로 정한 것

이슈가 "정하지 못함"으로 둔 것과 검토에서 새로 나온 것을 정했다. 모두 A안이다. 자세한 근거 기록은 사람이 따로 보관한다.

- **끝난 진행의 색인 대기(이슈 2번).** `progress`를 비우고 다음 주기에 다시 분류한다. 결정을 저장해 두고 재사용하는 안은 고르지 않았다. 대기 조건이 연결 Ticket으로 좁혀지면 이 경로는 드물고, 저장한 결정이 언제까지 유효한지 정하는 규칙이 더 필요해서다. 이 경로에서 모델 호출이 다시 나는 비용은 받아들인다.
- **`updated_at` 변경(이슈 4번).** 비교 키에서 `updated_at`만 뺀다. 바뀐 후보의 묶음만 다시 평가하는 안은 고르지 않았다. 그 안은 다음 문제가 있다.
  - 승자가 종료·상한으로 빠져 winners가 비면 `worker.py:218-223`이 신규 Incident를 만들 수 있다(D-027 위배).
  - 단계 전이 규칙을 새로 설계해야 한다.
  - 묶음별 `similar_ticket_ids` 검증(`decide.py:82-95`)이 어긋날 수 있다.
  - 계속 바뀌는 Incident 때문에 실패로 세지 않는 재평가가 끝나지 않을 수 있다.

  종료·상한·소속 변경은 후보 재조회(`candidates.py:16,69`)와 저장 직전 재검증(`store.py:61-91`)이 계속 잡는다.

  받아들이는 위험이 하나 있다. 앞 주기에서 탈락한 후보는 이후 분석 완료로 제목·요약이 바뀌어도 다시 평가하지 않아, 같은 사건이 둘로 나뉠 수 있다. 승자는 최종 비교 때 그 주기의 최신 정보로 다시 비교되므로 위험은 "탈락 판단이 낡은 경우"로 한정된다.

  제목·요약 해시를 비교 키에 넣는 안은 이슈가 예로 든 "분석 완료로 인한 재시작"이 남아 고르지 않았다. 370 계획 §6의 "후보가 바뀌었으면"에 `updated_at` 변경은 들어가지 않는다.
- **`index_ready` 개수 검사(이슈 3번).** Qdrant `linked=True` point 수와 DB 연결 Ticket 수를 비교한다. "Qdrant 전체 수와 `indexed_revision > 0`인 Ticket 수"를 비교하는 안은 두 경우에 비연결 Ticket 때문에 막혀서 고르지 않았다.
  - 색인 워커가 `upsert`(`index.py:36`)를 먼저 하고 DB 갱신(`index.py:40-44`)을 나중에 하는 사이
  - 재생성 없는 `reindex`(`index.py:97-110`) 도중

  선택한 비교가 성립하는 근거는 세 가지다.
  - Ticket이 `linked`가 되는 곳은 `branch/store.py:112` 하나뿐이고 `linked`는 다른 상태로 바뀌지 않는다.
  - 연결과 색인 예약이 같은 트랜잭션이라 막 연결된 Ticket은 대기 검사가 먼저 잡는다.
  - 조회 사이의 경합은 한 주기 지연(실패로 세지 않음)으로만 나타난다.

  필터 개수는 payload 색인이 없어 전체 스캔이며 이 비용은 받아들인다.
- **실패 검사 범위(검토에서 추가).** 실패 검사도 연결 Ticket만 본다. 이슈 본문에는 없었지만 같은 D-013 불일치다. 연결 Ticket의 쓰기 실패는 지금처럼 실패 횟수에 들어간다(370 계획 §6).
- **101건 테스트 샘플.** 손샘플 1건을 테스트 코드가 ID만 바꿔 복제한다. 101건 JSON을 손으로 쓰는 안은 fixture가 커지고 읽기 어려워 고르지 않았다.
- **`max_incident_tickets`와 모델 컨텍스트.** 모델별 컨텍스트 차이는 `[agent.<단계>] max_input_chars`로 맞추는 것이 맞고, Ticket 개수 상한은 크기를 대신하지 못한다. 분류 입력은 상한의 영향을 거의 받지 않고, 영향은 L2 분석 입력(`analyze/context.py:96-105`, 크기 상한 없음)에 있다. #399 계획이 이미 이 문제를 별도 이슈로 뺐으므로 이 이슈에서는 바꾸지 않는다. 이번 결정들은 상한 값과 관계없이 성립한다.

## 바뀐 점
