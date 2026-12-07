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
- 개발 중 분석 전 후보에 출발지 IP(`source_ips`)를 넣고, 출발지와 공격 유형이 모두 다르면 다른 근거가 있어야 연결하는 분류 규칙(D-100)을 더했다가 실제 LLM 측정 결과로 모두 되돌렸다(`git revert`, 이력은 브랜치에 남음). D-100는 폐기했다. 자세한 이유는 계획 "바뀐 점"과 아래 "확인 방법"의 실제 LLM 측정에 있다.

## 다음 사람이 알아야 할 것

- 이 브랜치는 PR #441(#440) 머지 전에 만들었다가 머지 뒤 `origin/main`으로 rebase했다. `worker.py`는 충돌 없이 합쳐졌고, #440의 단일 승자 경로도 같은 `_finish()`를 지나 바로 하는 색인이 적용된다. `tests/test_l2_branch_db.py` 끝부분은 #440 테스트 뒤에 #442 테스트를 이어 붙여 충돌을 풀었다.
- **같은 바퀴에 모인 것만 한 번에 분석한다.** L1이 Ticket을 바퀴마다 1건씩 넘기면 분석은 여전히 Ticket 수만큼 돈다(아래 측정 S2: 5건 → 분석 5회, 변화 없음). 분석 전 대기(debounce)는 계획에서 뺐다. 필요하면 새 이슈로 올린다. `incidents.updated_at`은 연결·분석 저장·`held` 해제 때 모두 바뀌므로 그 기준으로 쓰면 안 된다.
- **분석 요약 없이 분류되는 경우가 늘었다.** 예전에는 같은 바퀴의 2번째 이후 Ticket이 다음 바퀴로 밀리는 사이 첫 Incident가 분석돼, 요약이 있는 후보와 비교됐다. 이제 같은 바퀴에 모인 Ticket은 요약 없는 후보(#440이 넣은 시각·목적지·공격 유형·탐지명만)와 비교된다. 실제 LLM 측정에서 같은 웹앱을 노린 다른 공격(출발지·기법이 다르고 벡터 유사도 0.775~0.848)이 4회 중 1회 합쳐졌다. 모델은 후보에 없는 "같은 출발지 IP"를 근거로 댔다. 요약 없는 후보와 비교할 때의 분류 근거는 새 이슈로 다룬다.
- **후보에 출발지 IP 목록을 그대로 넣지 않는다.** 넣어 봤더니 출발지만 바꾼 같은 공격이 "출발지가 다르고 공유 경로가 없다"며 갈라졌다(Q5 맞게 묶음 3/3 → 1/3). 프롬프트에 "출발지가 다르다는 것만으로 나누지 않는다"를 적어도 막지 못했다. 공유 경로(`paths`)는 출발지 엔티티(`role=src`)가 같을 때만 생기므로 출발지가 다른 Ticket 사이에는 생기지 않는다.
- `tests/test_l2_scenarios_llm.py`의 케이스(1a·1b·5·5b·5c·5d)는 Alert에 공격 유형(`finding_info.types`)이 없어 공격 유형을 쓰는 분류 규칙을 검증하지 못한다. 그런 규칙을 다시 만들면 공격 유형이 있는 케이스부터 만든다.
- 테스트 가짜 store에 `upsert`가 없으면(`FakeStore`, `SimpleNamespace()` 등) 이제 연결 뒤 바로 하는 색인이 `AttributeError`로 실패해 경고를 남기고 `failed_revision`을 쓴다. 같은 워커로 다음 Ticket을 분류하는 테스트를 새로 쓰면 `index_failed`가 날 수 있으니 가짜 store에 `upsert`를 넣는다.
- `index_one()`이 revision을 읽기 전에 실패하면(job `SELECT` 자체 실패 등) `failed_revision`이 남지 않아 다음 Ticket은 `index_failed`가 아니라 `index_pending`이 된다. 예전부터 같았다.
- Windows 로컬에서 `uv run pytest`를 돌리면 일부 테스트 파일이 cp949로 읽혀 수집 단계에서 `UnicodeDecodeError`가 난다. `PYTHONUTF8=1`을 주면 된다(CI와 무관).

## 확인 방법

- 새 테스트(`-m db`):
  - `test_one_l2_round_links_same_attack_burst_and_analyzes_once`: 구현 전 실패 → 구현 후 통과
  - `test_inline_index_failure_keeps_link_and_next_tickets_wait_without_failures`: 구현 전 실패 → 구현 후 통과
  - `test_ticket_linked_after_review_ready_sends_incident_back_to_analysis`: 구현 전후 모두 통과(D-028 회귀 확인)
- #443 머지 뒤 `origin/main`으로 rebase한 상태에서 `PYTHONUTF8=1`로: `uv run ruff format --check .`, `uv run ruff check .` 통과. `uv run pytest -m db` 960 통과. `uv run pytest`는 3624 통과·56 실패였는데, 실패는 모두 `tests/ingest/unit/test_config.py`·`test_main_warnings.py`이고 로컬 `config/local.toml`의 수집 설정 때문이다. `local.toml`이 없는 worktree에서는 이 브랜치와 `origin/main` 모두 두 파일 58건이 통과한다.
- 측정: 가짜 LLM·메모리 벡터 store·임시 DB로 실제 `[executor.l2]` 바퀴(`_round()`)를 돌려 같은 공격 Ticket 5건의 연결·분석 횟수를 셌다(측정 스크립트는 레포 밖에 둠). 왼쪽은 #441이 들어간 `origin/main`, 오른쪽은 이 브랜치다.

  | 지표 | S1 5건 동시 | S2 바퀴마다 1건 | S3 2+2+1건 |
  |---|---|---|---|
  | 5건 모두 연결까지 바퀴 수 | 5 → 1 | 5 → 5 | 5 → 3 |
  | 1바퀴 뒤 연결 수 | 1 → 5 | 1 → 1 | 1 → 2 |
  | 분석(조사+보고) 횟수 | 5 → 1 | 5 → 5 | 5 → 3 |
  | 분석마다 Ticket 수 | 1,2,3,4,5 → 5 | 그대로 | 1,2,3,4,5 → 2,4,5 |
  | 분류 LLM 호출 | 4 → 4 | 4 → 4 | 4 → 4 |
  | `index_pending` 대기 | 10 → 0 | 0 → 0 | 6 → 0 |
  | 바퀴 처리 시간 합(ms, 1회 측정이라 참고용) | 1505 → 596 | 1078 → 1215 | 1483 → 894 |

  색인 쓰기는 9 → 10으로 보이지만, 구현 전에는 마지막 Ticket의 연결 색인이 측정을 멈춘 뒤의 다음 바퀴로 밀려 세지지 않은 것이다. Ticket마다 색인 쓰기는 escalation 때 1회, 연결 때 1회로 전후가 같다.
- 실제 LLM 측정: 분류는 실제 모델(`config/local.toml`의 `[llm]`)과 실제 BGE-M3 임베딩으로, 분석은 사람이 쓴 요약을 남기는 가짜로 돌렸다(측정 스크립트는 레포 밖). 같은 바퀴에 Ticket이 모두 있는 경우다. 왼쪽은 `origin/main`(후보 요약 있음), 오른쪽은 이 브랜치(후보 요약 없음)이고 시나리오마다 3회다.

  | 시나리오 | 맞게 묶음 | 분석 횟수(3회 합) | 분류 호출 |
  |---|---|---|---|
  | Q1 같은 공격 5건 | 3/3 → 3/3 | 15 → 3 | 12 → 12 |
  | Q2 서로 다른 공격 3+2건(벡터 하한 아래) | 3/3 → 3/3 | 15 → 6 | 9 → 9 |
  | Q4 같은 웹앱의 다른 공격 3+2건(벡터 하한 위) | 3/3 → 3/3, 별도 1회 실행에서 0/1(잘못 합침) | 15 → 6 | 12 → 12 |
  | Q5 같은 공격 5건, 출발지 IP만 다름 | 3/3 → 3/3 | 15 → 3 | 12 → 12 |

  되돌린 `source_ips` 버전은 Q4 2/3, Q5 1/3이었고, 규칙 D-100를 더한 버전은 Q5 2/3이었다. `tests/test_l2_scenarios_llm.py`(3회)는 `source_ips`가 들어간 버전에서 17/18이 `llm_expected`와 맞았다(5d 1회 다름).
