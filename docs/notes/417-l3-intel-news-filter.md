---
issue: 417
date: 2026-12-04
owner: Interludeal
plan: 417-l3-intel-news-filter.md
supersedes: [221-threat-intel.md]   # RSS 파싱·저장 규칙과 수집 출력 줄만 바뀌었다. 나머지는 그대로다
---

# L3 뉴스 수집이 저장 전에 출처별 규칙으로 기사를 거른다

## 한 일

- `soc.l3.intel`은 RSS 기사를 `threat_news`에 넣기 전에 출처별 규칙으로 거른다. 보안뉴스는 `<category>`가 `사건·사고`인 기사만, The Hacker News는 제목에 제외 문구 6개가 없는 기사만 저장한다. CISA KEV와 규칙이 없는 `rss` 출처는 전부 저장한다.
- `[[l3.intel.sources]]`에 선택 키 `include_categories`, `exclude_title`이 생겼다. 틀린 값과 모르는 키는 `ConfigError`이고 메시지에 설정 값을 넣지 않는다.
- 결과 줄이 `이름: 가져옴 n, 걸러냄 n, 새로 저장 n, 갱신 n, 실패 x`가 됐다. 가설 생성 워커 로그와 `soc.l3 hunt` 출력에도 같은 줄이 나온다. 제목과 카테고리 문자열은 출력하지 않는다.
- `docs/decisions.md`의 L3 위협 시나리오 입력(D-029) 메모와 "기록"에 필터를 적었다. 새 라이브러리, 환경변수, 마이그레이션은 없다.

## 계획과 달라진 점

없음. 작게 고른 것만 적는다.

- 두 비교 함수(`category_allowed`, `title_excluded`)를 묶어 부르는 `_wanted(source, item)`를 `collect.py`에 두었다.
- 출처 표는 `name`을 먼저 읽고 모르는 키를 검사한 뒤 `kind`를 본다. 모르는 키 메시지에 출처 이름을 넣기 위해서다.

## 다음 사람이 알아야 할 것

- **웨비나 문구는 작은 표본으로 정했다.** 2026-12-03에 The Hacker News로 제한한 검색 1회의 웨비나 관련 글 10건으로 골랐고, 그중 7건을 거른다. `Webinar:`로 시작하는 모양, `webinar guide`, 제목에 webinar가 없는 홍보 글은 통과한다. 머지 후 걸러냄 건수와 통과한 홍보 글을 지켜본다.
- **`config/local.toml`.** `config/local.toml`에서 `[[l3.intel.sources]]`를 다시 적었다면 `include_categories`·`exclude_title`도 함께 적는다. 빠지면 필터 없이 저장되고 `걸러냄 0`으로 나온다.
- **출처 표의 모르는 키.** `config/local.toml`의 출처에 `name`·`kind`·`url`·`include_categories`·`exclude_title` 밖의 키가 있으면 시작이 실패한다.
- **피드가 분류 이름이나 형식을 바꾸면** 보안뉴스는 종료 코드 0인 채 `걸러냄`이 `가져옴`과 같아지고 저장이 0건이 된다. 건수로 알아챈다. 가운뎃점은 U+00B7이고 닮은 글자는 맞지 않는다.
- **이미 저장된 행은 남는다.** 다시 받아 필터에 걸려도 지우거나 갱신하지 않는다. 카테고리는 저장하지 않으므로 기존 보안뉴스 행은 카테고리로 거를 수 없고, 정리 작업이 다시 쓸 수 있는 것은 `title_excluded()`다. 가설 생성 입력은 최근 `news_window_days`일만 보므로 기존 행은 시간이 지나면 입력에서 빠진다. 뉴스 API에는 계속 보인다.
- **Windows(cp949)에서 `uv run pytest`가 수집 오류 5건으로 멈추는 것은 이 브랜치와 무관한 기존 문제다**(`tests/fixtures/api/ui_seed.json`을 인코딩 지정 없이 읽는 테스트들). `PYTHONUTF8=1`로 피한다.
- **열린 PR #419와 `docs/decisions.md`가 겹친다**(2026-12-04 확인). 둘 다 "기록" 맨 위에 줄을 더해 병합 충돌이 난다. 나중에 머지하는 쪽이 양쪽 줄을 모두 남긴다. `config/default.toml`은 둘 다 고치지만 자동으로 합쳐진다.

## 확인 방법

- 마무리 검사(2026-12-04): `uv run ruff format .`(바뀐 파일 없음), `uv run ruff check .`, `PYTHONUTF8=1 uv run pytest`(3073건 통과, 921건 제외), `scripts/generate_contracts.py --check`, `uv lock --check` 모두 통과. `db` 테스트는 다시 돌리지 않았고 아래 결과를 쓴다. `llm`·`embedder` 마커는 돌리지 않았다
- `uv run ruff format --check .`, `uv run ruff check .`: 통과(564개 파일)
- `uv run pytest`(이 Windows PC)
  - 그대로: 수집 오류 5건(위 cp949)
  - `PYTHONUTF8=1`: 3073건 통과, 921건 제외
