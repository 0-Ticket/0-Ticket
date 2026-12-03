---
issue: 417
date: 2026-12-03
owner: Interludeal
supersedes: [221-threat-intel.md]
---

# L3 뉴스 수집에서 공격과 무관한 기사를 카테고리·제목 필터로 걸러 저장하지 않게 하기

## 목표

`soc.l3.intel`이 RSS 기사를 저장하기 전에 출처별 규칙(허용 카테고리, 제외 제목 패턴)으로 공격과 무관한 기사를 걸러 `threat_news`에 넣지 않는다. CISA KEV는 거르지 않는다. 출력에는 출처별로 걸러낸 건수가 나온다.

`supersedes`는 `221-threat-intel.md`의 RSS 파싱·저장 규칙과 수집 출력 줄만 바꾼다. 나머지는 그대로다.

## 방법

우선순위는 엉뚱한 기사를 막는 것이 먼저다. 수집량이 줄어드는 문제는 걸러낸 건수로 지켜본 뒤 후속으로 보강한다.

### 1. 설정 (`[[l3.intel.sources]]`)

```toml
# boannews
include_categories = ["사건·사고"]   # 가운뎃점은 U+00B7
# thehackernews
exclude_title = [
    "weekly recap",
    "threatsday",
    "[webinar]",
    "expert webinar",
    "watch this webinar",
    "join this webinar",
]
```

- 두 키는 선택이고 `kind = "rss"`에만 허용한다.
- 아래는 `ConfigError`다.
  - `cisa_kev` 출처에 두 키 중 하나를 적음
  - 값이 목록이 아님, 빈 목록, 문자열이 아닌 원소, 빈 문자열이나 공백뿐인 문자열
  - 출처 표에 `name`·`kind`·`url`·`include_categories`·`exclude_title` 밖의 키가 있음. 메시지에는 출처 이름과 모르는 키 이름만 넣고 값은 넣지 않는다. 이 검사는 `[[l3.intel.sources]]` 표에만 적용한다.
- 보안뉴스에는 제목 패턴을 두지 않고, 공격 키워드 조건도 더하지 않는다. The Hacker News 패턴에 맨 `webinar`와 `webinar:`는 넣지 않는다. 출처 `name`은 저장 키라 바꾸지 않는다.

### 2. 파싱 (`parse.py`)

- `NewsItem`에 카테고리(문자열 여러 개, 기본은 빈 값)를 더한다.
- `parse_rss()`는 item의 `<category>`를 모두 읽고 제목과 같은 `clean_text`로 정리한다. 정리 뒤 빈 값은 버린다.
- KEV 항목의 카테고리는 비어 있다.

### 3. 비교 (`collect.py`)

DB를 모르는 함수 두 개 `category_allowed(categories, allowed)`, `title_excluded(title, patterns)`를 `collect.py`에 둔다.

- 카테고리: 설정 값은 앞뒤 공백을 뺀다. 정리한 item 카테고리 중 하나라도 허용 값과 **정확히 같으면** 통과한다. 유니코드 정규화는 하지 않는다.
- `include_categories`가 있는 출처에서 카테고리가 없는 item은 버린다.
- 제목: 정리한 제목에 대해 `casefold()` 부분 문자열로 비교한다. 정규식은 쓰지 않는다.
- 한 출처에 두 키가 다 있으면 둘 다 통과해야 저장한다.
- 규칙이 없는 `rss` 출처와 `cisa_kev`는 거르지 않는다.

### 4. 저장과 출력

- 데이터가 흐르는 순서: 받기 → 파싱 → (`rss`만) 필터 → `save_news()`.
- **이미 저장된 기사를 다시 받았는데 필터에 걸리면 지우지도 갱신하지도 않는다.**
- 출력 줄은 `이름: 가져옴 n, 걸러냄 n, 새로 저장 n, 갱신 n, 실패 x`다. `가져옴`은 필터 전 파싱한 수다. KEV와 ATT&CK 줄에도 `걸러냄 0`을 쓴다. ATT&CK을 건너뛴 줄은 그대로다.
- 한 출처의 항목이 전부 걸러져도 성공이다(종료 코드 0).
- 카테고리와 제목은 밖에서 온 문자열이다(`docs/security.md`). 비교에만 쓰고 출력·로그에는 건수만 남긴다.
- 가설 생성 워커와 수동 명령 `soc.l3 hunt`는 `format_results` 줄을 그대로 내보내므로 `generate.py`·`command.py` 코드는 바꾸지 않는다.

