---
issue: 486
date: 2026-12-15
owner: Pandyo
supersedes: []
---

# L2 분석이 인용 근거(Alert·Event)의 엔티티를 코드로 읽어 Incident 엔티티에 합친다

## 목표

L2 분석이 인용한 `alt_`·`evt_`가 가리키는 Alert·Event의 `entities`를 코드가 DB에서 읽어 Incident 엔티티에 합치고, 어느 레코드에도 없는 모델 엔티티는 구분해 남긴다. L3 검증에는 이미 있는 동작이다. 후보 매칭 SQL(`_GRAPH_QUERY`), 공격자 측 판정(D-103·D-108), `contracts/`, Incident `entities` 항목 모양은 바꾸지 않는다.

## 방법

### 0단계: 측정 (코드 변경 전 게이트)

읽기만 하고 분석 워커는 실행하지 않는다. 랩 DB에서 잰다.

- 발급 Event(클래스 0)·수집 Alert·Event별로 `entities`가 비어 있지 않은 비율
- 기존 분석 산출물의 인용 근거 전체(`findings_citations`)를 레코드로 읽었을 때 분석 1건당 엔티티 수 분포(중앙값·p95·최댓값). 상한 50의 근거
- 레코드에는 있는데 그 분석의 모델 엔티티에는 없던 것의 비율(보충 효과)
- 모델 엔티티 중 레코드에 없는 것의 비율

결과를 `docs/notes/486-*.md`에 남기고 사람이 범위를 정한 뒤 1단계를 시작한다. 임의의 통과선은 두지 않는다. 보충 효과가 거의 0이거나 레코드 엔티티가 전부 비어 있으면 코드 변경 없이 멈추고 보고한다.

### 1단계: 읽는 함수 공용화

- `src/soc/l3/hunt/store.py`의 `record_entities`(근거 ID가 가리키는 `alerts`·`events`의 `entities`와 행이 없는 ID 수)를 공용 위치(예: `soc.evidence`의 새 모듈)로 옮긴다. L3 호출부(`verify.py`)는 import만 바뀌고 동작과 기존 L3 테스트는 그대로다.
- L3 `merge_entities`와 그 키 `(type, 값, role)`는 건드리지 않는다.

### 2단계: L2 저장 때 합치기

- `src/soc/l2/analyze/store.py` `save_success`가 `findings_citations`(최상위·`timeline[]`·`entities[]`의 근거 ID 전체, `l2/analyze/tasks.py`)의 `alt_`·`evt_`만 읽는다. 다른 ID와 DB에 없는 ID는 건너뛰고 행이 없는 ID 수를 센다.
- 합치는 순서는 기존 Incident 엔티티 → 레코드 엔티티(인용 순서) → 모델 엔티티이고, 키는 지금의 `(type, 정규화한 값)`이다. 같은 키는 먼저 들어온 엔티티의 `role`을 유지한다. 기존 `_merge_entities`를 이 순서의 입력으로 쓴다.
- 레코드에서 읽어 더하는 엔티티는 분석 1회당 상한(초안 50, 코드 상수 한 곳, 0단계 측정으로 조정)까지만 더한다. 인용 순서로 앞에서부터 더하고 넘긴 수를 센다. 기존 Incident 엔티티와 모델 엔티티는 자르지 않는다.
- Incident `details`에 `model_only_entities`(읽은 레코드 엔티티 어디에도 `(type, 정규화한 값)`이 없는 모델 엔티티), `record_entities_omitted`(상한으로 넘긴 수), `missing_evidence_rows`(행이 없는 ID 수)를 남긴다. 분석 라운드마다 진단 값으로 다시 쓰이므로 가장 최근 라운드 것만 남는다.
- 기존 Incident에 소급해 다시 합치지 않는다.

## 바꿀 곳

- `src/soc/l3/hunt/store.py`: `record_entities`를 공용 위치로 이동
- `src/soc/l3/hunt/verify.py`: import 변경
- 공용 위치의 새 모듈(예: `src/soc/evidence/`): `record_entities`
- `src/soc/l2/analyze/store.py`, 필요하면 `worker.py`: 저장 때 DB에서 레코드 엔티티를 읽고 합치며 `details`에 기록
- L2 분석 DB 테스트와 fixture, `docs/notes/486-*.md`(측정 결과), `docs/decisions.md`(D-112)

## 다른 코드와 맞물리는 곳

- Incident `entities` 항목 모양은 그대로이고 `details`는 `additionalProperties: true`라 계약 변경이 아니다. 새 키 `model_only_entities`·`record_entities_omitted`·`missing_evidence_rows`가 생긴다.
- 합치는 근거를 바꾸는 정책이라 새 결정 D-112을 올린다.
- Incident `entities`를 읽는 곳은 코드를 바꾸지 않고 영향만 기록한다.
  - L2 분석 입력(`l2/analyze/context.py`의 `incident`와 `lookup_assets`): 엔티티가 늘면 입력이 커진다. 입력 예산 줄이기(D-109)는 Ticket·Alert만 줄이므로 첫 호출 입력이 예산을 넘으면 `budget_exceeded`로 `held`가 될 수 있어 레코드 엔티티 상한을 둔다
  - 화면: 엔티티 표(`incident/model.ts` `entityRows`)와 헤더·그래프 툴바의 개수가 `incident.entities`를 읽는다. 새 엔티티는 #478의 "측" 열에서 "—"로 보이는 것이 정상이다
  - 승인 시 `ui_write.approve_incident`가 `cases.entities`로 그대로 복사한다. L3 가설(`recent_cases`)과 `confirmed_cases`·`similar_cases` 도구(상한과 `total`로 자름)가 읽는다
  - 분류 후보 문맥(`l2/branch/candidates.py`): role이 `dst`인 Incident 엔티티가 `destinations` 힌트에 들어간다. Ticket 병합이 이미 같은 방식이다
  - 영향 없음: `_GRAPH_QUERY`와 `direction.join_keys`는 알럿·Hunt 엔티티를 읽는다. #478의 `attacker_entities`도 알럿에서 계산한다
