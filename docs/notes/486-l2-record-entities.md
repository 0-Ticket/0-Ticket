---
issue: 486
date: 2026-12-15
owner: Pandyo
plan: 486-l2-record-entities.md
supersedes: []
---

# L2 레코드 엔티티 합치기 — 0단계 측정

## 결론

**실데이터 측정 불가. 측정만으로는 게이트를 통과도 멈춤도 판정하지 못했다.** 이 컴퓨터에서 읽을 수 있는
DB는 모두 화면 개발용 합성 시드뿐이다. 아래 시드 숫자는 쿼리가 도는지 확인한 참고값이고, 계획의
"보충 효과가 거의 0이면 멈춘다" 판단에 쓰지 않는다. 측정 시점에는 1·2단계 코드를 시작하지 않았고, 아래
소유자 결정으로 게이트를 푼 뒤 1·2단계를 구현했다(아래 "한 일 (1·2단계)").

**소유자 결정(2026-12-15): 게이트를 풀고 계획대로 1·2단계를 진행한다. 상한 50과 보충 효과는 운영 데이터가 생기면 사후 확인한다.**

게이트를 닫으려면 실제 수집·L2 분석을 돌린 랩 DB가 필요하다. 특히 (3)·(4)는 `agent_logs`에 L2 조사
출력이 남아 있어야 잴 수 있다(아래 "모델 엔티티의 출처").

## 쓴 DB

로컬 `zero-ticket-soc-postgres-1`(127.0.0.1:5432), 계정 `zt`의 읽기 전용 세션(`SET TRANSACTION READ ONLY`)으로
SELECT만 했다. `DATABASE_READONLY_URL`(계정 `zt_reader`)은 인증에 실패해 쓰지 못했다.

| DB | alerts | events | incidents | incident_artifacts | L2 agent_logs | raw_records 출처 |
|---|---|---|---|---|---|---|
| `zt` | 7 | 1 | 5 | 4 | 0 | `dev-seed-ui` 12건 전부 |
| `zt_478_dev` | 10 | 1 | 7 | 4 | 0 | `dev-seed-ui` 15건 전부 |

두 DB 모두 `raw_records.siem_profile`이 전부 `dev-seed-ui`(`src/soc/api/dev_seed.py`의 `SEED_SOURCE`)이고
`ingest_runs`가 0건이다. 즉 `tests/fixtures/api/ui_seed.json`을 넣은 것이다. 그 밖의 DB(`postgres`,
`zt372_demo`, `soc_test_*`)는 비었거나 테이블이 없다. #473 측정에 쓴 수집 알럿 29,019건의 DB는 이
컴퓨터에 없다(로컬 볼륨은 위 하나뿐이다).

## 결과 (참고: 합성 시드, 게이트 판단 근거 아님)

두 DB가 같은 값이다.

| 항목 | `zt` | `zt_478_dev` |
|---|---|---|
| (1) 발급 Event(`ocsf_class = 0`) entities 채움 | 0/0 (행 없음) | 0/0 (행 없음) |
| (1) 그 밖의 Event entities 채움 | 1/1 | 1/1 |
| (1) 수집 Alert entities 채움 | 7/7 (100%) | 10/10 (100%) |
| (2) 산출물 수 / `alt_`·`evt_` 인용 수 / 행 없는 ID | 4 / 4 / 0 | 4 / 4 / 0 |
| (2) 분석 1건당 레코드 엔티티 수(중복 제거) 중앙값·p95·최댓값 | 2 · 2 · 2 | 2 · 2 · 2 |
| (2) 50 초과 산출물 | 0 | 0 |
| (3) 대리값: 레코드 엔티티 중 Incident 엔티티에 없는 것 | 4/8 (50%) | 4/8 (50%) |
| (4) 대리값: Incident 엔티티 중 인용 레코드에 없는 것 | 0/4 (0%) | 0/4 (0%) |
| (3)·(4) 본값: L2 조사 출력 기준 | 잴 수 없음(0건) | 잴 수 없음(0건) |

시드는 산출물마다 인용이 한 건이라 분포가 모두 2다. 상한 50의 근거가 될 수 없다. 50은 초안 그대로이고
실데이터 분포로 정해야 한다.

## 측정 방법과 한계

- 비교 키는 계획과 같은 `(type, normalize_entity_value(type, value))`다(`soc.entities`). 레코드 엔티티는
  L3의 `record_entities`(`src/soc/l3/hunt/store.py`)를 그대로 불러 읽었다(읽기만 하는 함수다).
- **인용 근거의 출처.** `incident_artifacts.evidence_ids`는 `findings_citations`와 `analysis_citations`
  (보고 단계의 최상위·기법 근거)의 합집합이다(`l2/analyze/store.py`). 보고 단계는 발급 근거를 새로 인용할 수
  있어서 이 열은 조사 인용의 **상한**이다. `entities[]`의 근거 ID는 산출물에 따로 남지 않는다.
