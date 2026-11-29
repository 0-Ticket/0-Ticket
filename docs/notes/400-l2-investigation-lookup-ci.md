---
issue: 400
date: 2026-11-29
owner: Juhyeok0603
plan: 400-l2-investigation-lookup.md
supersedes: [400-l2-investigation-lookup.md]
---

# CI 통합 테스트의 가짜 L2 조회 기록을 보정했다

## 한 일

CI의 `db or qdrant` 검사에서 랩 순환과 파이프 통합 테스트 2건이 실패했다. 두 테스트가 공유하는 가짜 L2 조사 실행은 성공 결과만 돌려주고 Agent Log를 쓰지 않아, #400의 조회 검사가 의도대로 Artifact 저장을 막았다. 가짜 실행이 손으로 만든 0건 조회 샘플을 해당 run과 Incident의 Agent Log에 저장하도록 고쳤다. 두 통합 테스트는 성공한 `query_siem` 기록도 확인한다.

## 계획과 달라진 점

확정 계획의 파일 목록에는 `tests/test_lab_cycle_db.py`, `tests/test_pipeline_db.py`가 없었다. 이 두 기존 통합 테스트도 새 조회 전제를 사용하므로 가짜 실행만 보정했다. 제품 코드의 기록 누락 차단 규칙은 유지했다.

## 다음 사람이 알아야 할 것

- 두 테스트는 SIEM 판정 품질을 시험하지 않는다. 가짜 L2 실행이 정상 0건 조회를 했다는 최소 전제만 DB에 기록한다.
- 기존 기록의 기본 검사와 관련 DB 검사 외에 CI 전체 `db or qdrant` 실행에서는 두 실패가 있었다. 수정 후 로컬에서는 영향받은 DB 테스트 모듈 9건이 통과했다. 전체 CI 재실행 결과는 아직 확인하지 못했다.
- 11월 27일 서버의 반복 원인 집계와 변경 후 조회 성공률·`evt_` 비율은 여전히 사람 확인이 필요하다.

## 확인 방법

- `uv run pytest -m db tests/test_lab_cycle_db.py tests/test_pipeline_db.py -q`: 9건 통과(임시 로컬 PostgreSQL).
- `uv run ruff format --check .`, `uv run ruff check .`: 통과.
- `uv run pytest -q`: 2,858건 통과, 기본 선택에서 889건 제외.
