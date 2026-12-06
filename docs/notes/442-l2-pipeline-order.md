---
issue: 442
date: 2026-12-07
owner: uptime-zero
plan: 442-l2-pipeline-order.md
supersedes: []
---

# L2 분류가 연결 직후 Ticket을 바로 색인해 같은 바퀴의 Ticket을 이어서 분류한다

## 한 일

- `L2BranchWorker._finish()`가 `save_branch()`로 Ticket을 `linked`로 저장한 직후 같은 autocommit 연결로 `index_one()`을 불러 그 Ticket을 바로 색인한다. `save_branch()`의 트랜잭션은 이미 커밋된 뒤라 Qdrant 쓰기는 DB 트랜잭션 밖이다(D-013).
- 그래서 같은 바퀴에 가져온 다음 Ticket이 `index_pending`으로 밀리지 않고 방금 연결된 Ticket을 후보로 찾아 이어서 분류된다. 같은 바퀴에 모인 같은 공격의 Ticket은 한 Incident로 묶인 뒤 `l2_analyze`가 한 번 분석한다.
- 바로 하는 색인이 실패하면 `failed_revision`이 남고, 경고 로그(ticket_id와 예외 클래스 이름만)를 남긴 뒤 정상 종료한다. 연결된 Ticket은 그대로이고, 다음 Ticket은 `index_failed` 대기로 가며 `failures`는 늘지 않는다(D-027). 실패한 색인은 기존 `L2IndexWorker`가 다시 쓴다.
- executor 순서, 분석 폴링, 설정 키는 바꾸지 않았다.

## 계획과 달라진 점

- 테스트 (a)~(c)는 모두 `tests/test_l2_branch_db.py`에 두고, 샘플은 `tests/fixtures/l2/same_attack_burst.json` 하나로 만들었다. 테스트는 `config/default.toml`의 `[executor.l2]` 워커 순서로 실제 `Executor`를 만들고 `_threads[0]._round()`를 부른다(비공개 속성 접근).
- 구현을 먼저 하고 테스트를 뒤에 썼다(사용자가 역할을 그렇게 나눔). 대신 새 테스트를 구현 전 코드(`worker.py`를 stash)에서 돌려 (a)·(b)가 실패하고 (c)는 통과하는 것을 확인했다.

## 다음 사람이 알아야 할 것

- 이 브랜치는 PR #441(#440)이 머지되기 전의 `origin/main`에서 만들었다. #441도 `src/soc/l2/branch/worker.py`를 고치므로 rebase 때 `_finish()` 주변에서 충돌할 수 있다.
- **같은 바퀴에 모인 것만 한 번에 분석한다.** L1이 Ticket을 바퀴마다 1건씩 넘기면 분석은 여전히 Ticket 수만큼 돈다(아래 측정 S2: 5건 → 분석 5회, 변화 없음). 분석 전 대기(debounce)는 계획에서 뺐다. 필요하면 새 이슈로 올린다. `incidents.updated_at`은 연결·분석 저장·`held` 해제 때 모두 바뀌므로 그 기준으로 쓰면 안 된다.
- 테스트 가짜 store에 `upsert`가 없으면(`FakeStore`, `SimpleNamespace()` 등) 이제 연결 뒤 바로 하는 색인이 `AttributeError`로 실패해 경고를 남기고 `failed_revision`을 쓴다. 같은 워커로 다음 Ticket을 분류하는 테스트를 새로 쓰면 `index_failed`가 날 수 있으니 가짜 store에 `upsert`를 넣는다.
- `index_one()`이 revision을 읽기 전에 실패하면(job `SELECT` 자체 실패 등) `failed_revision`이 남지 않아 다음 Ticket은 `index_failed`가 아니라 `index_pending`이 된다. 예전부터 같았다.
- Windows 로컬에서 `uv run pytest`를 돌리면 일부 테스트 파일이 cp949로 읽혀 수집 단계에서 `UnicodeDecodeError`가 난다. `PYTHONUTF8=1`을 주면 된다(CI와 무관).
- 구현 전 `origin/main` 기준 Windows 로컬에서 `tests/test_mcp_replay.py::test_script_is_never_executed`가 실패한다. #441의 커밋 33f5215가 고친 Windows 경로 문제이고 이 이슈와 무관하다.

## 확인 방법

- 새 테스트(`-m db`):
  - `test_one_l2_round_links_same_attack_burst_and_analyzes_once`: 구현 전 실패 → 구현 후 통과
  - `test_inline_index_failure_keeps_link_and_next_tickets_wait_without_failures`: 구현 전 실패 → 구현 후 통과
  - `test_ticket_linked_after_review_ready_sends_incident_back_to_analysis`: 구현 전후 모두 통과(D-028 회귀 확인)
- `uv run ruff format --check .`, `uv run ruff check .` 통과. `PYTHONUTF8=1 uv run pytest`: 구현 전 3394 통과·1 실패 → 구현 후 3394 통과·1 실패(위의 기존 실패). `uv run pytest -m db`: 911 → 914 통과.
- 측정: 가짜 LLM·메모리 벡터 store·임시 DB로 실제 `[executor.l2]` 바퀴(`_round()`)를 돌려 같은 공격 Ticket 5건의 연결·분석 횟수를 셌다(측정 스크립트는 레포 밖에 둠).

  | 지표 | S1 5건 동시 | S2 바퀴마다 1건 | S3 2+2+1건 |
  |---|---|---|---|
  | 5건 모두 연결까지 바퀴 수 | 5 → 1 | 5 → 5 | 5 → 3 |
  | 1바퀴 뒤 연결 수 | 1 → 5 | 1 → 1 | 1 → 2 |
  | 분석(조사+보고) 횟수 | 5 → 1 | 5 → 5 | 5 → 3 |
  | 분석마다 Ticket 수 | 1,2,3,4,5 → 5 | 그대로 | 1,2,3,4,5 → 2,4,5 |
  | 분류 LLM 호출 | 4 → 4 | 4 → 4 | 4 → 4 |
  | `index_pending` 대기 | 10 → 0 | 0 → 0 | 6 → 0 |
  | 바퀴 처리 시간 합(ms, 참고용) | 1475 → 706 | 1231 → 1196 | 1395 → 868 |

  색인 쓰기는 9 → 10으로 보이지만, 구현 전에는 마지막 Ticket의 연결 색인이 측정을 멈춘 뒤의 다음 바퀴로 밀려 세지지 않은 것이다. Ticket마다 색인 쓰기는 escalation 때 1회, 연결 때 1회로 전후가 같다.
