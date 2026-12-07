---
issue: 442
date: 2026-12-07
owner: uptime-zero
supersedes: []
---

# L2 파이프라인 순서 개선 (연결 Ticket 즉시 색인)

## 목표

L2 분류 워커가 Ticket을 `linked`로 저장한 직후 그 Ticket을 바로 색인해, 같은 바퀴에서 기다리던 나머지 `escalated` Ticket이 `index_pending`으로 밀리지 않고 이어서 분류되게 한다. 같은 바퀴에 모인 같은 공격의 Ticket은 하나의 Incident로 묶인 뒤 `l2_analyze`가 한 번만 분석한다.

## 방법

1. `src/soc/l2/branch/worker.py` `_finish()`에서 `save_branch()`가 성공(`saved.saved`)하면, 같은 DB 연결과 `service`로 `index_one(conn, ticket_id, service)`를 바로 실행한다.
   - 분류 워커 연결은 autocommit이고 `save_branch()`는 자기 트랜잭션을 커밋한 뒤 돌아오므로, Qdrant 쓰기는 DB 트랜잭션 밖에서 일어난다(D-013).
   - `index_one()`은 advisory lock으로 직렬화되고, 실패하면 `failed_revision`을 남기고 예외를 다시 던진다. `_finish()`는 `except Exception`으로 잡아 `_LOGGER.warning`으로 남기고 정상 종료한다. 로그에는 예외 클래스 이름과 ticket_id만 남기고 예외 메시지는 넣지 않는다.
   - 다음 Ticket은 `index_ready()`에서 `IndexWriteFailed`를 받아 #435의 `index_failed` 대기로 간다(`failures` 증가 없음, D-027). 실패한 색인 job은 기존 `L2IndexWorker`가 다시 시도한다.
   - 다음 바퀴의 `L2IndexWorker`는 `revision <= indexed_revision`이면 건너뛰므로 같은 Ticket을 두 번 색인하지 않는다.
2. executor 순서(`l2_ticket_index` → `l2_branch` → `l2_analyze` → `case_index`), `poll_limit`, 분석 폴링은 바꾸지 않는다. `poll_limit`(10)이 `max_incident_tickets`(10)과 같아 Incident 하나에 들어갈 Ticket은 한 바퀴에 모두 가져온다.
3. 테스트는 `tests/fixtures/l2/`에 손으로 만든 샘플로 먼저 쓴다.

## 바꿀 곳

- `src/soc/l2/branch/worker.py`: `_finish()`에서 저장 성공 직후 `index_one` 호출과 예외 격리
- `tests/fixtures/l2/`: 같은 공격의 `escalated` Ticket 5건 샘플, 2~5번을 같은 Incident로 연결하는 분류 결과 샘플
- `tests/test_l2_branch_db.py` 또는 `tests/test_lab_cycle_db.py`: 아래 DB 테스트
  - (a) 실제 `[executor.l2]` 워커 순서로 executor `_round()`를 1회 돌리면 5건이 모두 `linked`가 되고 하나의 Incident로 묶이며, 분석 에이전트 호출이 1회만 일어난다(호출 횟수를 세는 가짜 객체 사용).
  - (b) 바로 하는 색인이 `StoreError`로 실패하면 첫 Ticket은 `linked`를 유지하고 `failed_revision`이 남는다. 다음 Ticket은 `index_failed` 대기로 가고 `failures`는 늘지 않는다. Qdrant가 복구되면 다음 Ticket이 정상 분류된다.
  - (c) `awaiting_review` Incident에 새 Ticket이 붙으면 `analyzing`으로 돌아간다(D-028).

## 다른 코드와 맞물리는 곳

없음. `index_one()`, `save_branch()`, executor, 설정 키, 테이블은 바꾸지 않고 기존 함수를 부르기만 한다.

## 범위 밖

- 분류와 분석을 별도 스레드로 분리
- L2 분석 저장 단계 예외 처리·조사 결과 보존
- Incident당 Ticket 상한(`max_incident_tickets = 10`) 변경
- executor에서 분류를 비울 때까지 다시 돌리는 루프, `l2_analyze`가 분류 대기 Ticket을 보고 분석을 미루는 방식
- 분석 전 안정화 대기(debounce)와 그 설정 키