### 5. 결정 목록 (`docs/decisions.md`, 개발 때 고친다)

- L3 위협 시나리오 입력(D-029) 메모에 더한다: "RSS는 저장 전에 출처별 규칙(허용 카테고리, 제외 제목)으로 공격과 무관한 기사를 거르고 저장하지 않는다. CISA KEV는 거르지 않는다(#417)"
- "기록"에 더한다: "#417 · L3 위협 시나리오 입력(D-029) 메모에 RSS 저장 전 출처별 필터를 더했다. 사용자가 계획을 확정함."

### 순서

샘플(`tests/fixtures/l3_intel/`) → 테스트 → 파싱 → 설정 검사·비교 함수·저장 전 필터·출력 → `config/default.toml` → 결정 목록·개발 기록.

### 테스트

| 구분 | 파일 | 확인하는 것 |
|---|---|---|
| 기본 | `tests/test_l3_intel.py` | 카테고리 파싱(여러 개, 없음, KEV는 빈 값), 두 비교 함수, 바뀐 샘플의 기대값 |
| 기본 | `tests/test_l3_config.py` | 기본 설정의 필터 값, 틀린 설정 거부 |
| db | `tests/test_l3_intel_db.py` | 허용 항목만 저장, The Hacker News 제외와 `webinar`가 든 공격 기사 저장, 규칙 없는 출처, KEV 두 표 저장, 전부 걸러짐, 기존 행 유지, 출력 줄과 문자열 미노출. `l3_config()`에 필터 키를 더하고 건수 기대값을 고친다 |
| db | `tests/test_l3_hunt_db.py`, `tests/test_l3_hunt_worker_db.py` | 고치지 않고 통과하는지 |

- 샘플은 모두 손으로 만든다. 실제 피드 원문과 기사 제목은 옮기지 않는다(`docs/security.md` "데이터").
- 보안뉴스 샘플의 기존 두 항목(지시처럼 보이는 제목 포함)에는 `사건·사고`를 붙여 남기고, 새 항목은 뒤에 더한다.
- `test_l3_intel_db.py`의 RSS 응답 상한은 5,000바이트다. 샘플은 그 아래로 둔다.

계획에서 새로 정한 것도 테스트로 고정한다.

| 고정할 동작 | 구분 | 파일 |
|---|---|---|
| 두 필터 키가 모두 있는 출처는 둘 다 통과해야 저장된다. 하나만 통과하는 항목은 양쪽 모두 저장되지 않는다 | db | `tests/test_l3_intel_db.py` |
| 출처 표의 모르는 키는 `ConfigError`이고, 메시지에 출처 이름과 키 이름은 있고 그 값은 없다 | 기본 | `tests/test_l3_config.py` |
| 이미 저장된 행은 다시 받은 내용이 필터에 걸려도 지워지거나 바뀌지 않는다(`updated_at` 포함) | db | `tests/test_l3_intel_db.py` |

## 바꿀 곳

`src/soc/l3/intel/`과 `[l3.intel]` 설정은 #221, 가설 생성은 #223, 뉴스 API는 #239에서 만들었다(각 계획의 owner Pandyo). **담당 확인 필요**하며 PR 리뷰에서 받는다.