- **모델 엔티티의 출처.** 분석 1회의 모델 엔티티(`findings.entities`)는 따로 저장되지 않는다.
  `_merge_entities`가 Ticket 병합 엔티티와 함께 `incidents.entities`에 합쳐 넣는다. 그래서
  - 대리값 (3)은 "지금 Incident에 없는 레코드 엔티티"다. 2단계가 실제로 더할 양에 가깝지만, Ticket에서 온
    엔티티가 섞여 모델만 놓친 양보다 작게 나온다.
  - 대리값 (4)는 Ticket 엔티티 중 인용되지 않은 알럿 것도 "모델만"으로 세므로 뜻이 다르다.
  - 본값은 L2 조사 출력(`agent_logs`, `stage='l2'`, `kind='model'`, 출력이 `incident_findings` 모양)에서
    잰다. 이 행은 시드에 0건이다. 모델 행의 `name`은 모델 이름이라 출력 모양으로 고른다.
- 행·엔티티 값은 출력하지 않고 건수만 셌다.

## 쓴 쿼리

(1) 채움률:

```sql
SELECT 'event_class0', count(*), count(*) FILTER (WHERE jsonb_array_length(entities) > 0)
  FROM events WHERE ocsf_class = 0
UNION ALL
SELECT 'event_other', count(*), count(*) FILTER (WHERE jsonb_array_length(entities) > 0)
  FROM events WHERE ocsf_class <> 0
UNION ALL
SELECT 'alert', count(*), count(*) FILTER (WHERE jsonb_array_length(entities) > 0) FROM alerts;
```

(2)·(3)·(4) 대리값의 입력:

```sql
SELECT a.id, a.evidence_ids, i.entities
  FROM incident_artifacts a JOIN incidents i ON i.id = a.incident_id;
-- 산출물마다 record_entities(conn, evidence_ids)로 레코드 엔티티와 행 없는 ID 수를 읽고
-- (type, normalize_entity_value) 키 집합으로 개수·차집합을 센다.
```

(3)·(4) 본값의 입력(실 DB에서 다시 돌릴 것):

```sql
SELECT DISTINCT ON (run_id) subject_id, run_id, output
  FROM agent_logs
 WHERE stage = 'l2' AND subject_type = 'incident' AND kind = 'model' AND outcome = 'ok'
   AND output ? 'timeline' AND output ? 'entities' AND output ? 'evidence_ids'
 ORDER BY run_id, seq DESC;
-- output마다 최상위·timeline[]·entities[]의 evidence_ids(findings_citations와 같은 순서)로
-- record_entities를 읽고, 레코드 키 - 모델 키(entities[].entity)가 (3), 모델 키 - 레코드 키가 (4)다.
```

측정 스크립트는 레포에 넣지 않았다(코드 변경 없음). 위 쿼리와 이 절의 설명으로 다시 만들 수 있다.

## 다음 사람이 알아야 할 것

- 게이트를 닫으려면 실제 수집분과 L2 분석 기록(`agent_logs`)이 있는 랩 DB에서 위 쿼리를 다시 돌린다.
  분석을 새로 돌리지 않고 재려면 그 DB에 L2 조사 출력이 남아 있어야 한다.
- `DATABASE_READONLY_URL`의 `zt_reader` 인증이 이 컴퓨터에서 실패한다. 측정은 주 계정의 읽기 전용 세션으로 했다.

## 한 일 (1·2단계)

L2 분석이 저장할 때(`save_success`) 조사 출력의 인용 근거 전체(`findings_citations`: 최상위·`timeline[]`·
`entities[]`)에서 `alt_`·`evt_`가 가리키는 Alert·Event의 엔티티를 같은 트랜잭션에서 읽어 Incident
엔티티에 합친다. 순서는 기존 Incident 엔티티 → 레코드 엔티티(인용 순서) → 모델 엔티티이고, 키는 기존
`(type, normalize_entity_value)`라 같은 키는 먼저 들어온 것의 role이 남는다. 레코드에서 새로 더하는
엔티티만 분석 1회당 `RECORD_ENTITY_CAP = 50`(`l2/analyze/store.py`)까지 더한다. Incident `details`
최상위에 `model_only_entities`(읽은 레코드 어디에도 키가 없는 모델 엔티티), `record_entities_omitted`
(상한으로 넘긴 수), `missing_evidence_rows`(행이 없는 `alt_`·`evt_` 수)를 성공 라운드마다 다시 쓴다.

읽는 함수 `record_entities`는 `src/soc/evidence/records.py`로 옮겼고 본문은 그대로다. 계약·마이그레이션·
화면·API·후보 매칭 SQL·방향 판정은 바꾸지 않았다. `worker.py`는 `save_success`가 이미 연결을 받으므로 바꿀
필요가 없었다.

## 계획과 달라진 점

