---
issue: 433
date: 2026-12-05
owner: uptime-zero
plan: 433-l2-branch-stability.md
supersedes: []
---

# L2 분류 핵심 버그 수정 (101건 KeyError, 색인 대기 상태 손상, 다주기 진행 유지)

## 한 일

- 연결 Ticket이 101건을 넘을 때 `find_candidates()`가 죽던 원인을 고쳤다. 페이지별 dict가 `hits` 튜플 변수를 덮어써서 두 번째 페이지부터 실패했다. 변수 이름을 `by_ticket_id`로 바꿨다.
- `index_ready()`를 연결 Ticket(`tickets.status = 'linked'`) 기준으로 좁혔다. 대기·실패 수는 한 SQL 문에서 세고, 마지막으로 `store.count({"linked": True})`가 연결 Ticket 수와 같은지 본다.
- 색인 대기 기록을 두 곳에서 고쳤다. 시작 시 대기는 `details.l2_branch`를 병합해 `coverage`·`reason`만 바꾼다(진행·스냅샷·실패 횟수 유지). 마무리 중 대기는 진행을 비우고 다음 주기에 처음부터 다시 분류한다.
- 진행 유지 비교를 `_same_candidates()` 하나로 모았다. 후보의 `incident_id`·`ticket_id`·`score`만 비교하고 `updated_at`은 무시한다. `handle()`과 `_finish()`가 같이 쓴다. 저장 형식은 그대로다.
- `VectorStore.count()`에 생략 가능한 필터를 더했다. 필터 조립은 `search`와 같은 `build_filter()`를 쓴다.

## 계획과 달라진 점

- `VectorStore.count`의 인자 이름은 `filter`가 아니라 `filters`로 했다. `search`와 같은 이름이고, `filter`는 내장 이름과 겹친다.
- Qdrant `count` 테스트는 `tests/test_l2_branch_db.py`가 아니라 `tests/test_store_qdrant.py`에 두었다. 저장소 계층의 일반 동작이라서다.
- 종료된 Incident는 `dismissed`로 테스트했다. `incidents.status` CHECK에 `closed`가 없다. `confirmed`도 종료 상태지만 `dismissed`가 비연결 실패 흐름과 같은 종료 값이라 골랐다.
- 시작 시 대기 기록은 `_record`(전체 덮어쓰기)가 아니라 `_mark_index_pending()`(병합)으로 했다. 마무리 대기는 `state` 전체를 기록하므로 기존 방식을 유지했다.

## 다음 사람이 알아야 할 것

- 실패 검사(`failed_revision = revision`)도 연결 Ticket만 본다. 비연결 Ticket의 쓰기 실패는 분류 준비를 막지 않는다. 이슈 본문에는 없던 항목이고 계획의 "토론으로 정한 것"에 있다.
- 탈락한 후보는 이후 분석 완료로 제목·요약이 바뀌어도 다시 평가하지 않는다. 같은 사건이 둘로 나뉠 수 있다. 계획에서 받아들인 위험이다. 승자는 최종 비교에서 최신 정보로 다시 비교된다.
- `worker()` 테스트 헬퍼의 `FakeStore.count`는 이제 `filters`를 받는다. 필터가 있으면 DB의 연결 Ticket 수를 돌려준다. 기존 테스트의 동작은 그대로다.
- `tickets` 테이블 CHECK에 따라 `origin = 'auto'`인 Ticket은 Alert가 정확히 한 건이어야 한다. 손샘플 `tests/fixtures/l2/similar_linked.json`에 Alert 템플릿을 넣은 이유다. Alert의 `raw_id`는 `branch.json`의 raw 기록을 가리킨다.
- 비연결 Ticket의 대기·실패·point 없음은 준비 검사에서 무시한다. 이 조건은 "Ticket이 `linked`가 되는 곳은 `branch/store.py`뿐이다"라는 전제에 기댄다. 그 전제가 깨지면 이 조건도 다시 봐야 한다.
- Qdrant `count({"linked": True})`는 payload 색인이 없어 전체 스캔이다. 계획에서 받아들인 비용이다.
- Windows에서 `uv run pytest`를 전체로 돌릴 때는 `PYTHONUTF8=1`이 필요하다. 기본 cp949로 읽어 일부 테스트 모듈 수집이 실패한다. 이 변경과 무관한 환경 문제다.

## 확인 방법

- 개발 중 처음 실패 확인(옛 코드): `test_hundred_and_one_similar_linked_tickets_do_not_break_candidates`는 `KeyError: slice(100, 200, None)`(두 번째 페이지에서 dict 슬라이스)로 실패했다. `test_index_pending_at_finish_waits_for_next_cycle_then_links`는 진행이 비워지지 않아, `test_index_pending_at_start_keeps_progress_and_failures`는 진행과 실패 횟수가 덮여서, `test_index_ready_counts_only_linked_tickets`와 `test_reindex_passes_once_linked_tickets_are_indexed`는 비연결 Ticket 대기가 준비 검사를 막아서 실패했다. `test_updated_at_change_resumes_twelve_candidate_pool`은 `updated_at`만 바뀌었는데 처음부터 3번을 다시 불러(3 == 1) 실패했다. `test_updated_at_change_during_model_run_does_not_restart_finish`는 `candidates_changed`로 escalated에 남아 실패했다. Qdrant `count({"linked": True})` 테스트는 옛 시그니처에서 TypeError로 실패했다.
- 회귀 확인용(옛 코드에서도 통과): 연결 후보 종료·상한 도달 뒤 처음부터 다시 검토하는 `test_candidate_closed_or_full_restarts_twelve_candidate_review[dismissed|full]`와 `test_candidate_closed_during_model_run_restarts_finish`. 이들은 바뀌지 않아야 할 동작을 고정한다.
- 개발 중 테스트 작성 오류(계획과 무관): 손샘플의 `origin = auto` Ticket에 Alert가 없어 CHECK에 걸렸고, 종료 상태로 `closed`를 써서 `incidents_status_check`에 걸렸다. 둘 다 테스트 입력을 고쳤다.
- 최종 `uv run ruff format --check .`, `uv run ruff check .` 통과.
- 최종 `db`·`qdrant` 테스트: `tests/test_l2_branch_db.py`, `tests/test_l2_branch_batches.py`, `tests/test_l2_branch.py`, `tests/test_store_qdrant.py` 91건 통과. `tests/test_l2_scenarios_db.py` 38건 통과.
- 전체 `uv run pytest`(기본): 3386건 통과, 1건 실패. 실패는 `tests/test_mcp_replay.py::test_script_is_never_executed`이고, 테스트 문자열 안의 Windows 경로가 Python 이스케이프로 잘못 해석되는 문제다. 이 변경과 무관하고(L2·Store 모듈을 쓰지 않는다) 고치지 않았다.
