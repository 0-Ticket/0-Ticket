---
issue: 465
date: 2026-12-11
owner: uptime-zero
supersedes: []
---

# 에이전트 근거 ID·siem_ref 불일치(evidence_id_error) 수정 재요청

## 목표

공용 실행기(`src/soc/agent/runner.py`)가 근거 장부 위반(`evidence_ids`)이나 `siem_ref` 위반(`_cited_refs`)을 만나면 run을 바로 버리지 않고, 남은 `max_turns` 안에서 1회 수정 재요청을 보낸다. 고친 응답이 통과하면 run이 정상 완료된다. 계약·도구·프롬프트는 바꾸지 않는다(이슈의 안 A).

## 방법

### 검증·재요청 흐름

`_execute()`의 출력 검증을 응답마다 같은 순서로 도는 흐름 하나로 정리한다.

1. 형식 검사(`_check_output`). 위반이면 형식 재요청을 쓴다. 이미 썼으면 `failure="format_error"`, `validation="format_error"`로 끝낸다.
2. 형식을 통과하면 근거 장부 검사(`task.cited_ids`)와 `siem_ref` 검사(`task.cited_refs`, 있을 때만)를 **둘 다** 한다. 위반이 하나라도 있으면 찾은 위반을 모두 재요청 메시지 하나에 합쳐 근거 재요청을 쓴다. 이미 썼으면 `failure="evidence_id_error"`, `validation="evidence_id_error"`로 끝낸다.
3. 재요청은 종류별 1회, 합쳐서 최대 2회다(형식 1회 + 근거 1회). 근거 재요청 뒤 응답이 형식 위반이어도 형식 재요청을 아직 안 썼으면 쓸 수 있다.
4. 턴: 실행마다 `used += len(result.raw_responses)`로 누적하고, 재요청은 `max_turns - used` 턴으로 돌린다. 재요청할 차례에 남은 턴이 0 이하이면 모델을 부르지 않고 `failure="budget_exceeded"`, `validation`은 그 위반 종류(`format_error` 또는 `evidence_id_error`)로 끝낸다. 기존 형식 오류 동작(`docs/notes/209-agent-core.md`)과 같다.
5. `cited_ids`·`cited_refs` 함수가 예외를 내면(추출 실패) 재요청하지 않고 지금처럼 바로 `evidence_id_error`로 끝낸다. 계약을 통과한 출력에서 나는 예외라 코드 문제일 가능성이 크다.
6. 재요청 중 모델이 도구를 더 부르면 장부(`tools.evidence_ids`, `tools.siem_refs`)는 그만큼 늘고, 검사는 그 시점의 장부로 한다.

### 재요청 메시지

코드가 만든 고정 문장과 경로만 넣는다. 모델이 낸 값, `siem_ref` 원문, 출력 본문은 넣지 않는다.

- `evidence_ids` 위반: `근거 오류(evidence_ids): 근거 장부에 없는 ID가 있다. 입력과 도구 결과에 나온 alt_·evt_·agl_ ID만 정확히 복사해 다시 답하라.`
- `siem_refs` 위반: `근거 오류(siem_refs): 도구 결과에 없는 siem_ref가 있다. 도구 결과에 보인 siem_ref 값을 앞뒤 공백 없이 그대로 복사해 다시 답하라.`
- 둘 다 위반이면 두 문장을 한 메시지에 함께 넣는다.
- 위치: 종류마다 문장 뒤에 위반 경로를 붙인다(예: `timeline[2].evidence_ids[0]`).
  - 출력 전체를 값 일치로 훑지 않는다. `evidence_ids`·`siem_refs` 키 아래 목록의 항목만 보고, 그 항목이 장부(또는 `tools.siem_refs`)에 없으면 위반 경로로 센다.
  - 경로는 계약 필드 이름 모양(`^[a-z][a-z0-9_]*$`)의 키와 정수 인덱스로만 만든다. 그 모양이 아닌 키(모델이 정하는 동적 키)는 따라 내려가지 않는다.
  - 종류마다 최대 10개까지 적고, 넘으면 `외 N건`을 붙인다.
  - 위반 판정은 태스크의 `cited_ids`·`cited_refs`가 한다. 경로 탐색은 메시지에만 쓴다. 판정은 위반인데 경로를 하나도 찾지 못하면 경로 없이 종류와 규칙 문장만 보낸다.
