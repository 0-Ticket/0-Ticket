---
issue: 422
date: 2026-12-04
owner: Interludeal
plan: 422-ocsf-full-schema.md
supersedes: []
---

# OCSF 1.9.0 전체 스키마를 고정하고 프로필 선언으로 검증한다

## 한 일

OCSF 1.9.0 클래스 87개(Windows 확장 7개 포함)와 객체 194개를 프로필 15개의 속성까지 `ocsf/`에 고정하고,
조회용 파생 정의(`ocsf/derived/`: 클래스 목록, 설명을 뺀 줄인 정의)를 만들어 커밋했다. 검증기는 문서의
`metadata.profiles`에 선언한 프로필의 속성과 필수만 적용하므로 선언이 없는 알럿의 결과는 전과 같다.
`events`의 CHECK(마이그레이션 0313)와 Event 계약의 `class_uid` enum은 2004를 뺀 86개다. 결정은 D-095다.

## 계획과 달라진 점

- **받는 스크립트의 쓰기 전 검사를 둘 더했다.** 클래스 번호는 0 이상의 정수여야 하고(번호가 파일 이름이
  된다), 모든 `object_type`이 받은 객체 안에서 풀려야 한다(빠진 객체는 검증에서 조용히 실패한다). 참조를
  모으는 `references()`는 이 검사에 남겨 썼다.
- **`EVENT_CATEGORIES` 대신 `ocsf_schema.class_category()`를 뒀다.** "정의·CHECK·계약 enum·
  `EVENT_CATEGORIES`가 같다"는 확인은 시드 생성 함수가 86개 클래스 모두에서 정의의 카테고리를 쓰는지로
  한다(`tests/normalize/test_event_classes.py`).
- **기존 테스트의 기대값을 바꿨다.** 지운 테스트와 건너뛰게 한 테스트는 없다.
  `test_every_class_the_script_fetches_is_pinned_and_vice_versa`는 `CLASSES`가 없어져 클래스 파일을 파생
  클래스 목록·`CLASS_COUNT`와 대조한다. `test_ocsf_full_schema.py`는 개수(8·138 → 87·194), `events` CHECK
  테스트와 계약의 틀린 샘플은 1007(이제 실재하는 클래스)을 1999로 바꿨다.
- **계획의 "바꿀 곳"에 이름이 없던 파일:** `tests/fixtures/contracts/valid/event.json`(Windows 클래스
  샘플), 새 테스트 `test_ocsf_profiles.py`·`test_derive_ocsf_schema.py`·`test_event_classes.py`.
