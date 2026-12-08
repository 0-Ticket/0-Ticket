---
issue: 456
date: 2026-12-08
owner: uptime-zero
supersedes: []
---

# L2 조사 조회 검증 및 프롬프트·도구 정합 (null 인자·사건 구간 검사, 단계 규칙·보고 도구 정리)

## 목표

모델이 쓰지 않는 `query_siem` 인자를 `null`로 채워 보낸 정상 조회가 L2 분석의 필수 조회로 인정되고, 사건 구간(`context.window`)과 겹치지 않는 조회는 인정·인용되지 않는다. L2 단계 프롬프트(`l2.md`)와 조사·보고 작업 프롬프트, `[tools.allowed].l2_report` 사이에 도구 사용 지시 충돌이 없다.

## 방법

1. **`summarize_lookup()` 인자 정리 (`src/soc/l2/analyze/worker.py`)**
   - 유효 키 집합은 `soc.tools.siem`의 정의(모든 대상의 필터 합집합 + `target`·`start_ms`·`end_ms`·`sort`·`limit`)에서 만든다. 손으로 다시 적지 않는다.
   - 집합 밖의 키가 하나라도 있으면 값이 `null`이어도 그 조회를 거부한다.
   - 값이 `None`인 인자는 뺀다(`cleaned`). 남은 인자만 기존대로 `evidence` 허용 필터·타입·`sort`·`limit` 규칙으로 검증한다. 도구도 `null` 필터를 "쓰지 않음"으로 처리한다(`siem.py` `_used_filters`).
   - 필수 조회로 인정하는 대상은 지금처럼 `evidence`뿐이다. `evidence` 인덱스가 `web_access`·`cloudtrail` 인덱스를 포함하고, 조사·보고 프롬프트와 #400 계획도 `evidence`만 말한다.
   - 보고 입력 `lookup[].query`에는 `cleaned`만 넣는다.
2. **사건 구간 겹침 검사 (`src/soc/l2/analyze/worker.py`)**
   - `summarize_lookup()`이 사건 구간 `window = {"from", "to"}`(`context.window`)를 받는다. `start_ms < window["to"]`이고 `end_ms > window["from"]`인 조회만 인정한다.
   - 포함이 아니라 겹침인 이유: `to`는 handle 시작 시각(now)이라 조사 중 모델이 잡은 `end_ms`가 `to`를 넘을 수 있다.
   - 겹치지 않는 조회는 `lookup`에서도 뺀다. 보고의 인용 허용 목록에 그 `call_id`가 들어가지 않는다.
   - 인정된 조회가 없으면 기존대로 `missing_siem_query`로 실패한다. 구간이 겹치는 정상 0건 조회는 #400대로 통과한다.
   - `lookup` 건수에 상한은 두지 않는다. 병렬 도구 호출이 꺼져 있고(`src/soc/agent/runner.py` `parallel_tool_calls=False`) `[agent.l2] max_turns = 12`라 조사 한 번의 도구 호출은 많아야 11번이다.
3. **프롬프트 분리 (`l2.md`, `l2_investigate.md`, `l2_report.md`)**
   - `src/soc/agent/prompts/l2.md`에는 L2 공통 원칙과, 분류·조사에 함께 쓰이는 두 줄(분류 작업 줄, 비슷한 사례 검색 줄)만 남긴다. `l2_classify.md`는 고치지 않는다.
   - `l2_investigate.md`로 옮김: 엔티티 중심 시간순 정리, 평판 조회(`lookup_indicator`) 해석, KEV·CVE 확인으로 영향을 판단하는 부분.
   - `l2_report.md`로 옮김: ATT&CK 기법↔근거 ID 연결, ATT&CK·CVE를 도구로 확인(기억하지 않기, `not_in_kev`·`no_data` 해석), 탐지 룰·대응은 제안으로만 쓰기.
   - 양쪽에: 영향 범위·원인은 확인된 근거까지만 쓰고 확인하지 못한 것은 그렇다고 쓴다.
   - 지움: 차단·성공 판정 줄. 조사·보고 프롬프트에 이미 같은 내용이 있다.
   - `l2_report.md` 첫 줄의 "도구는 부르지 않는다"를 "SIEM·원문 조회 도구는 없다. ATT&CK 기법과 CVE는 도구로 확인하고, 같은 기법 ID·CVE는 한 번만 확인한다"는 뜻으로 고친다.
   - `[tools.allowed].l2_report`(ATT&CK·CVE 도구 3개)와 D-086은 그대로 둔다.