- 메시지는 `screen_input`을 거쳐 비밀 가림(D-048)과 `max_input_chars` 예산 검사를 그대로 받는다.
- 판정은 지금과 같다. `strip()`·유사도 비교 같은 출력 보정은 넣지 않는다.

### Agent Log

기존 형식 재요청과 같다. 첫 최종 응답은 `LogRecorder._held`에 보류됐다가 재요청의 `on_llm_start`에서 기록되고, 마지막 model 줄이 최종 `validation`과 `failure`를 받는다. 재요청 메시지는 다음 model 줄의 입력(새로 더해진 항목, D-036)으로 남는다.

## 바꿀 곳

- `src/soc/agent/runner.py`: `_execute()` 검증·재요청 흐름, 근거 위반 경로 탐색, 재요청 메시지 조합
- `tests/fixtures/agent/`: 재요청 시나리오 손 샘플 추가, `evidence_id_error.json` 갱신
- `tests/test_agent_core.py`, `tests/test_agent_siem_refs.py`: 새 시나리오 테스트
- 단일 최종 응답으로 `evidence_id_error`를 기대하던 기존 테스트의 steps 보강 또는 턴 부족 시나리오 분리:
  - `tests/test_tools_registry.py`
  - `tests/test_tools_ssh.py`
  - `tests/test_l3_hunt_db.py`, `tests/fixtures/l3_hunt/verify_cites_unseen_alert.json`
  - `tests/l1/test_l1_judge_db.py`
  - `tests/test_tools_siem.py`

## 다른 코드와 맞물리는 곳

없음. `run_task`·`AgentResult`·`AgentTask`의 모양, 실패 코드 목록, 계약, Agent Log 줄 형식은 그대로다. 동작만 바뀐다: `run_task`를 쓰는 모든 태스크(L1·L2·L3·norm)에서 근거 위반이 재요청으로 복구될 수 있고, 재요청에 턴이 남지 않으면 근거 위반이 `budget_exceeded`(`validation="evidence_id_error"`)로 끝난다. 호출자(L1 판정, L2 분석 워커, L3 검증, 이벤트 LLM 정규화)는 두 코드를 모두 재시도하지 않는 실패로 똑같이 다루므로 흐름은 바뀌지 않고 기록된 코드만 달라진다.

## 범위 밖

- `siem_ref` 짧은 별칭 방식(이슈의 안 B). 실모델 재측정에서 근거 재요청 빈도가 비용상 부담이면 별도 이슈로 다룬다
- `siem_ref` 대조 때 `strip()`·유사도 매칭 같은 출력 보정(이슈의 안 C, D-049·`docs/security.md`와 충돌)
- `tools/registry.py`의 도구 인자 오류(`invalid_argument`) 연속 실패 처리
- `agent/llm.py`의 도구 정의 글자 수 입력 예산 반영과 턴 누적 `budget_exceeded` 개선
- L2 분석 워커(`src/soc/l2/analyze/`)의 실패 처리·체크포인트 정책
- `docs/decisions.md`(D-024 포함). 재요청 정책은 결정 목록에 올리지 않는다

## 완료 기준

