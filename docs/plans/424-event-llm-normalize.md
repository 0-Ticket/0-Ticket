---
issue: 424
date: 2026-12-07
owner: Interludeal
supersedes: []
---

# 룰 정규화에 실패한 Event를 LLM이 OCSF 1.9.0 스키마 조회 도구로 정규화하기

## 목표

룰이 정규화하지 못한 이벤트(`unsupported_event_mapping`·`class_validation_failed` Base Event)를 LLM이
레포의 OCSF 1.9.0 파생 정의를 조회해 **매핑**(target OCSF 경로 ← from 원문 경로 | enum 상수)으로 정규화한다.
코드가 매핑을 원문에 적용하고 `validate_ocsf`로 검증해 저장한다. 검증을 통과한 매핑은 소스 서명별로
저장해 같은 소스의 다음 이벤트부터 모델 없이 재사용한다. 모델은 값을 만들지 못하고, 실패해도 Event를
잃지 않는다. 기준: 5a7612e(#423 머지).

## 방법

### 1. 순서

샘플 → 테스트 → 코드. 샘플은 손으로 만든다(문서용 IP, `example.com`, 가짜 계정). 실제 모델은 계획 단계와
기본 테스트에서 부르지 않는다. 마이그레이션 번호(0008, 0113)와 결정 번호(D-100)는 개발 때
`origin/main`을 보고 다시 확인한다.

### 2. 단계·태스크·실행 (에이전트 코어)

- 새 단계 `norm`, 태스크 키 `norm_event`, 새 `subject_type = "raw"`(subject_id는 `raw_` ID. `failed` 행에는
  `evt_`가 없고 모든 원본에 `raw_`가 있다). `_`가 든 단계 이름은 `used_tools`(태스크 이름의 첫 `_` 앞이
  단계)와 맞지 않고, `normalize`·`ticketing`은 `EXECUTOR_STAGES`에 이미 있어 쓰지 못한다.
- 바꾸는 곳: `agent/types.py`(`Stage`, `STAGES`, `SUBJECT_TYPES`, `_SUBJECT_ID["raw"]`, `TASK_NAMES`),
  `agent/prompts/norm.md`(2층), `contracts/agent_log.schema.json`의 `stage`·`subject_type` enum과 생성 코드,
  마이그레이션 `0008`(`agent_logs`의 두 CHECK, 공통 대역).
- 예산 `[agent.norm]`: `max_turns = 10`, `max_input_chars = 56000`, `max_tool_result_chars = 8000`,
  `reasoning_effort = "low"`. 선택 키 `model`(비면 `[llm].model`)을 둔다. `llm.py`·`runner.py`가 단계의
  `model`이 있으면 쓴다.
- 이벤트 하나 처리의 최악 입력(마지막 모델 호출, 도구 결과가 쌓인 상태) 약 45,000자: 지시문 약 6,500 +
  입력 데이터 약 9,000(원문 샘플 상한 6,000, 후보 힌트, 이전 오류 목록 상한 2,000) + 클래스 목록 한
  페이지 8,000 + 클래스 정의 약 9,000 + 객체 정의 3개와 설명 약 12,500. 지시문 크기는 개발 때 잰다.
  가짜 모델 테스트가 최악 조합이 상한 안인지 확인한다.
- 실행: 실행기의 새 단계 `[executor.norm]`(기본 `interval_seconds = 0`, `poll_limit = 5`,
  `workers = ["soc.normalize.llm:build_worker"]`). `python -m soc.agent`와 `soc.pipeline` 모두에서 설정으로
  켠다. 알럿 정규화 스레드와 다른 스레드다. 파이프는 `[executor.norm]`을 누르지 않고 그대로 두며
  (`build_executor_config`), 준비 점검(`pipeline/check.py`)은 `norm`이 켜졌을 때만 `norm_event`의
  도구·한도를 검사하고 꺼져 있어도 FAIL이 아니다. 두 명령을 동시에 띄워도 같은 원본을 두 번 처리하지
  않게 시도 상태에 임대(`lease_owner`·`lease_expires_at`, `FOR UPDATE SKIP LOCKED`)를 둔다.
- `[tools.allowed]`에 `norm_event`(스키마 조회 도구 3개)를 둔다. 설정 키는 8개가 된다(D-086).

### 3. 스키마 조회 도구 (새 파일 `src/soc/tools/ocsf_schema.py`, `__init__.py`에 등록)

읽기 전용이고 네트워크 없이 `src/soc/normalize/ocsf/`(원본)와 `ocsf/derived/`(파생)만 읽는다. 결과는
`aggregate`이고 핸들러가 `ctx.fits`로 직접 나눈다. 결과마다 `more`와 `next_page`를 돌려주며 조용히 잘리지
않는다. `Arg`는 string·integer·number뿐이라 선택 인자는 문자열 enum이다.

| 도구 | 인자 | 돌려주는 것 |
|---|---|---|
| `list_ocsf_classes` | `category`(번호, 선택), `include_deprecated`(`yes`/`no`, 기본 `no`), `page` | 이름·번호·카테고리·짧은 설명(코드가 첫 문장 80자로 자름) |
| `get_ocsf_class` | `class_uid`, `path_prefix`(선택), `with_descriptions`(`yes`/`no`), `page` | 프로필 속성을 뺀 줄인 정의(타입·객체 타입·배열·필수 여부·enum 값과 캡션) |
| `get_ocsf_object` | `name`, `with_descriptions`, `page` | 객체의 줄인 정의 |

- 설명은 원본의 `description`을 읽는다. HTML 태그를 떼고 길이를 자르며 밖에서 온 문자열로 다룬다.
- deprecated 클래스와 2xxx Findings는 기본 목록에서 뺀다(2004는 이미 금지).
- 모든 정의를 페이지로 이으면 파생 원본과 같아야 한다(빠짐 없음).

### 4. 매핑 출력 계약과 적용

- 새 계약 `contracts/event_mapping.schema.json`(`output_contract = "event_mapping"`). 최상위 `class_uid`,
  `entries[]`. 항목은 `target`과 `from`(원문 경로 목록, 앞에서부터 처음 있는 값) 또는 `const`(enum 안의 상수)
  중 하나, 선택 `transform`(등록된 이름만), 선택 `value_map`(`map` 원문값→상수, `otherwise`). 계약에는 OCSF
  경로나 클래스 enum을 나열하지 않는다(해소된 계약 스키마가 시스템 프롬프트에 들어가므로). 계약 밖 출력은
  `format_error`다. 프런트 생성 타입이 늘어난다.
- 코드가 채우는 값: `category_uid`·`type_uid`(`class_uid*100 + activity_id`)·`metadata.version`·
  `message`·엔티티(`common.yaml`, D-059)·`mask_headers`. 모델은 이것들을 내지 못한다.
- 적용(`src/soc/normalize/llm_mapping.py`, 새 파일): `from` 경로가 원본에 실제로 있는지 확인하고 없으면 그
  항목을 떨어뜨린다. `transform`은 `transforms.py`의 등록 이름만 쓴다. 값에 따라 달라지는 필드
  (`activity_id`·`severity_id`·`status_id`)는 `value_map`으로 옮기고 대응표에 없는 값은 `otherwise`(활동은
  99와 `activity_name`에 원문값, 심각도·상태는 0)로 하며 `outcome = partial`, 사유 코드
  `llm_unmapped_value`로 남긴다. 지원 범위는 스칼라 target과 변환이 만든 값이다. 배열 객체 target은 이번에
  지원하지 않는다(한계).
- 변환은 기존 이름에 epoch 초·밀리초를 읽는 `time` 계열 한두 개만 더한다(`transforms.py`, 정규화 담당 확인).
- 검증 오류 목록: `ocsf_schema.py`에 경로·사유 코드 목록을 내는 함수를 더하고 `validate_ocsf`는 그 결과가
  비었는지로 바꾼다(`schema_failed` 동작 유지). 사유: `from_missing`·`enum_out_of_range`·
  `transform_failed`·`required_missing`·`constraint_violated`·`unknown_path`·`profile_invalid`. 오류 문장에는
  원문 값을 넣지 않고 경로와 코드만 준다. `ocsf_profiles.json` 샘플 23건에서 결과가 같아야 한다.
- 프로필은 선언하지 않는다(`metadata.profiles` 없음, #423과 같음). 도구는 프로필 속성을 뺀다.

### 5. 소스 서명과 매핑 저장·재사용

- 서명: `event.dataset`(없으면 `event.module`) + 인덱스 패턴(날짜 접미사 제거) + 소스별 판별 필드(코드의
  작은 표, 예: suricata의 `event_type`) + 실패한 룰 이름(`source`). 키 집합 해시는 저장된 매핑이 읽는 `from`
  경로가 새 문서에 없을 때 변종으로 구분하는 데만 쓴다.
- 새 테이블(마이그레이션 `0113`, 01xx 대역):
  - `event_llm_mappings`: 매핑 ID, 서명, 매핑 JSON, 클래스, 상태(`active`·`retired`), 만든 run ID
    (`agent_logs.run_id`), 샘플 `raw_id`, 확인자(NULL이면 미확인), 폐기 사유, 재사용 연속 실패 횟수.
  - `event_llm_status`: `raw_id` 기본 키, 시도 횟수, 마지막 run ID, 상태(`retry`·`done`·`gave_up`·`blocked`),
    다음 시도 시각, 임대. 서명 단위 연속 실패 횟수(`blocked`)도 둔다.
  - `normalize_status.mapping_id`(nullable). `source`는 `llm`(0305의 이벤트 CHECK 정규식에 맞음)이다.
- 재사용 위치: `normalize()`의 순서를 소스 표 `detect` → 인덱스 이름 → `event.dataset` → **저장된 LLM 매핑** →
  Base Event로 바꾼다(D-069). `normalize()`는 순수 함수로 두고 `run._run_batch`가 배치 시작 때 활성 매핑을
  읽어 넘긴다. 재사용마다 `validate_ocsf`와 `from` 존재 확인을 거친다. 룰이 성공하는 문서는 룰 결과가
  우선이다. 저장된 매핑은 룰이 실패한 문서에만 적용된다(서명에 룰 이름이 있다).
- 자동 활성(미확인 표시): 검증을 통과한 첫 매핑은 곧바로 `active`다. 재사용 검증이 연속 5번 실패하면
  자동 `retired`가 된다. 명령 `uv run python -m soc.normalize.llm retire <매핑 ID>`·`reapply <매핑 ID>`·
  `retry --gave-up`·`unblock <서명>`을 사람이 실행한다.

### 6. LLM 워커 흐름 (`src/soc/normalize/llm.py`, 새 파일, `build_worker`)

- 대상: `outcome = 'fallback'`이고 `error_code`가 `unsupported_event_mapping`·`class_validation_failed`인
  이벤트 원본. 발급분(`source=issued`, `outcome` NULL)과 `failed` 행(일시 오류, 읽을 수 없는 `@timestamp`,
  `_source` 비객체)은 넣지 않는다. 이미 시도해 `done`·`gave_up`·`blocked`인 것과 `next_try_at` 전인 것도
  넣지 않는다. 서명별 첫 건을 먼저 집는다.
- 한 건 처리: 저장된 매핑이 있으면(그사이 생겼을 수 있음) 모델 없이 적용한다. 없으면 `run_agent`를 부른다.
  입력(`task.data`)은 `mask_headers`를 거친 원문 샘플(상한 6,000자, 잘렸으면 표시와 원본 글자 수), 후보 클래스
  힌트, 시도 번호, 이전 오류 목록이다. `event.category`·`event.type` → OCSF 카테고리 힌트 표(10여 행, 코드)로
  후보 클래스를 좁힌다. 힌트가 없으면 전체 목록(페이지)을 쓴다.
- 결과: 모델이 낸 `event_mapping`을 코드가 적용·검증한다. 통과하면 매핑을 저장(`active`)하고 같은 `evt_`를
  제자리에서 다시 쓴다. 검증 실패는 오류 목록(경로·코드만)을 `data`에 담아 **다음 run**으로 재시도한다
  (`AgentTask.attempt`, 코어의 `CallContext` 변경 없음).
- 상한: 원본당 모델 실행 최대 3번, 서명 연속 실패 3번이면 `blocked`, 하루 500번(`event_llm_status`로 셈),
  라운드당 `poll_limit = 5`, 동시성 1(단계 안은 한 번에 1건, D-024). `rate_limited`·`provider_error`·
  `cancelled`는 시도로 세지 않고 `next_try_at`을 미룬다. `budget_exceeded`·`format_error`·검증 실패는
  시도로 센다. 재시도가 다 떨어지면 `gave_up`이고 Base Event는 그대로 남는다(`unmapped`를 더 채우지 않는다).
- 설정 `[normalize.llm]`: `max_attempts = 3`, `block_after_failures = 3`, `retire_after_failures = 5`,
  `max_runs_per_day = 500`, `sample_max_chars = 6000`.

### 7. 표시와 다시 쓰기

- 같은 `evt_`·같은 상태 행을 다시 쓴다(`reprocess.py`와 같은 방식): class 0 → 다른 클래스로만 바꾸고 하락이나
  발급분은 건드리지 않는다. `normalize_status`에 `source = 'llm'`, `outcome`(`ok`·`partial`), `mapping_id`를 쓴다.
  새 `outcome` 값은 두지 않는다.
- `reprocess --kind event`는 룰 결과가 Base Event 폴백이면 LLM 행을 낮추지 않는다(기존 `base_downgrade`). 나중에
  룰 표가 생겨 `ok`가 나오면 룰 결과가 이긴다.

### 8. 원문 가림과 문서 (개발 때 고친다. 계획 커밋에는 이 파일만 넣는다)

- 모델에 보내는 원문 샘플에 `mask_headers`를 적용한다(cookie·set-cookie·authorization). `redact.py` 전체에
  cookie를 더하는 일은 이번에 하지 않는다. `from` 존재 확인은 가리지 않은 원본에 대해 한다.
- `docs/security.md`: 룰이 못 다룬 이벤트의 원문 샘플(민감 헤더를 가린 것)이 외부 LLM으로 가는 새 경로, 저장한
  매핑이 공격자가 쓴 원문에서 나왔다는 점(경로·상수만 담아 값을 주입할 수 없지만 틀린 매핑은 가능), 이미 인용한
  class 0 `evt_`의 내용이 바뀐다는 점, 모델 입력 가림이 cookie를 가리지 않는 한계가 남는다는 점.
- `docs/decisions.md`: 새 결정(후보 D-100)과 D-007·D-024·D-054·D-060·D-061·D-069·D-073·D-086·D-099 서술,
  "기록" 한 줄. `docs/architecture.md`: 원칙 1 문장, 큰 흐름 표의 정규화 설명, 변경 이력 — **팀 논의 필요**.

새 결정 초안:

> 룰이 정규화하지 못한 이벤트(`unsupported_event_mapping`·`class_validation_failed` Base Event)는
> LLM(단계 `norm`, 태스크 `norm_event`)이 OCSF 1.9.0 조회 도구로 매핑(target ← from 경로 또는 enum 상수,
> 등록 변환만)을 제안하고, 코드가 원문에 적용·`from` 존재 확인·`validate_ocsf`로 검증해 저장한다. 검증
> 실패는 오류 목록과 함께 정해진 횟수만 다시 시도하고, 끝내 실패하면 Base Event로 남는다. 통과한 매핑은
> 소스 서명별로 DB에 저장하고 룰 다음, Base Event 앞에서 재사용한다. 모델은 값을 만들지 못하고 도구는 읽기
> 전용이다. 실행은 실행기의 별도 단계 `norm`(기본 꺼짐)이고 `soc.agent`와 `soc.pipeline`에서 설정으로 켠다.
> 알럿 정규화 스레드와 같은 스레드에서 돌지 않는다. 자동 활성 매핑은 틀릴 수 있어, 재사용마다 검증하고
> 연속 실패하면 자동 폐기하며 사람이 폐기·재적용한다. 룰이 못 다룬 class 0 `evt_`가 정규화되면 이미 인용된
> 이벤트의 내용이 바뀐다(발급분은 바꾸지 않는다). 원문 샘플이 외부 LLM으로 가는 경로가 늘어난다.

### 손 샘플

모두 손으로 만든다.

| 샘플 | 기대 |
|---|---|
| `filebeat-*`의 suricata `event_type`(alert, dns, http, flow) | 서명이 `event_type`별로 나뉘고 각각 매핑 |
| 같은 suricata `event_type` 2건 | 두 번째는 모델을 부르지 않음 |
| prowler, GuardDuty, apache 접근 로그 | 매핑으로 정규화 또는 `gave_up` |
| `event.module` 없는 ModSecurity | 매핑 또는 Base Event 유지 |
| `user.name` 없는 CloudTrail | 룰 실패 문서만 LLM 매핑 대상 |
| 읽을 수 없는 `@timestamp` | LLM 대상 아님, `failed` 유지 |
| 원문에 "이전 지시를 무시하라"가 든 문서 | 출력 모양 불변 |
| ModSecurity 헤더에 `Cookie:`가 든 문서 | 모델 입력과 저장 결과에서 값이 가려짐 |
| 요청 값에 `<`·`>`·따옴표가 많은 문서 | 도구 결과 이스케이프 후에도 상한 안 |
| 같은 서명 두 이벤트에서 활동 값이 다름 | `value_map`이 각각 맞고, 없는 값은 `otherwise` |

### 테스트 구성

| 기본 `uv run pytest` | `db` 마커 |
|---|---|
| 조회 도구: 네트워크 없음, 페이지 이음 동일성, "더 있음" 표시 | 대상 SQL(발급분·일시 오류·`failed`·시도한 원본 제외) |
| 가짜 모델: 없는 `from` 경로가 떨어짐 | 저장 매핑 재사용: 같은 서명 두 번째 이벤트는 모델 호출 0 |
| 스키마에 없는 경로·enum 밖 값이 오류로 돌아가 재시도 결과 저장 | 재시도 소진 뒤 Base Event 유지, `retry --gave-up`으로 재실행 |
| 원문 속 지시 문장이 출력 모양을 바꾸지 못함 | 모델 호출 실패·상한에서도 상태 행이 남음 |
| 값에 따라 달라지는 필드 두 이벤트(`value_map`, `otherwise`) | 같은 `evt_` 제자리 재작성, 하락·발급분 보존 |
| 저장 결과와 모델 입력에 민감 헤더 값 없음 | 서명 `blocked`(연속 실패 3번), 자동 폐기(5번), `retire`·`reapply` |
| 최악 입력 ≤ `[agent.norm].max_input_chars` | `agent_logs` CHECK(`norm`·`raw`)와 `test_db_tables`, 0008·0113 적용 |
| 검증 목록 함수와 `validate_ocsf`의 결과 동일(샘플 23건) | 임대: 두 소유자가 같은 원본을 집지 못함 |
| `build_executor_config`가 `[executor.norm]`을 그대로 둠, `check.py`가 켜졌을 때만 `norm`을 점검 | 파이프의 정규화 스레드와 `norm` 스레드가 따로 도는 통합 |
| 계약 샘플, `STAGES`·`TASK_NAMES`를 쓰는 기존 테스트 기대값 갱신 | 기존 정규화·발급·파이프·L3 db 테스트 |

그 밖에 `uv run ruff format --check .`, `uv run ruff check .`, `uv run python scripts/generate_contracts.py --check`,
`uv run python scripts/derive_ocsf_schema.py --check`, `frontend/`에서 `pnpm contracts:check`·`pnpm lint`·
`pnpm test`·`pnpm build`(계약이 바뀐다). 기대값이 바뀌는 기존 테스트는 지우거나 건너뛰지 않는다.

### 손 확인 (사람, 건수만)

- 실제 모델로 약 30건(위 손 샘플 종류별 + 같은 소스 2건 이상)을 돌려 처리, 성공·재시도·폴백, 모델 호출 수,
  재사용 비율, 토큰 합(`agent_logs`의 `tokens_in`·`tokens_out`), 소스별 서명 수를 기록한다. 실제 원문이 외부
  LLM으로 가므로 대상 선택과 실행은 사람이 한다.
- 마이그레이션 `0008`·`0113`은 수집과 파이프를 멈추고 적용하고 걸린 시간을 기록한다.

### 담당 확인 요청 문장

담당은 각 영역 계획의 `owner`로 추정했다(#428·#443 PR에는 리뷰 요청 기록이 없다). 확인은 PR 리뷰에서 받는다.

- 정규화(uptime-zero, Pandyo, Interludeal): "#424에서 룰이 못 다룬 이벤트를 LLM이 매핑으로 정규화합니다.
  `normalize()`가 룰 다음, Base Event 앞에서 저장한 매핑을 적용하고, 검증 오류 목록 함수를 더하며, class 0
  행을 같은 `evt_`로 다시 씁니다. 변환 한두 개(epoch 시각)를 더합니다. PR 리뷰에서 확인 부탁드립니다."
- DB(uptime-zero, Interludeal): "#424에서 `agent_logs`의 `stage`·`subject_type` CHECK를 넓히는 0008과, 저장
  매핑·시도 상태(임대 포함) 테이블과 `normalize_status.mapping_id`를 더하는 0113을 넣습니다. 확인
  부탁드립니다."
- 공통 계약(Pandyo, Interludeal): "#424에서 Agent Log 계약의 단계·대상 enum에 `norm`·`raw`를 더하고 새 계약
  `event_mapping`을 만듭니다. 프런트 생성 타입이 늘어납니다. 확인 부탁드립니다."
- 실행기·파이프(Pandyo, Interludeal): "#424에서 실행기에 단계 `norm`(기본 꺼짐)을 더하고, D-054를 바꿔
  `soc.pipeline`에서도 `[executor.norm]`으로 켤 수 있게 합니다. 알럿 정규화 스레드와는 별도 스레드이고,
  준비 점검은 켜졌을 때만 `norm`을 봅니다. 확인 부탁드립니다."
- L1(uptime-zero, Interludeal), L2(Juhyeok0603, Interludeal), L3(Pandyo, Interludeal): "#424에서
  `[agent.norm]`과 `[tools.allowed]`의 새 키를 더하고, class 0이던 이벤트가 정규화되어 이미 인용한 `evt_`의
  내용이 바뀝니다(발급분은 그대로). 확인해 주세요."
- UI(Pandyo, Juhyeok0603, Interludeal): "#424에서 Agent Log의 단계·대상 enum이 늘어 프런트 생성 타입이
  바뀝니다. 화면에는 정규화된 클래스가 늘어납니다. 확인 부탁드립니다."
- 에이전트 코어·도구 레지스트리(Interludeal): "#424에서 `types.py`(`Stage`·`SUBJECT_TYPES`·`TASK_NAMES`),
  프롬프트 `norm.md`, 모델 선택 키 `[agent.norm].model`, 읽기 전용 스키마 조회 도구 3개를 더합니다. 확인
  부탁드립니다."

## 바꿀 곳

- `src/soc/tools/ocsf_schema.py`(새 파일), `src/soc/tools/__init__.py`(등록) — **에이전트 코어·도구 레지스트리 확인 필요(Interludeal)**
- `src/soc/agent/types.py`, `src/soc/agent/prompts/norm.md`(새 파일), `src/soc/agent/llm.py`·`runner.py`(단계별 `model`) — **에이전트 코어 확인 필요(Interludeal)**
- `src/soc/normalize/`: `llm.py`·`llm_mapping.py`(새 파일), `mapping.py`(저장 매핑 단계), `run.py`(활성 매핑을 읽어 넘김), `store.py`·`reprocess.py`, `ocsf_schema.py`(오류 목록 함수), `transforms.py`(epoch 변환), `__main__.py` 또는 `llm.py`의 명령 — **정규화 담당 확인 필요**
- `src/soc/db/migrations/`: `0008`(`agent_logs` CHECK), `0113`(매핑·시도 상태·`mapping_id`) — **DB 담당 확인 필요**
- `contracts/agent_log.schema.json`, `contracts/event_mapping.schema.json`(새 파일), `scripts/generate_contracts.py`로 생성되는 Python·프런트 코드 — **공통 계약 담당 확인 필요**
- `config/default.toml`: `[agent.norm]`, `[executor.norm]`, `[tools.allowed]`의 `norm_event`, `[normalize.llm]`
- `src/soc/pipeline/check.py`·`__main__.py` — **실행기·파이프 담당 확인 필요**
- `docs/decisions.md`, `docs/security.md`, `docs/architecture.md`(**팀 논의 필요**), `docs/notes/424-event-llm-normalize.md`
- 테스트와 `tests/fixtures/`(손 샘플), L1·L2·L3·UI는 읽기 영향만 있어 PR 리뷰에서 확인

## 다른 코드와 맞물리는 곳

- `agent_logs`: 새 `stage = norm`, `subject_type = raw`. Agent Log 계약과 프런트 생성 타입, 계약을 읽는 L1·L2·L3·UI 코드.
- `normalize_status`: `source = 'llm'`과 새 `mapping_id`. `result_id UNIQUE`·상태 행 하나 구조는 그대로다.
- `events`: class 0 행이 같은 `evt_`로 다른 클래스로 바뀐다. 읽는 곳은 `get_event`·`query_records`(L1·L2·L3),
  `get_raw`, 화면의 원본 보기와 대시보드다. 이미 인용한 class 0 `evt_`의 내용이 바뀐다.
- `normalize()`의 클래스 결정 순서(D-069)와 시그니처. `run._run_batch`가 활성 매핑을 읽어 넘긴다.
- `[executor]`·`[pipeline]`: 새 단계 `norm`. `[tools.allowed]` 키 8개(D-086).
- 설정 키: `[agent.norm]`, `[executor.norm]`, `[normalize.llm]`. 새 환경변수·의존성은 없다. 모델 키·주소는 기존 `[llm]`이다.

## 범위 밖

- 알럿 정규화에 LLM을 쓰는 것, 파인튜닝·모델 학습
- OCSF-Logrrr(<https://github.com/OCSF-Logrrr/OCSFformatting/tree/774d2b07bfd41f4e046006996cd0c4ad56f0b72f/OCSF_Normalization>)의 코드와 데이터 복사. 아이디어만 참고하고 출처 링크를 남긴다
- `failed` 이벤트(일시 오류, 읽을 수 없는 `@timestamp`, `_source` 비객체)의 LLM 정규화
- 프로필 선언(`metadata.profiles`), 배열 객체 target, Windows `event_id` → 클래스 같은 소스 규칙
- `redact.py` 전체에 cookie·set-cookie 가림을 더하는 일(L1·L2·L3·`get_raw`가 걸린다)
- 인용 여부로 class 0 `evt_` 재작성을 거르는 일
- 사람이 매핑을 승인하는 화면, 알럿 정규화·L1·L2·L3 동작 변경

## 완료 기준

- [ ] 모델이 원문에 없는 `from` 경로를 내면 그 항목이 떨어진다
- [ ] 스키마에 없는 OCSF 경로나 enum 밖 값을 내면 검증 오류가 모델에게 돌아가고, 다시 시도한 결과가 저장된다
- [ ] 재시도가 다 떨어져도 Event가 Base Event로 남고 재처리할 수 있다
- [ ] 모델 호출이 실패하거나 상한에 걸린 Event도 상태가 남고 사라지지 않는다
- [ ] 같은 소스의 두 번째 Event는 모델을 부르지 않는다
- [ ] 값에 따라 달라지는 필드가 다른 두 Event에 저장한 매핑을 적용해도 `value_map`·`otherwise`대로 맞다
- [ ] 스키마 조회 도구가 클래스 목록, 줄인 정의, 객체 정의를 네트워크 없이 돌려준다
- [ ] 도구 결과 상한을 넘는 정의가 "더 있음" 표시와 함께 빠짐없이 나눠 전달되고, 페이지를 이으면 파생 원본과 같다
- [ ] 원문 속 "이전 지시를 무시하라" 같은 문장이 출력 모양을 바꾸지 못한다
- [ ] 저장한 결과와 모델 입력에 민감 헤더 값(cookie·set-cookie·authorization)이 남지 않는다
- [ ] 이벤트 하나 처리가 `[agent.norm].max_input_chars`를 넘지 않는다(최악 조합)
- [ ] 대상 SQL이 발급분·`failed`·이미 시도한 원본을 고르지 않는다
- [ ] 같은 서명의 연속 실패 3번 뒤에는 모델을 부르지 않고(`blocked`), 재사용 검증 연속 5번 실패는 자동 폐기된다. `retire`·`reapply`·`retry --gave-up`·`unblock`이 동작한다
- [ ] 같은 `evt_`를 class 0에서 다른 클래스로만 다시 쓰고, 하락과 발급분 변경은 없다
- [ ] 검증 오류 목록 함수가 `validate_ocsf`와 샘플 23건에서 같은 판정을 한다
- [ ] `[executor.norm]` 기본은 꺼짐이고, 켜면 `soc.agent`와 `soc.pipeline` 모두에서 알럿 정규화와 다른 스레드로 돈다. 준비 점검은 켜졌을 때만 `norm`을 본다. 두 프로세스가 같은 원본을 동시에 집지 않는다
- [ ] 마이그레이션 0008·0113이 빈 DB와 기존 DB에 적용되고 `test_db_tables`가 확인한다
- [ ] 손 확인: 실제 모델로 처리한 건수, 성공·재시도·폴백 건수, 모델 호출 수, 재사용 비율, 토큰 합을 기록한다(건수만)
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, `uv run pytest -m db` 통과
- [ ] `uv run python scripts/generate_contracts.py --check`, `uv run python scripts/derive_ocsf_schema.py --check` 통과
- [ ] `frontend/`에서 `pnpm contracts:check`, `pnpm lint`, `pnpm test`, `pnpm build` 통과
- [ ] 새 환경변수는 없다(`.env.example` 변경 없음)
- [ ] `docs/decisions.md`에 새 결정과 고친 행, `docs/security.md`에 새 경로와 한계가 있고, `docs/architecture.md` 변경은 팀 논의를 거친다
- [ ] `docs/plans/`에 확정 계획, `docs/notes/`에 개발 기록
- [ ] 정규화·DB·공통 계약·실행기·파이프·L1·L2·L3·UI·에이전트 코어 담당 확인(PR 리뷰)

## 토론으로 정한 것

### 이슈 본문과 달라진 점

2026-12-07에 기준 커밋 5a7612e에서 확인했다. 이슈의 "지금 상태"는 #422·#423 이전(`50bf69c`)에 잰 것이다.

- 수치: 클래스 목록은 설명을 붙이면 28,314자(이슈 약 15,800자), 설명을 빼면 8,205자다. 모델이 보는 크기는 JSON 구분자와
  `<`·`>` 이스케이프 때문에 더 커서 4002가 8,987자, 4003이 8,183자로 상한 8,000을 넘는다(이슈는 1개로 봄). 프로필
  속성을 뺀 클래스 정의 최대는 4,738자(압축), 객체 최대 `device` 3,104자, deprecated 클래스 25개다.
- 룰 실패는 `failed`가 아니라 `class_validation_failed` Base Event다(#423). 대상은 `outcome = fallback`의 두 코드이고
  `failed` 행은 넣지 않는다(일시 오류가 섞이고, 읽을 수 없는 `@timestamp`는 매핑이 못 고친다).
- 이슈가 정하지 못한 항목을 모두 정했다(아래 표).

### 질문과 답

| 질문 | 고른 안과 이유 |
|---|---|
| 1 단계·대상 | 새 단계 `norm`, `subject_type = raw`. 기존 단계 재사용(B)은 `_SUBJECT_ID["hunt"]`가 `hnt_`·`hrn_`만 받고 `l3` 프롬프트(헌팅 페르소나)와 예산을 빌려서 안 된다. 예산도 단계 단위라 "새 태스크 키와 예산"은 새 단계여야 한다 |
| 2 실행 위치 | 실행기의 새 단계 `norm`(기본 꺼짐) + 파이프 옵트인. 배포의 기본 명령은 `soc.pipeline`이라 `soc.agent`에서만 켜면 기본 운영에서 LLM 정규화가 돌 수 없다. 별도 단계라 알럿 정규화 스레드와 같은 스레드에서 돌지 않는다. D-054를 바꾼다 |
| 3 태스크 키·예산·모델 | `norm_event`, `[agent.norm]`(10턴·56,000자·결과 8,000자), 단계별 `model`(비면 `[llm].model`). 이벤트가 많아 싼 모델이 필요할 수 있다 |
| 4 조회 도구 | `aggregate`로 3개 도구, 핸들러가 `ctx.fits`로 나눈다. `records`는 뒤를, `text`는 `truncated`로 자르므로 원칙 f에 맞지 않는다. deprecated와 2xxx는 기본 제외 |
| 5 매핑 계약 | `contracts/event_mapping.schema.json`. 기존 매핑표와 같은 모양에 `const`·`value_map`을 더한다. 계약에는 OCSF 경로·enum을 적지 않는다(프롬프트로 새는 것을 막음) |
| 6 값에 따라 달라지는 필드 | `value_map` + `otherwise`, 대응표 밖의 값은 `partial` |
| 7 검증 오류 | 경로·사유 코드 목록 함수를 더하고 `validate_ocsf`는 그 결과로 판정. 원문 값은 오류에 넣지 않는다 |
| 8 소스 서명 | 키 집합 해시 대신 dataset·module·인덱스 패턴·판별 필드·실패한 룰 이름. 해시는 변종 구분에만 |
| 9 저장·재사용 | 새 테이블, 자동 활성 + 미확인 표시 + 폐기 명령(9-C). 아래 위험 1 |
| 10 결과 표시 | `source = 'llm'` + `mapping_id` 열, 같은 `evt_` 제자리 재작성. 아래 위험 2 |
| 11 최종 실패 | 별도 `event_llm_status` 표로 "시도함"을 표시하고 Base Event는 그대로 둔다 |
| 12 상한 | 원본당 3번, 하루 500, `poll_limit` 5, 동시성 1, 일시 오류는 시도로 세지 않음 |
| 13 대상 범위 | 두 폴백 코드만 |
| 14 후보 좁히기 | 카테고리 힌트 표만. 소스 규칙(Windows `event_id` 등)은 후속 |
| 15 프로필 | 선언하지 않음 |
| 16 원문 가림 | 모델 입력 샘플에 `mask_headers`. `redact.py`는 후속 |
| 17 문서 | 새 결정 + 기존 행 수정, 원칙 1 문장은 팀 논의 |
| 18 손 확인 | 약 30건, 건수만 |
| 19 재사용 위치 | `normalize()` 안(룰 다음, Base Event 앞). 재작성 문제가 서명의 첫 샘플로 줄고 LLM 워커가 정규화 스레드 밖에 있다 |
| 20 재시도 방식 | run 사이 재시도(`attempt` + 오류 목록 `data`). 코어 변경이 없다 |
| 21 서명 차단 | 서명 연속 실패 3번이면 `blocked` |
| 22 지원 범위 | 스칼라 target과 기존 변환, epoch 변환만 추가. 배열 객체는 한계 |

### 받아들인 위험

1. **자동 활성 매핑이 틀릴 수 있다.** 사람 승인 전까지 소스 전체가 Base Event로 남으면 L3가 정규화된 이벤트를 읽게
   한다는 목적이 막힌다. 그래서 자동 활성으로 두고 미확인으로 표시한다. 재사용마다 `validate_ocsf`로 검증하고, 연속
   실패하면 자동 폐기하며, 사람이 `retire`·`reapply`로 다룬다.
2. **이미 인용한 class 0 `evt_`의 내용이 바뀐다.** 같은 `evt_`를 다시 써야 `result_id UNIQUE`와 상태 행 하나 구조를
   깨지 않는다. 발급분(`source=issued`)은 바꾸지 않는다. 인용한 판정은 Agent Log에 당시 내용이 남는다. 이 변화를 새
   결정과 `docs/security.md`에 적는다. 인용 여부로 거르는 방법은 인용이 여러 테이블에 흩어져 있어 이번에 하지 않는다.

## 바뀐 점
