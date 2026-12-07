---
issue: 423
date: 2026-12-04
owner: Interludeal
supersedes: [382-siem-direct-evidence.md, 349-event-mapping-tables.md]
---

# #382에서 지운 이벤트 정규화 룰을 되살리고 L3가 정규화 Event를 읽게 하기

`supersedes`는 일부만 바꾼다. 382의 "이벤트를 정규화하지 않는다", "이벤트 수집 대상을 두지 않는다",
"`query_records`는 알럿만"과, 349의 "nginx는 `event.module`로 판별한다", "ModSecurity의 `time_stamp`를
읽을 수 없으면 실패한다"를 대체한다. 근거 발급과 그 밖의 내용은 그대로다.

## 목표

이벤트를 OCSF 1.9.0으로 정규화해 `events`에 저장하고, L3가 가설 헌팅 중에 그 Event를 읽고 `evt_` ID를
근거로 인용한다. 클래스를 정하지 못했거나 룰이 실패한 Event는 Base Event로 남겨 #424가 DB에서 골라낸다.
근거 발급(D-085)은 유지한다.

## 방법

### 1. 순서

샘플 → 테스트 → 코드. 룰의 출처는 `d2b2c98^`다. #382가 고쳐서 남긴 파일(`mapping.py`, `transforms.py`,
`store.py`, `run.py`, `reprocess.py`, `table_check.py`, `errors.py`, `__main__.py`)은 통째로 덮지 않고
이벤트 부분만 옮긴다. `EVENT_CATEGORIES`는 #422에서 없어졌으므로 `ocsf_schema.class_category()`를 쓴다.

### 2. 수집

- `config/default.toml`의 `[[ingest.sources]]`는 알럿 1개와 이벤트 6개다: `logs-nginx.access-*`,
  `logs-apache.access-*`, `logs-aws.cloudtrail-*`, `logs-azure.activitylogs-*`, `logs-gcp.audit-*`,
  `filebeat-*`. `time_field`는 `@timestamp`, `class`는 적지 않는다(D-067 폐기 유지).
- 마이그레이션(후보 `0112`, 개발 때 `origin/main`을 보고 다시 확인)
  - `ingest_checkpoints`에서 `source_kind = 'event'` 행을 지운다. 다음 수집은 첫 실행 규칙대로
    지금부터 24시간(`initial_lookback_seconds`)을 읽는다. 더 필요하면 `--since 7d`를 쓴다.
  - `raw_records (siem_ref)` 인덱스를 더한다(아래 5의 조회가 쓴다. 지금 유니크 인덱스는
    `siem_profile`이 앞이라 `siem_ref`만으로는 쓰지 못한다).

### 3. 클래스 결정과 폴백

- 순서: 소스 표 `detect` → 인덱스 이름(웹 → 4002, 클라우드 → 6003) → `event.dataset`이
  `aws.cloudtrail`·`azure.activitylogs`·`gcp.audit`이면 6003 → Base Event(0).
- `detect`: `nginx.yaml`은 `event.dataset equals nginx.access`(옛 `event.module` 조건을 교체),
  `modsecurity.yaml`은 옛 `event.module equals modsecurity` 그대로다.
- 인덱스나 dataset으로 고른 6003의 `source`는 `class_6003`이다.
- 클래스를 정하지 못하면 Base Event, `outcome = fallback`, `unsupported_event_mapping`,
  `source = unknown`.
- 4002·6003 룰이 실패해도 Base Event, `outcome = fallback`, `class_validation_failed`로 저장하고
  `source`에는 실패한 룰 이름(`nginx`, `modsecurity`, `class_4002`, `class_6003`)을 남긴다.
  - 룰이 변환 중에 실패한 경우(ModSecurity `time_stamp`가 있는데 읽을 수 없음 등)와 룰 결과가 OCSF·계약
    검증에서 떨어진 경우를 모두 포함한다. Base Event의 `time`은 `@timestamp`다.
  - 대상은 `validation_failed`·`schema_failed`·`ContractError`뿐이다. `asset_lookup_failed`·`db_error`·
    `escape_collision`은 `failed` 후 재시도다.
  - Base Event도 만들 수 없을 때(`@timestamp`를 읽을 수 없음, `_source`가 객체가 아님)만 `failed`다.
  - 정규화(`run.py`)와 재처리(`reprocess.py`)가 같은 폴백 함수를 쓴다.
