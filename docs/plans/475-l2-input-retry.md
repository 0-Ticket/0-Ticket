---
issue: 475
date: 2026-12-11
owner: uptime-zero
supersedes: []
---

# L2 조사 입력 요약·턴 여유 확보 및 복구 불가 실패 자동 재시도 제외

## 목표

Alert 100건 규모의 Incident도 L2 조사(`l2_investigate`) 첫 호출 입력이 `[agent.l2].max_input_chars` 안에 들어가고, 멀티턴 도구 호출 여유 24,000자가 남는다. 시간이 지나도 낫지 않는 실패(첫 호출 입력 초과, 읽을 Ticket 없음)로 보류된 Incident는 매시간 자동 재시도되지 않고, Ticket 구성이 바뀌거나 운영자가 재개할 때만 다시 분석된다.

## 방법

### 1. 조사 전용 Alert·Event 요약 (`src/soc/l2/analyze/context.py`)

- `alert_model_input()`·`event_model_input()`(`soc.contracts`)과 L2 분류(`l2/branch/decide.py`) 입력은 바꾸지 않는다. `context.py`가 그 결과를 받아 조사 전용 요약으로 줄인다.
- Alert 요약: `id`, `raw_id`, `time`, `severity`, `title`, `rule_id`, `entities`, `assets`, `triage`, `details`(기존 `alert_model_input`의 나머지 `details`), 그리고 `ocsf.finding_info`의 `types`와 `analytic`의 이름만. 그 밖의 `ocsf`는 뺀다. 값이 없는 키는 싣지 않는다.
- Event 요약: `event_model_input()` 결과에서 `ocsf`만 뺀다(`id`, `raw_id`, `time`, `ocsf_class`, `summary`, `entities`, `assets`, `details`).
- `time`은 반드시 남긴다. 조사 구간 `window` 계산(`read_context`)이 이 값을 쓴다.
- 로컬 개발 DB 실측(200건): Alert 평균 2,097자 → 약 600자, Event 평균 575자 → 418자.

### 2. Alert 생략 (`context.py`, `src/soc/l2/analyze/worker.py` `_fit_context`)

- 지금처럼 Ticket 단위로 예산에 들어가는 앞쪽 Ticket까지 싣고 뺀 수를 `omitted_tickets`로 남긴다.
- 첫 Ticket 하나도 통째로 들어가지 않으면, 그 Ticket의 Alert를 시간순(이른 것부터)으로 예산까지만 싣는다. 모델 입력에 생략한 Alert 수를 `omitted_alerts`로 남긴다(Ticket 생략과 같은 관례로 모델 입력에만 둔다).
- Event는 생략하지 않는다(Ticket 판정이 고른 근거뿐이고 작다). 그래도 넘으면 기존대로 run이 `budget_exceeded`를 내고 방법 5의 안전망이 받는다.
- `window`는 생략 전 전체 Alert·Event 시각으로 계산한 값을 그대로 둔다(지금 `limited()`도 다시 계산하지 않는다).
- `allowed_evidence_ids`는 입력에 실제로 실린 기준으로 맞춘다. Ticket 묶음 근거(판정 `evidence_ids` 포함)에서 생략된 Alert의 `alt_`만 빼고, 판정의 `agl_`과 실린 `evt_`는 남긴다. 생략분은 모델이 `get_alert`·`query_records`로 확인하면 장부(`tools.evidence_ids`, `runner.py` `_check_evidence`)에 들어가 인용할 수 있다.
- `limited()`가 이전 Artifact의 근거 ID(`read_context`가 DB에 있는 것만 넣은 값)를 잃지 않게 고친다. 지금은 Ticket 묶음에서만 근거 ID를 다시 만들어, 생략이 생기면 모델 입력(`previous_artifact`)에 보이는 ID를 인용할 수 없다.

### 3. 조사 여유 분리 (`src/soc/evidence/excerpt.py`, `worker.py`)

- `fit_to_budget(..., reserve_chars: int = RESERVE_CHARS)` 키워드 인자를 더한다. `RESERVE_CHARS = 8_000`과 보고(`l2_report`) 호출은 그대로다.
- `_fit_context()`는 `worker.py`의 코드 상수 `INVESTIGATE_RESERVE_CHARS = 24_000`을 넘긴다. 설정 키는 더하지 않는다.

