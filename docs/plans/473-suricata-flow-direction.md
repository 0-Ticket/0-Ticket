---
issue: 473
date: 2026-12-11
owner: Juhyeok0603
supersedes: []
---

# Suricata flow 양 끝으로 L2 방향 판정을 보정한다

## 목표

Suricata 알럿의 `flow` 양 끝(연결을 시작한 쪽과 받은 쪽)을 정규화 때 Alert `details`에 남기고,
L2 분류가 그 값으로 공격자 쪽을 고른다. 응답 쪽 알럿에서 패킷 `source.ip`가 우리 서버로 뒤집혀도
요청 알럿과 **같은 조인 키**가 나오고, 서로 다른 공격자가 공용 목적지 서버 IP로 같은 Incident
후보에 올라오지 않는다. D-103의 방향 판정 정확도만 올린다. Incident 정의와 Ticket 상한은 바꾸지 않는다.

## 방법

### 0. 측정이 먼저다 (코드 변경 전)

`flow` 필드가 실제 데이터에 얼마나 있는지 모르는 상태다. 이 레포의 fixture·매핑표에는 `flow` 경로가
하나도 없고, lab 표본 100건에서 양 끝이 있었다는 것만 확인됐다. 그래서 코드를 고치기 전에 운영
Elasticsearch(또는 로컬 DB의 `raw_records`)를 재서 `docs/notes/473-suricata-flow-direction.md`에 남긴다.

재는 것:

| 항목 | 왜 |
|---|---|
| 소스별 분모(알럿 수)와 `suricata.eve.flow.src_ip`·`flow.dest_ip`가 **둘 다** 유효한 건수 | 보정이 실제로 적용되는 비율 |
| 누락 유형(필드 없음 / 한쪽만 있음 / IP 형식 오류) | fallback으로 가는 경로의 구성 |
| `flow` 양 끝과 패킷 끝(`source.ip`·`destination.ip`)의 일치율, 뒤집힌 건수 | 이 작업의 효과 크기 |
| `suricata.eve.direction`의 실제 필드 경로와 값 분포 | 교차 확인용. 코드는 쓰지 않는다 |

임의의 채움률 통과선은 두지 않는다. fallback이 있어 채움률이 낮아도 코드는 깨지지 않고, 낮으면
"효과가 작다"는 결론이 수치로 남는 것이 맞다. 다만 **쓸 수 있는 flow 정보가 전혀 없거나 방향을
신뢰할 수 없으면** fallback이 동작해도 이 작업의 목적을 달성하지 못하므로, 기록만 하고 진행하지 않고
사람과 설계를 다시 논의한다. 측정이 아래 전제(필드 의미, SQL 유지)를 깨면 같다. 정한 변경안은
「바뀐 점」에 남긴다.

### 1. 정규화가 flow 양 끝을 남긴다

`src/soc/normalize/mapping.py`의 `_direction_details(raw, alert_source)`가 `source_kind`·
`network_direction` 다음에 suricata일 때만 `flow`를 더한다.

```json
"flow": {
  "src": "<suricata.eve.flow.src_ip>",
  "dst": "<suricata.eve.flow.dest_ip>",
  "src_field": "suricata.eve.flow.src_ip",
  "dst_field": "suricata.eve.flow.dest_ip"
}
```

- **양 끝이 모두 유효한 IP일 때만** 키를 넣는다. 방향 보정에는 양쪽이 다 필요하다. 한쪽만 있거나
  형식이 틀리면 `flow` 키를 아예 넣지 않는다(추측하지 않는다). 그 알럿은 오늘의 추정 경로로 간다.
- 값은 기존 엔티티와 같은 `ip` 변환·정규화를 쓴다. 형식 검사는 `soc.entities`의 정규화와 같은 기준이다.
- 새 Ticket 컬럼도, 새 엔티티도, 새 role도 만들지 않는다. `contracts/alert.schema.json`의 `details`는
  `additionalProperties: true`라 **계약 변경이 없다**.