4. **테스트 (샘플 → 테스트 → 코드)**
   - `tests/fixtures/l2/`에 샘플을 추가한다: `null` 선택 인자가 든 정상 조회, 알 수 없는 키가 `null`인 조회, 사건 구간 밖 조회, 구간에 걸친 조회.
   - `tests/test_l2_analyze.py`: `null` 인자 통과와 `query`에서 `None`이 빠지는 것, 알 수 없는 키 거부, 구간 겹침·미겹침, 겹치지 않는 조회가 `lookup`에서 빠지는 것.
   - `tests/test_l2_branch_db.py`·`tests/test_l2_report_evidence_db.py`: `null` 인자 조회로 보고까지 가는 것, 구간 밖 조회만 있으면 `missing_siem_query`. 기존 테스트의 조회 범위가 새 구간 검사에 걸리면 샘플 값을 맞춘다. 테스트를 지우거나 건너뛰지 않는다.
   - `tests/test_agent_prompts.py`: 옮긴 문구를 새 위치에서 검사하고, `l2_report.md`에 "도구는 부르지 않는다"가 없는지와 ATT&CK·CVE 확인 지시가 있는지 검사한다. 기존 검사는 지우지 않고 대상만 옮긴다.
   - `tests/test_l2_unanalyzed_candidate_llm.py`: `_without_null_arguments` 우회는 동작으로 판별해 켠다. `summarize_lookup()`이 `null` 인자 샘플을 거부하는 옛 코드일 때만 쓰고, 최신 코드에서는 실제 함수를 그대로 쓴다. `version` 판별(`index_one`)은 #453이 `_finish`를 바꾸면 틀어질 수 있어 우회 판단에 쓰지 않는다.

## 바꿀 곳

- `src/soc/l2/analyze/worker.py`: `summarize_lookup()` 인자 정리·구간 겹침 검사, `handle()`에서 `context.window` 전달
- `src/soc/agent/prompts/l2.md`: 조사·보고 전용 줄 제거
- `src/soc/l2/prompts/l2_investigate.md`: 조사 전용 줄 추가
- `src/soc/l2/prompts/l2_report.md`: 첫 줄 수정, 보고 전용 줄 추가
- `tests/fixtures/l2/`, `tests/test_l2_analyze.py`, `tests/test_l2_branch_db.py`, `tests/test_l2_report_evidence_db.py`, `tests/test_agent_prompts.py`, `tests/test_l2_unanalyzed_candidate_llm.py`

## 다른 코드와 맞물리는 곳

- `summarize_lookup()`의 인자에 사건 구간이 더해진다. 부르는 곳은 `L2AnalyzeWorker.handle()`과 `tests/test_l2_unanalyzed_candidate_llm.py`(monkeypatch로 감쌈)다.
- 보고 입력 `lookup` 항목의 모양(키)은 그대로다. `query`에서 `null` 인자가 빠지고, 구간 밖 조회가 빠진다. `lookup`은 저장되지 않고 보고 입력에만 쓰인다.
- `l2.md`가 바뀌어 `l2_classify`·`l2_investigate`·`l2_report`의 `prompt_version` 해시가 바뀐다. 해시는 Agent Log에 기록만 된다. 분류에 들어가는 분류 지시 내용은 그대로다.
- #453(PR #455)과 `tests/test_agent_prompts.py`를 함께 고친다. 머지 순서에 따라 rebase가 필요할 수 있다.

## 범위 밖

