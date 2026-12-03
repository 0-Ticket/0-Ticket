---
issue: 415
date: 2026-12-03
owner: Pandyo
plan: 415-scenario-ticket-grouping.md
supersedes: []
---

# 시나리오 모드가 같은 시나리오·키·창의 알럿을 Ticket 하나로 묶는다

## 한 일

- **시나리오 정의**: `[ticketing] scenario_rule_ids`(룰 목록)는 `scenarios`(이름·룰 ID·창·묶음 키)가 됐다. 설정 파일, DB `ticketing_policy.scenarios`(jsonb), 정책 API가 같은 규칙(`soc.ticketing.parse_policy`)으로 검사한다. 한 룰이 두 시나리오에 있는 설정과 옛 키는 거부한다.
- **묶기**: 시나리오 룰에 걸린 알럿은 같은 시나리오·같은 키 값·창 안·`new`·10개 미만인 Ticket에 붙는다. 없으면 새 scenario Ticket이 된다. 붙일 때 엔티티를 합치고 제목을 다시 계산하며 L2 색인을 다시 예약한다.
- **L1**: L1은 시나리오 Ticket을 `created_at` + 창이 지난 뒤 판정한다. 판정 중 알럿이 붙었으면 그 판정은 버린다. 알럿이 2개 이상이면 모델의 `title`을 정리해 제목으로 쓴다(D-071).
- **유일성**: 알럿 하나가 Ticket 하나에만 속하는 규칙은 새 표 `ticket_alerts(alert_id PK)`가 지킨다(마이그레이션 `0111`).
- **계약**: scenario Ticket은 `alert_ids` 1~10개를 허용한다. `l1_verdict`에는 선택 필드 `title`이 생겼다.
- **화면**: 정책 화면은 기존 룰 체크 목록을 `scenarios`로 읽고 쓰도록만 고쳤다.

## 계획과 달라진 점

- **`ticket_alerts`를 쓰는 주체(계획 "바뀐 점"에 기록, 사람이 유지하기로 정함).** 앱 코드가 직접 쓰지 않고 `tickets`의 AFTER INSERT/UPDATE 트리거(`tickets_sync_alerts`)가 `alert_ids`에서 맞춰 쓴다. 대상 origin은 예전 유일 인덱스와 같은 `auto`·`scenario`·`l1`이다. 트리거도 같은 트랜잭션이라 계획의 "같은 트랜잭션에서 쓴다"는 지켜진다. 이렇게 한 이유는 두 가지다. 앱 코드가 아닌 곳(시드, 테스트의 직접 INSERT)에서 만든 Ticket도 같은 보장을 받고, 쓰는 곳을 빠뜨릴 수 없다. `_insert_ticket`의 충돌 판단은 제약 이름 `ticket_alerts_pkey`로 바꿨다.
- **실행 집계에 `attached`를 더했다.** `python -m soc.l1.ticketing` 출력과 파이프 워커 로그(`pipeline/workers.py`)가 `candidates= created= attached= pending= skipped= failed=`가 됐다. 붙인 알럿을 `created`나 `skipped`로 세면 뜻이 틀려서다.
- **대기 확인 위치.** 계획은 `_read_subject`에서 대기 중인 Ticket을 거르라고 했지만, `handle`에서 `_waiting()`으로 거른다. `_read_subject`는 실패 기록·저장 경로도 함께 쓰는데, 대기는 판정 시작에서만 막으면 충분하다. `poll`도 같은 조건으로 거른다.
- **열린 Ticket 조건은 Ticket에 저장된 창(`details.scenario.window_minutes`)으로 잰다.** 정책의 창을 바꿔도 이미 만든 Ticket의 창은 그대로다. 기준 시각도 처음 정한 값에서 바뀌지 않는다.
- **status 재확인은 잠금 조회로 한다.** 붙일 Ticket은 `SELECT … FOR UPDATE`로 고른다. PostgreSQL은 행 잠금을 얻은 뒤 WHERE(`status = 'new'` 포함)를 다시 확인하므로, 그 사이 판정된 Ticket은 뽑히지 않는다. 같은 조건을 한 번 더 따로 확인하지 않았다.
- **계약 왕복 테스트(`test_valid_samples_pass_without_losing_fields`)에 예외를 하나 뒀다.**
  - 계약에 처음 생긴 선택 필드(`l1_verdict.title`)는 입력에 없으면 생성 모델이 `None`으로 채운다.
  - 그래서 그 계약 schema에서 최상위 선택 필드이고, 입력에 없고, 값이 `None`인 키만 빼고 비교한다. 다른 필드가 사라지거나 더해지는 것은 모든 계약에서 그대로 잡는다.
  - 처음에는 `exclude_unset=True`로 모든 계약에 적용했다가, 다른 계약에서 필드가 더해지는 것을 못 잡게 돼서 좁혔다.
  - 선택 필드가 새로 생기면 `test_only_l1_verdict_has_optional_top_level_fields`가 실패해 알려 준다.
- **정적 제약 검사 테스트(`test_case_search_sample_constraints.py`)를 0111에 맞췄다.** scenario는 1~10개, auto·l1은 1개, 유일성은 원소 단위(트리거 범위 `auto`·`scenario`·`l1`)로 본다.

## 다음 사람이 알아야 할 것