- fallback 경로(정규화 실패)는 그대로 둔다. `source_kind`가 없고 따라서 `flow`도 없다.

### 2. `direction.py`가 역할 대신 flow 값으로 바깥쪽을 고른다

`src/soc/l2/branch/direction.py`의 `orientation()`·`join_keys()`가 `details.flow`가 있으면 그것을 쓴다.
`role`은 패킷 기준이라 응답 알럿에서 뒤집히므로, **값**으로 고른다.

| `details.flow` 상태 | 방향 | 공격자 측 키 | 강도 |
|---|---|---|---|
| 양 끝 있고 `flow.dst`가 우리 자산 | inbound | `flow.src` 값 | trusted |
| 양 끝 있고 `flow.src`가 우리 자산 | outbound | `flow.dst` 값 | trusted |
| 양 끝 있고 자산·공인 IP로 못 가림 | unknown | `flow.src` 값 (오늘은 role `src`) | weak |
| `flow` 없음·형식 오류 | 오늘 그대로 | 오늘 그대로 | 오늘 그대로 |

- 세 번째 줄이 이 작업의 실질이다. 응답 알럿의 weak 키가 우리 서버(role `src`)에서 공격자(`flow.src`)로
  바뀌어, 서로 다른 공격자가 공용 서버 IP로 후보에 묶이지 않는다.
- **flow 시작 IP를 공격자 측 키로 고정하지 않는다.** 나간 연결(C2)에서 시작한 쪽은 침해된 우리
  호스트다. 그래서 flow는 "어느 쪽이 시작했는가"만 알려 주고, 공격자 쪽을 고르는 규칙(자산 조회 →
  공인 IP)은 D-103 그대로 두되 **패킷 끝이 아니라 flow 끝에** 적용한다.
- `actor`는 오늘처럼 언제나 weak, `target`과 역할 없는 엔티티는 오늘처럼 잇지 않는다.
- 공인 IP 가지(`_is_public_ip`)는 오늘 동작 그대로다. flow 끝에 적용하는 것만 달라진다.

### 3. 후보 조회 SQL은 유지한다

`src/soc/l2/branch/graph.py`의 `_GRAPH_QUERY`를 고치지 않는다.

- seed 쪽은 `worker.py`의 `_sources()`가 알럿마다 `entities`·`assets`·`details`를 모두 넘기므로
  배관 변경이 없다. `_keys()`가 `details.flow`를 읽으면 끝이다.
- 피어 쪽은 SQL이 `p.entities`만 뒤진다. 선택된 공격자 측 값은 그 알럿의 엔티티 중 하나여야 조인된다.
  응답 알럿이면 `flow.src`는 보통 패킷 `destination.ip`, 즉 role `dst` 엔티티라 값 비교로 걸린다.
  SQL은 role로 1차만 줄이고 최종 판단은 파이썬이 하므로(`graph.py` 주석) 역할이 달라도 문제없다.
- 단계 0 측정에서 **"선택된 값이 그 알럿의 엔티티에 없는"** 사례가 확인되면, 그때 피어 `details`를
  조회 대상에 넣는 안을 별도로 검토한다. 미리 넓히지 않는다. SQL의 `_JOINABLE_ROLES`를 느슨하게 하면
  `target`·역할 없는 엔티티까지 후보가 되어 D-103이 막은 것을 되돌린다.

### 4. 옛 Alert와 섞여도 돈다

그래프는 열린 Incident 전체를 보므로 `flow`가 없는 옛 Alert가 계속 피어로 비교된다.

- 옛 Alert는 오늘의 추정 경로로 간다(fallback). 혼재 매칭을 손샘플과 테스트로 확인한다.
- 소급 채우기는 **운영 선택**으로만 기록한다. `python -m soc.normalize reprocess --source suricata`가
  `details`를 갱신 대상에 포함하므로(D-063) 필요하면 사람이 돌린다. 이 작업에서는 돌리지 않는다.