- `src/soc/l2/branch/`, `src/soc/l2/prompts/l2_classify.md` (#453과 충돌 방지). `l2.md`에 남는 분류 줄 정리도 여기서 하지 않는다
- `[tools.allowed]` 변경, D-086 변경
- 조사 결과 계약(`incident_findings`)에 기법 칸 추가
- 보고 입력 `lookup` 상한·`lookup_omitted`
- 도구 정의 글자 수를 입력 예산에 넣는 변경(`agent/llm.py`)
- 저장 단계 예외 기록·조사 결과 보존·누락 Ticket 처리, `log_error` 보고 재시도 제거(#287)
- `l2_investigate.md`·`l2_report.md`의 응답 코드·주요 경로 품질 문구 변경

## 알려진 위험

이 수정으로 운영에서 거의 돌지 않던 경로(보고 → 근거 발급 → 분석 요약 → 다음 분류)가 돌기 시작한다.

1. **같은 공격이 여러 Incident로 갈라질 수 있다.** #445 측정에서 요약 있는 후보와 비교하자 출발지만 다른 같은 공격이 10회 중 6회 갈라졌고, 후보에 없는 "같은 출발지 IP"를 근거로 든 이유도 있었다(`docs/notes/445-l2-unanalyzed-candidate.md`). 지금은 `null` 인자 버그로 요약이 없어 가려져 있다. 분류는 범위 밖이다. #453 머지 뒤 다시 확인한다.
2. **보고 단계의 실패 유형이 새로 보인다.** #445 우회 뒤 `evidence_id_error`가 나왔다. 연속 실패 3회 → `held`(D-028)도 그대로 적용된다.
3. **비용과 쓰기가 는다.** Incident마다 보고 실행, 근거 발급(`raw_records`·`events` 쓰기, 원문 가져오기), 보고 재시도가 돈다.
4. **단위를 잘못 쓴 조회(초 단위 등)는 이제 `missing_siem_query`로 실패한다.** 의도한 변화다. 계속되면 `held`로 간다. Agent Log의 조회 범위로 원인을 가리는 방법을 `docs/notes/`에 남긴다.

## 완료 기준

- [ ] `null` 선택 인자가 든 정상 `query_siem` 조회가 `summarize_lookup()`을 통과하고, 보고 입력 `lookup[].query`에는 `null` 인자가 빠져 있다. 알 수 없는 키는 값이 `null`이어도 거부된다.
- [ ] 사건 구간과 겹치지 않는 조회만 한 조사는 `missing_siem_query`로 실패하고, 겹치지 않는 조회는 `lookup`에 들어가지 않는다. 사건 구간과 겹치는 정상 0건 조회는 계속 통과한다.
- [ ] 필수 조회로 인정하는 대상은 `evidence`뿐이고, 조사·보고 프롬프트의 대상 문구와 맞다.
- [ ] `l2.md`, `l2_investigate.md`, `l2_report.md`와 `[tools.allowed].l2_report` 사이에 도구 사용 지시 충돌이 없다. `l2.md`에는 공통 원칙과 분류·비슷한 사례 줄만 남는다.
- [ ] `tests/test_l2_unanalyzed_candidate_llm.py`의 `null` 우회는 동작으로 판별해 옛 코드에서만 켜진다.
- [ ] `tests/fixtures/l2/`의 손 샘플로 `null` 인자, 알 수 없는 키, 구간 겹침·미겹침, `evidence` 대상을 확인하는 단위·DB 테스트가 있다.
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, 관련 `-m db` 테스트가 통과한다.
- [ ] (사람 확인) 실제 LLM으로 L2 분석을 1건 이상 돌려, `null` 인자 때문인 `missing_siem_query`가 사라졌는지와 `l2_report` 성공 수를 따로 센다.

## 토론으로 정한 것

- **필수 조회 대상은 `evidence`만.** 이슈는 `web_access`·`cloudtrail`까지 넓힐지 열어 두었다. `evidence` 인덱스가 두 대상의 인덱스를 포함하고 프롬프트·#400과 맞아 넓히지 않는다. 프롬프트 대상 문구도 고칠 것이 없다.
- **`l2.md`의 분류 줄과 비슷한 사례 줄은 남긴다.** 이슈는 공통 원칙만 남기자고 했지만, 두 줄은 분류에도 쓰이고 옮길 곳(`l2_classify.md`)이 범위 밖(#453)이다.
- **`l2_report`의 ATT&CK·CVE 도구는 유지하고(이슈의 안 B) 프롬프트 첫 줄을 고친다.** 조사 결과 계약에 기법 칸이 없어, 도구를 빼면 보고가 기법 ID를 확인할 방법이 없다. 저장 때 없는 ID는 버려지지만 실제로 있는 다른 기법 ID를 고른 오류는 막지 못한다. D-086은 원래 SIEM 조회·`get_raw`만 뺐고 ATT&CK·CVE는 의도적으로 남겼으므로 결정을 바꾸지 않는다. 이에 따라 ATT&CK·CVE 확인 줄은 보고 프롬프트로 가고, 조사에는 KEV·CVE로 영향을 판단하는 부분만 둔다.
- **겹치지 않는 조회는 `lookup`에서도 뺀다.** 이슈는 필수 조회 인정 기준만 적었다. 넣어 두면 보고가 사건과 무관한 구간의 0건을 인용할 수 있다.
- **`lookup` 상한은 두지 않는다.** 조사 한 번의 도구 호출은 많아야 11번이라 입력 예산 압박이 크지 않다. 보고 입력 형식을 넓히지 않고 배포 뒤 관찰한다.
- **#445 우회는 동작으로 판별한다.** 이슈는 제거 여부를 열어 두었다. 최신 코드에서는 실제 수정을 검증하고, #445 노트의 #442 전 재측정 방법은 계속 동작하게 한다.
- **알려진 위험 1~4를 적고, 사람 확인 항목에서 `missing_siem_query` 해소와 `l2_report` 성공을 따로 센다.**
- 이슈가 인용한 저장소 밖 출처의 이름은 이 파일에 옮기지 않고 내용으로 적었다.

## 바뀐 점

