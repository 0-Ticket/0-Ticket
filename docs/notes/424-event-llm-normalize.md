---
issue: 424
date: 2026-12-07
owner: Interludeal
plan: 424-event-llm-normalize.md
supersedes: []
---

# 룰이 못 다룬 이벤트를 LLM이 OCSF 매핑으로 정규화함

## 한 일

룰이 정규화하지 못해 Base Event(0)에 남은 이벤트(`unsupported_event_mapping`·`class_validation_failed`)를
LLM이 정규화한다. 새 단계 `norm`(태스크 `norm_event`, 대상 `raw_` ID)의 run이 OCSF 1.9.0 스키마 조회 도구
3개(`list_ocsf_classes`·`get_ocsf_class`·`get_ocsf_object`)로 정의를 읽고 **매핑**(target OCSF 경로 ← from 원문
경로, 또는 enum 속성의 상수, 등록 변환, 원문 값 → enum 대응표)을 낸다. 코드가 원문에 적용하고
`ocsf_violations`로 검사한 결과만 저장한다. 검증을 통과한 매핑은 소스 서명별로 `event_llm_mappings`에 자동
활성(미확인)으로 저장되고, `normalize()`가 룰 다음·Base Event 앞에서 모델 없이 재사용한다. 같은 `evt_`를
class 0에서 다른 클래스로만 다시 쓴다. 실행은 실행기의 별도 단계 `[executor.norm]`(기본 꺼짐)이고
`soc.agent`와 `soc.pipeline`에서 설정으로 켠다. 모델은 #446의 LLM 설정에서 `norm_event` 작업에 연결한 LLM이고,
연결 전에는 이 단계가 대기한다. 결정은 D-102다.

## 만든 것

| 커밋 | 내용 |
|---|---|
| ① `ocsf_violations` | 검증기가 어긴 곳을 경로·사유 코드 목록으로 낸다. `validate_ocsf`는 그 목록이 비었는지로 판정한다(같은 검사 하나) |
| ② 스키마 조회 도구 | `src/soc/tools/ocsf_schema.py`. `aggregate` 결과를 `ctx.fits`로 쪽으로 나눈다(`more`·`next_page`) |
| ③ 코어 | 단계 `norm`·태스크 `norm_event`·대상 `raw`, `[agent.norm]`, `[tools.allowed] norm_event`, 마이그레이션 0009(처음 번호 0008), Agent Log 계약. 처음에 더한 단계별 모델 키는 ⑩에서 뺐다 |
| ④ 매핑 | `event_mapping` 계약, `llm_mapping.py`(서명·정적 검사·적용·재사용), `normalize(raw, mappings)`, 0113, 재처리 |
| ⑤ 워커 | `normalize/llm.py`: 대상 선택, 재시도, 임대, 서명 차단, 하루 상한, `python -m soc.normalize.llm` 명령 |
| ⑥ 실행기·파이프 | 파이프가 `[executor.norm]`을 누르지 않는다. 준비 점검은 켜졌을 때만 `norm`을 본다 |
| ⑦ 프롬프트 | `prompts/norm.md`, epoch 변환 `epoch_s`·`epoch_ms`, 가짜 모델 통합 테스트 |
| ⑧ 문서 | `decisions.md`(D-102와 고친 행), `security.md`, `architecture.md`(팀 논의 필요), 이 기록 |
| ⑨ 번호 이동 | #446 때문에 마이그레이션 0008 → 0009, 결정 D-101 → D-102(#424가 쓴 줄만) |
| ⑩ 모델 선택 | 단계별 모델 키와 `stage_config()`를 없애고 `norm_event`를 #446의 LLM 슬롯(8번째 작업)으로 둔다 |

## 계획과 달라진 점

- **번호가 두 번 밀렸다. 마이그레이션 0008 → 0009, 결정 D-100 → D-101 → D-102.** 계획 파일의 후보 번호(0008·0113,
  D-100)는 고치지 않았다(지난 계획은 고쳐 쓰지 않는다). 개발 중 `origin/main`이 두 번 움직였다.
  - 2026-12-07 #442(#444)가 L2 분류 규칙을 D-100으로 먼저 써서 이 이슈의 결정을 D-101로 옮겼다(2162e44로 rebase).
    #442의 D-100 행과 그 기록은 그대로 두었다.
  - 같은 날 #446이 `0008_llm_settings.sql`과 D-101(키 암호화)을 먼저 써서(1d0be32로 rebase) #424의 `agent_logs` CHECK
    마이그레이션을 `0009_agent_log_norm.sql`로, 결정을 D-102로 옮겼다. `0113`은 그대로다. 파일 이름, `test_db_tables`,
    `tests/test_agent_log_norm_db.py`, 주석, 문서에서 #424가 쓴 줄만 바꿨고 #446의 `0008`·D-101 줄은 그대로다
    (`git grep`으로 확인).