- `l3/hunt/verify.py`는 바꾸지 않았다. verify는 `store.record_entities`로 부르고 기존 L3 테스트 5곳이
  `monkeypatch.setattr(store, "record_entities", ...)`로 그 이름을 바꿔 끼운다. verify의 import를 새 모듈로
  바꾸면 그 테스트들이 가짜를 끼우지 못해 테스트를 고쳐야 한다. 그래서 `l3/hunt/store.py`가 새 모듈의 함수를
  같은 이름으로 다시 내보낸다(`from soc.evidence.records import record_entities as record_entities`).
  L2·L3가 같은 함수 객체를 쓰는지는 테스트로 확인한다.
- `details` 키는 계획 문구대로 최상위에 두었다. 기존 L2 진단 값(`details.l2_analyze.*`)과 자리가 다르다.
- `model_only_entities`는 모델이 낸 엔티티 항목(type·value·role)을 그대로 담는다. 같은 키 중복은 걸러 내지 않는다.

## 다음 사람이 알아야 할 것 (1·2단계)

- 상한은 "기존 Incident에 없는, 레코드에서 새로 더해질 엔티티" 수에 건다. 이미 있는 엔티티와 같은 키는
  상한을 쓰지 않는다. 상한으로 넘긴 엔티티와 같은 키를 모델이 내면 모델 단계에서 들어간다(모델은 자르지 않는다).
- 여러 라운드 누적 상한은 없다(계획의 알려진 한계).
- 후보 문맥(`l2/branch/candidates.py`)의 `destinations` 힌트는 Incident 엔티티 중 role `dst`도 읽으므로,
  레코드에서 들어온 `dst` 엔티티가 힌트에 보일 수 있다(계획에 적은 예외). 후보 매칭(`_GRAPH_QUERY`)과
  공격자 측 판정(`direction.join_keys`)은 Alert·Hunt 엔티티만 읽어 바뀌지 않는다.
- 기존 Incident에는 소급하지 않는다. 다음 분석 라운드부터 합쳐진다.

## 확인 방법

- 테스트 먼저(2026-12-15): `tests/test_l2_record_entities_db.py`를 쓰고 구현 전에 돌렸다.
  `uv run pytest -m db tests/test_l2_record_entities_db.py` → **4 failed, 1 passed**. 실패는 role 순서
  (모델의 `dst`가 남음), `details.model_only_entities` 없음, `RECORD_ENTITY_CAP` 없음, `soc.evidence.records`
  없음이다. 통과한 1건은 후보 매칭이 바뀌지 않는다는 확인이라 구현 전에도 통과하는 것이 맞다.
- 구현 뒤 같은 파일 5 passed. 테스트: 합치는 순서·먼저 들어온 role 유지·정규화 중복(`BEACON.example`)·
  행 없는 ID(1)·모델만 낸 엔티티, 레코드 엔티티가 빈 경우, 상한 초과(60개 중 50개, 넘긴 수 10, 모델 엔티티는
  잘리지 않음), Incident 엔티티를 늘려도 `read_graph` 후보·경로·일치 엔티티·target host가 같음, L2·L3 같은 함수.
- 샘플: `tests/fixtures/l2/record_entities.json`(손으로 만든 모델 엔티티 3개), 나머지는 기존 `tests/fixtures/l2/branch.json`.
- 전체 검사는 `config/local.toml`·`.env`를 뺀 작업 트리 복사본에서 돌렸다. DB 테스트는 DB 이름 `postgres`, `QDRANT_URL=http://127.0.0.1:6333`.
- 최종 검사(2026-12-15, 브랜치 `7e41da5`를 새로 클론, `config/local.toml`·`.env` 없음):
  `ruff format --check`(689 files) 통과, `ruff check` 통과, `uv run pytest` 4122 passed,
  `uv run pytest -m "db or qdrant"`(DB 이름 `postgres`, `QDRANT_URL=http://127.0.0.1:6333`) 1112 passed·경고 1
  (Qdrant 서버 버전을 못 읽어 호환성 검사를 건너뛴다는 qdrant-client 경고), `pnpm contracts:check` 42개 일치.
  화면 코드는 바꾸지 않아 `pnpm lint`·`test`·`build`는 돌리지 않았다.
- 검토: `af69a4e` 통과(조건 1건: 계획 "바뀐 점"에 재export 기록, 노트 결론 정리), `7e41da5`로 조건을 채웠다.
- 사람이 확인: 실데이터에서의 상한 50과 보충 효과(0단계 측정 불가).

## 후속 후보

- 실 수집·L2 분석 기록이 있는 DB에서 0단계 쿼리를 다시 돌려 상한 50과 보충 효과를 사후 확인한다.
  운영 뒤에는 `details.record_entities_omitted`·`model_only_entities`·`missing_evidence_rows`도 함께 센다.
- 후보 문맥 `destinations` 힌트가 레코드에서 들어온 `dst` 엔티티를 싣는 예외를 테스트로 고정한다.
- 여러 라운드 누적 상한(라운드가 쌓이면 엔티티가 계속 는다)과 분석 입력 예산(D-109) 영향을 운영 데이터로 본다.
- `DATABASE_READONLY_URL`(`zt_reader`) 인증 실패 원인을 확인한다(이 컴퓨터의 환경 문제로 보임).