### 4. 조사 프롬프트 (`src/soc/l2/prompts/l2_investigate.md`)

- 입력의 Alert·Event는 요약이고, 예산 때문에 Ticket(`omitted_tickets`)이나 Alert(`omitted_alerts`)가 생략될 수 있다고 알린다.
- 세부 OCSF는 `get_alert`·`get_event`로, 생략된 Alert는 `get_alert`·`query_records`로 확인한 뒤에만 근거로 쓴다고 안내한다.
- `get_raw`는 판단에 꼭 필요한 핵심 건만 골라 부르라고 안내한다(결과가 입력 예산에 쌓인다).

### 5. 복구 불가 실패의 자동 재시도 제외 (`src/soc/l2/analyze/store.py`, `worker.py`)

- 실패 횟수와 `held` 전환은 지금과 같다(연속 3회에 `held`).
- `held`가 될 때 이번 실패가 복구 불가면 `details.l2_analyze`에 `auto_retry = false`와 `held_ticket_ids`(잠근 행의 `ticket_ids`)를 기록한다. 복구 불가는 다음 둘이다.
  - 조사 run의 `budget_exceeded`이고 `usage["turns"] == 0`(첫 호출이 보내지기 전에 막힘)
  - `unreadable_tickets`
- 워커는 `save_failure()`에 복구 불가 여부를 넘긴다(조사 결과의 `usage`는 워커만 안다).
- `poll()`과 `_analyze()`의 `held` 복귀 조건:
  - 표식 없는 `held`: 지금처럼 `held_at`부터 `failure_retry_cooldown_ms`가 지나면 복귀(D-028).
  - `auto_retry = false`: `ticket_ids`가 `held_ticket_ids`와 같으면 쿨다운이 지나도 복귀하지 않는다. 다르면(새 Ticket이 붙음) 쿨다운을 기다리지 않고 바로 복귀한다. 비교는 순서까지 같은지 본다(`ticket_ids`는 뒤에 붙이기만 한다).
