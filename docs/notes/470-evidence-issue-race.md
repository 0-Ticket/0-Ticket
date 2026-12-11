---
issue: 470
date: 2026-12-11
owner: Pandyo
plan: 470-evidence-issue-race.md
supersedes: []
---

# 같은 SIEM 문서를 동시에 발급해도 근거가 빠지지 않는다

## 한 일

두 작업이 같은 SIEM 문서를 동시에 처음 발급하면, 늦게 저장한 쪽이 `raw_records`의
`(siem_profile, siem_ref)` 유니크에 걸려 그 근거를 버렸다. 이제 `issue()`는 `_save`에서
`psycopg.errors.UniqueViolation`이 나면 같은 연결에서 앞의 조회(`_existing or _attach or _existing`)를
한 번 더 해 앞선 쪽의 `evt_`를 쓴다. 다시 조회해도 없거나 실패하면 지금처럼 그 근거만 버린다.
다른 `psycopg.Error`는 지금처럼 그 근거만 버린다(D-085).

## 계획과 달라진 점

- 앞의 조회식을 두 곳에서 부르므로 `_stored(conn, ref, now_ms)` 함수로 뺐다. 조회 순서와 뜻은 같다.
- 다시 조회할 때의 `ContractError`(붙일 수집 원본이 계약에서 떨어지는 경우)도 버리는 쪽으로 잡는다.
  첫 조회처럼 위반 경로만 경고로 남긴다. 첫 조회에서 이미 통과한 문서라 실제로는 거의 생기지 않는다.

## 다음 사람이 알아야 할 것

- `_save`의 트랜잭션은 `UniqueViolation` 때 이미 롤백됐고 연결은 autocommit이라, 같은 연결로 바로
  다시 조회할 수 있다. 연결을 트랜잭션 안에서 넘기면 이 가정이 깨진다.
- 수집과 발급이 동시에 저장해 `evt_`가 둘이 되는 틈은 범위 밖이다(#423 계획 5절).
- 근거가 이미 빠진 채 저장된 판정·checkpoint는 보정하지 않았다.
- 다른 DB 오류 테스트는 그 오류에서 버리는지만 본다. "`UniqueViolation`에서만 다시 조회한다"는 것
  자체를 가르지는 않는다.

## 확인 방법

- 고치기 전: `uv run pytest -m db tests/test_evidence_issue_db.py -k "two_issuers or another_database_error"`
  → 1 실패(`test_two_issuers_of_the_same_document_get_the_same_event`, 늦은 쪽 `dropped=1`), 1 통과
- 고친 뒤: 같은 명령 2 통과, `tests/test_evidence_issue_db.py` 전체 통과
- 전체(`config/local.toml` 없는 작업 트리 사본): `ruff format --check`·`ruff check` 통과,
  `uv run pytest` 3962 통과, `uv run pytest -m "db or qdrant"` 1075 통과(`QDRANT_URL` 설정)
- 동시 발급 테스트는 타이밍에 기대지 않는다. 가짜 `fetch` 안에서 두 번째 연결로 같은 문서를 먼저
  발급한 뒤 원문을 돌려준다.
- 다른 DB 오류 테스트는 `raw_records`에 한 문서만 막는 `CHECK ... NOT VALID` 제약을 걸어
  `CheckViolation`을 낸다. 그 문서만 버리고(`dropped=1`) 다른 문서는 발급된다.