- `PYTHONUTF8=1 uv run pytest -m db`: 868건 통과, 2건 실패, 7건 오류(약 22분)
  - 임시 PostgreSQL 16.15 컨테이너(`postgres:16-alpine`, trust 인증, UTF8). CI는 17.6이다
  - 통과하지 못한 9건은 모두 `qdrant` 표시 테스트이고 원인은 `QDRANT_URL`이 없는 것이다. Qdrant는 띄우지 않았고, 이 브랜치가 고친 파일이 아니다
  - 새 테스트 5건과 기대값을 고친 9건은 모두 통과했다
  - `test_l3_intel_db.py` 46/46, `test_l3_hunt_db.py` 47/47, `test_l3_hunt_worker_db.py` 19/19, `test_tools_local_intel_db.py` 24/24
- 구현 전 실패 확인
  - 기본 테스트(구현 전): `tests/test_l3_intel.py`는 `category_allowed` import 오류, `tests/test_l3_config.py`는 15건 실패·13건 통과
  - db 테스트(구현 뒤에 `origin/main` 코드 사본에 새 테스트와 샘플을 넣어 확인): 새 5건과 고친 9건, 모두 14건이 실패하고 나머지 32건은 통과
- 주요 테스트
  - `tests/test_l3_intel.py`: 카테고리 파싱(여러 개, 앞뒤 공백, CDATA 안 엔티티, 빈 값), `category_allowed`, 기본 설정 문구의 제외·유지 제목
  - `tests/test_l3_config.py`: 기본 필터 값(U+00B7), 틀린 필터 설정과 모르는 키 거부(메시지에 값 없음), 다른 표의 키는 무시
  - `tests/test_l3_intel_db.py`(`db`)
    - 새 테스트: `test_filtered_items_are_not_saved`, `test_sources_without_rules_save_everything`, `test_source_with_both_rules_needs_both_to_pass`, `test_fully_filtered_source_succeeds`, `test_filtered_items_leave_stored_rows_untouched`
    - 기대값을 고친 테스트: `test_collect_saves_all_sources`, `test_same_items_twice_are_stored_once`, `test_changed_item_is_updated`, `test_failed_sources_are_skipped_and_others_saved`, `test_timeout_source_is_skipped`, `test_output_has_counts_only`, `test_new_attack_version_is_added_next_to_old`, `test_stored_attack_version_without_detail_is_downloaded_again`, `test_stored_attack_version_without_actors_is_downloaded_again`
- 샘플 크기: `boannews_rss.xml` 2,700바이트, `thn_rss.xml` 2,727바이트(테스트의 RSS 상한 5,000바이트)

### 실제 출처로 실행(임시 DB, 2026-12-03)

빈 임시 DB에 마이그레이션 35개를 적용하고 `uv run python -m soc.l3.intel`을 두 번 이어서 돌렸다. 두 번 다 종료 코드 0, 실패 없음.

| 출처 | 1차 가져옴 | 1차 걸러냄 | 1차 새로 저장 | 1차 갱신 | 2차 가져옴 | 2차 걸러냄 | 2차 새로 저장 | 2차 갱신 |
|---|---|---|---|---|---|---|---|---|
| `boannews` | 50 | 36 | 14 | 0 | 50 | 36 | 0 | 0 |
| `thehackernews` | 50 | 2 | 48 | 0 | 50 | 2 | 0 | 0 |
| `cisa_kev` | 1810 | 0 | 1810 | 0 | 1810 | 0 | 0 | 0 |
| `attack` | 706 | 0 | 706 | 0 | 건너뜀(버전 20.0이 이미 있음) | | | |

실행 뒤 `threat_news` 행은 `boannews` 14, `thehackernews` 48, `cisa_kev` 1810이고 `kev_entries`는 1810이다.

### CI에서 처음 확인되는 것

- `qdrant` 표시 테스트 9건: `tests/test_case_index_qdrant.py` 4건, `tests/test_tools_case_search_qdrant.py` 3건, `tests/test_l2_branch_db.py` 2건
- PostgreSQL 17.6에서의 `db` 테스트(로컬은 16.15)

### 사람이 확인

- 위 실제 출처 실행 건수를 PR에 적는다.
- 쓰는 환경에서 순서대로: `config/local.toml`에서 `sources`를 덮어썼다면 필터 키를 함께 적고 다른 키는 지운다(있으면 시작 실패) → `uv run python -m soc.l3.intel` → `걸러냄` 건수 확인 → 새로 들어온 보안뉴스 행이 `사건·사고` 기사뿐인지 확인(카테고리는 저장하지 않으므로 원문에서 본다)
- 담당 확인(Pandyo): `soc.l3.intel`·`[l3.intel]` 설정(#221), 가설 생성 입력과 로그 줄(#223), 뉴스 API에 보이는 기사(#239)