- **필수:** `run.py`의 알럿 폴백(`fallback_alert`)에 "알럿만" 조건을 둔다. 이벤트는 어떤 경우에도
  Alert가 되지 않는다.
- `errors.py`의 `EVENT_FALLBACK_REASONS`에 `unsupported_event_mapping`·`class_validation_failed`를 둔다.
  `error_code`에는 CHECK가 없어 마이그레이션이 필요 없다.
- 소스 표 이름으로 `issued`를 쓰지 못하게 `event_tables`의 이름 검사에 더한다.
- 프로필은 선언하지 않는다(`metadata.profiles` 없음, `cloud` 객체를 채우지 않음).

### 4. 엔티티와 마스킹

- 모든 이벤트 클래스에 `common.yaml` 엔티티 규칙을 적용하고, 4002는 그 위에 소스 표(`modsecurity.yaml`)를
  더한다. Base Event는 `common.yaml`만 쓴다. `4002.yaml`의 `entities`와 옛 `_entities()`는 되살리지 않는다.
  `host.name`·`agent.*`는 엔티티가 아니다.
- IP가 아닌 `ip` 값은 엔티티에서 빠지고 `outcome`을 낮추지 않는다.
- 이벤트의 `ocsf`에도 `mask_headers`를 적용한다(D-059).

### 5. 같은 원문이 두 길로 들어올 때 (`evt_` 하나)

프로필과 무관한 `siem_ref`(`soc.ids.siem_ref_key`)와 `raw_records.kind = 'event'`로 맞춘다. 수집과 발급의
프로필이 같은 SIEM을 본다고 가정한다. 알럿 원본은 맞추지 않는다.

| 경우 | 동작 |
|---|---|
| 수집·정규화가 먼저 | 발급의 중복 확인이 프로필과 관계없이 성공한 Event를 찾아 그 `evt_`를 쓴다. 정규화된 것을 발급분보다 먼저 고른다 |
| 수집 원본이 아직 결과가 없음(상태 행 없음·`pending`·`failed`) | 새 원본을 만들지 않고 저장된 그 원본에 class 0 발급 Event를 붙인다. `normalize_status`를 한 트랜잭션에서 `succeeded`·`source = issued`로 만들고 임대를 푼다. 그 사이 정규화가 끝났으면 그 `evt_`를 쓴다 |
| 발급이 먼저 | 수집은 같은 `siem_ref`에 `source = issued`인 이벤트 원본이 있으면 저장하지 않는다(요약의 "건너뜀"). 그 문서는 class 0로 남는다 |

정규화기의 저장은 임대와 `status <> 'succeeded'`를 함께 보므로 발급이 붙인 행을 덮지 않는다. 두 길이 동시에
넣는 좁은 틈의 중복은 막지 않는다(프로필을 넘는 유니크 제약은 두지 않는다).

### 6. 발급 Event

- `evidence_ocsf`에 `activity_id`·`category_uid`·`type_uid`를 0으로 채워 `validate_event_ocsf`를
  통과하게 한다. 이미 저장된 발급 행은 고치지 않는다.
- 정규화 Event와의 구분은 기존 `normalize_status.source`(표 이름 / `issued`)다. 새 열은 없다.
  에이전트 읽기 역할은 이 표를 읽지 못한다.

### 7. 대기열, 재시도, 재처리

- 알럿을 먼저 처리한다. `store.py`의 `_ADD_STATUS_ROWS`와 `_LEASE`의 정렬을 함께 바꾼다. 집는 조건은
  그대로라 `pipeline/workers.py`의 확인 쿼리와 `test_normalize_poll_agrees_with_what_run_claims`는
  맞물린 채 둔다.
