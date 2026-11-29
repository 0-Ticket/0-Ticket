---
issue: 400
date: 2026-11-29
owner: Juhyeok0603
plan: 400-l2-investigation-lookup.md
supersedes: []
---

# L2 조사의 SIEM 조회를 확인한 뒤 보고한다

## 한 일

조사 작업 프롬프트에 `query_siem(target="evidence")` 성공 조회를 최소 한 번 요구했다. 워커는 조사 run의 Agent Log에서 정상 조회를 확인하고, 없으면 Artifact 발급 전 `missing_siem_query`로 실패 처리한다. 정상 0건은 통과하며 조회 범위·건수·`agl_` ID와 오류 건수는 보고 입력 `data.lookup`에 들어간다. 보고는 조회 조건 안에서만 0건을 설명하고 0건만으로 `not_threat`을 선택하지 않는다.

## 계획과 달라진 점

없음.

## 다음 사람이 알아야 할 것

- `agent_logs`의 출력 객체와 입력 범위를 검증한다. 결과 히트 원문은 보고 요약에 싣지 않는다. DB 조회가 실패하면 예외가 전파되어 Artifact를 저장하지 않는다.
- `query_siem`의 `limit`은 모델이 직접 지정하거나 도구 기본값으로 채운다. Agent Log 입력의 두 형태를 모두 허용한다. `total`은 SIEM 전체 일치 건수라 표시 히트와 `omitted`의 합보다 클 수 있다.
- Claude Code가 프롬프트·해당 테스트를 작성하고 Codex가 기존 근거 ID와 충돌하는 문장을 고쳤다. Claude Code의 백엔드 검토에서 발견한 `limit` 인자 누락을 Codex가 수정했다.
- 11월 27일 서버의 225회 실행 원인 집계와 변경 후 동일 범위의 성공 조회·`evt_` 비율은 서버 접근 또는 사람 측정이 필요하다. 완료 기준 확인 전까지 이 이슈를 완료로 표시하지 않는다.
- 조사·보고 프롬프트의 버전 해시가 바뀐다. 공통 `base.md`와 출력 계약은 그대로다.

## 확인 방법

- 손으로 만든 `tests/fixtures/l2/lookup.json`으로 정상 0건, 히트, 잘림, 도구 오류, 손상된 응답을 확인한다.
- `uv run pytest tests/test_agent_prompts.py tests/test_l2_analyze.py -q`: 91건 통과.
- 임시 로컬 PostgreSQL에서 `uv run pytest -m 'db and not qdrant' tests/test_l2_branch_db.py tests/test_l2_report_evidence_db.py -q`: 62건 통과, Qdrant 병행 테스트 2건 제외.
- 다른 Incident의 같은 run 기록은 통과시키지 않는 테스트와 실제 `query_siem` 결과를 보고 입력으로 전달하는 DB 테스트를 확인했다.
- `uv run ruff format --check .`: 547개 파일 형식 통과. `uv run ruff check .`: 통과.
- `uv run pytest`: 2,858건 통과, 선택 실행 대상 889건 제외. Qdrant 등 통합 테스트는 기본 명령의 선택 대상이 아니다.
- 서버 전후 비교 기준: 변경 전 조사 225회 중 무도구 220회, Artifact 56건 중 `evt_` 근거 6건. 변경 후 집계는 아직 없다.
