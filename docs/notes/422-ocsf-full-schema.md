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

- **커밋 하나만으로는 테스트가 통과하지 않는다.** 검증기·스크립트, 받은 원본, 파생 파일, 마이그레이션·계약을
  리뷰하기 쉽게 나눠 커밋해 중간 커밋에는 실패하는 테스트가 있다. 브랜치 끝에서 통과한다.
- **정의를 다시 받으면 파생도 다시 만든다.** `scripts/fetch_ocsf_schema.py` 다음에
  `scripts/derive_ocsf_schema.py`. 안 하면 기본 `pytest`가 실패한다.
- **새 클래스 번호는 세 곳이 같아야 한다.** `ocsf/classes/`(2004 제외), 마지막
  `events_ocsf_class_uid_check` 마이그레이션, 계약 `class_uid` enum. `test_event_classes.py`가 본다.
- **0313을 다른 PR이 먼저 쓰면** 번호를 옮긴다. 파일 이름은 `test_db_tables.py`와
  `test_normalize_db.py`(`test_rows_stored_before_the_wider_class_check_survive_it`)에도 있고, D-095는
  `decisions.md`·`SOURCE.md`·0313의 주석에 있다.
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
- **Windows에서 `pnpm lint`:** 작업 폴더가 CRLF면 `prettier --check`가 73개 파일에서 실패한다(이 이슈가
  만든 것이 아니다. 다시 만든 생성 파일은 LF다). `eslint`는 오류 0(기존 경고 1), LF로 내보낸 사본의
  `prettier --check`는 통과했다.
- **이 PC에는 `pnpm`이 PATH에 없다.** `corepack`에 있던 pnpm 11.9.0을 네트워크를 끄고 썼다.
- **확인하지 못한 것:** Qdrant 테스트(`QDRANT_URL` 없음, CI에서 확인), PostgreSQL 17.6, 서버·개발 DB에 0313
  적용, 실제 ELK. 0313은 공용 DB와 개발 DB에 적용하지 않았다.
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