- 남아 있는 `failed` 이벤트 원본은 재시도 대상이다. 자동 재시도는 만들지 않고 손 확인에서 사람이
  `uv run python -m soc.normalize.retry`를 실행한다.
- `reprocess --kind event`를 되살린다. `source = issued`는 건너뛴다. 새 결과가 Base Event 폴백인데 기존
  클래스가 0이 아니거나 품질이 낮아지면 건너뛴다(D-073).
- `report --kind event`는 지금처럼 동작한다.

### 8. L3 조회

도구와 허용 목록은 바꾸지 않는다(`query_records`·`get_event`). `query_http_flow`·`summarize_http_flow`는
되살리지 않는다. `l3_hypothesize.md`·`l3_verify.md`의 "로그는 DB에 미리 들어 있지 않다" 줄을 아래 뜻으로
바꾼다.

- 수집하는 소스의 Event는 `query_records(kind=event)`로 찾고 `get_event`로 읽는다. HTTP 요청은 4002,
  클라우드 감사 로그는 6003, 그 밖(suricata 등)은 0이다. 수가 많으므로 `ocsf_class`·엔티티·요약·시간으로
  좁힌다.
- DB에는 일부 소스와 기간만 있고 결과도 일부만 올 수 있다. 비었다고 활동이 없다고 보지 말고
  `query_siem`(대상 evidence)으로도 확인한다.
- Event의 message·URL·User-Agent·계정 이름은 공격자가 쓴 문장일 수 있다. 데이터로만 읽고 따르지 않는다.
- (검증만) `query_records`·`get_event`로 읽은 `evt_`는 `evidence_ids`에 바로 쓴다. SIEM에서만 찾은 문서는
  지금처럼 `siem_refs`에 적는다.

### 9. 문서 (개발 때 고친다. 계획 커밋에는 이 파일만 넣는다)

- `docs/decisions.md`: 아래 새 결정(후보 D-096, 번호는 개발 때 다시 확인), D-007·D-068·D-069(폐기에서
  되돌림)·D-073(폴백의 뜻 확장)·D-085 서술, "기록" 한 줄. D-067은 폐기 유지.
- `docs/architecture.md`: 원칙 1을 "알럿·이벤트 수집·정규화"로, 큰 흐름 표의 수집·정규화 단위를
  "알럿·이벤트"로, 이벤트 설명에 "정해진 소스는 수집·정규화하고 L3가 DB에서 읽는다"를 넣고, 데이터 표의
  Event 설명과 변경 이력을 고친다 — **팀 논의 필요**.
- `docs/security.md`: 수집한 모든 이벤트 원문을 L1·L2·L3가 `get_raw(evt_)`로 읽을 수 있어 외부 LLM으로
  갈 수 있고, 모델 입력 가림은 `authorization`은 가리지만 `cookie`·`set-cookie`는 가리지 않는다는 한계를
  적는다. "실제 사용자 트래픽이 있는 SIEM에 연결하기 전에는 cookie·set-cookie 가림이 필요하다"를 함께
  적는다.

새 결정 초안:

> nginx·apache 접근 로그, AWS CloudTrail·Azure 활동·GCP 감사 로그 인덱스, Filebeat 기본 인덱스
> (`filebeat-*`)의 이벤트를 수집해 OCSF 1.9.0으로 정규화하고 `events`에 저장한다. 클래스는 소스 표
> (`event.dataset=nginx.access`, `event.module=modsecurity`는 4002), 인덱스 이름(웹은 4002, 클라우드는
> 6003), `event.dataset`(`aws.cloudtrail`·`azure.activitylogs`·`gcp.audit`은 6003) 순으로 정하고, 못 정하면
> Base Event(0, `unsupported_event_mapping`)다. 4002·6003 룰이 실패하면 Base Event(0,
> `class_validation_failed`)로 저장하고 그것도 못 만들 때만 `failed`다. 이벤트는 Alert가 되지 않는다.
> 엔티티는 `common.yaml`에 소스 표를 더한다. 근거 발급은 유지하고 같은 `siem_ref`는 `evt_` 하나로 맞춘다.
> 발급분은 `source=issued`이고 재처리하지 않는다. L3는 `query_records`·`get_event`로 읽는다. D-085의
> 비정규화 서술과 D-069의 폐기를 대체한다.