- **모델 선택을 #446 방식으로 바꿨다(계획의 `[agent.norm].model`을 대체).** 계획 "방법" 2는 단계별 모델 설정 키와
  `stage_config()`로 정했으나, #446이 모델을 설정 파일이 아니라 DB의 LLM 슬롯으로 옮겼다(`[llm].model`도 없다). 그래서
  `[agent.norm].model`과 `stage_config()`를 없앴다. `norm_event`는 `TASK_NAMES`에 있으므로 LLM 설정의 8번째 작업이다
  (슬롯 이름은 코드가 `TASK_NAMES`로 검사하므로 마이그레이션은 필요 없다). 실행기용 워커 표 `llm_store.WORKERS`에
  `event_llm`(단계 `norm`, 작업 `norm_event`)을 더했다. 결과:
  - `norm_event`에 LLM이 연결되지 않았으면 #446의 다른 워커처럼 `norm` 워커는 대기한다. 원본을 집지 않으므로 시도
    횟수는 오르지 않고 `gave_up`·차단도 되지 않는다. 직접 `run_agent`가 불려도 `provider_error`(일시 오류)라 시도로 세지
    않는다(`tests/normalize/test_llm_worker_db.py`).
  - 준비 점검은 `norm`을 켰을 때만 `norm_event`를 본다. 비어 있으면 LLM 점검은 SKIP(FAIL 아님)이고, 연결돼 있는데
    호출이 실패하면 FAIL이다(#446 규칙).
  - D-009의 "작업 이름 7개"를 8개로 고쳤고, D-086의 키는 이미 여덟 개다. D-102가 D-009·D-086을 가리킨다.
- **사유 코드를 더했다.** 검증기 사유 코드에 `type_mismatch`(타입·배열 여부)와 `unknown_class`를 더했다(계획의
  일곱 개는 매핑 계층까지 합친 이름이다). 매핑 계층 코드는 `from_missing`·`transform_failed`·
  `transform_unknown`·`entry_invalid`·`target_not_allowed`·`target_conflict`다.
- **`const`는 enum 속성에만 쓴다.** 계획 계약 설명에는 "고정 문자열"도 있었으나, 아무 문자열이나 상수로 쓰면
  모델이 값을 지어낼 수 있어 정적 검사(`entry_invalid`)로 막았다. 계획 "방법" 4의 "enum 안의 상수"와 같다.
- **`normalize(raw, mappings)`는 활성 매핑이 있을 때만 두 번째 인자를 준다.** 기존 테스트가 `normalize`를 한
  인자짜리 가짜로 바꿔 끼운다. 매핑이 없으면 `normalize(raw)` 그대로 부른다.
- **룰 결과가 최종 검증에서 떨어질 때도 저장한 매핑을 먼저 쓴다.** `checked_result(…, mappings)`: 룰이 낸 결과가
  OCSF·계약 검증에서 떨어지면(6003이 `actor`를 못 채운 경우) 그 룰 이름의 저장 매핑을 쓰고, LLM 결과가 최종
  검증에서 떨어지면 그 매핑의 실패로 기록하고 룰만으로 Base Event로 돌아간다.
- **`uses`는 성공·실패를 모두 센다.** 재사용을 시도한 횟수이고 `consecutive_failures`가 연속 실패다. 같은 `evt_`를
  다시 쓸 때(`reprocess_event`)도 센다.
- **`gave_up`이 `blocked`보다 먼저다.** 한 원본이 시도를 다 쓴 순간 서명의 연속 실패도 한도에 이르면 그 원본은
  `gave_up`이고 서명은 차단된다(원본의 `blocked`가 아니다). `retry --gave-up`은 그 서명의 차단도 함께 푼다.
- **테이블이 하나 더 있다.** 계획의 두 표에 서명별 연속 실패를 세는 `event_llm_signatures`(0113)와 하루 상한을
  세는 `agent_logs_norm_started_idx` 인덱스를 더했다. 시도 표의 열 이름은 `last_errors`다.
- **`mapping.py`의 `_event`가 `severity_id`를 받는다.** 룰은 1이고 매핑이 정한다. `message`는 매핑이 낸 값을 먼저
  쓴다(룰은 `message`를 내지 않아 그대로다).
- **`reprocess_event()`를 더했다.** 워커·`reapply`가 한 원본을 같은 규칙(하락·발급분 건너뜀)으로 다시 쓴다.
  `_EVENT_CURRENT`에 `source IS DISTINCT FROM 'issued'`를 더해 직접 부를 때도 발급분을 건드리지 않는다.
- **도구 등록 순서.** `default_registry()`에서 OCSF 도구 3개를 AWS 도구 앞에 뒀다(`test_tools_aws`가 AWS
  스크립트 도구가 마지막이라고 본다).
- **epoch 변환 이름은 `epoch_s`·`epoch_ms`다.** 2000-01-01~2100-01-01 밖은 읽지 못하는 값이다(초와 밀리초를
  헷갈린 값을 거른다).
- **기존 테스트의 기대값을 바꿨다**(지우거나 건너뛴 것은 없다): `test_tools_registry`의 도구 이름 목록,
  `test_pipeline_config`의 기본 `[executor]` 단계 집합, `test_db_tables`의 마이그레이션·표 목록,
  `tests/contract_samples.py`의 계약 이름.
- **`test_contracts`의 왕복 비교는 `event_mapping`에만 느슨하다.** `test_valid_samples_pass_without_losing_fields`는
  계약 검증을 통과한 모델을 `model_dump`해 샘플과 같은지 본다. `event_mapping`은 (1) 항목마다 `from`과 `const` 중 하나만
  쓰므로 안 쓴 선택 필드(`from`·`const`·`transform`·`value_map`)가 생성 모델에서 None으로 채워지고, (2) JSON 키 `from`이
  파이썬 예약어라 필드 이름이 `from_`(별칭 `from`)이어서 기본 덤프와 샘플이 다르다. 그래서 `LENIENT_ROUNDTRIP = {"event_mapping"}`
  에만 `by_alias=True`로 덤프하고 입력에 없고 None인 키만 빼고 비교한다. 다른 계약은 원래의 엄격한 비교 그대로다
  (`origin/main`과 같은 코드 경로). 이 계약에서도 값이 있는 키가 더해지거나 사라지면 잡힌다. 놓치는 것은 "입력에
  없는 선택 필드가 None으로 더해지는 변화"뿐이고, 이 계약의 선택 필드는 모두 그런 필드다. 계약 담당 확인 대상이 늘지
  않도록 계약 파일은 그대로 두고 테스트만 좁혔다.

## 다음 사람이 알아야 할 것

- **rebase.** `origin/main` 1d0be32(#446)에 rebase했다(그 앞은 2162e44, #442). #442는 `docs/decisions.md`(D-100, 기록)와
  L2 분류 워커만 바꿔 충돌은 기록 절 한 곳이었다. #446은 LLM 설정을 DB로 옮겨 `runner.py`(모델 선택), 마이그레이션
  번호, `decisions.md`(D-054·기록 절), `architecture.md`(변경 이력), `test_db_tables.py`에서 충돌했다. #446 쪽을 기준으로
  살리고 #424 변경을 그 위에 얹었다.
- **켜는 법.** (1) admin이 LLM 설정 API로 `norm_event` 슬롯에 LLM을 연결한다(마이그레이션 0009·0113을 적용하고
  `LLM_MASTER_KEY`가 있어야 한다). (2) `config/local.toml`에 `[executor.norm] interval_seconds = 60`을 적고 환경변수
  `DATABASE_URL`이 있어야 한다. `python -m soc.agent`와 `python -m soc.pipeline` 둘 다 이 값으로 켠다. 슬롯이 비어 있으면
  `norm` 워커는 기다리기만 한다. 한도는 `[normalize.llm]`이다. 개발 DB에는 `python -m soc.agent.dev_llm_seed`가 모든 작업
  (`norm_event` 포함)에 같은 LLM을 연결한다.
- **LLM 설정의 상태 응답이 달라진다.** `/api/llm/status`의 `slots`가 8개, `missing`에 `norm_event`가 더해지고
  `workers`에 `event_llm`(단계 `norm`)이 나온다. `norm`을 켜지 않은 배포에서도 `norm_event`가 `missing`으로 보인다
  (이 값은 필요한 작업만 알려 주고 실행 여부는 알려 주지 않는다, #446). 프런트 LLM 설정 화면(#447)은 아직 없고,
  생성 타입의 `stage`·`key`는 문자열이라 이 변경으로 `frontend/`에 하드코딩된 목록은 없다. #447이 슬롯 목록을
  하드코딩하면 8번째를 빠뜨리지 않아야 한다.
- **마이그레이션.** `0009`(공통 대역, #446이 0008을 써서 번호를 옮겼다)는 이미 0313까지 적용한 DB에서 "더 큰 번호 뒤에 적용한다"는 경고를 내고 정상이다.
  `0113`은 새 표 3개와 `normalize_status.mapping_id`, `agent_logs_norm_started_idx`를 만든다. 서버는 수집과
  파이프를 멈추고 적용하고 걸린 시간을 기록한다(`agent_logs`의 부분 인덱스).
- **자동 활성 매핑은 사람이 보지 않은 것이다.** `python -m soc.normalize.llm list`가 `확인=아니오`로 보여 준다.
  `review <ID> <이름>`으로 확인 표시, `retire <ID>`로 폐기, `reapply <ID>`로 그 매핑이 만든 행을 다시 정규화한다.
  폐기해도 이미 쓴 행은 Base Event로 낮추지 않는다(하락 방지). 틀린 행을 고치려면 새 매핑이 생긴 뒤 `reapply`한다.
- **한계.** 배열 속성은 target으로 쓰지 못한다. 프로필은 선언하지 않는다(도구도 프로필 속성을 뺀다).
  `failed` 이벤트(`@timestamp`를 읽을 수 없음 등)는 대상이 아니다. 원문 샘플은 최대 `sample_max_chars`(6,000자)이고
  자르면 `document_truncated`·`document_chars`를 준다. `value_map`은 대소문자만 무시하고 정확히 맞춘다.
  원문에 없던 값은 `otherwise`(활동은 99와 `activity_name`)라서 `partial`·`llm_unmapped_value`가 된다.
- **서명.** 실패한 룰 이름 + `event.dataset`(없으면 `event.module`) + 인덱스 패턴(`.ds-`와 날짜 접미사를 뗀 것) +
  판별 필드(지금은 `suricata.eve`의 `suricata.eve.event_type`뿐, `llm_mapping._DISCRIMINATORS`)다. 같은 서명인데 문서
  모양이 달라 저장 매핑이 맞지 않으면 그 문서가 키 집합 해시 변종 매핑을 새로 배운다. 판별 필드를 더하려면
  `_DISCRIMINATORS`에 더한다.
- **임대와 두 프로세스.** `event_llm_status`의 임대(`lease_owner`·`lease_expires_at`)가 같은 원본을 두 프로세스가
  동시에 집지 못하게 한다. 임대 시간은 `[normalize.llm] lease_seconds`(600초)다. 하루 모델 실행 상한은
  `agent_logs`의 `stage = 'norm'`인 `run_id` 수로 센다(같은 DB를 보는 프로세스의 합).
- **원문 샘플이 외부 LLM으로 간다.** `mask_headers`로 cookie·set-cookie·authorization을 가린 사본이지만 본문·URL 속
  토큰은 그대로다(`docs/security.md`). `redact.py` 전체에 cookie를 더하는 일은 하지 않았다(후속, 별도 안건).
- **이미 인용한 class 0 `evt_`가 바뀐다.** 인용한 run의 Agent Log에는 당시 내용이 남지만 `get_event`로 지금 읽으면
  다르다. 발급분(`issued`)은 건드리지 않는다(`docs/security.md`, D-102).
- **`docs/architecture.md` 변경은 팀 논의가 필요하다**(원칙 1의 문장, 큰 흐름, 변경 이력).
- **낡은 설명.** `src/soc/agent/prompts/base.md` 6번("로그는 DB에 미리 들어 있지 않다")은 #423 뒤에도 그대로다.
  이 이슈가 손대지 않았다(norm 단계에는 영향이 없다).
- **지시문 실측.** 계획의 추정은 약 6,500자였다. 실제 `compose_instructions`(base + norm + 계약 요약·스키마)는
  4,647자다. 계획의 최악 입력(원문 샘플 상한 6,000자, 오류 목록 20개, 클래스 목록 한 쪽, 4002 정의 + 설명 쪽,
  객체 3개 `device`·`osint`·`url`)에서 마지막 모델 호출 입력은 47,854자이고 `[agent.norm].max_input_chars`는
  56,000자다(`tests/test_agent_norm_run.py`). 모델이 여러 클래스와 설명 쪽을 더 읽으면 넘을 수 있고, 그러면
  `budget_exceeded`로 끝나 시도로 센다.
- **OCSF-Logrrr.** 참고한 아이디어: 확실한 소스 규칙을 먼저 쓰고 점수로 클래스를 정하는 2단계 판별, 클래스별 줄인
  정의를 모델에 주는 방식, Windows `event_id` → 클래스 아이디어(이번에는 쓰지 않았다). 코드와
  `class_schemas/`·`keyword_table.json`은 복사하지 않았다. 출처:
  <https://github.com/OCSF-Logrrr/OCSFformatting/tree/774d2b07bfd41f4e046006996cd0c4ad56f0b72f/OCSF_Normalization>
- **확인하지 못한 것.** 실제 모델 API, 실제 ELK, 공용·개발 DB에 0009·0113 적용, PostgreSQL 17.6(로컬은
  `postgres:16-alpine`), Qdrant 마커 테스트, 계획의 "손 확인"(실제 모델로 처리한 건수)은 사람이 한다.

## 확인 방법

2026-12-07, Windows, `PYTHONUTF8=1`. 아래는 `origin/main` 1d0be32(#446)로 rebase하고 번호를 0009·D-102로 옮기고 모델 선택을 LLM 슬롯으로 바꾼 뒤의
결과다. 실제 모델·ELK·공용 DB·개발 DB는 쓰지 않았다.

- `uv run ruff format --check .`(635개 통과), `uv run ruff check .`: 통과.
- `uv run pytest`: 3,880 통과, 0 실패(1,050개 제외). #446 기록의 기본 실행은 3,723이었다.
- `uv run python scripts/generate_contracts.py --check`, `uv run python scripts/derive_ocsf_schema.py --check`, `uv run python scripts/export_api_schemas.py --check`: 통과.
- `frontend/`(corepack pnpm 11.9.0, 네트워크 끔): `contracts:check`(42개 일치), `test` 262 통과, `build` 통과. `lint`는
  `eslint` 오류 0(기존 경고 1)이다. `prettier --check .`는 작업 폴더가 CRLF라 이 이슈가 손대지 않은 파일까지 79개를
  지적한다(#422 기록과 같다). 커밋한 `frontend/`를 내보내 줄바꿈을 LF로 바꾼 사본은 `prettier --check .`를 통과했다. `test`는 이번에는 한 번에
  262건이 통과했다(db 테스트와 겹치면 `ticket-detail.test.tsx` 한 건이 시간 초과로 실패한 적이 있다). `contracts:check`는
  rebase로 작업 폴더의 생성 파일이 CRLF로 다시 쓰여 "차이"로 나왔고(`git ls-files --eol`은 인덱스 LF),
  `node scripts/generate.mjs`로 다시 만들면 42개 일치하고 `git diff`는 비어 있다(작업 폴더의 `M` 표시는 줄바꿈뿐이다).
- db(임시 컨테이너 `soc424-pg`, `postgres:16-alpine`, 끝나고 삭제): `PYTHONUTF8=1 uv run pytest -m "db and not qdrant"`
  **996 통과, 0 실패**(24분. 띄우기 전·후 `df -h .` 여유 5.1G, 컨테이너는 지웠다). 이 이슈의 db 테스트:

  | 파일 | 통과 |
  |---|---|
  | `tests/normalize/test_llm_mapping_db.py`(표 제약, 저장 매핑 재사용, 자동 폐기, 같은 `evt_` 다시 쓰기, 발급분, 하락 방지) | 11 |
  | `tests/normalize/test_llm_worker_db.py`(대상 SQL, 서명 대표, 재사용, 재시도, 상한, 임대, 차단, 명령, 슬롯 미연결 대기) | 20 |
  | `tests/test_agent_log_norm_db.py`(0009·0113을 0313·0112까지 적용한 DB에 늦게 적용, CHECK) | 3 |
  | `tests/test_db_tables.py`(마이그레이션·표 목록) | 전체 실행에 포함 |

  기존
  정규화·근거 발급·파이프·랩 사이클 db 테스트(`tests/normalize/`, `test_evidence_issue_db.py`, `test_pipeline_db.py`,
  `test_lab_cycle_db.py`)는 전체 실행에서 통과했다.
- 테스트 ID 대조(`origin/main` 1d0be32 대비, 함수 이름과 `parametrize` 개수): 지운 테스트 함수 0개. #446과 겹치는 기존
  테스트 파일에서 바꾼 것은 `test_llm_settings`(워커 표 7 → 8), `test_llm_settings_db`(슬롯·워커 수 7 → 8, 비어 있는 작업
  5 → 6), `test_db_tables`(목록), `test_tools_registry`, `test_pipeline_config`, `test_contracts`, `contract_samples`
  뿐이다. `test_agent_config`·`test_agent_llm*`·`test_agent_core`·`test_agent_executor`는 그대로다.
- 가짜 모델 한 바퀴(#446 rebase 전 코드로 돌린 결과이고 다시 돌리지 않았다. 모델 호출 자리는 가짜 함수라 슬롯 변경의 영향을 받지 않는다. `event_samples.json`의 #423 실패 종류 샘플 + 같은 소스 두 건, 같은 임시 서버의 별도 DB
  `soc424_hand`, 건수만). 모델은 데이터셋별로 정해 둔 답을 내는 가짜이고 실제 모델이 아니다:

  | 항목 | 건수 |
  |---|---|
  | 원본 | 29(샘플 27 + 같은 소스 재사용 확인용 2) |
  | 규칙 정규화 | 26 저장, 3 `failed`(`@timestamp`를 읽을 수 없음, LLM 대상 아님) |
  | 규칙 뒤 Base Event 폴백(LLM 대상) | 15 |
  | worker 라운드(`poll_limit` 5) | 7 |
  | 모델 호출(센 시도) | 27 |
  | LLM 정규화 성공 | 7(모델 5회 호출로 매핑 5개를 저장해 5건, 모델 없이 같은 소스 2건) |
  | 모델 없이 처리한 비율 | 2/7 = 0.29 |
  | 재시도 | apache 1건이 처음에 정의에 없는 경로를 내서 한 번 더(모델 2회) |
  | 시도 소진(`gave_up`) | 7(6003이 필수로 요구하는 사용자·출발지 IP가 원문에 없는 감사 로그와 dataset이 없는 문서) |
  | 서명 차단(`blocked`) | 서명 7개, 원본 1건 |
  | 남은 Base Event 폴백 | 8 = 15 − 7 |
  | 클래스별 이벤트 | 0: 11, 4001: 2, 4002: 6, 6003: 7(룰 정규화 7건, LLM 6003은 0건) |

  **이 건수는 가짜 모델이 정해 둔 답으로 실패·재시도·차단 경로를 태운 결과이며 실제 모델의 성공률이 아니다.**
  못 푼 문서는 Base Event 그대로 남고(`gave_up`), 같은 서명이 연속 실패하면 모델 호출이 멈춘다(원본마다 3번씩
  부르지 않는다).
- 지시문(`compose_instructions`) 4,647자, 최악 입력의 마지막 모델 호출 47,854자(한도 56,000자):
  `PYTHONUTF8=1 uv run pytest tests/test_agent_norm_run.py -s`.
- 주요 새 테스트: `tests/normalize/test_ocsf_violations.py`(검증기 동일성·사유 구분), `tests/test_tools_ocsf_schema.py`(87개
  클래스·194개 객체를 쪽으로 이어 붙이면 파생 원본과 같음, 네트워크 차단), `tests/test_agent_norm_stage.py`,
  `tests/normalize/test_llm_mapping.py`, `tests/test_agent_norm_run.py`, `tests/test_pipeline_norm.py`.
- 디스크 여유: 컨테이너를 띄우기 직전과 db 테스트 뒤 모두 5.4~5.5GB(2GB 이상).
