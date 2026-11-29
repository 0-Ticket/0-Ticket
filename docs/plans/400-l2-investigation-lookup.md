---
issue: 400
date: 2026-11-29
owner: Juhyeok0603
supersedes: []
---

# L2 조사에서 SIEM 로그를 확인한 뒤 보고한다

## 목표

L2 조사가 SIEM 이벤트 로그를 한 번도 성공적으로 조회하지 않은 채 보고서와 Artifact를 만드는 일을 막는다. 정상 조회에서 결과가 0건이어도 그 사실과 조회 범위를 보고 단계가 알 수 있게 한다. 조회 결과가 비었다는 이유만으로 위협이 없다고 판정하지 않는다.

## 방법

1. 개발 전에 11월 27일 서버의 Agent Log를 `run_id`·Incident·`attempt`·조사/보고 실패별로 집계한다. Ticket 추가, 사람 반려, `held` 복귀에 따른 재분석을 구분해 225회 반복의 원인을 건수로 기록한다. 반복을 만드는 동작의 수정 여부는 별도 이슈에서 정한다. 실제 로그 본문·주소·계정·비밀은 기록하지 않는다.
2. `l2_investigate.md`에 최종 조사 결과를 내기 전에 조회 구간 안에서 `query_siem(target="evidence")`을 최소 한 번 실행하도록 쓴다. 그래프 밖 주변 기록을 무조건 조회시키지는 않는다. 필요한 소스는 `event.module`로 좁히되, 조회 조건과 범위에 맞는 결과가 0건이라는 사실을 전체 활동 부재로 해석하지 않게 한다. `base.md`는 고치지 않는다. 공통의 “필요한 만큼”은 조사 작업에서 이 최소 조회를 포함하는 뜻으로 적용한다.
3. 조사 `AgentResult.ok` 뒤, 발급·보고 전에 워커가 그 `run_id`의 `agent_logs` 도구 줄을 읽는다. `name = query_siem`, `outcome = ok`, 입력·출력의 `target = evidence`, 출력이 정상 조회 객체(`total`, `total_relation`, `hits`, `omitted`)인 호출만 성공으로 센다. `TOOL_ERROR`, 다른 도구, 다른 대상, 기록 누락·손상은 통과시키지 않는다. 정상 조회 0건은 성공이다. 성공한 호출이 하나도 없으면 `save_failure`에 `missing_siem_query`를 기록하고 Artifact를 만들지 않는다. 기존 연속 실패 3회 → `held` → 1시간 뒤 복귀(D-028)를 그대로 쓴다. Agent Log 조회 자체가 실패해도 Artifact를 저장하지 않는다.
4. 워커가 성공한 조회의 `agl_` ID, 검증된 조회 인자(범위·필터), `total`·`total_relation`·표시된 히트 수·`omitted`를 짧은 `data.lookup` 목록으로 보고 태스크에 넘긴다. 같은 run의 조회 오류 건수도 값만 넘긴다. 조회가 0건인지, 문서는 있으나 결과 한도로 모델에게 보이지 않았는지는 `total`과 `total_relation`으로 구분한다. 조회 인자와 도구 출력은 밖에서 온 데이터로 취급하고 기존 `screen_input`을 거친다. 보고 태스크의 허용 근거 ID에 해당 `agl_` ID를 더해 조회 결과를 인용할 수 있게 한다(D-058). `l2_report.md`는 `data.lookup`의 범위 안에서만 0건을 서술하고, 0건만으로 `not_threat`을 고르지 않게 한다. 원문 근거 발급과 `siem_refs` 검사는 D-085대로 유지한다.
5. 실제 모델·서버 확인은 사람이 한다. 변경 전 기준 0회 도구 호출 220/225(97.8%), Artifact의 `evt_` 6/56(10.7%)과 비교하되, 전체 도구 호출·성공한 `evidence` 조회·조회 결과 건수·발급된 `evt_`를 따로 센다. 같은 기준의 기간과 Incident 범위를 적고 건수만 `docs/notes/`에 남긴다. 조회 성공 뒤에도 `evt_` 비율이 오르지 않으면 무관한 조회·`siem_refs` 선택·근거 발급 실패를 Agent Log와 발급 건수로 구분한다.

## 바꿀 곳

- `src/soc/l2/prompts/l2_investigate.md`: 최종 답 전 `evidence` 조회 의무, 0건의 의미, 조회 실패 시 결론 금지
- `src/soc/l2/prompts/l2_report.md`: `data.lookup` 해석과 0건만으로 자동 기각하지 않는 규칙
- `src/soc/l2/analyze/worker.py`: 조사 run의 Agent Log 검사, 실패 저장, 보고용 조회 요약
- `src/soc/l2/analyze/tasks.py`: 보고 입력 `lookup`과 인용 가능한 조회 `agl_` ID
- `tests/fixtures/l2/`: 손으로 만든 정상 0건·조회 오류·결과가 잘린 조회 샘플
- `tests/test_l2_analyze.py`, `tests/test_l2_branch_db.py`, `tests/test_l2_report_evidence_db.py`, `tests/test_agent_prompts.py`: 조회 판정, 실패·재시도, 보고 입력·인용, 프롬프트 회귀. 가짜 실행이 Agent Log를 쓰지 않는 기존 DB 테스트도 새 전제에 맞춘다. 테스트 편의를 위해 기록 누락을 통과시키지 않는다.
- `docs/notes/400-l2-investigation-lookup.md`: 개발 기록과 사람이 확인한 집계·한계