- #478과는 `docs/decisions.md`의 D 번호만 겹칠 수 있다(#478은 D-110). 프런트와 `IncidentDetail` 응답은 건드리지 않는다.

## 범위 밖

- L3 `merge_entities`와 그 키 변경
- 기존 Incident에 소급해 합치기
- 분석 입력(`incident.entities`·`assets`) 예산 줄이기(D-109)
- 라운드별 구분 기록(분석 산출물에 남기는 것)
- 여러 라운드에 걸친 누적 상한. 상한은 분석 1회당이라 라운드가 쌓이면 엔티티는 계속 늘 수 있다(알려진 한계)
- 화면 변경

## 완료 기준

- [ ] 0단계 측정(발급·수집 레코드 채움률, 분석 1건당 엔티티 수 분포, 보충 효과, 모델만 낸 비율)을 `docs/notes/486-*.md`에 남기고 사람이 범위를 정했다. 보충 효과가 거의 0이거나 레코드 엔티티가 전부 비면 코드 변경 없이 멈추고 보고했다
- [ ] `record_entities`가 공용 위치로 옮겨져 L2·L3가 같은 함수를 쓰고, L3의 동작과 기존 L3 테스트는 그대로 통과한다
- [ ] 인용한 Alert·Event의 엔티티가 Incident 엔티티에 들어간다. `alt_`·`evt_`만 읽고 그 밖의 ID와 DB에 없는 ID는 건너뛰며 행이 없는 ID 수가 `details.missing_evidence_rows`에 남는다
- [ ] 합치는 순서(기존 → 레코드 → 모델)와 먼저 들어온 role 유지를 테스트가 확인한다
- [ ] 같은 엔티티가 `role`·표기만 달라도 한 번만 들어가고, 이미 Incident에 있는 엔티티는 그대로다
- [ ] 어느 레코드에도 없는 모델 엔티티는 합쳐지고 `details.model_only_entities`에 남는다
- [ ] 레코드 엔티티가 상한을 넘으면 상한까지만 더하고 넘긴 수가 `details.record_entities_omitted`에 남는다. 기존 Incident·모델 엔티티는 잘리지 않는다
- [ ] 엔티티가 늘어도 L2 분류 후보 매칭과 공격자 측 판정(D-103·D-108)의 결과는 바뀌지 않는다는 것을 손으로 만든 샘플로 확인한다(`destinations` 힌트는 예외로 기록)
- [ ] 손으로 만든 fixture로 근거 레코드에 엔티티가 있는 경우, 없는 경우, 모델만 낸 경우, 같은 엔티티 중복 경우, 상한 초과 경우를 덮는 DB 테스트가 있다
- [ ] 기존 호출자·계약 검사와 전체 필수 검사가 통과한다

## 토론으로 정한 것

- 읽는 함수 `record_entities`만 공용 위치로 옮기고 합치는 규칙은 단계마다 둔다(소유자 결정 A). 합치는 키를 L3와 맞추면 기존 Incident 엔티티와 어긋난다.
- 읽을 근거: 이슈 본문의 "인용한 근거"는 세 곳(최상위, `timeline[]`, `entities[]`)이라 전체를 읽는다. 모델이 타임라인 근거에서 본 IP·계정을 엔티티에서 빠뜨리는 것이 이 이슈의 동기다.
- 모델만 낸 엔티티는 지금처럼 합치고 `details`에 구분을 남긴다. 제외는 정보를 잃고 승인 시 Case로 복사되는 엔티티가 줄어 L3 가설 입력에 영향을 준다. 라운드별 기록은 이번에 제외한다.
- role은 지금 키 그대로 먼저 들어온 것을 유지한다. 합치는 순서가 기존 → 레코드 → 모델이라 레코드의 role이 모델이 적은 role보다 우선한다. Ticket 병합이 이미 같은 규칙이다.
- 이슈에 없던 상한을 더했다. 분석 입력의 예산 줄이기는 Ticket·Alert만 줄이므로 엔티티가 늘어 첫 호출 입력이 예산을 넘으면 `held`가 되어 자동 복귀하지 않는다(D-109). 레코드에서 더하는 엔티티에만 분석 1회당 50개(초안)를 두고 측정으로 조정한다. 여러 라운드 누적은 막지 못한다.
- 이슈 본문의 "채움률을 센다"를 코드 변경 전 게이트로 올렸다(#473 방식). 측정 결과로 사람이 범위를 정한 뒤 시작한다.
- 새 결정 D-112을 올린다. 계약·마이그레이션은 없다.

## 바뀐 점

- 2026-12-15: 소유자가 0단계 게이트를 풀었다. 실데이터 측정이 불가해(합성 시드뿐) 계획대로 진행하고, 상한 50과 보충 효과는 운영 데이터가 생기면 사후 확인한다(`docs/notes/486-l2-record-entities.md`).
- 2026-12-15: `l3/hunt/verify.py`는 그대로 두고 `l3/hunt/store.py`가 `soc.evidence.records`로 옮긴 `record_entities`를 같은 이름으로 다시 내보낸다. 기존 L3 테스트 5건이 `store.record_entities`를 monkeypatch하기 때문이며, L2·L3가 같은 함수 객체를 쓰는지는 테스트(`test_l2_and_l3_read_records_with_the_same_function`)로 확인한다.
- 2026-12-16: 최신 `main`을 병합하며 #467이 D-111을 먼저 써서 이 계획의 결정 번호를 D-112로 바꿨다.
