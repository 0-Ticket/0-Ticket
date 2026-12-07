---
issue: 423
date: 2026-12-04
owner: Interludeal
plan: 423-event-normalize-restore.md
supersedes: [382-siem-direct-evidence.md, 349-event-mapping-tables.md]
---

# 이벤트 정규화 룰을 되살리고 L3가 정규화 Event를 읽게 함

`supersedes`는 일부만 바꾼다. 382의 "이벤트를 정규화하지 않는다"와 349의 nginx 판별·읽을 수 없는 요청
시각 처리다.

## 한 일

#382가 지운 이벤트 정규화를 되살리고 수집 대상을 알럿 1개와 이벤트 6개(옛 5개 + `filebeat-*`)로 켰다.
nginx·ModSecurity는 4002, 클라우드 감사 로그는 6003이고, 클래스를 못 정하거나 룰이 실패하면 사유 코드를
남긴 Base Event다. 이벤트는 Alert가 되지 않고, 정규화는 알럿을 먼저 처리한다. 같은 SIEM 문서는 `evt_`
하나이고 발급 Event는 OCSF 검증을 통과한다. L3 프롬프트는 수집 Event를 `query_records`·`get_event`로
읽게 했다. 결정은 D-099다.

## 되살린 방식

| 커밋 | 내용 |
|---|---|
| `chore(normalize): restore deleted files` | `d2b2c98^`에서 **그대로** 되살린 22개: `event_tables.py`, `mapping_tables/events/` 9개, `tests/fixtures/normalize/events/`·`event_tables/` 7개, `test_event_{assemble,quality,tables,transforms}.py`, `test_web_event_samples.py` |
| `feat(normalize): port event paths` | 남은 파일에 **이벤트 부분만 이식**(아래 목록) |
| `test(normalize): restore event tests` | 남은 테스트 파일에서 #382가 지운 이벤트 테스트와 `destination.json`을 되돌림. `test_normalize_db.py`는 #422의 클래스 목록을 두고 3-way로 합침 |
| 그 뒤 | 계획에 따른 수정 |

`8e53b5b`처럼 #382의 테스트 변경을 거꾸로 적용하면 #382가 더한 **알럿 테스트도 함께 빠진다.** 마무리 때
`main`과 수집한 테스트 ID를 대조해 찾았고, 알럿의 저장 원자성(`test_alert_save_and_status_are_written_together`),
조회 실패 뒤 재시도(`test_retry_succeeds_after_transient_lookup_failure`), 목적지 생략 테스트의 알럿 두
경우(`alert_same_ip`, `alert_destination_only`)를 되돌렸다. 지금 `main`에만 있는 테스트 ID 10개는 동작이 계획대로
바뀐 것(이벤트 거부·실패 기대 6, 발급 Event 검증 실패 1, 수집 원본을 두고 새로 발급 1)과 매개변수가 붙은 둘뿐이다.
되돌리기 방식으로 파일을 다룰 때는 테스트 ID를 대조한다.

이식한 것:

- `mapping.py`: `normalize()`의 이벤트 분기, `_web_event`, `_cloud_event`, `_base_event`, `_event`,
  `_entities`, `_source`, 상수(`REQUEST_TIME_GAP`·`REQUEST_TIME_CODE`·`_WEB_INDEX`·`_CLOUD_INDEX`·
  `API_ACTIVITY_PREFIXES`·`ENTITY_FIELDS`·`_ABSENT`)와 import. `d2b2c98^`와의 차이는 #422의
  `class_category` 줄뿐인 것을 확인했다.
- `transforms.py`: `HTTP_ACTIVITY_IDS`, `http_method`·`method_name`·`to_int`·`geo_coordinates`·`ctime_utc`와
  보조 함수·상수
