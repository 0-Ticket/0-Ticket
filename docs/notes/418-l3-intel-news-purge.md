---
issue: 418
date: 2026-12-04
owner: Interludeal
plan: 418-l3-intel-news-purge.md
supersedes: [221-threat-intel.md]   # "보관 기간은 아직 없다" 중 필터 전 rss 행의 일회성 정리만 바뀌었다
---

# 필터 전에 저장한 rss 뉴스를 사람이 실행하는 명령으로 지운다

## 한 일

- L3 가설 재료인 뉴스 표 `threat_news`에는 저장 전 필터(#417) 전에 들어온 공격과 무관한 기사가 남아 있다. 이를 지우는 명령 `uv run python -m soc.l3.intel.purge --before <시각>`이 생겼다. 기본은 출처별 대상 건수만 내고, `--apply`를 붙이면 지운다. 삭제 전체가 트랜잭션 하나다.
- 대상은 `fetched_at`이 기준 시각보다 이른 `rss` 행 중, `include_categories`가 있는 출처(보안뉴스)의 행 전부와 `exclude_title`만 있는 출처(The Hacker News)의 제외 제목에 맞는 행이다.
- `cisa_kev` 행, `kev_entries`, ATT&CK 표, 규칙이 없는 출처와 설정에 없는 출처의 행, Hunt는 바뀌지 않는다. 설정에 없는 출처는 이름별 건수를 알린다.
- 정기 보관 기간·자동 삭제는 여전히 없다. 마이그레이션, 새 라이브러리, 환경변수는 없다.
- `docs/decisions.md`의 D-029 메모와 "기록"에 적었다.

## 계획과 달라진 점

계획 파일 "바뀐 점"(설정에 없는 출처는 이름별 건수) 말고, 작게 고른 것:

- 설정에 없는 출처의 건수도 `--before`보다 이른 `rss` 행만 센다. 줄은 `<이름>: 설정에 없는 출처, 남김 n`이다.
- 삭제하는 함수 이름은 `purge_news()`다. SQL은 `purge.py`에 두었고 `store.py`·`collect.py`는 고치지 않았다.
- `--app` 같은 줄임 인자는 받지 않는다(`allow_abbrev=False`). 틀린 `--before` 값은 오류 문구에 다시 출력하지 않는다.
- 샘플은 `tests/fixtures/l3_intel/purge_seed.json`을 새로 만들었다.

## 다음 사람이 알아야 할 것

- **삭제는 되돌릴 수 없다.** 이 명령은 필터 전 행 정리용이다. 나중에 늦은 기준 시각으로 다시 돌리면 필터를 통과해 쌓인 보안뉴스까지 지운다.
- **정리 대상**(모두 `kind = 'rss'`이고 `fetched_at`이 기준 시각보다 이른 행):

  | 설정의 출처 | 대상 | 출력 |
  |---|---|---|
  | `include_categories`가 있음(보안뉴스). `exclude_title`이 함께 있어도 같다 | 전부 | `대상 n` / `삭제 n` |
  | `exclude_title`만 있음(The Hacker News) | 제외 제목에 맞는 행 | `대상 n` / `삭제 n` |
  | 규칙 없음 | 없음 | `규칙 없음` |
  | 설정의 `rss` 출처가 아닌 이름 | 없음(지우지 않음) | 이름별 건수만 |

  `cisa_kev` 행은 어떤 출처 이름이든 대상이 아니다.
- **기준 시각 T를 정하는 법**: 옛 수집기를 모두 멈춘 뒤, 새 코드를 처음 돌리기 전의 시각(시간대 포함). 이미 새 코드로 띄운 환경은 `걸러냄`이 처음 나온 실행이 시작하기 직전 시각이다. 너무 이르면 무관한 행이 남고(더 늦은 T로 다시 실행하면 된다), 너무 늦으면 필터를 통과해 쌓인 행까지 지운다.
- **같은 T로 다시 실행해도 안전한 이유**: 대상은 `fetched_at < T`인 행뿐이다. `fetched_at`은 처음 받은 시각이라 다시 받아도 바뀌지 않고, 지운 뒤 다시 수집한 행은 T보다 뒤의 새 시각을 받는다. 그래서 같은 T의 두 번째 실행은 0건이다. T를 더 늦게 바꾸면 이 보장은 없다.
- **기준 시각을 늦게 잡아도 보안뉴스 피드에 남은 기간(약 하루)의 기사는 다시 수집으로 돌아오고, 피드에서 빠진 것만 잃는다.**
- **다시 수집한 같은 기사는 새 `id`를 받는다.** Hunt의 뉴스 `id`로 `threat_news`를 찾지 말고 `details`의 복사본을 쓴다.
- **옛 수집기가 하나라도 같은 DB에 쓰면 무관한 행이 다시 쌓인다**(실행기의 L3 생성 워커, `soc.l3 hunt`, `soc.l3.intel`). `config/local.toml`에서 `sources`를 다시 적고 필터 키를 빠뜨린 환경도 같다. 그런 환경에서 정리 명령은 그 출처를 `규칙 없음`으로 낸다.
- `config/local.toml`에서 다른 `rss` 출처에 `include_categories`를 넣으면 그 출처의 기준 이전 행도 모두 대상이다. 건수 보기에서 확인한다.
- `fetched_at`은 수집한 컴퓨터의 시계로 적힌 값이다.

### 공용 DB에서 실행하는 순서(담당 확인·머지 뒤, 이슈 담당자)

공용 DB의 정리는 담당 확인과 머지 뒤에 이슈 담당자가 팀에 알리고 실행한다.

1. 그 DB에 쓰는 옛 수집기를 모두 멈추고 시각 T를 적는다(시간대 포함, 예: `2026-12-04T14:00:00+09:00`). `config/local.toml`에서 `sources`를 다시 적었다면 필터 키를 함께 적는다. 이미 새 코드로 띄운 환경은 `걸러냄`이 처음 나온 실행이 시작하기 직전 시각을 T로 쓴다.
2. 백업한다. `pg_dump`의 `-t threat_news --data-only -f <파일>`을 쓰고 셸의 `>`는 쓰지 않는다. 파일에는 기사 본문이 있으므로 `data/`(커밋되지 않음)나 레포 밖에 둔다. 개발용 compose라면 아래와 같다.

   ```powershell
   docker compose exec -T postgres sh -c 'pg_dump -U $POSTGRES_USER -d $POSTGRES_DB -t threat_news --data-only -f /tmp/threat_news.sql'
   ```

   ```powershell
   docker compose cp postgres:/tmp/threat_news.sql data/threat_news.sql
   ```

   다시 수집한 뒤에 통째로 복원하면 `(source, source_ref)`가 겹친다.
3. 새 코드로 `uv run python -m soc.l3.intel`을 한 번 실행해 보안뉴스의 `걸러냄`이 `가져옴`보다 작은지 확인한다.
4. `uv run python -m soc.l3.intel.purge --before <T>`로 건수를 본다.
5. 같은 명령에 `--apply`를 붙여 지운다.
6. `uv run python -m soc.l3.intel`로 다시 수집하고, 같은 T로 `--apply`를 다시 실행해 0건인지 본다.
7. 실행기를 시작하고, 정리 전 대상 건수·지운 건수·다시 수집한 건수를 PR이나 이슈에 댓글로 더한다.

### 맞물리는 곳

- `threat_news`와 `soc.l3.intel`은 #221, 뉴스 API는 #239에서 만들었다(owner Pandyo). 담당 확인이 필요하다: 지운 과거 기사는 `GET /api/threat-news`에서 사라지고, 공용 DB의 `DATABASE_URL` 계정이 테이블 소유자인지는 코드로 알 수 없다.
- 열린 PR #419와 `docs/decisions.md` "기록" 맨 위가 겹친다(계획 시점 확인). 나중에 머지하는 쪽이 양쪽 줄을 모두 남긴다.

## 확인 방법

- 마무리 검사(2026-12-04): `uv run ruff format .`(567개 파일, 바뀐 것 없음), `uv run ruff check .`, `PYTHONUTF8=1 uv run pytest`(3088건), `scripts/generate_contracts.py --check`, `uv lock --check` 통과. `db` 테스트는 그 뒤 코드가 바뀌지 않아 아래 결과를 쓴다. `llm`·`embedder` 마커는 돌리지 않았다
- `PYTHONUTF8=1 uv run pytest`: 3088건 통과(새 기본 테스트 15건 포함). `PYTHONUTF8` 없이 나는 cp949 수집 오류는 #417 기록의 기존 문제다
- `PYTHONUTF8=1 uv run pytest -m db`: 874건 통과, 2건 실패, 7건 오류(약 23분)
  - 임시 PostgreSQL 16.15 컨테이너(`postgres:16-alpine`, trust 인증, UTF8). CI는 17.6이다
  - 통과하지 못한 9건은 모두 `tests/test_l2_branch_db.py`(2), `tests/test_case_index_qdrant.py`(4), `tests/test_tools_case_search_qdrant.py`(3)의 Qdrant 테스트이고 원인은 `QDRANT_URL`이 없는 것이다. Qdrant는 띄우지 않았다
  - 이 이슈와 관련된 결과: `test_l3_intel_db.py` 52/52(새 6, 기존 46). 같은 표를 쓰는 `test_l3_hunt_db.py` 47/47, `test_l3_hunt_worker_db.py` 19/19, `test_tools_local_intel_db.py` 24/24, `test_api_db.py` 40/40
- 구현 전 실패 확인: `tests/test_l3_intel.py`와 `tests/test_l3_intel_db.py` 모두 `soc.l3.intel.purge` import 오류로 수집 실패
- 주요 테스트
  - `tests/test_l3_intel.py`: `--before` 검사(없음, 형식, 시간대 없음, 미래), 줄임·누락 인자, 설정 오류, `DATABASE_URL` 없음, 접속 실패 출력에 주소 없음
  - `tests/test_l3_intel_db.py`(`db`, 새 6건): `test_purge_without_apply_only_counts`, `test_purge_apply_deletes_targets_only`, `test_purge_keeps_hunts_that_quote_deleted_news`, `test_purge_source_with_both_rules_takes_all_rows`, `test_purge_after_recollect_finds_nothing`, `test_purge_failure_deletes_nothing`

### 임시 DB 재현(실제 출처, 2026-12-04)

임시 컨테이너 `soc418-pg`(`postgres:16-alpine`)의 빈 DB에 마이그레이션 35개를 적용했다. 필터 키를 뺀 설정으로 수집 → 시각 T 기록 → 기본 설정으로 수집 → `purge --before T` → `--apply` → 다시 수집 → 같은 T로 `--apply`. "필터 키를 뺀 설정으로 수집"은 저장소 설정에서 `include_categories`·`exclude_title`만 뺀 값으로 `collect()`를 부르는 임시 스크립트로 했고, 그 스크립트는 커밋하지 않았다.

| 단계 | `boannews` | `thehackernews` | `cisa_kev` |
|---|---|---|---|
| 필터 없이 수집: 새로 저장 | 50 | 50 | 1811 |
| 필터 설정으로 수집: 걸러냄 / 새로 저장 | 35 / 0 | 3 / 0 | 0 / 0 |
| 정리 건수 보기: 대상 | 50 | 3 | - |
| `--apply`: 삭제 | 50 | 3 | - |
| 삭제 뒤 행 수 | 0 | 47 | 1811 |
| 다시 수집: 걸러냄 / 새로 저장 | 35 / 15 | 3 / 0 | 0 / 0 |
| 같은 T로 `--apply`: 삭제 | 0 | 0 | - |
| 마지막 행 수 | 15 | 47 | 1811 |

건수 보기 전후의 행 수는 같았다. 같은 컨테이너에서 `pg_dump -t threat_news --data-only -f`가 성공하는 것도 확인했다(compose의 두 명령은 실행하지 않았다). 끝난 뒤 `docker rm -f -v soc418-pg`로 지웠고, 컨테이너와 그 볼륨은 남지 않았다.

### CI에서 처음 확인되는 것

- Qdrant 테스트 9건(`QDRANT_URL`이 없어 로컬에서 통과하지 못함)
- PostgreSQL 17.6에서의 `db` 테스트(로컬은 16.15)

### 사람이 확인

- 위 재현 건수를 PR에 적는다.
- 공용 DB 실행(위 순서)은 담당 확인·머지 뒤에 하고 건수를 PR 댓글로 더한다.
- 담당 확인(Pandyo): `threat_news` 삭제(#221), 뉴스 API에서 사라지는 과거 기사(#239), 공용 DB의 `DATABASE_URL` 계정.
