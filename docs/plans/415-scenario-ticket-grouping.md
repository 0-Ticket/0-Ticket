---
issue: 415
date: 2026-12-03
owner: Pandyo
supersedes: []
---

# 시나리오 모드: 시나리오에 맞는 알럿을 Ticket 하나로 묶기

## 목표

시나리오 모드에서 같은 시나리오·같은 묶음 키 값·시간 창 안의 알럿을 scenario Ticket 하나로 묶는다. L1은 창이 끝난 뒤 묶음 전체를 한 번에 판정하고, 알럿이 2개 이상이면 모델이 준 요약 제목을 쓴다. 규칙은 시나리오 정의와 묶는 규칙(D-091), 묶음 Ticket 요약 제목(D-071)이다.

## 방법

### 시나리오 정의 (TOML·DB·API·검사)

- `[ticketing] scenario_rule_ids`를 `[ticketing] scenarios`로 바꾼다. 항목은 다음과 같다.
  - `name`: 비어 있지 않은 문자열, 시나리오끼리 중복 불가
  - `rule_ids`: 비어 있지 않은 문자열 목록
  - `window_minutes`: 정수 1~1440, 생략하면 15
  - `group_by`: `src_ip` | `dst_ip` | `user` | `host`, 생략하면 `src_ip`
