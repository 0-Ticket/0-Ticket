---
issue: 486
date: 2026-12-15
owner: Pandyo
plan: 486-l2-record-entities.md
supersedes: []
---

# L2 레코드 엔티티 합치기 — 0단계 측정

## 결론

**실데이터 측정 불가. 게이트는 아직 열려 있다(통과도 멈춤도 아니다).** 이 컴퓨터에서 읽을 수 있는
DB는 모두 화면 개발용 합성 시드뿐이다. 아래 시드 숫자는 쿼리가 도는지 확인한 참고값이고, 계획의
"보충 효과가 거의 0이면 멈춘다" 판단에 쓰지 않는다. 1·2단계 코드는 시작하지 않았다.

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
