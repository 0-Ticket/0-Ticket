---
issue: 422
date: 2026-12-04
owner: Interludeal
supersedes: [328-ocsf-schema-mapping-tables.md, 340-event-class-config.md, 347-event-ocsf-top-level.md]
---

# OCSF 1.9.0 전체 스키마(프로필 포함)와 조회용 정의를 만들어 고정하기

`supersedes`는 일부만 바꾼다. 328의 "프로필 없이(`profiles=`) 받는다", 340의 "고정 클래스 목록 8개", 347의 "`events`의 `class_uid` CHECK 7개"를 대체한다. 그 밖의 내용은 그대로다.

## 목표

OCSF 1.9.0 클래스 87개(Windows 확장 7개 포함)와 객체 194개 전부를 프로필 15개의 속성까지 `src/soc/normalize/ocsf/`에 고정하고, 스키마 조회에 쓸 파생 정의를 만든다. 검증기는 문서가 선언한 프로필만 적용해 지금 알럿의 검증 결과를 바꾸지 않는다. Event로 저장할 수 있는 클래스를 7개에서 86개(2004 제외)로 넓힌다.

## 방법

1. **샘플과 테스트 먼저.** 아래 "프로필·제약 손 샘플"을 `tests/fixtures/normalize/`에 손으로 만들고 실패하는 테스트를 먼저 쓴다. 실제 로그 원문은 쓰지 않는다.
2. **받는 스크립트**(`scripts/fetch_ocsf_schema.py`).
   - 고정 목록 `CLASSES`와 참조 순회를 없애고 `/api/1.9.0/classes`·`/objects` 목록 전체를 받는다.
   - Windows 확장은 클래스·객체 모두 `win/<이름>` 경로로 받는다. 객체 키는 `win/reg_key` 형식, 클래스 파일은 `classes/<번호>.json`이다.
   - 프로필은 15개 이름을 상수로 두고 `?profiles=`에 명시한다. 검증기와 스크립트가 같은 상수를 쓴다.
   - 순서대로 받는다(약 280건, 48초). 재시도는 `httpx.HTTPTransport(retries=2)`의 연결 재시도뿐이다.
   - 전부 받아 검사한 뒤에만 쓴다. 검사: `/profiles`의 이름이 상수 15개와 같다, 클래스 87개·객체 194개, 응답의 이름·확장이 요청과 같다, 클래스 번호가 겹치지 않는다, 처리하지 않는 `constraints` 종류가 없다. 하나라도 실패하면 아무것도 쓰지 않고 0이 아닌 코드로 끝난다. 서버는 모르는 프로필 이름을 오류 없이 무시하므로 이름 검사가 필요하다.
   - 파일은 `encoding="utf-8"`, `newline="\n"`, 1칸 들여쓰기, 키 정렬로 쓴다. 객체는 `objects.json` 하나다. 목록에 없는 클래스 파일은 지운다. 받은 정의는 직접 고치지 않는다.
3. **검증기**(`ocsf_schema.py`).
   - 속성의 `profiles`가 비어 있지 않은 목록이면 프로필 속성이다. 이름으로 판정하지 않고, 키가 없거나 `null`이면 원래 속성이다.
   - 프로필 속성과 그 필수 조건은 문서 최상위 `metadata.profiles`에 그 프로필을 선언했을 때만 적용한다. 선언하지 않은 프로필의 속성이 있으면 실패다. 속성의 목록에 프로필이 둘 이상이면 하나만 선언해도 허용한다.
   - 중첩 객체의 프로필 속성도 문서 최상위 선언을 따른다.
   - `metadata.profiles`의 값은 `cloud` 또는 `linux/linux_users` 형식이다. 15개 밖의 이름이나 문자열 목록이 아닌 값은 `schema_failed`다. 클래스가 지원 목록에 두지 않은 프로필을 선언해도 그것만으로는 오류가 아니다.
   - 선언값은 함수 인자로 넘긴다. 전역 상태에 두지 않는다(단계가 스레드로 돈다).
   - `field_definition`·`required_children`은 원래 속성만 돌려준다. `table_check.py`의 동작은 지금과 같고, 매핑표에 프로필 선언 문법은 만들지 않는다.
   - `constraints` 항목의 점 경로(`patch_state`의 `device.os.version` 등)는 중첩 값을 따라가 확인한다.