- [ ] `evidence_ids` 장부 위반이나 `siem_refs` 위반(선행 공백·오타 포함)이 나오면 남은 `max_turns` 안에서 1회 재요청하고, 고친 응답이 통과하면 run이 정상 완료된다(`cited_siem_refs`에 정확한 `(_index, _id)`).
- [ ] 한 응답에 두 위반이 함께 있으면 재요청 메시지 하나에 두 종류를 함께 알린다.
- [ ] 재요청 뒤에도 위반이 남으면 `failure="evidence_id_error"`, `validation="evidence_id_error"`, `output=None`, `cited_siem_refs={}`로 끝난다.
- [ ] 재요청은 형식 1회 + 근거 1회를 넘지 않고, 누적 턴(`used`)이 `max_turns`를 넘지 않는다. 남은 턴이 없으면 모델을 다시 부르지 않고 `failure="budget_exceeded"`, `validation="evidence_id_error"`로 끝난다.
- [ ] `cited_ids`·`cited_refs` 추출 실패는 재요청하지 않고 `evidence_id_error`로 끝난다.
- [ ] 재요청 메시지에는 고정 문장과 경로만 있다. 경로는 계약 필드 이름 모양의 키와 정수 인덱스로만 이뤄지고 종류별 최대 10개, 넘으면 `외 N건`이다. 모델이 낸 ID·`siem_ref` 원문·출력 본문은 없다.
- [ ] `siem_ref` 대조에 출력 보정이 없다.
- [ ] `tests/fixtures/`의 손 샘플로 재요청 성공, 동시 위반 합침, 재요청 후 위반, 턴 부족, 형식→근거 연속 재요청, 추출 실패, 경로 상한, 값 비노출을 확인하는 테스트가 있고, 모든 `agent_logs` 줄이 `agent_log` 계약을 통과한다. 영향받는 기존 테스트가 모두 통과한다.
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`가 통과한다.
- [ ] (사람 확인) 실제 LLM으로 `l2_investigate`·`l1_ticket_judgment`를 돌려 `evidence_id_error`가 재요청으로 복구되거나 줄어드는지 건수로 확인한다.

## 토론으로 정한 것

- **재요청 횟수:** 종류별 1회(형식 1회 + 근거 1회, 최대 2회). 통합 1회로 하면 형식 재요청 뒤 나온 근거 위반을 구제하지 못한다. 이슈는 미정으로 남겼다.
- **턴 소진 시 실패 코드:** `failure="budget_exceeded"`, `validation="evidence_id_error"`. 기존 형식 오류 재요청 동작과 맞추고, 호출자 쪽 처리는 두 코드가 같다. 이슈는 미정으로 남겼다.
- **동시 위반 합침:** 장부 검사와 `siem_ref` 검사를 둘 다 한 뒤 재요청 메시지 하나에 합친다. 앞의 위반만 알리면 1회 기회를 쓰고도 나머지를 고치지 못한다.
- **재요청에 위치(경로)를 넣는다.** 이슈 원안은 종류와 규칙만이었다. 형식 오류 재요청이 "경로와 규칙"을 넣는 것과 맞추고, 긴 `siem_ref` 목록에서 `_id` 오타 하나를 고치게 돕는다. 공용 코어라 출력 전체를 값 일치로 훑지 않고 `evidence_ids`·`siem_refs` 키 아래 항목만, 계약 필드 이름 모양의 키와 정수 인덱스로 경로를 만들며 종류별 10개 상한을 둔다. 동적 키가 경로에 섞이지 않게 하고, 경로를 못 찾으면 종류와 규칙만 보낸다.
- **`siem_ref` 고정 문구:** 위반의 대부분이 선행 공백 1칸이라 "앞뒤 공백 없이 도구 결과에 보인 값을 그대로 복사"를 명시한다.
- **추출 실패는 재요청하지 않는다.** 이슈 원안은 추출 실패도 재요청 문구로 조합하는 것이었다. 계약을 통과한 출력에서 나는 예외라 모델이 고칠 수 없을 가능성이 커 턴만 쓴다.
- **대책 범위는 안 A.** 안 B는 L1·L2·L3 공통 계약과 D-058·D-085 서술을 바꾸므로 재측정 뒤 별도 이슈로 한다.
- **영향 테스트 추가:** 이슈 목록에 빠진 `tests/l1/test_l1_judge_db.py`, `tests/test_tools_siem.py`도 단일 최종 응답으로 `evidence_id_error`를 기대해 함께 고친다.
- **`docs/decisions.md`는 고치지 않는다.** D-024는 재요청 정책을 다루지 않는다.

## 바뀐 점

- 2026-12-11 · 완료 기준의 실모델 확인 중 `l1_ticket_judgment`는 재지 않고 L2 실측(#445 측정 테스트, 근거 재요청 3건 모두 복구)과 `tests/l1/test_l1_judge_db.py`·실행기 단위 테스트로 갈음한다. 같은 실행기 코드를 타고, 위반 비율(1.9%)이 낮아 변화를 보려면 수백 run이 필요하다. 사용자가 정함.