## 완료 기준

- [ ] 같은 공격의 `escalated` Ticket 5건이 동시에 대기 중일 때 L2 한 바퀴(`_round()` 1회)로 5건 모두 `linked`가 되고, 묶인 Incident의 분석은 1회만 실행된다.
- [ ] 바로 하는 색인은 `save_branch()` 트랜잭션 밖에서 실행되고(D-013), 실패해도 이미 `linked`된 Ticket은 그대로이며 다음 Ticket은 `index_failed` 대기로 가고 `failures`는 늘지 않는다.
- [ ] 분석 완료(`awaiting_review`) 뒤 새 Ticket이 붙으면 기존 D-028대로 `analyzing`으로 돌아간다.
- [ ] `tests/fixtures/`의 손 샘플로 위 시나리오를 확인하는 DB 테스트가 있다.
- [ ] 실제 L1→L2 간격에서 같은 공격 Ticket이 몇 바퀴에 나뉘어 연결되고 분석이 몇 번 도는지 `docs/notes/442-l2-pipeline-order.md`에 측정해 남긴다.
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, 관련 `-m db` 테스트가 통과한다.

## 토론으로 정한 것

- 분류 소진 방식은 바로 하는 색인만 한다(A1). 이것만으로 한 바퀴에 가져온 Ticket이 이어서 분류된다. executor에 다시 돌리는 루프를 넣으면 L1도 같이 쓰는 공용 코드가 바뀌고, 분석 쪽에서 미루면 계속 들어오는 부하에서 분석이 멈출 수 있어 하지 않는다.
- 분석 전 대기 시간은 두지 않는다(B1). `incidents.updated_at`은 Ticket 연결·분석 저장·`held` 해제 때 모두 바뀌어 "마지막 Ticket이 붙은 뒤 N초"로 쓸 수 없고(D-028의 근거와 같다), 다른 기준을 두려면 새 결정과 설정 키가 필요하다. L1이 Ticket을 몇 초 간격으로 넘기므로 이 이슈만으로 H-05가 모두 해결되지는 않는다. 측정을 개발 기록에 남기고 필요하면 새 이슈로 올린다.
- 완료 기준은 동작만으로 쓴다. 이슈의 "가설서 T-203"과 H-번호는 레포 문서에 출처가 없어 근거로 적지 않는다.
- 테스트는 워커 `handle()`을 따로 부르지 않고 executor `_round()`로 실제 순서를 돌린다.

## 바뀐 점