## 다른 코드와 맞물리는 곳

- 보고 태스크의 `data.lookup`이 늘고 조회 `agl_` ID가 허용 근거에 들어간다. `incident_findings`·`incident_analysis`·Artifact 계약과 화면용 응답, 설정 키, DB 테이블은 바꾸지 않는다.
- 조사 실패가 한 라운드를 차지하고 3회 연속이면 `held`가 되는 기존 규칙(D-028)이 SIEM 조회 실패·미조회에도 적용된다. SIEM 장애가 지속되면 쿨다운마다 재시도한다. 배포 전 서버의 `evidence` 대상 조회가 실제로 성공하는지 사람이 확인한다.
- `l2_investigate`와 `l2_report`의 `prompt_version` 해시는 바뀐다. `base.md`는 그대로라 L1·L3 프롬프트는 바뀌지 않는다.
- `l2_report`의 전체 도구 호출 23회는 이벤트 로그 조회 23회를 뜻하지 않는다. 현재 보고 태스크에는 `query_siem`이 없고 ATT&CK 확인 도구만 있다(D-086). 따라서 전후 측정은 도구 이름과 결과를 구분한다.

## 범위 밖

- `base.md` 수정, L1의 SIEM 조회 대상 선택, Ticket→Incident 분류, 225회 반복 동작 수정
- `max_turns`·`reasoning_effort`·조회 예산·분석 입력 상한·Incident당 Ticket 상한 변경
- 새 도구·설정·DB 열·공통 출력 계약. 조회 0건 설명은 모델의 자기 신고 필드가 아니라 Agent Log에서 만든 보고 입력으로 전달한다.

## 완료 기준

- [ ] `l2_investigate.md`가 `evidence` 조회 전 결론을 금지하고, `base.md`를 바꾸지 않아도 최소 조회 의무가 분명하다.
- [ ] 성공한 `query_siem(target="evidence")`이 없는 조사는 Artifact 없이 분석 실패로 저장된다. 도구 오류·다른 대상·기록 누락도 실패하고, 정상 조회 0건은 통과한다.
- [ ] 보고 입력이 성공한 조회의 범위·결과 건수·`agl_` ID를 받으며 0건과 잘림을 구분한다. 보고서가 0건만으로 `not_threat`을 고르지 않도록 지시한다.
- [ ] `tests/fixtures/l2/`의 손 샘플로 실패·0건·히트 있음·잘림·보고 재시도와 기존 근거 발급을 확인한다. 기존 테스트를 지우거나 건너뛰지 않는다.
- [ ] 225회 반복의 원인을 실행별 집계로 확인해 개발 기록에 건수만 남기고, 반복 동작은 이 브랜치에서 고치지 않는다.
- [ ] 사람이 같은 기준으로 서버 전후를 측정해 전체 조사 중 성공한 `evidence` 조회 비율과 Artifact의 `evt_` 비율을 기록한다. 기존 기준 220/225 무도구 실행 비율은 낮아지고, 6/56 `evt_` 비율은 올라간다. 그렇지 않으면 원인을 확인하고 완료로 표시하지 않는다.
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest` 통과. `docs/plans/`에 이 계획, `docs/notes/`에 개발 기록이 있다.

## 토론으로 정한 것

- **공통 지침 대신 조사 작업 프롬프트만 고친다.** `base.md`는 L1·L2·L3가 함께 쓰므로 원칙 7에 따라 범위를 좁혔다. 이슈의 `base.md:3` 수정안과 다르지만 조사에 필요한 최소 조회를 4층 지시로 명시한다.
- **이 이슈에서 코드 가드를 만든다.** 단순 도구 호출 횟수는 ATT&CK 조회 같은 무관한 호출도 포함하므로, 성공한 `query_siem(target="evidence")`의 Agent Log 줄을 검사한다. 조회 실패를 통과시키지 않고 기존 D-028 실패·보류 흐름을 쓴다.
- **0건 상태는 코드가 보고에 전달한다.** 조사 모델 출력 계약에 필드를 더하자는 안을 검토했으나, 사람이 최종적으로 Agent Log에서 파생한 `data.lookup`을 골랐다. 모델의 자기 신고를 근거로 삼지 않고 계약·생성 코드를 바꾸지 않는다.
- **225회 반복 원인은 집계하고 수정은 분리한다.** 보고 실패 뒤 재조사, Ticket 추가 뒤 재분석, `held` 복귀가 기존 코드의 가능한 경로지만 실제 원인은 집계 전까지 단정하지 않는다.
- **이슈 본문의 두 전제를 바로잡는다.** `l2_investigate.md:11`은 이미 조건부 문장이 아니고, `l2_report`는 `query_siem`을 쓸 수 없다. 두 줄을 모두 무조건 조회로 바꾸거나 보고의 전체 도구 호출을 로그 조회 건수로 취급하지 않는다.
- 새 라이브러리나 팀 공통 도구·계약 결정을 하지 않았으므로 `docs/decisions.md`에는 추가할 행이 없다.

## 바뀐 점