- 기존 Incident 소속은 어느 경우에도 자동으로 고쳐 쓰지 않는다.

### 5. 다른 소스는 동작을 유지한다

| 소스 | 방침 |
|---|---|
| ModSecurity | 오늘 그대로. `transaction.client_ip`가 이미 role `src` 엔티티고 고정 `inbound`이며 inbound는 `dst`를 아예 잇지 않는다. **회귀 테스트로 고정만 한다** |
| GuardDuty | 오늘 그대로. `network_direction`으로 방향을 읽는다(D-103). `flow`를 넣지 않는다 |
| 출처 불명(`unknown`)·`source_kind` 없는 옛 Alert | 오늘 그대로. 자산·공인 IP 추정 |
| L3 Hunt | 오늘 그대로. `details`가 없어 추정 경로로 간다 |

### 6. 여러 알럿이 든 Ticket

`read_graph()`가 source마다 seed를 만들어 키 합집합으로 조회하므로 시작 IP를 하나 고르는 코드가
없다. 테스트로 고정만 한다. 한 Ticket의 키 합집합이 서로 무관한 두 Incident를 후보로 올리는
bridge는 D-103부터 있던 성질이고, 이번 범위에서 바꾸지 않는다(모델 판정이 게이트다).

### 7. 개발 순서

1. 단계 0 측정과 `docs/notes/` 기록. 전제가 깨지면 멈추고 사람과 의논.
2. `tests/fixtures/`에 손샘플을 먼저 더한다(별도 커밋).
3. 테스트를 먼저 실패시킨다.
4. 정규화(`_direction_details`).
5. `direction.py`.
6. 혼재·회귀 테스트.
7. 결정(D-108)·계획·기록.

## 바꿀 곳

- `src/soc/normalize/mapping.py`: `_direction_details`가 suricata일 때 `details.flow`(양 끝 + 원본 필드명)를 남긴다
- `src/soc/l2/branch/direction.py`: `orientation()`·`join_keys()`가 `details.flow`가 있으면 역할 대신 값으로 바깥쪽을 고른다
- `tests/fixtures/normalize/alert_skeleton.json`: suricata 요청·응답(패킷 끝이 뒤집힌 것), `flow` 한쪽만 있음, IP 형식 오류 샘플
- `tests/fixtures/l2/direction.json`: 위 표 네 줄과 ModSecurity·GuardDuty·Hunt·옛 Alert 사례
- `tests/fixtures/l2/scenarios/cases.json`: 서로 다른 공격자가 같은 서버를 때리는 응답 알럿 사례, 옛/새 Alert 혼재 사례
- `tests/test_l2_direction.py`, `tests/normalize/test_when_and_guardduty.py`(또는 같은 자리의 정규화 테스트), `tests/test_l2_scenarios_db.py`
- `docs/decisions.md`: D-108 추가
- `docs/plans/473-suricata-flow-direction.md`, `docs/notes/473-suricata-flow-direction.md`

## 다른 코드와 맞물리는 곳

- **Alert `details`에 `flow` 키가 하나 늘어난다.** `alert_model_input()`이 `details`를 모델에 전달하므로
  L1·L3의 모델 입력에도 보인다. 값은 IP와 우리가 쓴 필드 이름뿐이고 데이터로만 전달된다
  (`docs/security.md`). 계약은 `additionalProperties: true`라 변경이 없다. L1·L3 담당 확인이 필요하다.