- `parse_policy`가 키, 형식, 범위, 목록 밖 `group_by`를 거부한다. 한 룰 ID가 두 시나리오에 있는 설정도 거부한다. 옛 키 `scenario_rule_ids`가 있으면 고정 문구 `ConfigError`("[ticketing] scenario_rule_ids는 scenarios로 바꾼다")로 거부한다(#297 방식). 문구에는 값을 넣지 않는다.
- `TicketingPolicy`는 `mode`와 `scenarios`(생략 값을 채운 튜플)를 갖는다. `as_dict()`는 API와 같은 모양으로 돌려준다.
- 정책 API(`TicketingPolicyBody`·`TicketingPolicyResponse`)의 모양은 `{mode, scenarios: [{name, rule_ids, window_minutes, group_by}]}`이다. 응답은 생략 값까지 채워서 준다.
- 마이그레이션 `0111`:
  - `ticketing_policy`에 `scenarios jsonb NOT NULL`을 더한다.
  - 기존 `scenario_rule_ids`의 룰마다 `{name: 룰 ID, rule_ids: [룰 ID], window_minutes: 15, group_by: "src_ip"}`로 옮긴다. 옮긴 다음 옛 컬럼을 지운다.
  - jsonb 형식은 DB CHECK 대신 `parse_policy`가 읽을 때 검사한다(`read_active_policy`가 이미 이 경로다).
  - 적용 안내: 파이프·API·`python -m soc.l1.ticketing`을 멈춘 뒤 적용한다. 새 코드는 옛 키를, 옛 코드는 새 컬럼을 읽지 못한다(#297 방식).

### 알럿 한 개 = Ticket 한 개 (DB)

- 같은 `0111`에서 다음을 한다.
  - `ticket_alerts(alert_id text PRIMARY KEY, ticket_id text NOT NULL REFERENCES tickets(id))` 표를 만든다. 기존 Ticket(`auto`·`scenario`·`l1`)의 `alert_ids`로 채운다.
  - 0104의 `tickets_auto_scenario_l1_alert_uidx`와 `tickets_auto_scenario_l1_single_alert_check`를 지운다.
  - 새 CHECK를 둔다: `origin IN ('auto','l1')`이면 `cardinality(alert_ids) = 1`, `origin = 'scenario'`이면 1~10.
  - `tickets`는 `ACCESS EXCLUSIVE` 잠금 아래에서 검사부터 제약 추가까지 한다(0104 방식). 같은 alert가 여러 Ticket에 있으면 명확한 오류로 중단하고 자동으로 고치지 않는다.
- `_insert_ticket`과 붙이기는 같은 트랜잭션에서 `ticket_alerts`에 쓴다. 충돌 처리는 지금의 유일 인덱스 이름 대신 `ticket_alerts`의 PK 이름으로 판단한다. L3 Ticket(`alert_ids = []`)은 행이 없다.
- 다른 코드는 계속 `tickets.alert_ids` 배열을 읽는다.
- `0007_agent_reader_tickets.sql`과 비슷하게 에이전트 읽기 역할이 `ticket_alerts`를 읽어야 하는 곳이 있는지 개발 때 확인한다. 읽는 곳이 없으면 권한을 주지 않는다.

### 묶는 규칙 (`src/soc/l1/ticketing.py`)

- `_process_alert`에서 알럿 룰이 시나리오에 있으면 묶음 키 값을 찾는다. `entities`에서 키의 (type, role)이 `src_ip`=(ip, src), `dst_ip`=(ip, dst), `user`=(user, actor), `host`=(host, target)이고 값이 정확히 하나일 때만 키 값으로 쓴다.
- 키 값이 있으면 순서대로 한다.
  1. (시나리오 이름, 키 값)으로 `pg_advisory_xact_lock`을 건다. 알럿 행 잠금은 이미 걸려 있다.
  2. 후보 Ticket을 `FOR UPDATE`로 찾는다. 조건은 `origin = 'scenario'`, `status = 'new'`, `details`의 시나리오·키·값이 같음, 알럿 수 10 미만, 알럿 time이 [기준 − 창, 기준 + 창] 안이다. 기준은 `details`의 첫 알럿 time이다. 여럿이면 `created_at`이 이른 것을 고른다.
  3. 찾았으면 `alert_ids`에 알럿을 더하고 `ticket_alerts`에 쓴다. `entities`는 합집합으로 바꾼다((type, value, role) 기준 중복 없음, 기존 순서 뒤에 새 것). `title`은 소속 알럿 전체로 `ticket_title`을 다시 계산하고 `updated_at`을 바꾼다. 계약을 검사한 뒤 `enqueue`한다.
  4. 없으면 새 scenario Ticket을 만든다.
- 키 값이 없으면 새 scenario Ticket을 만들고 묶지 않는다.
- 새 scenario Ticket의 `details`: `{"scenario": {"name", "group_by", "group_value"(없으면 null), "anchor_time"(첫 알럿 time, epoch ms), "window_minutes", "judge_after"(created_at + 창, epoch ms)}}`. 이 값은 L1 단계(W04와 L1 워커)만 읽는다.
- 창 기준(`anchor_time`)은 처음 만들 때 정하고 바꾸지 않는다. 기준보다 이른 알럿이 붙어도 그대로다.

### L1 판정 (`src/soc/l1/judge.py`)

- `poll()`은 `details.scenario.judge_after`가 현재 시각(벽시계 epoch ms)보다 큰 `new` Ticket을 건너뛴다. `_read_subject`도 같은 조건으로 `None`을 돌려줘 대기 중인 Ticket을 판정하지 않는다.
- `_task`가 판정에 쓴 `alert_ids`를 기억한다. `_apply`는 Ticket `FOR UPDATE` 뒤 현재 `alert_ids`와 비교해서 다르면 저장하지 않고 돌아간다. `l1_attempts` 실패로도 세지 않는다. 다음 poll이 다시 판정한다.
- `_settle`이 이미 발급한 근거(`events` 행)는 그대로 남는다. 불일치일 때 남는 근거 행으로 받아들인다.
- `l1_verdict` 계약에 선택 필드 `title`(string, 길이·pattern 없음)을 더한다. 설명에는 "알럿이 2개 이상인 Ticket 판정에서만 쓴다. 저장하지 않는다"를 적는다.
- `_settle`은 저장 전에 `siem_refs`와 함께 `title`을 뗀다. `_apply`는 Ticket의 알럿이 2개 이상이고 `title`이 있으면 `clean_title`을 거친 값으로 `tickets.title`을 같은 트랜잭션에서 덮어쓴다. 결과가 `(제목 없음)`이면 기존 제목을 둔다. 알럿이 1개면 모델 제목을 쓰지 않는다.
- 지시문 `_PROMPT`에 "Ticket의 Alert가 2개 이상이면 사건 흐름을 요약한 title을 쓴다" 한 줄을 더한다.
- 승격 경로(`origin = l1`)의 `_make_ticket`은 지금처럼 알럿 하나다.

### 공통 계약

- `contracts/ticket.schema.json`:
  - `allOf` 첫 규칙을 둘로 나눈다. `auto`·`l1`은 `alert_ids` 1개, `scenario`는 1~10개다.
  - `alert_ids` 설명을 "auto·l1은 Alert 하나, scenario는 같은 시나리오로 묶은 Alert 1~10개(D-091). Alert 하나는 Ticket 하나에만 속한다. 중복 없음"으로 바꾼다.
  - `title` 설명에 D-071을 더한다.
- `contracts/l1_verdict.schema.json`: 선택 `title`을 더한다.
- `scripts/generate_contracts.py`로 Python·TS를 다시 생성한다.

### 화면 (최소)

- `pnpm contracts`로 생성 TS(`TicketingPolicyResponse.ts`, `Ticket.ts`, `L1Verdict.ts` 등 바뀐 것)를 다시 만든다.
- `policy-page.tsx`는 기존 룰 선택 UI를 그대로 둔다.
  - 읽기: `scenarios`의 `rule_ids`를 펼쳐 룰 목록으로 보여 준다.
  - 저장: 선택된 룰과 그 룰이 들어 있던 시나리오를 남긴다. 새로 선택한 룰은 `{name: 룰 ID, rule_ids: [룰 ID]}` 시나리오로 보낸다. 창과 키는 생략 값이다.
  - 새 편집 UI는 만들지 않는다.
- `policy.test.tsx`, `test-utils.tsx`, `App.test.tsx`, `tests/fixtures/frontend/auth.json`의 모의 정책을 새 모양으로 고친다.
- 디자인은 바뀌지 않으므로 스크린샷은 필요 없다.

### 설정

- `config/default.toml`은 `scenarios = []`이다.

## 바꿀 곳

- `src/soc/ticketing.py`: `TicketingPolicy`, `POLICY_KEYS`, `parse_policy`, `read_active_policy`, `replace_active_policy`, 시나리오 검사, `ticket_title` docstring(0104 언급)
- `src/soc/l1/ticketing.py`: `_process_alert` 분기, 묶음 키 추출, 붙이기, `_make_ticket`의 `details`와 D-071 주석, `_insert_ticket`의 `ticket_alerts` 쓰기와 충돌 판단, `_TICKET_UNIQUE_INDEX`
- `src/soc/l1/judge.py`: `poll`, `_read_subject`, `_task`/`_apply`의 `alert_ids` 비교, `_settle`의 `title` 떼기, 제목 덮어쓰기, `_PROMPT`
- `src/soc/db/migrations/0111_scenario_grouping.sql`: 새 파일
- `src/soc/api/models.py`: `TicketingPolicyBody`·`TicketingPolicyResponse`
- `src/soc/api/routes/ticketing_policy.py`: 바뀐 모양 반영(필요하면)
- `contracts/ticket.schema.json`, `contracts/l1_verdict.schema.json`, 생성 코드(`src/soc/contracts/generated/`, `frontend/src/api/generated/`)
- `config/default.toml`
- `frontend/src/policy-page.tsx`, `policy.test.tsx`, `test-utils.tsx`, `App.test.tsx`, `tests/fixtures/frontend/auth.json`
- `tests/`: `test_ticketing.py`, `test_ticketing_db.py`, `test_ticketing_policy_migration_db.py`(CHECK 정의 비교, 0111 옮기기), `test_api.py`, `test_db_tables.py`, `test_auth*.py`, `test_lab_cycle_db.py` 중 정책 모양을 쓰는 곳, L1 judge 테스트
- `tests/fixtures/`: 시나리오 정책과 묶음용 알럿 샘플(문서용 IP 대역만)

## 다른 코드와 맞물리는 곳

- **공통 계약** `ticket.schema.json`: scenario의 `alert_ids` 1~10개. `l1_verdict.schema.json`: 선택 `title`. L1·L2·L3·UI 담당 전원의 승인이 필요하다.
- **DB**: `tickets`의 CHECK와 유일 인덱스를 대체하고 새 표 `ticket_alerts`를 만든다. `ticketing_policy.scenario_rule_ids`를 `scenarios`로 바꾼다.
- **설정 키**: `[ticketing] scenario_rule_ids`를 `scenarios`로 바꾼다. 옛 키는 거부하므로 조직의 `config/local.*`를 고쳐야 한다.
- **정책 API**: 요청·응답 모양이 바뀐다. 옛 모양은 422다.
- **Ticket `details.scenario`**: L1 단계 전용 값이다. 다른 단계는 읽지 않는다(계약 설명 그대로).
- **다른 단계에 미치는 영향**: L2 분류·분석, 유사 사례 색인, UI 상세는 이미 `alert_ids`를 배열로 읽어서 코드를 바꾸지 않는다. 알럿이 여럿인 Ticket이 들어오는 것만 달라진다.

## 범위 밖

- 한 룰이 여러 시나리오에 있을 때의 Ticket 연결과 L2 분류 입력 변경. 이번에는 설정을 거부하고 별도 이슈로 한다.
- 시나리오 편집 화면(이름·창·키 입력 UI). 사용자가 따로 고친다.
- 판정된 Ticket에 알럿을 붙이고 다시 판정하는 것.
- 불일치로 버린 판정의 근거 행 정리.

## 완료 기준

- [ ] 정책 설정·DB·API가 `scenarios`(이름, 룰 ID, 시간 창, 묶음 키)를 받고, 생략 값(15분, `src_ip`)을 채운다. 목록 밖 키, 범위를 벗어난 창(0, 1441), 빈 이름·룰 목록, 중복 이름을 거부하는 테스트가 있다
- [ ] 한 룰 ID가 두 시나리오에 있는 설정을 거부하는 테스트가 있다
- [ ] 옛 키 `scenario_rule_ids`가 고정 문구로 거부되는 테스트가 있다
- [ ] 기존 `scenario_rule_ids` 행이 룰마다 시나리오 하나로 옮겨지는 마이그레이션 테스트(`db` 마커)가 있고, 바뀐 CHECK 정의 비교가 통과한다
- [ ] 같은 시나리오, 같은 키, 창 안(기준보다 이른 늦은 알럿 포함), `new` Ticket이 있으면 알럿이 그 Ticket에 붙는 테스트가 있다
- [ ] 창 밖, 키 다름, 다른 시나리오, Ticket이 이미 판정됨, 알럿 10개가 찬 경우에 각각 새 Ticket이 생기는 테스트가 있다
- [ ] 묶음 키 값이 없거나 여러 개인 알럿은 혼자 Ticket이 되는 테스트가 있다
- [ ] 묶은 Ticket의 `entities`가 소속 알럿 엔티티의 합집합(중복 없음)이고, `title`이 `ticket_title` 재계산값인 테스트가 있다
- [ ] 같은 알럿이 두 Ticket에 들어가지 않는다. 같은 시나리오·키의 첫 알럿 두 개를 동시에 처리해도 Ticket이 하나다(`db` 마커)
- [ ] L1이 `judge_after` 전의 scenario Ticket을 건너뛰고, 지난 뒤에 판정하는 테스트가 있다
- [ ] L1 판정 중 알럿이 붙으면 판정을 저장하지 않고, `l1_attempts`가 늘지 않으며, 다음 처리에서 다시 판정하는 테스트가 있다(가짜 모델)
- [ ] 알럿이 2개 이상인 Ticket은 판정 후 `title`이 모델 제목(`clean_title` 적용)으로 바뀐다. `(제목 없음)`이 되거나 `title`이 없으면 기존 제목을 유지한다. 1개인 Ticket은 알럿 제목으로 남는다. 저장된 `verdict`에 `title`이 없다. 이 내용을 확인하는 테스트가 있다
- [ ] `origin = scenario`에서 `alert_ids` 2~10개는 계약을 통과하고 11개는 거부된다. `auto`·`l1`에서 여러 개는 거부된다. 이 내용을 확인하는 테스트가 있다
- [ ] default 모드 동작과 기존 scenario·L1 1차 판정 테스트가 그대로 통과한다
- [ ] D-071 확정, D-091 시나리오 정의·묶는 규칙이 `docs/decisions.md`에 있다(이 계획 커밋에 포함)
- [ ] 공통 계약 변경이라 L1·L2·L3·UI 담당자 전원이 승인한다
- [ ] 키·비밀 값이 코드, 테스트, 로그, notes, PR에 없다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, `uv run pytest -m "db or qdrant"` 통과
- [ ] `frontend/`에서 `pnpm contracts:check`, `pnpm lint`, `pnpm test`, `pnpm build` 통과
- [ ] `docs/plans/`에 확정 계획, `docs/notes/`에 개발 기록이 있다. notes에 0111 적용 안내(파이프 중지)가 있다

## 토론으로 정한 것

- **L1 대기**: L1은 창이 끝날 때까지 `new` scenario Ticket을 판정하지 않는다. 이슈 그대로 두면 L1이 몇 초 안에 판정해 묶이는 일이 거의 없기 때문이다. 대기는 벽시계 `created_at` + 창으로 잰다. 알럿 time 기준으로 재면 수집이 늦을 때 기다림 없이 바로 판정된다.
- **시간 창**: 기본 15분, 1분~24시간. 기준은 첫 알럿 time이고 [기준 − 창, 기준 + 창] 안이면 붙인다(늦게 들어온 이른 알럿 포함). 기준을 고정해 묶음이 끝없이 이어지지 않게 한다.
- **룰이 여러 시나리오에 있을 때**: 이슈의 "막지 않고 연결" 대신 설정을 거부한다. `details`는 계약상 다른 단계가 읽지 않는 값이다. 또 L2 `resolve_decision`은 후보 밖 Incident를 거부해서 입력에 연결을 넣는 것만으로는 같은 Incident로 가지 않는다. 연결과 L2 변경은 별도 이슈로 한다. 이슈의 해당 절과 완료 기준 2개(연결 기록, L2 입력)는 빠지고 "중복 룰 설정 거부" 테스트가 들어온다.
- **판정 제목**: `l1_verdict`에 선택 `title`(길이·pattern 없음)을 두고 저장 시점에 `clean_title`로 정리한다(D-072 방식). 알럿 하나·여럿 계약을 나누지 않는다.
- **경합**: 붙이는 쪽은 알럿 → (시나리오, 키) advisory → Ticket `FOR UPDATE` 순서로 잠근다. 판정 쪽은 `alert_ids`를 비교한다. 불일치는 실패로 세지 않는다. 무한 재판정은 창 대기와 상한 10개가 막는다.
- **알럿 유일성**: 확장을 쓰지 않고 `ticket_alerts(alert_id PK)` 표로 DB가 보장한다. 0104의 인덱스와 CHECK를 대체한다.
- **묶음 키 값이 여러 개**: 값이 정확히 하나일 때만 묶는다. 순서에 기대지 않는다.
- **옛 TOML 키**: 고정 문구로 거부한다(#297 방식).
- **화면**: CI를 깨지 않도록 생성 TS와 정책 화면을 최소로 고친다. 편집 UI는 사용자가 한다. 이슈의 "API 모양까지만"을 넓힌 것이다.
- **알럿 수 상한**: 10개. 넘으면 새 Ticket을 만든다.
- **마이그레이션**: `0111` 하나로 정책 옮기기와 `ticket_alerts`를 함께 한다. 적용 전 파이프를 멈춘다.

## 바뀐 점

- 2026-12-03 · `ticket_alerts`는 앱 코드가 직접 쓰지 않고 `tickets`의 AFTER INSERT/UPDATE 트리거(`tickets_sync_alerts`)가 `alert_ids`에서 맞춰 쓴다(같은 트랜잭션, 대상 origin `auto`·`scenario`·`l1`). 사람이 유지하기로 정함.