- **0111 적용 순서.** 파이프·API·`python -m soc.l1.ticketing`을 멈춘 뒤 적용한다. 새 코드는 옛 컬럼 `scenario_rule_ids`를, 옛 코드는 새 컬럼 `scenarios`를 읽지 못한다. 0200·0300대가 이미 적용된 DB에서는 "더 작은 번호" 경고가 나오지만 적용된다.
- **옛 설정 키는 거부된다.** 조직의 `config/local.*`에 `scenario_rule_ids`가 남아 있으면 `ConfigError`("[ticketing] scenario_rule_ids는 scenarios로 바꾼다")로 멈춘다. DB 행은 0111이 옮기지만 TOML은 사람이 고쳐야 한다.
- **`details.scenario`는 L1 단계 전용이다.** W04와 L1 워커만 읽는다. 키: `name`, `group_by`, `group_value`(없으면 null), `anchor_time`, `window_minutes`, `judge_after`. L2는 지금 읽지 않는다.
- **버린 판정의 근거 행은 남는다.** `_settle`이 근거를 먼저 발급하기 때문에, 알럿이 붙어 판정을 버려도 발급한 `events` 행은 남는다(계획에서 받아들임).
- **묶음 키 값은 서로 다른 값이 정확히 하나일 때만 쓴다.** 같은 IP가 엔티티에 두 번 나와도 값은 하나로 본다.
- **화면은 최소로만 고쳤다.** 정책 화면은 룰을 평평한 체크 목록으로만 보여 준다.
  - 저장된 시나리오는 설정(창·키·이름)을 유지하고 체크 해제된 룰만 빠진다. 새로 체크한 룰은 룰 ID를 이름으로 한 시나리오가 되고, 창과 키는 서버 기본값이다.
  - 새 룰 ID가 기존 시나리오 이름과 같으면 이름 중복으로 저장이 422가 되고, 화면에는 "저장하지 못했어요"가 뜬다.
  - 시나리오 편집 UI는 사용자 몫이다.
- **룰이 여러 시나리오에 있을 때의 Ticket 연결과 L2 분류 변경은 별도 이슈로 남았다.**
- **경합 때 기존 Ticket 재사용.** 0104 인덱스가 없어져서, `_insert_ticket`은 이제 트리거가 내는 `ticket_alerts_pkey` 위반을 "이미 만든 Ticket"으로 바꾼다. 이 경로는 0111 전에도 직접 테스트가 없었다. 이번에 두 개를 더했다. 순서대로 겹치는 경우와, 두 번째 INSERT가 첫 트랜잭션 커밋을 기다리는 동시 경우다. 제약 이름을 옛 인덱스 이름으로 바꾸면 두 테스트가 실패하는 것도 확인했다.
- **지우는 경우.** `alert_ids`에서 빠진 알럿은 트리거가, 지운 Ticket의 행은 FK `ON DELETE CASCADE`가 `ticket_alerts`에서 지운다. 그 알럿으로 새 Ticket을 만들 수 있는 것까지 테스트한다(`test_removed_or_deleted_alerts_free_their_ticket_alerts_rows`).
- **에이전트 읽기 역할(`soc_agent_reader`)에는 `ticket_alerts` 권한을 주지 않았다.** 에이전트는 `tickets.alert_ids`만 읽는다.
- **이 PC의 실행 환경.**
  - `.env`의 `DATABASE_URL`은 컨테이너에 없는 DB 이름(`zt_dev`)을 가리킨다. DB 테스트는 같은 서버의 `zt`로 접속해 돌렸다(`export DATABASE_URL="${DATABASE_URL%/*}/zt"`). 테스트는 그 안에 임시 DB를 만들기만 하므로 결과는 같다.
  - `QDRANT_URL`도 `.env`에 없어 `http://127.0.0.1:6333`(compose)으로 주고 돌렸다.
- **이 PC에서 `main`에도 있는 실패.** 기본 `pytest` 5건이 `main`에서도 똑같이 실패한다. `config/local.toml`의 `[tools.allowed]` 때문이다: `test_agent_task_tools` 2건, `test_tools_get_raw`, `test_tools_siem`, `test_tools_ssh`. `test_tools_ssh_host`와 ELK 테스트는 실제 접속 대상이 필요하다.

## 확인 방법

- `uv run ruff format --check .`: 562 files already formatted
- `uv run ruff check .`: All checks passed
- `uv run pytest`: 3033 passed, 5 failed. 5건은 위 local.toml 때문이고 `main`에서도 실패한다.
- `uv run pytest -m "db or qdrant"`(`DATABASE_URL`을 `zt`로 바꿈): 861 passed. qdrant 31 errors와 `test_l2_branch_db` 2 failed는 `QDRANT_URL`이 없어서였다. `QDRANT_URL`을 주고 해당 5개 파일을 다시 돌려 90 passed.
- `frontend/`: `pnpm contracts:check`(37개 일치), `pnpm lint`(오류 0, 경고 1은 기존 `flow-chart.tsx`), `pnpm test`(16 files, 237 tests), `pnpm build` 성공.
- 주요 테스트:
  - `tests/test_scenario_grouping_db.py`: 붙이기, 늦은 알럿, 창 밖·키 다름·다른 시나리오·판정됨·10개 초과, 키 없음·여럿, 동시 처리, `ticket_alerts`·CHECK, 충돌 시 재사용(순서·동시), 빠진 알럿·지운 Ticket의 행 정리
  - `tests/l1/test_l1_scenario_db.py`: 대기, 판정 중 붙음, 요약 제목, 알럿 하나 제목 유지
  - `tests/test_scenario_policy_migration_db.py`: 0111 옮기기, 제약 고정
  - `tests/test_ticketing.py`: 정책 검사, 계약 1~10개
  - `tests/test_ticketing_db.py`: API 모양과 거부
- 샘플: `tests/fixtures/ticketing/scenario_alerts.json`(알럿 8건, 문서용 IP 대역)