- `src/soc/l3/intel/parse.py`: `NewsItem` 카테고리, `<category>` 읽기. 필터에 필요하다. (#221, 담당 확인 필요)
- `src/soc/l3/intel/collect.py`: `Source` 필터 필드, `read_settings()` 검사, 비교 함수, 저장 전 필터, `SourceResult`의 걸러낸 건수, `format_results()`. (#221, 담당 확인 필요)
- `config/default.toml`: `[[l3.intel.sources]]`에 출처별 규칙. `local.toml`에서 `sources`를 다시 적으면 필터 키도 적어야 한다는 주석. (#221, 담당 확인 필요)
- `tests/fixtures/l3_intel/boannews_rss.xml`, `thn_rss.xml`: 카테고리와 걸러지는 항목·남는 항목
- `tests/test_l3_intel.py`, `tests/test_l3_intel_db.py`, `tests/test_l3_config.py`: 새 테스트와 바뀐 기대값(지우거나 건너뛰지 않음)
- `docs/decisions.md`: D-029 메모와 "기록" 한 줄(위 5)
- `docs/notes/417-l3-intel-news-filter.md`: 개발 기록

## 다른 코드와 맞물리는 곳

- **새 설정 키** `include_categories`, `exclude_title`. 새 의존성, 새 환경변수, 마이그레이션은 없다.
- **출처 표의 모르는 키를 거부한다.** `config/local.toml`의 출처에 다른 키가 있으면 시작이 실패한다. PR "사람이 확인"과 개발 기록에 적는다.
- **`config/local.toml`.** L3 설정 로더는 목록을 통째로 덮어쓴다. PR "사람이 확인"과 개발 기록 "다음 사람이 알아야 할 것"에 적는다: "`config/local.toml`에서 `[[l3.intel.sources]]`를 다시 적었다면 `include_categories`·`exclude_title`도 함께 적는다. 빠지면 필터 없이 저장되고 `걸러냄 0`으로 나온다."
- **수집 출력 줄(#221).** `걸러냄`이 더해진다. 가설 생성 워커의 로그와 수동 `soc.l3 hunt` 출력(#223)에도 같은 줄이 나온다.
- **`NewsItem`(#221).** 기본값이 있는 필드가 늘어난다. 저장하는 열은 그대로다.
- **가설 생성 입력(#223)과 뉴스 API(#239).** 코드와 모델은 그대로이고, 새로 들어오는 기사가 줄어든다.
- **후속 정리 작업(기존 `threat_news` 행).** 카테고리를 저장하지 않으므로 기존 보안뉴스 행은 카테고리로 거를 수 없다. 다시 쓸 수 있는 것은 `title_excluded()`다.

## 범위 밖

- 이미 `threat_news`에 들어간 무관한 행의 정리(후속 이슈)
- CISA KEV, ATT&CK 수집
- LLM으로 기사를 분류하는 필터, 기사 본문(`content:encoded`) 읽기
- 카테고리 저장(컬럼, 마이그레이션, 뉴스 API 모델)
- `recent_news()`의 선택 방식, `news_limit`·`news_window_days`, `l3_hypothesize` 프롬프트
- 보안뉴스 피드 주소 교체
- 수집량 보강(허용 카테고리 추가, 출처 추가, `recent_news` 배분)
- The Hacker News의 벤더 칼럼, 정책·법정 기사, 제목에 위 패턴이 없는 웨비나 홍보 글

## 완료 기준

- [ ] 손으로 만든 보안뉴스 샘플에 허용 카테고리 항목과 아닌 항목(`<category>` 포함)이 있고, 허용 항목만 저장된다. 지시처럼 보이는 제목의 항목은 샘플에 남긴다
- [ ] `include_categories`가 있는 출처에서 카테고리가 없는 항목은 저장되지 않는다
- [ ] 카테고리가 여러 개면 하나만 맞아도 저장되고, 앞뒤 공백이 있어도 맞는다
- [ ] The Hacker News 샘플의 `Weekly Recap`, `ThreatsDay`, 웨비나 홍보 문구 항목은 대소문자와 관계없이 저장되지 않고, 일반 공격 기사와 제목에 `webinar`가 든 공격 기사는 저장된다
- [ ] 규칙이 없는 `rss` 출처는 지금처럼 모두 저장된다
- [ ] CISA KEV 항목은 필터와 관계없이 모두 `threat_news`와 `kev_entries`에 저장된다
- [ ] 기본 설정의 허용 카테고리(U+00B7)와 제외 문구가 이 계획의 값이다
- [ ] 틀린 필터 설정(`cisa_kev`에 적음, 목록이 아님, 빈 문자열이나 공백뿐인 문자열)은 `ConfigError`다
- [ ] 빈 목록, 문자열이 아닌 원소, 출처 표의 모르는 키도 `ConfigError`이고, 모르는 키 메시지에는 출처 이름과 키 이름만 있고 값은 없다
- [ ] 출력에 출처별 걸러낸 건수가 나오고 기사 제목·카테고리 문자열은 나오지 않는다
- [ ] 전부 걸러진 출처는 성공이고(종료 코드 0) 건수가 나온다
- [ ] 두 필터 키가 모두 있는 출처는 둘 다 통과해야 저장된다
- [ ] 이미 저장된 행은 필터 때문에 지워지거나 바뀌지 않는다
- [ ] 샘플이 바뀌어 달라지는 기존 테스트의 기대값을 고친다(테스트를 지우거나 건너뛰지 않음)
- [ ] `docs/decisions.md`의 D-029 메모와 "기록"이 갱신됐다
- [ ] 실제 출처로 한 번 실행해 출처별 가져옴·걸러냄·저장 건수를 PR에 적는다
- [ ] `db` 마커 테스트 통과
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest` 통과
- [ ] `docs/plans/`에 확정 계획, `docs/notes/`에 개발 기록. 기록 "다음 사람이 알아야 할 것"에 아래를 적는다
  - 웨비나 문구는 검색으로 본 웨비나 관련 글 10건의 작은 표본으로 정했다. 머지 후 걸러냄 건수와 통과한 홍보 글을 지켜본다
  - `config/local.toml`에서 `sources`를 다시 적은 환경은 필터 키도 적어야 하고, 출처 표에 다른 키가 있으면 시작이 실패한다

계획 확정 시점에는 로컬 Docker 엔진에 연결되지 않았다. `db` 마커 테스트와 실제 출처 실행에는 PostgreSQL이 필요하다.

## 토론으로 정한 것

원래 이슈와 달라지거나 이슈가 정하지 못한 것이다.

1. **The Hacker News 제외 문구는 6개다**(위 1). 이슈 예시 `expert webinar`만으로는 부족하다. 2026-12-03에 그 사이트로 제한한 검색 1회의 웨비나 관련 글 10건을 제목 형식으로 세면 `[Webinar]` 4, `this webinar` 2, `Webinar:` 1, `expert webinar` 1, `webinar guide` 1, 제목에 표시 없음 1이었다. 고른 문구는 7건을 거른다. `webinar:`는 부분 문자열 비교라 같은 모양의 공격 기사 제목도 버릴 수 있어 뺐다. 전수 조사가 아니고, 웨비나 목록 페이지는 열지 못했다.
2. **카테고리는 `clean_text`로 정리한 뒤 정확히 비교한다.** 이슈의 "앞뒤 공백을 뺀 값"에 더해 CDATA 안의 HTML 엔티티도 풀린다. NFC·NFKC 정규화는 `・`(U+30FB)나 `•`(U+2022)를 `·`(U+00B7)로 바꾸지 않아 넣지 않는다.
3. **빈 목록도 `ConfigError`다.** `include_categories = []`는 뜻이 모호하고 전부 버리는 설정이 될 수 있다.
4. **출처 표의 모르는 키는 `ConfigError`다.** 이슈에 없던 것이다. 지금처럼 무시하면 키 오타로 필터가 조용히 꺼진다. 값은 메시지에 넣지 않고, 다른 설정 표에는 적용하지 않는다.
5. **`걸러냄`은 모든 결과 줄에 쓰고, 전부 걸러진 출처는 성공이다.** 줄 형식을 하나로 두고, 모두 무관한 것은 오류로 보지 않는다.
6. **`local.toml` 영향은 안내로만 알린다.** 규칙 없는 `rss` 출처는 정상 동작이라 경고 코드를 넣지 않는다.
7. **비교 함수는 `collect.py`에 둔다.** 새 모듈을 만들 만큼의 양이 아니다.
8. **새 결정 번호를 만들지 않고 D-029 메모와 "기록"에 적는다.** 같은 주제의 세부 규칙이다. `docs/decisions.md`는 계획 커밋에 넣지 않고 개발 때 고친다(사용자 지시).
9. **이미 저장된 기사를 다시 받았는데 필터에 걸리면 지우지도 갱신하지도 않는다.**

## 바뀐 점

- 2026-12-03: 계획에서 새로 정한 것(두 필터 키 동시 적용, 출처 표의 모르는 키 거부와 값 없는 메시지, 기존 행 유지)도 테스트로 고정한다. 테스트 표와 완료 기준(두 필터 키 항목)에 더했다.