### 손 샘플

모두 손으로 만든다. IP는 문서용 대역, 도메인은 `example.com`, 계정은 가짜 이름이다.

| 샘플 | 기대 |
|---|---|
| 옛 nginx·ModSecurity 픽스처 | 4002 |
| `filebeat-*` 모양 nginx access / error | 4002 / 0 `unsupported_event_mapping` |
| `filebeat-*` 모양 ModSecurity(`module`·`dataset` 있음 / 없음 / `time_stamp` 깨짐) | 4002 / 0 `unsupported_event_mapping` / 0 `class_validation_failed` |
| CloudTrail·Azure·GCP: 전용 인덱스, `filebeat-*`의 dataset | 6003 |
| CloudTrail에 `source.ip`·`user.name`·`event.action` 중 하나 없음, GCP에 `user.email`만 | 0 `class_validation_failed` |
| 요청·응답이 모두 없는 nginx access | 0 `class_validation_failed` |
| suricata, GuardDuty, prowler(모양 미확인이라 일반 샘플) | 0 `unsupported_event_mapping` |
| 읽을 수 없는 `@timestamp` | `failed`, Event·Alert 없음 |
| IP가 아닌 `source.ip`, `host.name` 있음 | 엔티티에 없음 |
| 같은 원문 두 길(수집 먼저 / 결과 없는 원본 / 발급 먼저), 알럿 원본과 같은 `siem_ref` | 위 5의 표, 알럿은 그대로 |
| 발급 Event | `validate_event_ocsf` 통과 |

### 테스트 구성

| 기본 `uv run pytest` | `db` 마커 |
|---|---|
| 되살린 `tests/normalize/test_event_*.py`·`test_web_event_samples.py` | 4002·6003·0 저장, `report --kind event` |
| 6003 판별(인덱스, dataset), 두 폴백, `failed`가 되는 경우 | 두 폴백 코드와 `failed`, 어느 경우든 Alert 0건 |
| 엔티티, 헤더 마스킹, 발급 Event 검증, "알럿만" 조건 | 알럿 우선 정규화, #424 대상 SQL |
| 수집 설정 기본 대상 | 두 길 세 경우와 임대 경쟁, 수집의 건너뜀 |
| 알럿 정규화·근거 발급·시드의 기존 테스트 | 재처리(발급분 건너뜀, 하락 보존) |
| 계약 샘플, 파생 `--check` | 체크포인트 삭제, 마이그레이션 목록, 근거 발급·시드 |
| | L3 검증 run(가짜 모델)이 Event를 읽고 `evt_` 인용 |
| | `test_pipeline_db.py`, `test_lab_cycle_db.py` |

기대값이 바뀌는 테스트(지우거나 건너뛰지 않는다):

- `tests/normalize/test_ocsf_profiles.py`: 발급 Event는 통과한다.
- `tests/ingest/unit/test_config.py`: 기본 수집 대상.
- 되살린 테스트: 없는 클래스로 쓴 1007은 1999, `event.module`이 없어도 `dataset`으로 nginx가 되는 경우,
  `time_stamp`를 읽을 수 없는 경우와 룰 검증 실패는 Base Event 폴백.
- `tests/fixtures/lab_cycle/events.json`의 ModSecurity 문서에 `event.module`·`event.dataset`을 더하고
  기대값은 `{4002: 4, 0: 1}`이다. `module`이 없는 경우는 별도 샘플로 남긴다.
- #382가 바꾼 이벤트 기대값(`test_pipeline_db.py`, `test_normalize_db.py`, `test_reprocess_db.py`,
  `test_normalize_main.py` 등).

그 밖에 `uv run ruff format --check .`, `uv run ruff check .`, `uv run python scripts/generate_contracts.py
--check`, `uv run python scripts/derive_ocsf_schema.py --check`. 계약을 바꾸지 않아 프런트 검사는 대상이
아니다.