- `errors.py`: `EVENT_PARTIAL_REASONS`, `EVENT_FALLBACK_REASONS`
- `store.py`: `_TABLES`·`_COLUMNS`의 event
- `run.py`: 알럿 폴백의 "알럿만" 조건
- `reprocess.py`: `_EVENT_COLUMNS`, `KINDS`, `_EVENT_CANDIDATES`, `_EVENT_CURRENT`, `_one_event`, 종류 분기
- `__main__.py`: `reprocess --kind alert|event`
- `table_check.py`: `EventTables` import, `EVENT_CODE_FILLED`, `check_event_tables`. #382가 더한 `common`
  엔티티의 ECS 필드 검사는 그대로 뒀다.

`transforms.py`·`errors.py`·`store.py`·`run.py`·`reprocess.py`·`__main__.py`는 #382 뒤에 바뀐 적이 없고
#382가 이 파일들에서 바꾼 것이 모두 이벤트 부분이라, #382의 변경을 거꾸로 적용한 결과가 `d2b2c98^`와
같다. 파일을 덮어쓴 것이 아니라 변경 묶음을 거꾸로 적용했다.

이식 뒤 계획 수정 전의 기준선은 `tests/normalize` 763건 통과, 1건 실패(#422 뒤 유효해진 클래스 1007)였다.

계획에 따라 바꾼 것:

- 판별: `nginx.yaml`은 `event.dataset=nginx.access`, 6003은 `event.dataset`으로도 고른다.
- 폴백: `mapping.fallback_event`(룰이 변환 중 실패)와 `run.checked_result`(결과가 검증에서 실패). 재처리도
  `checked_result`를 거친다.
- 엔티티: 모든 클래스가 `common.yaml`을 쓴다. `4002.yaml`의 `entities`와 `_entities()`를 지웠고
  `mask_headers`를 이벤트에도 적용한다.
- 대기열: `_ADD_STATUS_ROWS`와 `_LEASE`가 알럿을 먼저 고른다. 집는 조건은 같다.
- 두 길: `issue()`가 `_existing`(프로필 무관), `_attach`(결과 없는 수집 원본) 순으로 보고, 수집의
  `_INSERT_RAW`는 `source = issued`인 이벤트 문서를 저장하지 않는다.

## 계획과 달라진 점

- **결정 번호는 D-096이 아니라 D-099다.** 개발 중 `origin/main`에 D-096(#429), D-097(#431), D-098(#432)이
  차례로 머지돼 번호가 밀렸다(D-096 → D-097 → D-098 → D-099). 마이그레이션 `0112`는 겹치지 않는다.
  계획 파일의 "후보 D-096"은 고치지 않았다. 담당이 알린 D-098은 그 사이 #432가 써서 D-099로 했다.
- **남은 파일에 되돌린 테스트에서 알럿 테스트가 빠졌던 것을 마무리 때 고쳤다**(위 "되살린 방식").
- **브랜치를 `9269918`(#433·#435·#438·#440 포함)로 rebase했다.** 담당이 알린 기준은 `14ab9c1`(#431)이었으나
  `origin/main`이 더 나아가 있었다. `docs/decisions.md` "기록" 절은 #423·#429·#431·#432의 줄을 모두 남겼다.
  `src/soc/evidence/issue.py`와 `tests/test_evidence_issue_db.py`는 #432와 충돌해 둘을 합쳤다: 새 `_attach`·`_existing`도
  `tuple_row` 커서를 쓰고(연결이 `dict_row`여도 동작), 발급 Event를 `escape_unstorable`로 거쳐 NUL 문자를
  저장하지 않고, 계약에 어긋나는 수집 원본은 경고(참조·값 없이)와 함께 `dropped`로 둔다. 이 둘을 확인하는
  테스트 2개를 더했다.
- **계획이 적은 결정 행 밖에 D-059·D-067·D-095의 서술도 고쳤다.** D-059의 "Event 실패는 `failed`",
  D-095의 "발급 Event는 OCSF 검증에 실패한다"가 이번 변경과 부딪히고, D-067의 폐기 이유가 낡았다. D-067은
  폐기 그대로다.
- **`config/default.toml`의 `evidence` 조회 대상 주석을 고쳤다.** "이벤트를 정규화하지 않으므로"가 틀린 말이
  됐다. 값은 바꾸지 않았다.
- **수집 원본에 발급할 때는 SIEM에서 다시 가져오지 않는다.** 저장한 원본이 불변 사본이다. 그 원본의 시각을
  읽을 수 없으면 지금처럼 새로 가져와 발급 프로필에 저장한다.
- **#302의 "IP가 아닌 목적지 문자열을 엔티티에 보존"이 이벤트에서는 사라졌다**(계획의 엔티티 규칙).
  `test_normalize_destination.py`의 `web_verbatim` 기대값을 바꿨다. OCSF 본문에는 원문 글자가 남는다.
  L2·L3가 보는 엔티티가 달라지므로 두 담당의 확인 대상이다.

## 다음 사람이 알아야 할 것

- **중간 커밋은 단독으로 테스트가 통과하지 않는다**(squash 머지 전제).
- **같은 문서의 중복이 남는 경우:** 수집과 발급이 동시에 넣는 좁은 틈, 그리고 #382 뒤에도 수집하던 DB의
  옛 `failed` 원본을 재시도할 때다. 두 번째는 재시도 전에 건수를 센다(계획 "손 확인").
- **class 0 발급 Event로 남는 문서:** 발급이 먼저였던 것과, 정규화 전의 수집 원본에 발급한 것이다. 알럿을
  먼저 처리해 이벤트가 밀리면 뒤의 경우가 많을 수 있다.
- **`issue()`의 시그니처와 호출부는 같다.** 돌려주는 `evt_`가 정규화 Event일 수 있다.
- **L1·L2의 `query_records`·`get_event`에 수집 Event가 보인다.** `l2_investigate.md`의 "입력의 Event는 앞
  단계가 근거로 저장한 것뿐이다. 그 밖의 로그는 SIEM에서" 문장은 바꾸지 않았다(L2 담당 확인).
- **`get_raw`로 수집 원문 전체가 읽힌다.** `cookie`는 가려지지 않는다(`docs/security.md`). 실제 사용자
  트래픽 전에 가림이 필요하다.
- **서버 적용:** `0112`는 이미 03xx를 적용한 DB에서 "작지만 적용한다" 경고를 내는 것이 정상이다.
  `raw_records (siem_ref)` 인덱스를 만드는 동안 그 표의 쓰기가 대기하므로 수집과 파이프를 멈추고 적용한다.
  `config/local.toml`에 `[[ingest.sources]]`가 있으면 기본 목록을 통째로 대신한다.
- **`docs/architecture.md` 변경은 팀 논의가 필요하다.**
- **낡은 주석:** `src/soc/tools/__init__.py`의 Web 도구 설명과 몇몇 테스트 주석은 "이벤트를 정규화하지
  않는다"는 #382 때의 사정을 적고 있다. 동작과는 무관해 두었다.
- **Windows에서 `tests/test_mcp_replay.py::test_script_is_never_executed`가 실패한다.** 임시 경로의
  백슬래시가 파이썬 문자열의 이스케이프로 읽힌다. `ff25411`에서도 같고 이 이슈가 손대지 않은 #414 영역이다.
  CI(Linux)에서 확인한다.
- **손 확인에 더할 것:** 실제 랩 ModSecurity 문서에 `transaction.time_stamp`가 없으면 그 Event는
  `partial`(`missing_request_time_used_at_timestamp`)이고 시각은 `@timestamp`다. 건수를 센다.
- **L2·L3 담당 확인에 더할 것:** IP가 아닌 목적지 문자열은 이벤트 엔티티에서 빠진다(OCSF 본문에는 남는다).
- **확인하지 못한 것:** 실제 ELK, 서버·개발 DB에 `0112` 적용, 계획의 "손 확인" 항목, PostgreSQL 17.6(로컬은
  `postgres:16-alpine`), Qdrant 마커 테스트, 실제 모델.
- **담당 확인(PR 리뷰).** 요청 문장은 계획 파일에 있다. 결정 번호는 D-099로 읽는다.

## 확인 방법

2026-12-07, Windows, `PYTHONUTF8=1`. 아래는 `origin/main` `9269918`로 rebase한 뒤의 결과다.

- `uv run ruff format --check .`(607개 통과), `uv run ruff check .`: 통과.
- `uv run pytest`: 3,680 통과, 0 실패. 앞서 Windows에서만 실패하던 `test_mcp_replay`는 #438 이후 통과한다.
- `uv run python scripts/generate_contracts.py --check`, `uv run python scripts/derive_ocsf_schema.py --check`:
  통과. 계약과 프런트 생성 코드가 바뀌지 않아 `pnpm` 검사는 돌리지 않았다.
- DB: 임시 컨테이너 `soc423-pg`(`postgres:16-alpine`, 끝나고 삭제).
  `uv run pytest -m "db and not qdrant"` 전체: **948 통과, 0 실패**(23분 28초).
- 테스트 ID 대조: `main`에만 있는 ID는 10개이고 모두 위 "되살린 방식"의 뜻한 변경이다. 알럿 테스트는 빠진 것이 없다.

| 파일 | 통과 |
|---|---|
| `tests/normalize/test_event_flow_db.py`(새) | 9 |
| `tests/normalize/test_normalize_db.py` | 26 |
| `tests/normalize/test_reprocess_db.py` | 28 |
| `tests/normalize/test_alert_skeleton_db.py` | 16 |
| `tests/normalize/test_destination_db.py` | 2 |
| `tests/ingest/db/test_event_restart_db.py`(새, 0112) | 2 |
| `tests/test_db_tables.py` | 91 |
| `tests/test_evidence_issue_db.py` | 26 |
| `tests/test_l3_hunt_db.py` | 48 |
| `tests/test_lab_cycle_db.py`, `tests/test_pipeline_db.py` | 2, 7 |

- 같은 임시 서버의 별도 DB에서 손 샘플로 정규화를 한 번 돌렸다(빈 DB에 마이그레이션 37개). 문서 7건 중 먼저
  발급한 1건은 수집이 저장하지 않았고(저장 6), 수집한 1건은 정규화 전에 발급해 그 원본에 붙였다.
  `python -m soc.normalize`는 `claimed=5 succeeded=5 failed=0`이었다.

  | 구분 | 건수 |
  |---|---|
  | `events` 7건의 클래스 | 0: 4, 4002: 2, 6003: 1 |
  | `ok` | `nginx` 1, `modsecurity` 1, `class_6003` 1 |
  | `fallback` | `class_validation_failed`(`class_6003`, `user.name` 없는 CloudTrail) 1, `unsupported_event_mapping`(suricata) 1 |
  | `issued`(`outcome` 없음, class 0) | 2 |
  | `alerts` | 0 |

  `reprocess --kind event --dry-run`은 발급 2건을 뺀 5건을 읽고 바꿀 것이 없었다.
- 랩 모양 픽스처(`tests/fixtures/lab_cycle/events.json`)는 4002 4건, class 0 1건이다. 그 ModSecurity 문서에는
  `transaction.time_stamp`가 없어 `partial`이다. 실제 랩 문서에 그 필드가 있는지는 손 확인에서 본다.
- 손 샘플 정규화는 첫 rebase 전에 돌렸고 다시 돌리지 않았다. 그 뒤 들어온 #431·#432는 정규화·발급 코드를
  건드려 DB 전체와 발급 테스트로 대신 확인했다.
- 디스크 여유: 컨테이너를 띄우기 직전과 DB 테스트 뒤 모두 12GB.