- **`direction.py`의 판정 결과가 바뀐다.** `graph.py`가 쓰는 `join_keys()`의 반환이 달라져 저장되는
  `details.l2_branch`의 경로(`paths`) 값이 바뀔 수 있다. **형식은 그대로다**(`strength`는 #453이 이미 만들었다).
- **API·화면 변경 없음.** 새 API 필드가 없어 `pnpm contracts:check`가 걸리지 않고 디자인도 바뀌지 않는다.
- **설정 키 변경 없음. 새 환경변수 없음. 마이그레이션 없음.**
- **기존 Incident 소속은 소급 변경하지 않는다.**

## 범위 밖

- `_GRAPH_QUERY` 변경과 피어 `details` 조회. 단계 0 측정에서 필요가 확인되면 별건으로 올린다
- `_JOINABLE_ROLES` 완화(`target`·역할 없는 엔티티를 잇는 것)
- ModSecurity·GuardDuty·Hunt의 후보 로직 변경
- `suricata.eve.direction`(`to_server`·`to_client`)을 코드에서 쓰는 것. 측정에서 교차 확인만 한다
- 옛 Alert 소급 재정규화 실행. 수단(D-063)만 기록한다
- `docs/architecture.md`의 Incident 정의와 Incident당 Ticket 상한. #453이 남긴 팀 승인 안건은 별건이다
- 한 Ticket의 키 합집합이 두 Incident를 잇는 bridge 문제(D-103부터 있던 성질)
- 새 엔티티·새 role·새 Ticket 컬럼
- 분류 결과의 모델 효과 측정(#445 하네스). 이번 변경은 후보 생성 규칙이고 프롬프트를 바꾸지 않는다

## 완료 기준

- [ ] 단계 0 측정이 `docs/notes/473-suricata-flow-direction.md`에 있다: 소스별 분모, `flow` 양 끝이 모두 유효한 건수, 누락 유형(없음·한쪽만·형식 오류), flow 끝과 패킷 끝의 일치율·뒤집힌 건수, `suricata.eve.direction`의 실제 경로와 값 분포
- [ ] 쓸 수 있는 flow 정보가 전혀 없거나 방향을 신뢰할 수 없으면 코드를 고치지 않고 멈춰 사람과 의논한 기록이 있다
- [ ] suricata 요청 알럿과 응답 알럿(패킷 `source.ip`가 뒤집힌 것)이 **같은 조인 키**를 낸다. 방향이 outbound로 읽히면 키는 `flow.dst`다
- [ ] `flow.dst`가 우리 자산이면 `flow.src`가 trusted, `flow.src`가 우리 자산이면 `flow.dst`가 trusted, 못 가리면 `flow.src`가 weak로 나온다
- [ ] `flow`가 없거나 한쪽만 있거나 IP 형식이 틀린 알럿은 `details.flow`가 없고 오늘의 추정 경로와 같은 결과가 나온다
- [ ] 서로 다른 공격자가 같은 서버를 때린 응답 알럿 두 건이 그 서버 IP만으로는 같은 Incident 후보가 되지 않는다
- [ ] ModSecurity는 오늘과 같다: `transaction.client_ip`가 trusted(inbound)이고 공용 목적지 서버 IP(`dst`)로는 이어지지 않는다 — 회귀 테스트로 고정
- [ ] GuardDuty(INBOUND·OUTBOUND·방향 없음)·L3 Hunt·`source_kind` 없는 옛 Alert의 방향과 강도가 오늘과 같다
- [ ] `flow`가 있는 새 Alert와 없는 옛 Alert가 섞인 Incident에서도 후보 조회가 오류 없이 돌고 양쪽이 각자의 규칙으로 판정된다
- [ ] 여러 알럿이 든 Ticket이 알럿마다 자기 키를 내고, 시작 IP를 하나로 고르는 코드가 없다
- [ ] `_GRAPH_QUERY`를 고치지 않았고, 고쳐야 할 사례가 측정에서 나왔으면 별건으로 적었다
- [ ] 위 사례를 `tests/fixtures/`의 손제작 샘플로 확인하는 테스트가 있다
- [ ] 별도 lab DB에서 기존 100건을 다시 분류해 전후 Incident 소속과 분류 근거를 비교한 결과가 `docs/notes/`에 있다(사람이 돌리는 수동 단계, 분석 워커는 실행하지 않는다)
- [ ] 기존 Incident 소속이 소급 변경되지 않았다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest` 통과
- [ ] 새 환경변수·설정 키·마이그레이션·API 필드가 없다(그래서 `frontend/` 검사와 스크린샷은 해당 없음)
- [ ] `docs/decisions.md`에 D-108이 있고, `docs/plans/473-suricata-flow-direction.md`와 `docs/notes/473-suricata-flow-direction.md`가 있다

## 토론으로 정한 것

이슈 본문과 달라진 점만 적는다. 결정은 D-108이다. 검토에 OpenAI Codex(gpt-6-sol)의 독립 의견을 함께 썼고, 아래 1·3·4·6에서 같은 결론이 나왔다.

1. **"확인된 시작 IP를 후보 생성에 우선 사용한다"를 쓰지 않는다.** 이슈 본문의 이 문구를 그대로 따르면,
   침해된 우리 호스트가 C2로 나가는 연결에서 flow 시작 IP가 **우리 호스트**이므로 서로 다른 공격이
   그 IP로 합쳐진다. D-103이 일부러 없앤 합침이다(`docs/notes/453-l2-entity-candidates.md`의
   "같은 피해 호스트에서 나간 서로 다른 OUTBOUND 연결은 더 이상 합쳐지지 않는다"). 그래서 flow는
   **방향 보정에만** 쓰고 공격자 쪽 선택은 D-103의 자산 → 공인 IP 규칙을 flow 끝에 적용한다.
2. **보관은 Alert `details`다.** 매핑표에 `src` 엔티티로 더하면 응답 알럿에서 `src`가 둘이 되어 L1·L3
   입력과 시나리오 묶음 키(`ticketing.py`의 `GROUP_KEYS["src_ip"]`)가 흔들린다. `entity.schema.json`의
   `role` enum은 닫혀 있어 새 role은 계약·DB·소비자까지 바꾼다. `details`는 계약 변경이 없고 L2가 이미 받는다.
3. **`_GRAPH_QUERY`는 유지하고 측정 뒤에 판단한다.** seed 쪽은 `_sources()`가 `details`를 이미 넘긴다.
   피어 쪽은 SQL이 `p.entities`만 보지만, 응답 알럿의 `flow.src`는 보통 패킷 `destination.ip`(role `dst`)로
   이미 엔티티에 있다. 없는 사례가 측정에 나오면 그때 별건으로 넓힌다. 미리 role 필터를 느슨하게 하면
   D-103이 막은 `target`·역할 없는 엔티티가 후보가 된다.
4. **ModSecurity 쪽은 동작 변경이 아니다.** `client_ip`는 이미 role `src`, modsecurity는 고정 `inbound`,
   inbound는 `dst`를 아예 잇지 않는다. 실제 54건 모두 `client_ip == source.ip`
   (`docs/notes/332-modsecurity-suricata-mapping-tables.md`). 그래서 이슈 완료 기준 3의 뒷절
   ("목적지 서버 IP만으로 합쳐지지 않는다")은 **오늘 코드에서 이미 참**이고, 새로 만드는 것이 아니라
   회귀 테스트로 고정하는 것으로 바꿔 적었다.
5. **완료 기준 2의 문장을 바꿨다.** "요청·응답이 같은 `flow.src_ip`를 사용한다" → "요청·응답이 **같은
   조인 키**를 낸다". 방향이 outbound로 읽히면 조인 키는 `flow.dst`(C2 쪽)이고 그게 D-103의 규칙과 맞다.
   "항상 `flow.src_ip`를 쓴다"로 적으면 1번의 잘못된 설계를 완료 기준이 요구하게 된다.
6. **"여러 알럿이 든 Ticket은 시작 IP를 임의로 하나 고르지 않는다"는 이미 충족이다.** `read_graph()`가
   source마다 seed를 만든다. 새로 만들 것이 없어 테스트로 고정만 한다.
7. **`suricata.eve.direction`은 코드에서 쓰지 않는다.** flow 양 끝이 있으면 시작 쪽이 정해져 필요 없다.
   이슈가 적지 않았지만 Codex가 필드 경로가 `suricata.eve.alert.direction`이 아니라
   `suricata.eve.direction`이고 값(`to_server`·`to_client`)은 **플로우 기준 패킷 방향**이라 우리 망 기준
   inbound/outbound가 아니라고 지적했다. 측정에서 경로와 분포만 확인한다.
8. **측정을 단계 0으로 올려 개발 전 게이트로 뒀다(이슈에 없던 순서).** 이 레포에는 `flow` 경로 샘플이
   하나도 없다. Suricata는 alert 레코드에 flow 객체를 조건부로 쓴다. 필드가 희박하면 완료 기준 2·3이
   공중에 뜨므로, 확정 후 브랜치·계획 파일을 만들고 **코드 변경 전에** 잰다. 전제가 깨지면 기록만 하고
   진행하지 않고 사람과 변경안을 정해 「바뀐 점」에 남긴다.
9. **채움률 통과선은 두지 않는다.** fallback이 있어 채움률이 낮아도 코드는 깨지지 않고, 임의의 N은
   근거가 없다. 대신 **쓸 수 있는 flow 정보가 전혀 없거나 방향을 신뢰할 수 없으면** 목적 미달이므로
   설계를 다시 논의하는 중단 조건을 뒀다.
10. **옛 Alert 혼재는 fallback + 선택적 `reprocess`다.** 코드는 혼재를 견디고, 소급 채우기는 운영 선택으로
    남긴다(D-063이 `details`를 갱신 대상에 포함한다). 이슈는 "소급 재정규화 안 함"만 적고 혼재 시 동작을
    적지 않았다.
11. **#453이 남긴 팀 승인을 이 이슈의 전제로 두지 않는다.** `docs/architecture.md`의 Incident 정의 변경과
    Ticket 상한 제거 승인은 아직 미결이고(`docs/notes/453-*.md`) 그 문서는 여전히 "같은 공격으로 보이는
    Ticket들의 묶음"이다. 이번 범위는 방향 판정의 정확도 보정이라 그 문장을 건드리지 않으므로 승인
    안건을 늘리지 않는다. 그래서 **이슈 본문의 "Incident 묶음 기준의 변경"이라는 문구는 이 범위와 맞지
    않는다**. D-108에 "묶음 기준 문장은 그대로고 방향 판정만 바뀐다"를 명시한다.
12. **분류 결과의 모델 효과 측정(#445 하네스)은 넣지 않았다.** 이번 변경은 후보 생성 규칙이고 프롬프트를
    바꾸지 않는다. 대신 이슈의 완료 기준 5(lab DB 100건 전후 비교)를 **사람이 돌리는 수동 인수 단계**로
    적었다. 레포에 그 비교 도구는 없다.

## 바뀐 점

- **2026-12-11 · 결정 번호를 D-107 → D-108로 바꿨다.** 계획을 확정할 때 `origin/main`의 마지막
  결정이 D-106이어서 D-107을 잡았는데, 같은 날 #466(L3 수동 명령)이 먼저 머지되며 D-107을 썼다.
  양쪽 모두 push 전이라 서로 보이지 않았다. **머지된 쪽이 번호를 지키고 열린 PR이 양보한다**는
  기준으로 이 계획의 결정을 D-108로 옮겼다(사용자가 정함). 결정의 내용은 바뀌지 않았다.
  `docs/decisions.md`의 #466 D-107 줄과 `docs/plans/466-*`·`docs/notes/466-*`는 건드리지 않았다.
- **2026-12-11 · 양 끝이 모두 우리 자산이면 공인 IP 가지로 넘어가지 않는다.** 처음 구현은
  `_guess`와 같은 순서를 따라 그 경우에도 공인 IP로 한쪽을 골랐다. 그러면 공인 IP를 쓰는 DMZ
  호스트가 trusted 공격자 키가 되어 D-103이 막은 합침이 되살아난다. 이 계획과 D-108 표가 적은
  "양쪽이 모두 자산이어도 unknown"이 맞는 동작이라 코드를 그에 맞췄다(Codex 검토에서 발견).