- 성공(`_diagnostics`), 자동 복귀, 수동 재개 때 `held_at`·`auto_retry`·`held_ticket_ids`를 함께 지운다. 새 구성으로 다시 복구 불가 실패가 3회 나면 `held_ticket_ids`가 그 구성으로 다시 기록되므로 반복되지 않는다.
- 분석 중 Ticket이 붙으면 `save_failure()`가 입력 키 불일치로 실패를 저장하지 않으므로(#458), `held_ticket_ids`는 실제로 분석한 구성이다.

### 6. 수동 재개 CLI (`src/soc/l2/analyze/`)

- `uv run python -m soc.l2.analyze resume <incident_id>`: `held`인 Incident만 `analyzing`으로 돌리고 `failure_streak = 0`, `held_at`·`auto_retry`·`held_ticket_ids`를 지운다. 재개했으면 `resumed`, 아니면 `not_held`를 출력한다. `soc.l2.branch.index resume` 선례를 따른다.

### 7. 테스트

- `tests/fixtures/l2/`에 손으로 만든 작은 Alert·Event 샘플을 두고, Alert 100건은 테스트에서 그 샘플을 복제해 만든다.
- 단위: 조사 입력에 `ocsf` 전문이 없고 요약 필드만 있다. 분류 입력(`alert_model_input`)은 그대로다. Alert 100건 Ticket에서 첫 호출 입력이 `max_input_chars - 24,000` 이하이고 `omitted_alerts`가 남으며 `window`는 생략 전 기준이다. `allowed_evidence_ids`에 생략된 `alt_`이 없고 이전 Artifact 근거 ID는 남는다. `l2_report`의 `fit_to_budget` 여유가 8,000자 그대로다. 프롬프트 안내 문구 검사(`tests/test_agent_prompts.py`).
- DB(`-m db`): 복구 불가 실패로 `held`된 Incident는 쿨다운이 지나도 `poll()`에 안 나오고, Ticket이 붙으면 쿨다운 전이라도 나온다. 일시 실패로 `held`된 Incident는 쿨다운 뒤 나온다. 성공·자동 복귀·수동 재개 뒤 표식이 지워진다. CLI 재개.

## 바꿀 곳

- `src/soc/l2/analyze/context.py`: 조사 전용 요약, Alert 생략, `omitted_alerts`, `limited()`의 이전 Artifact 근거 ID 보존
- `src/soc/evidence/excerpt.py`: `fit_to_budget`의 `reserve_chars` 인자
- `src/soc/l2/analyze/worker.py`: `_fit_context` 여유 24,000자와 Alert 생략, 복구 불가 판정, `poll`·`_analyze` 복귀 조건과 표식 정리
- `src/soc/l2/analyze/store.py`: `save_failure`의 `auto_retry`·`held_ticket_ids` 기록, `_diagnostics`의 표식 정리
- `src/soc/l2/analyze/__main__.py`(새 파일): 수동 재개 CLI
- `src/soc/l2/prompts/l2_investigate.md`: 요약·생략·조회 안내
- `docs/decisions.md`: D-107
- `tests/fixtures/l2/`, `tests/test_l2_analyze.py`, `tests/test_l2_branch_db.py`, `tests/test_agent_prompts.py`

## 다른 코드와 맞물리는 곳

- `fit_to_budget`(`soc.evidence`): 키워드 인자 `reserve_chars`를 더한다. 기본값이 기존 8,000이라 기존 호출 동작은 같다.
- `incidents.details.l2_analyze`: 새 키 `auto_retry`·`held_ticket_ids`. 계약 밖 값이고 다른 단계는 읽지 않는다. 옛 `stopped` 키는 다시 쓰지 않는다.
- 체크포인트 재사용 키(#458): 형식은 그대로다. `_analyze`·`_input_key_matches`·`_save_checkpoint`가 모두 같은 `_fit_context` 최종 결과로 키를 만들므로 Alert 생략은 `input_ticket_ids`와 근거 지문(실린 `alt_`)에 같게 반영된다. 배포 전 체크포인트는 키가 달라지면 지금처럼 지우고 한 번 다시 조사한다.
- L2 분류(`l2/branch/decide.py`, `l2/branch/store.py`)와 `alert_model_input`·`event_model_input`, 설정 키는 바꾸지 않는다.

## 범위 밖

- `get_raw` 결과 상한 축소, 대화 이력 압축(D-036 `input_from` 복원이 깨진다). 중간 턴 `budget_exceeded`는 일시 실패로 계속 자동 재시도한다.
- `l2.md` 잔여 정리, `#453` 미사용 `ticket_branch` 색인 코드 폐기
- L2 분류 후보 SQL·경로 성능(H-19), L2 보고 품질·`not_threat` 안전장치·재분석 앵커링(H-11·H-13·H-14), 분류·분석 스레드 분리(H-26)

## 완료 기준

- [ ] L2 조사 입력에 Alert·Event의 `ocsf` 전문 대신 확정된 요약 필드가 들어가며, `l2/branch/decide.py`의 입력은 바뀌지 않는다.
- [ ] Alert 100건 손 샘플 Incident에서 조사 첫 호출 입력이 `max_input_chars - 24,000` 이하이고, 생략 수가 `omitted_alerts`에 남으며, `window`는 생략 전 기준이다.
- [ ] `allowed_evidence_ids`에 생략된 Alert ID가 없고, 이전 Artifact 근거 ID는 생략이 있어도 남는다.
- [ ] `l2_report`의 `fit_to_budget` 여유(8,000자)가 그대로다.
- [ ] 복구 불가 실패(첫 호출 `budget_exceeded`, `unreadable_tickets`)로 보류된 Incident는 `failure_retry_cooldown_ms`가 지나도 `poll()`에 안 나오고, 새 Ticket이 붙으면 쿨다운 없이 나온다.
- [ ] 일시 실패로 보류된 Incident는 쿨다운 뒤 자동 재시도된다(D-028).
- [ ] 성공·자동 복귀·수동 재개 뒤 `held_at`·`auto_retry`·`held_ticket_ids`가 지워지고, `python -m soc.l2.analyze resume`이 동작한다.
- [ ] `tests/fixtures/l2/` 손 샘플로 위 동작을 확인하는 단위·DB 테스트가 있다.
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, 관련 `-m db` 테스트가 통과한다.
- [ ] (사람 확인) 실제 LLM으로 기존에 `budget_exceeded`가 나던 Incident를 분석해 중간 턴 `budget_exceeded`가 줄었는지 본다.

## 토론으로 정한 것

- 요약 필드(질문 1-A): 평면 필드 + `details` 나머지 + `finding_info`의 `types`·`analytic` 이름. 사용자가 로컬 DB로 크기를 재 확인했다(Alert 71% 감소, `details` 나머지 평균 2자).
- Alert 생략(질문 2-A + 보완): 첫 Ticket도 안 들어갈 때 그 Ticket의 Alert를 시간순으로 예산까지 싣는다. `window`는 생략 전 기준, `allowed_evidence_ids`는 실린 것 기준, 생략분은 도구로 확인 뒤 인용. Event는 생략하지 않는다.
- 조사 여유(질문 3-A): 24,000자 코드 상수. 32,000자는 도구 정의(약 12,800자)와 지시문을 빼면 초기 입력 자리가 좁고, #453의 "설정 키를 더하지 않는다"와 맞춘다.
- 중간 턴 누적(질문 4-A): 요약 + 여유 + 프롬프트 안내로 완화만 한다. `max_tool_result_chars`는 `[agent.l2]` 공용이라 줄이면 분류·보고가 바뀌고, 압축은 D-036 복원을 깨서다.
- 제외 기준(질문 5-A): 첫 호출 `budget_exceeded`(`turns == 0`)와 `unreadable_tickets`만. 3회째 `held` 때 마지막 실패로 표식을 남긴다. 둘 다 모델 호출이 없어(전자는 `sent: false`, 후자는 runner를 안 부름) LLM 비용이 없다. 이슈 본문의 "LLM 비용 증가"는 이 두 실패에는 해당하지 않고, 실제로 쌓이는 것은 `analysis_round`·`failures`·Agent Log다. 사용자 실측: 첫 호출 초과 9건(Incident 2개 반복), 중간 턴 초과 15건(Incident 11개).
- 복귀 경로(질문 6-A + 보완): `held_ticket_ids`와 다르면 쿨다운 없이 바로 복귀, 같으면 복귀하지 않음. 수동 재개 CLI를 둔다. `l2/branch/store.py`(분류 코드)는 고치지 않는다(원칙 7). 코드 수정 배포 뒤에는 CLI로 되살린다.
- 표식 키(질문 7-A): 새 키 `auto_retry`. `stopped`는 0201 마이그레이션이 지운 옛 `round_limit` 표식이라 다시 쓰지 않는다.
- 결정(질문 8-A): D-028 본문은 두고 새 행 D-107로 일부를 대체한다(D-103 선례).
- 이전 Artifact 근거 ID(질문 9-A): 기존 결함(`limited()`가 이전 Artifact 근거 ID를 잃음)을 이번에 고친다. Alert 생략으로 `limited()`를 타는 경우가 늘어서다.

## 바뀐 점

- 2026-12-12 · Alert 조사 요약에 `ocsf.finding_info`의 `desc`·`related_analytics`(탐지 시그니처, D-097)와 `ocsf.message`를 다시 넣는다(위 1의 Alert 요약 필드와 질문 1-A를 대체). 실제 LLM으로 같은 Incident 12개 × 2회를 전문·처음 요약·보강 요약으로 비교했다. 처음 요약은 모델이 `get_raw`로 다시 읽어 조사 토큰이 전문보다 많고(110,654 대 102,784), 같은 입력 2회 판정 일치가 4/8, 전문과 판정 일치가 60%였다. 보강 요약은 성공 21/24(전문 18, 처음 요약 20), 조사 토큰 88,724, 반복 일치 7/9, 전문과 판정 일치 81%였다. Event 요약과 여유·생략·재시도 규칙은 그대로다. 사용자가 확정함.
- 2026-12-12 · 결정 번호를 D-107에서 D-109로 바꾼다. `main`에 #466이 D-107, #473이 D-108을 먼저 넣었다. 위 본문의 D-107은 이 결정을 가리킨다.
