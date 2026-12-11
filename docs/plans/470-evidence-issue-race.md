---
issue: 470
date: 2026-12-11
owner: Pandyo
supersedes: []
---

# 같은 SIEM 문서를 동시에 발급하면 한쪽 근거가 빠지는 경합 고치기

## 목표

두 작업이 같은 SIEM 문서를 동시에 처음 발급해도 둘 다 같은 `evt_` ID를 받고, 어느 쪽도 그 근거를 버리지 않는다.

## 방법

- `issue()`의 `_save` 호출에서 `psycopg.errors.UniqueViolation`만 따로 잡는다. `_save`의 트랜잭션은 이때 이미 롤백됐고 연결은 autocommit이다.
- 잡으면 앞의 조회(`_existing or _attach or _existing`)를 같은 연결에서 한 번 더 해 앞선 쪽의 `evt_`를 쓴다.
- 다시 조회해도 없거나 조회가 실패하면 지금처럼 그 근거만 버린다. 다른 `psycopg.Error`의 처리는 바꾸지 않는다(D-085).
- 테스트는 타이밍에 기대지 않는다. 가짜 `fetch`가 돌아가기 전에 두 번째 연결에서 같은 문서를 먼저 발급한다.

## 바꿀 곳

- `src/soc/evidence/issue.py`: `issue()`의 `_save` 예외 처리
- `tests/test_evidence_issue_db.py`: 동시 발급 테스트, 다른 DB 오류는 버리는 테스트(`db` 마커)

## 다른 코드와 맞물리는 곳

없음. `issue()`의 시그니처와 반환 형식, 테이블, 계약, 설정은 바꾸지 않는다. 호출하는 L1·L2·L3 워커도 바꾸지 않는다.

## 범위 밖

- 수집과 발급이 동시에 저장해 `evt_`가 둘이 되는 틈(`docs/plans/423-event-normalize-restore.md` 5절에서 막지 않기로 함)
- 근거가 이미 빠진 채 저장된 판정·checkpoint의 보정

## 완료 기준

- [ ] 같은 문서를 동시에 발급하면 두 호출이 같은 `evt_` ID를 받고 `dropped`는 0이다
- [ ] 이때 `raw_records`·`normalize_status`·`events`는 각각 1행이다
- [ ] 위 두 가지를 확인하는, 타이밍에 기대지 않는 `db` 테스트가 있다
- [ ] 그 밖의 DB 오류는 그 근거만 버리고 나머지를 계속한다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, `uv run pytest -m "db or qdrant"` 통과

## 토론으로 정한 것

- 고치는 방식: `UniqueViolation`만 잡아 다시 조회한다. 모든 `psycopg.Error`에서 다시 조회하는 안은 연결·권한 오류의 원인이 흐려져, `ON CONFLICT`·문서별 잠금은 저장 경로까지 바뀌어 고르지 않았다.
- 수집과의 중복 틈은 #423 결정대로 범위 밖이다.
- 이슈의 "`_existing`(필요하면 `_attach`까지)"는 223행의 조회식 전체를 다시 부르는 것으로 정했다.
- 이슈의 L1 영향 설명 정정: 근거가 빠져 `evidence_ids`가 비고 판정이 `benign`·`malicious`이면 그대로 저장되지 않는다. `src/soc/l1/judge.py` `_apply`의 계약 검사에서 예외가 나 실패 1회로 세고 3회면 `held`다. 다른 근거가 남거나 `undetermined`이면 그 근거 없이 저장된다.
- 새 결정(D-xxx)은 없다.

## 바뀐 점