- 2026-12-07 · 분석 전 후보에도 출발지 IP를 넣는다. 실제 LLM 측정에서 #442 이후 같은 바퀴의 Ticket이 요약 없는 후보와 비교되면서, 출발지 IP가 없는 후보 정보를 보고 모델이 "같은 출발지"라고 추측해 다른 공격(같은 웹앱, 다른 출발지·기법)을 합친 경우가 나왔다. 그래서 범위를 넓힌다.
  - 바꿀 곳: `src/soc/l2/branch/candidates.py` `summarize_alerts()`에 `source_ips`를 추가한다. Alert entities(최신 순) 다음 Incident entities에서 `type == "ip"`·`role == "src"` 값을 모으고, `ipaddress.ip_address()`로 검사해 유효한 값만 표준 표기(`str(...)`)로 남긴다. 중복을 빼고 최대 5개(`_LIST_CAP`)이며, 없으면 키를 넣지 않는다. `normalize_entity_value("ip")`는 형식이 틀린 값을 버리지 않으므로 쓰지 않는다.
  - 바꿀 곳: `VectorCandidate`(`candidates.py`), `Candidate`·`_candidate_data()`(`decide.py`), `worker.py`의 `Candidate` 생성에 필드를 넘긴다. `_snapshot`에는 넣지 않는다.
  - 바꿀 곳: `src/soc/l2/prompts/l2_classify.md` 필드 목록에 `source_ips` 설명만 추가한다. 같으면 연결 근거가 될 수 있고, 다르다는 것만으로 나누지 않는다. 판단 규칙은 바꾸지 않는다.
  - 다른 코드와 맞물리는 곳: 분류 LLM 입력의 후보 형식(#440)에 `source_ips`를 추가하고, 분류 프롬프트 필드 설명을 추가한다.
  - 테스트: `tests/fixtures/l2/candidate_context.json`에 출발지 IP를 추가한다. `summarize_alerts` 결과를 통째로 비교하는 기존 테스트의 기대값을 갱신한다. 형식이 틀린 값 제외, IPv6 표기 통일, Incident entities에만 있는 출발지(Hunt 기반 Incident), `_candidate_data`의 키 생략, 첫 호출 크기 한도(`source_ips` 5개 포함)를 확인한다.
  - 완료 기준 추가: 위 테스트가 있다. 실제 LLM으로 Q4(비슷하지만 다른 공격)와 Q1(같은 공격 5건)을 3회씩 돌려 잘못 합침 0건, 같은 공격 분리 0건인 결과와 모델 이유에 없는 사실이 나오지 않았는지를 `docs/notes/`에 남긴다(측정 스크립트는 레포 밖).
  - 프롬프트에서 출발지와 공격 유형이 모두 다르면 연결을 제한하는 규칙(B)은 넣지 않았다. 원인은 정보 누락이었고, 단계별로 IP·기법을 바꾸는 공격을 나눌 수 있으며 판단 정책 변경이라 새 결정이 필요하다. 이 변경 뒤에도 잘못 합치면 새 안건으로 올린다.
- 2026-12-07 · 출발지 IP를 넣은 뒤 실제 LLM으로 Q4를 3회 돌린 결과 1회는 여전히 다른 공격을 합쳤다. 모델은 출발지와 기법이 다른 것을 알면서도 같은 호스트·경로를 근거로 연결했다(confidence 0.58). 판단 기준 문제라서 분류 규칙(D-099)을 추가한다.
  - 바꿀 곳: `src/soc/l2/prompts/l2_classify.md`에 규칙을 추가한다. 새 Ticket과 후보 양쪽에 출발지 IP와 `attack_types`가 있고 둘 다 겹치지 않으면, 공유 경로(`paths`)처럼 같은 활동이라는 다른 근거가 있을 때만 연결한다. 같은 대상 호스트·URL 경로만으로는 연결하지 않는다. 한쪽에 값이 없으면 이 규칙을 쓰지 않는다.
  - 완료 기준 바꿈: 실제 LLM으로 Q4·Q1을 3회씩 돌려 잘못 합침 0건, 같은 공격 분리 0건이어야 한다. 기존 `tests/test_l2_scenarios_llm.py`(케이스 1a·1b·5·5b·5c·5d)를 규칙 추가 전후로 3회씩 돌려 `llm_expected`와 맞는 횟수가 줄지 않는지(같은 공격 과도 분리 없음) 확인하고 `docs/notes/`에 남긴다. 이 테스트는 docstring에 AI 도구가 실행하지 않는다고 적혀 있지만, 사용자가 이번 확인을 위해 실행을 요청했다.
- 2026-12-07 · 출발지 IP 추가와 분류 규칙(D-099)을 되돌린다. 실제 LLM으로 Q5(같은 SQLi 공격, 출발지 IP만 5개로 다름)를 3회씩 돌린 결과, 맞게 묶은 횟수가 origin/main 3/3, 연결 직후 색인만 한 버전(`545a6f3`) 3/3, `source_ips` 추가 1/3, 규칙 B 추가 2/3이었다. 모델은 다른 출발지 IP 목록을 보면 "출발지가 다르고 공유 경로가 없다"며 나눴다. Q4(비슷한 다른 공격)의 잘못 합침도 `source_ips`로 줄지 않았다(3회 중 1회).
  - 코드와 테스트는 `545a6f3` 상태(연결 직후 색인만)로 돌아간다. D-099는 폐기한다.
  - 완료 기준 바꿈: Q4·Q1 "잘못 합침 0건" 기준을 빼고, 실제 LLM 측정 결과(Q1·Q4·Q5)를 `docs/notes/`에 기록하는 것으로 한다.
  - 남는 위험: 같은 대상을 노린 다른 공격이 분석 요약 없이 비교될 때 합쳐질 수 있다(연결 직후 색인만 한 코드에서 Q4 4회 중 1회 관찰). 요약 없는 후보와 비교할 때의 분류 근거는 새 이슈로 다룬다.