### 손 확인 (사람, 건수만)

- 실제 인덱스·데이터 스트림 이름
- 서버 `config/local.toml`의 수집 목록. `[[ingest.sources]]`를 적으면 기본 목록 전체를 대신한다.
- 수집 대상별 성공 여부(API 키 권한 포함)와 소요 시간
- 이벤트 체크포인트와 `failed` 이벤트 원본의 전·후 건수, `soc.normalize.retry` 결과
- dataset별·클래스별·`outcome`별(사유 코드별) 건수
- CloudTrail의 6003 대 `class_validation_failed` 건수
- `raw_records`·`events` 표 크기
- 마이그레이션은 수집과 파이프를 멈추고 적용하고 걸린 시간을 기록한다. `raw_records (siem_ref)` 인덱스를
  만드는 동안 그 표의 쓰기가 대기한다(실행기가 `CONCURRENTLY`를 쓸 수 없다, 0006).
- `soc.normalize.retry`를 돌리기 전에, 같은 `siem_ref`에 `failed` 이벤트 원본과 발급 원본이 함께 있는
  건수를 센다. #382 뒤에도 이벤트 수집이 켜져 있던 DB에만 있을 수 있고, 재시도하면 그 문서에 `evt_`가
  하나 더 생긴다. 알려진 한계로 두고 코드는 더하지 않는다.

### 담당 확인 요청 문장