- **번호:** 마이그레이션 0313과 D-095를 그대로 썼다(2026-12-04에 `origin/main`은 `e51f1e5`, 열린 PR은
  #419뿐이고 D-092~D-094를 쓰며 마이그레이션이 없다).
- **db 테스트의 PostgreSQL은 16이다.** CI와 `compose.yaml`은 17.6이지만 로컬에 있던 `postgres:16-alpine`
  임시 컨테이너를 썼다(이미지를 새로 받지 않으려고).

## 다음 사람이 알아야 할 것

- **중간 커밋은 단독으로 테스트가 통과하지 않는다.** 검증기·스크립트, 받은 원본, 파생 파일,
  마이그레이션·계약을 리뷰하기 쉽게 나눠 커밋했고 브랜치 끝에서 통과한다(squash 머지 전제). 받은 정의 커밋
  (`306816f`)과 파생 파일 커밋(`fecf399`)은 스크립트 출력만 있는 생성물이라 리뷰에서 건너뛰어도 된다.
- **정의를 다시 받으면 파생도 다시 만든다.** `scripts/fetch_ocsf_schema.py` 다음에
  `scripts/derive_ocsf_schema.py`. 안 하면 기본 `pytest`가 실패한다.
- **새 클래스 번호는 세 곳이 같아야 한다.** `ocsf/classes/`(2004 제외), 마지막
  `events_ocsf_class_uid_check` 마이그레이션, 계약 `class_uid` enum. `test_event_classes.py`가 본다.
- **이 PR보다 먼저 머지되는 PR이 0313이나 D-095를 쓰면** 번호를 옮긴다. 0313은 마이그레이션 파일 이름과
  테스트 두 곳(`test_db_tables.py`, `test_normalize_db.py`의
  `test_rows_stored_before_the_wider_class_check_survive_it`), `decisions.md`의 D-068·D-095 서술에 있다.
  D-095는 `decisions.md`(D-007·D-061·D-068·D-095 행과 기록), `SOURCE.md`, 0313의 주석, 이 기록에 있다.
  2026-12-04에 열려 있던 AWS MCP 래퍼 PR은 D-092~D-094를 쓰고 마이그레이션이 없어 번호는 겹치지 않지만,
  `decisions.md`에서 병합 충돌이 날 수 있다.
- **`field_definition`·`required_children`은 원래 속성만 본다.** 매핑표에는 프로필 선언 문법이 없다.
  프로필 속성을 쓰는 표가 필요하면 그 이슈에서 인자를 더한다.
- **발급 Event는 지금도 OCSF 검증에 실패한다**(`activity_id`·`category_uid`·`type_uid` 없음). #423 몫이고
  `test_ocsf_profiles.py`가 지금 상태를 고정한다. #423이 고치면 그 테스트를 함께 바꾼다.
- **#424가 쓸 크기**(공백 없는 직렬화): 줄인 클래스 정의 최대 8,244자(4002, 87개 중 이것만 8,000자 초과),
  프로필 속성을 빼면 최대 4,738자, 객체 최대 3,104자(`device`), 클래스 목록 28,314자. deprecated 클래스는
  25개다.
- **레포 크기:** 원본 정의 약 4.7MB, 파생 약 1MB(디스크 기준).
- **줄바꿈:** git 인덱스의 OCSF JSON은 전부터 LF였고 `.gitattributes`로 체크아웃도 LF가 된다. 줄바꿈만
  바뀐 diff는 생기지 않았다. 이미 CRLF로 체크아웃된 다른 작업 폴더는 파일이 바뀌는 머지에서 LF가 된다.
- **Windows에서 `pnpm lint`는 로컬에서 실패했다.** 작업 폴더가 CRLF라 `prettier`가 이 이슈에서 손대지 않은
  파일까지 73개를 지적했다. `eslint`는 오류 0(기존 경고 1)이고, LF로 내보낸 HEAD 사본은
  `prettier --check`를 통과했다. CI 결과로 확인한다.
- **db 테스트는 PostgreSQL 16(로컬 `postgres:16-alpine`)으로 돌렸다.** CI는 17.6이다. Qdrant 테스트
  34개(그중 9개는 `db` 마커도 있다)는 CI에서 처음 확인된다.
- **이 PC에는 `pnpm`이 PATH에 없다.** `corepack`에 있던 pnpm 11.9.0을 네트워크를 끄고 썼다.
- **그 밖에 확인하지 못한 것:** 서버·개발 DB에 0313 적용, 실제 ELK. 0313은 공용 DB와 개발 DB에 적용하지
  않았다.
- **담당 확인(PR 리뷰).** 정규화·DB·공통 계약(L1·L2·L3·UI)·수집. 요청 문장은 계획 파일에 있다.

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`: 통과.
- `PYTHONUTF8=1 uv run pytest`: 3,236 통과(929 제외).
- `uv run python scripts/generate_contracts.py --check`, `uv run python scripts/derive_ocsf_schema.py --check`:
  통과.
- `frontend/`: `contracts:check`(37개 일치), `test`(237 통과), `build` 통과. `lint`는 위 CRLF 항목.
- db(임시 컨테이너 `soc422-pg`, `postgres:16-alpine`, 끝나고 삭제): 빈 DB에 마이그레이션 36개를 처음부터
  적용, `PYTHONUTF8=1 uv run pytest -m "db and not qdrant"` 876 통과. 이 이슈와 관련된 파일만 다시 돌리면
  157 통과: `test_normalize_db.py` 25, `test_db_tables.py` 91, `test_alert_skeleton_db.py` 15,
  `test_evidence_issue_db.py` 10, `test_l3_dev_seed_db.py` 10, `test_agent_dev_l1_db.py` 6.
- 실제 받기: `uv run python scripts/fetch_ocsf_schema.py`가 클래스 87·객체 194·프로필 15로 성공했고(cp949
  환경, `PYTHONUTF8` 없이), 다시 실행한 뒤 `git diff`가 비었다. 확정 전에 따로 받아 둔 사본과도 정의가
  같았다.
- 주요 새 테스트: `tests/normalize/test_ocsf_profiles.py`(손 샘플 `ocsf_profiles.json` 23건, 지금 알럿·폴백·
  발급 Event), `test_fetch_ocsf_schema.py`(가짜 HTTP, 실패 17가지에서 아무것도 안 씀),
  `test_derive_ocsf_schema.py`, `test_event_classes.py`, db의
  `test_a_windows_extension_class_event_passes_the_contract_and_is_stored`.