4. **파생 정의**(`scripts/derive_ocsf_schema.py`, 새 파일). 고정한 원본만 읽고 네트워크를 쓰지 않는다. 결과는 커밋한다. 파일 쓰기 형식은 원본과 같다.
   - `ocsf/derived/classes.json`: 클래스 목록. `uid`, `name`(`win/` 포함), `caption`, `category_uid`, `description`(원문 그대로), `deprecated`(해당할 때만).
   - `ocsf/derived/classes/<번호>.json`: `attributes`와 `constraints`만. 속성 키는 `type` 또는 `obj`(객체 타입), `array`(참일 때만), `req`(`optional`이면 생략), `enum`(값 → 캡션), `profiles`(프로필 속성만)다. 설명은 넣지 않고 설명 파생 파일도 만들지 않는다.
   - `ocsf/derived/objects.json`: 객체 키마다 같은 모양.
   - `--check`는 다시 만든 결과와 커밋된 파일을 줄바꿈 차이를 무시하고 비교하며, 빠진 파일과 남는 파일도 실패로 본다. 기본 `uv run pytest`가 이 검사를 돌린다.
5. **`.gitattributes`.** `src/soc/normalize/ocsf/**/*.json text eol=lf`.
6. **DB.** 마이그레이션 `0313`: `events_ocsf_class_uid_check`를 지우고 86개 번호(87개 중 2004 제외)를 나열한 CHECK를 다시 건다. `class_uid`가 없는 옛 행은 지금처럼 통과한다. 새 CHECK는 지금 값의 상위집합이다. 빈 DB는 번호 순으로 실행하므로 번호는 0304보다 커야 하고, 다른 PR이 0313을 먼저 쓰면 다음 번호로 옮긴다.
7. **계약.** `contracts/event.schema.json`의 `class_uid` enum을 같은 86개로 바꾸고 설명의 7개 나열을 고친다. Python은 `scripts/generate_contracts.py`, TS는 `frontend/`의 `pnpm contracts`로 다시 만든다.
8. **`mapping.py`.** `EVENT_CATEGORIES` 상수를 없애고 정의의 `category_uid`를 읽는다.
9. **수집.** 코드와 설정은 바꾸지 않는다. `[[ingest.sources]] class`의 허용 값은 "정의 파일이 있고 2004가 아닌 번호"라는 지금 규칙으로 86개가 된다.
10. **문서.** `docs/decisions.md`에 새 결정(전체 스키마 고정, 프로필 규칙, Event 허용 클래스)을 넣고 D-007·D-061·D-068의 서술을 고친 뒤 "기록"에 한 줄을 남긴다. 번호는 개발 때 `origin/main`과 열린 PR을 보고 정한다(PR #419가 D-092~D-094를 쓰고 있어 D-095가 후보다). `ocsf/SOURCE.md`에 받은 방법, 날짜, 프로필 15개 이름, 파생 명령을 적는다.

### 프로필·제약 손 샘플

| 샘플 | 기대 |
|---|---|
| 선언 없음 + 6003에 `cloud` | 실패 |
| 선언 없음 + 프로필 속성 없음 | 통과 |
| `cloud` 선언, `cloud` 없음 | 실패 |
| `cloud` 선언, `cloud` 있음, `osint` 없음 | 통과 |
| 모르는 이름(`linux_users`) 선언 / 목록이 아닌 `profiles` | 실패 |
| `linux/linux_users` 선언 + 중첩 객체의 `euid` / 선언 없이 | 통과 / 실패 |
| `datetime` 선언 + `*_dt` / 선언 없이 | 통과 / 실패 |
| 5021에 `osint` 없음(원래 required) | 실패 |
| 5023에 선언 없이 `cloud` | 통과 |
| Windows 201001 | 통과 |
| 5004에 `device.os.sp_name`·`sp_ver`·`version` 중 하나 / 모두 없음 | 통과 / 실패 |
| 지금 2004 알럿, 폴백 Base Event | 지금처럼 통과 |
| 지금 발급 Event | 지금처럼 실패(`activity_id`·`category_uid`·`type_uid` 없음) |

### 테스트 구성

| 기본 `uv run pytest` | `db` 마커 |
|---|---|
| 클래스 87·객체 194·프로필 15 고정, 위 손 샘플 | 허용 클래스 저장, 2004·없는 번호 거부 |
| 알럿 회귀 테스트(`tests/normalize/`) | Windows 클래스 Event의 계약 검증과 저장 |
| 근거 발급, L1·L3 시드, 매핑표 검사 | 시드·근거 발급·알럿 db 테스트 |
| 스크립트(네트워크 없이): `win/` 경로, 프로필 불일치, 실패 때 아무것도 안 씀 | 마이그레이션 목록, `class_uid`가 없는 옛 행 통과 |
| 파생 `--check`, 정의 파일(2004 제외)·마이그레이션 CHECK·계약 enum 일치, 계약 샘플 | |

그 밖에 `uv run ruff format --check .`, `uv run ruff check .`, `uv run python scripts/generate_contracts.py --check`, 파생 `--check`, `frontend/`의 `pnpm contracts:check`·`pnpm lint`·`pnpm test`·`pnpm build`.

## 바꿀 곳

- `scripts/fetch_ocsf_schema.py`: 전체 목록 순회, 프로필 15개 명시, `win/` 경로, 쓰기 전 검사, 인코딩·줄바꿈
- `src/soc/normalize/ocsf/`(`classes/`, `objects.json`, `SOURCE.md`, 새 `derived/`)
- `scripts/derive_ocsf_schema.py`: 새 파일
- `src/soc/normalize/ocsf_schema.py`: 프로필 판정, 점 경로 제약, `field_definition`·`required_children` — **정규화 담당 확인 필요**
- `src/soc/normalize/mapping.py`: `EVENT_CATEGORIES` 제거 — **정규화 담당 확인 필요**
- `src/soc/db/migrations/0313_*.sql`: `events` CHECK — **DB 담당 확인 필요**
- `contracts/event.schema.json`, `src/soc/contracts/generated/`, `frontend/src/api/generated/` — **공통 계약, L1·L2·L3·UI 담당 확인 필요**
- `src/soc/ingest/config.py`: 코드는 그대로, 허용 범위가 넓어짐 — **수집 담당 확인 필요**
- `.gitattributes`: `ocsf/` JSON의 `eol=lf`
- 테스트: `tests/normalize/test_ocsf_full_schema.py`, `test_fetch_ocsf_schema.py`(개수와 목록 기대값), `test_normalize_db.py`와 `tests/fixtures/contracts/invalid/event.json`(없는 클래스로 쓰던 1007을 정말 없는 번호로), `tests/test_db_tables.py`(마이그레이션 목록), 새 샘플
- `docs/decisions.md`, `docs/notes/422-ocsf-full-schema.md`

### 담당 확인 요청 문장

담당은 계획 파일의 `owner`로 추정했다. 확인은 PR 리뷰에서 받는다.

- 정규화(Pandyo, uptime-zero): "#422에서 OCSF 1.9.0 전체 정의를 프로필 포함으로 고정합니다. `ocsf_schema.py`는 `metadata.profiles`에 선언한 프로필의 속성과 필수만 적용하고 점 경로 제약을 처리하며, `EVENT_CATEGORIES`는 정의 파일에서 읽습니다. 선언이 없는 알럿의 검증 결과는 같습니다. PR 리뷰에서 확인 부탁드립니다."
- DB(uptime-zero): "#422에서 마이그레이션 0313으로 `events`의 `class_uid` CHECK를 7개에서 86개(2004 제외)로 넓힙니다. 기존 행은 그대로 통과합니다. PR 리뷰에서 확인 부탁드립니다."
- 공통 계약, L1·L2·L3·UI(uptime-zero, Pandyo, Juhyeok0603): "#422에서 Event 계약의 `class_uid` enum을 86개로 넓히고 Python·TS 생성 코드를 다시 만듭니다. 기존 값과 다른 필드는 그대로입니다. PR 리뷰에서 확인 부탁드립니다."
- 수집(uptime-zero, Pandyo): "#422에서 클래스 정의가 늘어 `[[ingest.sources]] class`의 허용 값이 7개에서 86개로 넓어집니다. 수집 코드와 배포 설정은 바꾸지 않습니다. PR 리뷰에서 확인 부탁드립니다."

## 다른 코드와 맞물리는 곳

- `validate_ocsf`·`validate_alert_ocsf`·`validate_event_ocsf`: 시그니처는 같다. 프로필을 선언한 문서의 판정이 새로 생긴다. 선언이 없는 문서는 지금과 같다.
- `field_definition`·`required_children`: 원래 속성만 돌려준다.
- `has_class_definition`: 87개 클래스에서 참이다. 수집 설정의 `class` 허용 값이 86개가 된다.
- `events`의 `class_uid` CHECK, Event 계약의 `class_uid` enum과 생성 타입(Python, TS의 `contract-event.ts`·`RawDetail.ts`).
- `mapping.EVENT_CATEGORIES`: 없어진다.
- `ocsf/` 파일: 클래스 8개 → 87개, 객체 138개 → 194개, `derived/` 추가. 원본 크기는 약 0.86MB → 4.7MB다.
- 설정 키와 환경변수는 바뀌지 않는다. 새 의존성은 없다.

## 범위 밖

- 이벤트 정규화 룰 되살리기, 수집 재개, L3 조회(#423)
- LLM 정규화와 스키마 조회 도구(#424)
- OCSF 1.9.0이 아닌 버전
- 발급 Event(`evidence_ocsf`)를 OCSF 검증에 통과하게 고치기
- 매핑표의 프로필 선언 문법, `field_definition`·`required_children`의 프로필 인자
- 설명 파생 파일, 줄인 정의의 deprecated 속성 표시
- 정의를 동시에 받기, `ci.yml` 변경

## 완료 기준

- [ ] 클래스 87개와 객체 194개가 프로필 15개의 속성을 포함해 `ocsf/`에 있고, `SOURCE.md`에 받은 방법과 프로필 이름이 적혀 있다
- [ ] 스크립트를 다시 실행하면 같은 파일이 나온다
- [ ] 로더가 처리하지 않는 `constraints` 종류가 있으면 아무것도 쓰지 않고 실패한다
- [ ] 프로필 이름이나 클래스·객체 개수가 어긋나면 스크립트가 아무것도 쓰지 않는다
- [ ] 새 정의로 알럿 회귀 테스트, 근거 발급 테스트, 시드 테스트, 매핑표 검사가 통과한다
- [ ] 프로필·제약 손 샘플의 통과·실패가 위 표대로 나온다
- [ ] 파생 파일이 원본과 어긋나면 검사가 실패한다
- [ ] Windows와 CI에서 파생 `--check` 결과가 같고, `ocsf/` JSON이 LF로 체크아웃된다
- [ ] 정의 파일(2004 제외), DB CHECK, 계약 enum이 일치하는 테스트가 있다
- [ ] 허용하기로 한 클래스의 Event는 Windows 확장 클래스를 포함해 계약 검증을 통과하고 DB에 저장된다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest` 통과
- [ ] `uv run pytest -m db`, `uv run python scripts/generate_contracts.py --check` 통과
- [ ] `frontend/`에서 `pnpm contracts:check`, `pnpm lint`, `pnpm test`, `pnpm build` 통과
- [ ] `docs/plans/`에 확정 계획, `docs/notes/`에 개발 기록
- [ ] 정규화·DB·공통 계약(L1·L2·L3·UI)·수집 담당 확인(PR 리뷰)

## 후속

### #423 (E2: 이벤트 정규화 룰 되살리기)

- 발급 Event는 `activity_id`·`category_uid`·`type_uid`가 없어 OCSF 검증에 실패한다(발급 경로는 계약만 검사한다). #423에서 다룬다.
- 되살리는 이벤트 룰은 `metadata.profiles`를 선언하지 않는 한 원래 속성만 쓸 수 있다.

### #424 (E3: LLM 정규화와 스키마 조회 도구)

- 파생 파일의 위치와 형식은 "방법" 4와 같다.
- 줄인 정의(enum 값+캡션)는 `http_activity`가 공백 없는 직렬화로 8,244자라 도구 결과 상한 8,000자를 넘는다(87개 중 1개). 클래스 목록도 상한을 넘는다. 스키마 조회 도구는 나눠 주기를 전제로 해야 한다. 프로필 속성을 빼면 클래스 최대 4,738자다.
- 설명은 원본의 `description`을 경로로 읽는다. HTML 태그가 섞인 밖에서 온 문자열이므로 데이터로만 다룬다.
- 프로필 선언 규칙은 "방법" 3과 같다: 선언한 프로필의 속성과 필수만 적용, 15개 밖의 이름은 실패, 중첩 객체는 문서 최상위 선언을 따른다.
- 매핑표에는 프로필 선언 문법이 없고 `field_definition`·`required_children`은 원래 속성만 본다. 프로필 속성이 필요하면 #424가 인자를 더하거나 원본을 읽는다.
- 검증기는 `schema_failed` 코드만 준다. 모델에게 돌려줄 오류 목록은 #424가 만든다.
- LLM 클래스 후보에서 deprecated 클래스를 기본 제외할지 검토한다.

## 토론으로 정한 것

### 이슈 본문과 달라진 점

2026-12-04에 공식 서버를 읽기 전용으로 받아 확인했다(기준 커밋 `e51f1e5`). 클래스·객체·프로필 개수, 6003의 속성 수, `win/` 경로, 참조 순회 192개, `/export/schema` 400, 제약 종류와 크기는 이슈와 같았다.

- `osint`가 required인 클래스는 87개이고 그중 86개가 프로필에서 온 것이다(5021은 원래 required). `cloud`는 86개다(5023은 원래 recommended).
- 줄인 정의의 크기는 형식에 따라 달라진다. 확정한 형식은 클래스 최대 8,244자다.
- `tests/ingest/unit/test_config.py`는 기대값이 바뀌지 않는다. 레포 밖 사본에서 정의만 바꾸면 기본 테스트 122건이 실패했고, 프로필 판정 시제품을 더하면 클래스·객체 개수를 보는 2건만 실패했다(지금 코드는 3088 통과).
- 이슈에 없던 변경: 1007을 없는 클래스로 쓰는 테스트와 계약 샘플, 마이그레이션 목록, 프런트 생성 타입, D-068의 "CHECK 7개".
- 지금 스크립트는 인코딩을 지정하지 않아 cp949 환경에서 쓰지 못한다(정의에 U+2011·U+2013·U+2014가 있다).
- `patch_state`(5004)의 점 경로 제약 때문에 지금 검증기는 이 클래스를 통과시키지 못한다.
- 지금의 발급 Event는 OCSF 검증에 실패한다. 프로필과 무관하다.

### 질문과 답

모두 추천안으로 정했다.

1. 프로필 required: **선언한 프로필에만 적용**. `profiles=` 정의가 전체 정의에서 프로필 속성만 뺀 것과 같아(87+194개, required·타입·객체·배열·enum·제약 차이 0) 선언이 없으면 지금과 같다. "항상 선택"은 선언 없는 프로필 속성까지 받아 빠뜨림을 못 잡는다.
2. 원본 배치: **`objects.json` 하나**, 1칸 들여쓰기·키 정렬 유지.
3. 파생 파일: **커밋하고 `--check`**. `ocsf/` JSON은 `.gitattributes`로 LF 고정하고, 비교의 줄바꿈 무시는 그대로 둔다.
4. 설명: **줄인 정의에는 넣지 않고** 원본에서 읽는다. enum은 값과 캡션을 둔다. 길이와 페이지 나누기는 #424의 도구가 정한다.
5. 마이그레이션 번호: **0313**. 정규화 대역(01xx)은 0304보다 먼저 실행돼 쓸 수 없다.
6. 제약 모양: **번호 나열**. DB가 마지막 방어선으로 남는다. `EVENT_CATEGORIES`는 정의에서 읽는다.
7. Findings: **2004만 제외**. 수집 설정의 지금 규칙과 같다.
8. 수집 허용 범위: **코드는 그대로 두고 담당에게 알림**.
9. 결정 목록: **새 결정 + D-007·D-061·D-068 수정**.
10. 실행·실패: **순차, 연결 재시도 2회, 검사를 모두 통과해야 씀**.
11. 점 경로 제약: **검증기가 따라감**.
12. deprecated 클래스 25개(Windows 3개 포함): **허용하고 클래스 목록에 표시**.
13. 발급 Event의 검증 실패: **범위 밖, #423에서 다룸**.

## 바뀐 점