담당은 계획 파일의 `owner`로 추정했다(#422의 PR에는 리뷰 요청이 없었다). 확인은 PR 리뷰에서 받는다.

- 정규화(Pandyo, uptime-zero): "#423에서 이벤트 룰을 되살립니다. 룰이 실패한 Event는
  `class_validation_failed` Base Event로 저장하고, 6003은 `event.dataset`으로도 판별하며, nginx 판별은
  `event.dataset`으로 바꿉니다. 알럿을 먼저 처리하고 재처리는 발급분을 건너뜁니다. PR 리뷰에서 확인
  부탁드립니다."
- 수집(uptime-zero, Pandyo): "#423에서 이벤트 수집 대상에 옛 5개와 `filebeat-*`를 켜고, 이벤트
  체크포인트를 지우며, 근거로 이미 발급한 문서는 다시 저장하지 않습니다. 서버 `local.toml`의 수집 목록도
  확인 부탁드립니다."
- 근거 발급(Juhyeok0603): "#423에서 발급이 같은 `siem_ref`의 수집 Event를 재사용하거나 결과가 없는 수집
  원본에 발급하고, 발급 Event에 OCSF 속성 세 개를 채웁니다. 수집으로 `get_raw`가 읽는 원문 범위가
  넓어지는 점도 확인 부탁드립니다."
- L3(Pandyo, Interludeal): "#423에서 L3 프롬프트를 고쳐 수집 Event를 읽게 합니다. suricata 같은 class 0이
  많아 클래스와 엔티티로 좁히도록 적습니다. 도구와 허용 목록은 그대로입니다. PR 리뷰에서 확인
  부탁드립니다."
- L1(uptime-zero), L2(Juhyeok0603): "#423 뒤에는 L1·L2 조회에 `filebeat-*` 수집 Event가 대량으로 보이고
  `get_raw`로 원문도 읽힙니다. D-085를 바꾸는 결정과, L2 조사 프롬프트의 '입력의 Event는 앞 단계가 근거로
  저장한 것뿐이다' 문장을 확인해 주세요."
- UI(Pandyo, Juhyeok0603): "#423 뒤에는 원본 보기와 대시보드에 수집 이벤트가 많이 늘어납니다. D-085를
  바꾸는 결정을 확인해 주세요."
- DB(uptime-zero): "#423에서 이벤트 체크포인트 행을 지우고 `raw_records (siem_ref)` 인덱스를 더하는
  마이그레이션을 넣습니다. PR 리뷰에서 확인 부탁드립니다."

## 바꿀 곳

- `src/soc/normalize/`: `event_tables.py`, `mapping_tables/events/`(`4002.yaml`은 `entities` 없이,
  `nginx.yaml`은 새 `detect`), `mapping.py`, `transforms.py`, `errors.py`, `table_check.py`, `run.py`,
  `store.py`, `reprocess.py`, `__main__.py` — **정규화 담당 확인 필요**
- `config/default.toml`의 `[[ingest.sources]]`, `src/soc/ingest/store.py` — **수집 담당 확인 필요**
- `src/soc/evidence/issue.py` — **근거 발급 담당 확인 필요**
- `src/soc/l3/prompts/l3_hypothesize.md`, `l3_verify.md` — **L3 담당 확인 필요**
- `src/soc/db/migrations/`의 새 파일 — **DB 담당 확인 필요**
- `docs/decisions.md`(D-085를 바꾸는 결정) — **L1·L2·L3·UI 담당 확인 필요**
- `docs/architecture.md`(팀 논의), `docs/security.md`, `docs/notes/423-event-normalize-restore.md`
- 테스트와 `tests/fixtures/`(`normalize/events/`, `normalize/event_tables/`, `normalize/destination.json`,
  `lab_cycle/events.json`, 새 샘플)

## 다른 코드와 맞물리는 곳

- `events`: 수집한 4002·6003·0 행이 발급 class 0 행과 섞인다. 읽는 곳은 `get_event`·`query_records`
  (L1·L2·L3), `get_raw`, L3 `record_entities`, L2의 근거 읽기, 화면의 원본 보기와 대시보드다.
- `normalize()`가 이벤트 원본을 다시 받는다. `reprocess --kind event`가 생긴다.
- `normalize_status`: 이벤트 행의 `outcome`·`source`·`error_code`(새 값 `class_validation_failed`). 발급이
  기존 수집 원본의 행을 `succeeded`·`issued`로 만들 수 있다.
- `soc.evidence.issue`: 시그니처와 호출부는 바꾸지 않는다. 돌려주는 `evt_`가 정규화 Event일 수 있다.
- `soc.ingest.store.save_page`: 발급된 이벤트 문서는 새로 저장하지 않는다.
- 설정: `[[ingest.sources]]` 이벤트 대상 6개. 새 설정 키·환경변수·의존성은 없다.
- 계약(`contracts/`)과 도구, `[tools.allowed]`는 바꾸지 않는다.
- DB: 이벤트 체크포인트 삭제와 `raw_records (siem_ref)` 인덱스.

## 범위 밖

- LLM 정규화와 스키마 조회 도구(#424)
- nginx·ModSecurity·클라우드 감사 로그 밖의 새 룰, 위에 적은 것 밖의 판별 확장
- 근거 발급 경로 제거
- OCSF 프로필 선언, 감사 로그 매핑 보강(`user.email` 등)
- 보관 기간과 삭제, 대시보드 성능
- `query_http_flow`·`summarize_http_flow`, `query_records` 필터 확장, 새 도구
- L1·L2에서 수집 Event를 가리는 제한, `cookie`·`set-cookie` 가림
- `[[ingest.sources]] class`를 정규화에 연결

## 완료 기준

- [ ] nginx·ModSecurity 픽스처가 4002로 정규화되고, 엔티티를 뺀 OCSF 문서가 옛 테스트의 기대값과 같으며 #422의 정의로 검증을 통과한다
- [ ] 이벤트 엔티티가 `common.yaml` 규칙(4002는 소스 표 추가)을 따르고, `host.name`과 IP가 아닌 IP 값은 엔티티가 아니며, `ocsf`에 헤더 마스킹을 적용한다
- [ ] CloudTrail·Azure 활동·GCP 감사 로그의 전용 인덱스 샘플과 `filebeat-*`의 dataset 샘플이 6003으로 정규화된다
- [ ] 클래스를 못 정하면 `unsupported_event_mapping`, 4002·6003 룰이 실패하면 `class_validation_failed` Base Event로 저장되고, Base Event도 못 만들 때만 `failed`다
- [ ] 이벤트는 어느 경우에도 Alert가 되지 않는다
- [ ] LLM 정규화 대상을 아래 "후속"의 SQL로 DB에서 골라낸다
- [ ] 이벤트가 밀려 있어도 새 알럿이 다음 배치에서 정규화된다
- [ ] 이벤트 재처리가 발급한 근거 Event를 건너뛰고, 기존 클래스를 Base Event로 낮추지 않는다
- [ ] 같은 원문의 두 길(수집 먼저, 결과 없는 원본, 발급 먼저)과 임대 경쟁이 "방법" 5대로 동작한다
- [ ] 발급 Event가 `validate_event_ocsf`를 통과한다
- [ ] 기본 설정의 수집 대상은 알럿 1개와 이벤트 6개이고 `class`가 없으며, 이벤트 체크포인트를 지운 뒤 첫 수집은 24시간이다
- [ ] L3 검증 run이 도구로 정규화 Event를 읽고 그 `evt_` ID를 근거로 인용한다(가짜 모델)
- [ ] 알럿 정규화와 근거 발급의 기존 테스트가 통과한다
- [ ] D-085를 바꾸는 결정이 `docs/decisions.md`에 있고, `docs/security.md`에 `get_raw` 한계와 cookie 가림 조건이 있다
- [ ] 손 확인: "손 확인" 항목을 건수로 기록한다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, `uv run pytest -m db` 통과
- [ ] `uv run python scripts/generate_contracts.py --check`, `uv run python scripts/derive_ocsf_schema.py --check` 통과
- [ ] `docs/plans/`에 확정 계획, `docs/notes/`에 개발 기록
- [ ] 정규화·수집·근거 발급·L3·L1·L2·UI·DB 담당 확인(PR 리뷰)

## 후속

### #424 (LLM 정규화와 스키마 조회 도구)

- 대상을 골라내는 SQL:

  ```sql
  SELECT r.id FROM raw_records r JOIN normalize_status s ON s.raw_id = r.id
   WHERE r.kind = 'event'
     AND (s.status = 'failed'
          OR (s.outcome = 'fallback'
              AND s.error_code IN ('unsupported_event_mapping', 'class_validation_failed')));
  ```

  `failed` 행은 `result_kind`가 NULL이라 `raw_records.kind`로 고른다. 발급분(`source = issued`)은
  `outcome`이 NULL이라 들어오지 않는다. 대상 범위와 표시 방법은 #424가 정한다.
- 프로필: 이 이슈의 룰은 `metadata.profiles`를 선언하지 않는다. 6003에 `cloud`를 선언하면
  `cloud.provider`가 필수다.
- 남는 실패 범위: `filebeat-*`의 suricata·prowler·GuardDuty·apache와 `event.module`이 없는 ModSecurity는
  `unsupported_event_mapping`, `user.name`이나 IP인 `source.ip`가 없는 CloudTrail 등은
  `class_validation_failed`, 읽을 수 없는 `@timestamp`는 `failed`다.
- `class_validation_failed` 행의 `source`는 실패한 룰 이름이다.

### 그 밖

- 실제 사용자 트래픽이 있는 SIEM에 연결하기 전의 `cookie`·`set-cookie` 가림
- 이벤트 보관 기간과 삭제, 대시보드의 이벤트 건수 조회 성능
- class 0 발급 Event로 남은 문서의 정규화: 발급이 먼저였던 문서와, 결과가 없는 수집 원본에 발급한
  문서("방법" 5). 알럿을 먼저 처리해 이벤트가 밀리면 뒤의 경우가 많을 수 있다.

## 토론으로 정한 것

### 이슈 본문과 달라진 점

2026-12-04에 기준 커밋 `ff25411`에서 확인했다. 이슈의 "지금 상태"는 #422 이전(`50bf69c`)에 잰 것이다.

- `EVENT_CATEGORIES`는 `class_category()`가 됐고, 클래스 제약은 0304의 7개가 아니라 0313의 86개다.
- 레포 밖 사본에서 옛 이벤트 테스트 7개 파일은 245개 통과, 1개 실패(#422 뒤 유효해진 1007)였다.
- 완료 기준 "결과 검증에 실패한 Event는 `failed`"를 **Base Event 폴백(`class_validation_failed`)**으로
  바꿨다. L3가 #424 전에도 읽을 수 있고, Event를 잃지 않기 위해서다. Alert가 되지 않는 것은 그대로다.
- 수집 대상에 `filebeat-*`를 더했다. ir-lab은 suricata·nginx·modsecurity·prowler와 CloudTrail·GuardDuty를
  모두 Filebeat 기본 인덱스로 보낸다. 옛 key는 데이터 스트림 이름이라 랩에 맞는 인덱스가 없다.
- 6003을 `event.dataset`으로도 판별한다. ir-lab의 CloudTrail은 `filebeat-*`에 `aws.cloudtrail`로 들어온다.
- nginx 판별을 `event.dataset=nginx.access`로 바꿨다.
- 같은 원문을 `evt_` 하나로 맞추는 데 `raw_records (siem_ref)` 인덱스가 필요해 마이그레이션에 더했다(계획을
  쓰며 정한 구현 세부). 없으면 수집의 저장마다와 발급의 중복 확인마다 `raw_records`를 훑는다.

### ir-lab 설정 (사용자 확인, 2026-12-04)

`common/elastic/filebeat.yml`: ModSecurity 입력의 `add_fields`는 `target: event`로 `dataset`·`module`을
넣어 `event.module=modsecurity`다. nginx 모듈은 access만 켜고 error는 `enabled: false`다. nginx 판별 변경은
앞으로 에러 로그를 켤 때를 위한 것이다. 실제 ELK는 확인하지 않았다(손 확인 항목).

### 질문과 답

| 질문 | 고른 안과 이유 |
|---|---|
| 1 구분 방법 | 기존 `normalize_status.source`. 어느 쪽이든 `evt_`를 인용하고 새 열이 필요 없다 |
| 2 같은 원문 두 길 | `evt_` 하나. 인용과 근거 장부가 한 ID로 모인다. `result_id`가 유니크라 나중에 합칠 수 없다 |
| 3 수집 소스 | 추천(옛 5개만)과 달리 `filebeat-*`를 더함. 위 이유. `class`는 되살리지 않음 |
| 4 옛 체크포인트 | 마이그레이션으로 지우고 24시간부터. L3 조회 기간은 `--since 7d`로 채울 수 있다 |
| 5 정규화 순서 | 알럿 먼저 |
| 6 남은 `failed` | 재시도 대상, 사람이 실행 |
| 7 엔티티 | `common.yaml`로 통일(D-059) |
| 8 #424 표시 | 기존 `outcome`·`error_code`·`status` |
| 9 재처리와 발급분 | 건너뜀. 인용한 근거의 내용을 바꾸지 않는다 |
| 10 Web 도구 | 되살리지 않음 |
| 11 L3 조회 길 | 프롬프트만 |
| 12 L1·L2 노출 | 그대로 두고 담당에게 알림 |
| 13 발급 Event 검증 | 세 속성을 채움 |
| 14 프로필 | 선언하지 않음 |
| 15 저장 공간 | 후속, 건수와 표 크기만 기록 |
| 16 문서 | 새 결정 + 기존 행 수정 |
| 17 검증 실패 | 추천(`failed`)과 달리 Base Event 폴백. 위 이유 |
| 18 `filebeat-*` 판별 | 추천(옛 룰)과 달리 6003 dataset 조건만 더함. 위 이유 |
| 19 nginx 판별 | `event.dataset`. 에러 로그가 룰 실패로 섞이지 않는다 |
| 20 변환 중 실패 | `@timestamp`가 읽히면 Base Event 폴백. 사유 코드로 표시가 남아 #349의 "표시 없이 대체하지 않는다"를 지킨다 |
| 21 `get_raw` 범위 | `security.md`에 한계와 연결 전 조건을 적고 후속 |

## 바뀐 점
