---
issue: 478
date: 2026-12-13
owner: Juhyeok0603, Pandyo
supersedes: []
---

# Incident 화면이 공격자 측을 구분해 보여준다

## 목표

Incident 화면의 관계 그래프 화살표, 엔티티 표, 그래프 노드가 L2 분류와 같은 기준(`soc.l2.branch.direction`)으로 공격자 측을 보인다. 화살표는 Alert의 패킷 역할이 아니라 연결을 시작한 쪽에서 받은 쪽으로 간다. 묶는 규칙, `_GRAPH_QUERY`, `contracts/`의 데이터 계약, Alert 엔티티의 `role` 값은 바꾸지 않는다. 표시 전용 변경이다.

## 방법

한 이슈·한 PR이다. 같은 브랜치(`fix/478-incident-attacker-side`)에서 1단계(백엔드)를 끝내 커밋·보고하면 2단계(프런트)가 이어받는다. 1단계 도중 응답 모양이 바뀌면 프런트 담당에게 알린다.

화면의 그래프와 엔티티 표는 `IncidentDetail.alerts[].entities[].role`로 프런트가 직접 계산한다(`frontend/src/incident/graph-model.ts`의 `arrowsAmong`·`arrowLinks`·`rolesOf`, `entity-table.tsx`). `GraphNode`·`GraphEdge`·`GraphPath`는 L2가 `details.l2_branch`에 저장한 Incident 연결 경로(`ticket_graphs`)라 이 작업의 대상이 아니다.

### 1단계 백엔드 (백엔드 개발자)

- `ui_read.incident_alerts`가 `details`도 읽는다. `details` 원문은 응답에 싣지 않고 계산한 값만 싣는다.
- `soc.l2.branch.direction`의 `flow_ends`·`orientation`·`join_keys`를 그대로 불러 쓴다. 화면용 규칙을 새로 만들지 않는다.
- `IncidentAlert`에 필드를 더한다(기존 필드는 그대로).
  - `flow`: `{started, received}`(정규화한 IP) 또는 null. 쓸 수 있는 `details.flow`가 없으면 null이다.
  - `direction`: `inbound`·`outbound`·`unknown`(`orientation` 결과).
  - `direction_confirmed`: bool. `flow`가 있거나 소스가 방향을 정하면(modsecurity, guardduty) true. `flow`가 없고 소스도 방향을 정하지 않는 Alert(suricata `flow` 없음, `source_kind` 없음)만 false.
- `IncidentDetail`에 `attacker_entities: [{type, value, strength}]`를 더한다. Alert마다 `join_keys`를 구해 어느 Alert에서든 공격자 키면 넣고, 같은 키가 여럿이면 `trusted`가 `weak`보다 우선한다. 값 정렬은 trusted 먼저, 종류·값 순이다.
- `ui_models.py`, `routes/workflow.py`, `dev_seed.py`, `tests/fixtures/api/*.json`을 갱신하고 `pnpm contracts`로 `frontend/src/api/generated/IncidentDetail.ts`를 다시 만든다. 이 응답 형식을 커밋·보고한 뒤 프런트에 넘긴다.
- 새 결정 D-110을 `docs/decisions.md`에 넣는다(이 계획과 함께 이미 추가).

### 2단계 프런트 (프런트 개발자, 같은 브랜치)

- `graph-model.ts`: Alert에 `flow`가 있으면 IP–IP 화살표만 `flow`(시작→받은 쪽)를 따르고, IP가 아닌 엔티티와 이은 화살표는 지금의 역할 규칙을 유지한다. `arrowLinks`(직접 연결 목록)도 같은 규칙을 따른다.
- 엔티티 표(`entity-table.tsx`, `model.ts`): "측" 열을 더한다. 공격자 측(`trusted`)은 "공격자 측", `weak`는 "공격자 측·근거 약함", 그 밖은 "—"다. 기본 정렬은 공격자 측 먼저, 그다음 연결 수다. 정렬 키에 "측"을 더하고 "공격자 측만" 필터 칩을 둔다. 값은 `attacker_entities`에서 읽는다.
- 그래프(`incident-graph.tsx`): 노드에도 같은 의미(공격자 측, 근거 약함)를 보인다. 색·테두리·라벨 같은 시각 값은 이 단계에서 사람이 정한다. `direction_confirmed`가 false인 Alert의 화살표는 다르게 그리고(시각 값은 사람이 정함) 범례에 "방향 확인 안 됨"을 둔다.
- 화살표 범례 문구("Alert에 기록된 출발→목적지 방향이며 공격 순서가 아님")를 새 뜻으로 고친다: 화살표는 연결을 시작한 쪽에서 받은 쪽이고, 시작한 쪽이 곧 공격자는 아니다(나간 연결에서는 공격자 측이 화살표 머리다).
- `graph-sample.ts`, `dev-sample.ts`, 프런트 테스트를 새 응답 모양으로 갱신한다.
- 디자인이 바뀌므로 전·후 스크린샷을 PR에 붙인다(D-075).

## 바꿀 곳

- `src/soc/api/ui_read.py`: `incident_alerts`가 `details`를 읽고 방향 필드와 공격자 측 집계를 계산
- `src/soc/api/ui_models.py`: `IncidentAlert`·`IncidentDetail` 필드 추가
- `src/soc/api/routes/workflow.py`: 응답에 새 값 연결
- `src/soc/api/dev_seed.py`, `tests/fixtures/api/*.json`, 백엔드 테스트: 새 샘플과 검증
- `frontend/src/api/generated/IncidentDetail.ts`: `pnpm contracts`로 재생성
- `frontend/src/incident/graph-model.ts`, `model.ts`, `entity-table.tsx`, `graph-sample.ts`, `dev-sample.ts`, `frontend/src/incident-graph.tsx`와 각 테스트
- `docs/decisions.md`: D-110

## 다른 코드와 맞물리는 곳

- `IncidentAlert`·`IncidentDetail` 응답 필드 추가(공통 계약, 사람 승인 받음). D-080이 `IncidentAlert`를 만들 때 선례를 남겼다.
- 같은 파일을 두 사람이 고치는 곳: `frontend/src/api/generated/IncidentDetail.ts`(백엔드가 재생성하고 프런트가 읽음), `tests/fixtures/api/*.json`과 `graph-sample.ts`·`dev-sample.ts`(같은 응답 모양을 따라야 함). 1단계가 먼저 확정하고 2단계가 이어받는다.
- `soc.l2.branch.direction`은 읽기만 한다. 고치지 않는다.
- 계획 427·380의 "Ticket·Entity 보기 `src`→`dst` 화살표", 화살표 범례 문구, 엔티티 부제 규칙을 D-110이 `flow`가 있는 IP–IP 화살표에 한해 대체한다.

## 범위 밖

- 묶는 규칙, `_GRAPH_QUERY`, `contracts/`, Alert 엔티티의 `role` 값, 기존 Incident 소속
- `GraphNode`·`GraphEdge`·`GraphPath`와 `details.l2_branch` 저장 값
- Hunt 전용 Ticket의 엔티티는 방향 정보가 없어 "—"로 둔다
- 피해 자산을 따로 판정해 보이는 것(서버는 공격자 측만 준다)

## 완료 기준

- [ ] 패킷이 뒤집힌 Alert의 그래프 화살표가 연결을 시작한 쪽에서 받은 쪽으로 간다. 예: `flow`가 `203.0.113.50 → 192.0.2.10`이면 패킷 `source.ip`가 `192.0.2.10`이어도 화살표는 `203.0.113.50 → 192.0.2.10`이다. IP가 아닌 엔티티와 이은 화살표는 지금 규칙 그대로다
- [ ] `flow`가 없고 소스도 방향을 정하지 않는 옛 Alert는 지금과 같은 그림이고 화면에서 "방향 확인 안 됨"으로 구분된다. modsecurity·guardduty는 확인된 것으로 본다
- [ ] 한 IP가 Incident A에서는 공격자 측, Incident B에서는 피해 쪽일 때 두 화면이 그 차이를 보인다(표의 "측" 열과 그래프 노드)
- [ ] `attacker_entities`가 Alert별 `direction.join_keys`와 같다. 화면이 분류와 다른 답을 내는 사례가 없다(백엔드 테스트가 직접 비교)
- [ ] 엔티티 표에 "측" 열, 공격자 먼저 정렬, "공격자 측만" 필터가 있다
- [ ] `tests/fixtures/`의 손으로 만든 샘플로 위 사례를 덮는 백엔드·프런트 테스트가 있다. 문서용 IP(`203.0.113.x`, `192.0.2.x`)는 공인 IP가 아니므로 샘플 Alert의 `assets`에 우리 쪽 IP를 넣는다
- [ ] 기존 응답 필드가 그대로이고 기존 호출자·테스트가 통과한다
- [ ] `pnpm contracts:check`, `pnpm lint`, `pnpm test`, `pnpm build`와 백엔드 필수 검사가 통과하고 전·후 스크린샷을 붙인다(D-075)

## 토론으로 정한 것

- 이슈의 "`GraphNode`·`GraphEdge`가 공격자 측 여부와 엣지 방향을 싣는다"를 "`IncidentAlert`·`IncidentDetail`에 필드를 더한다"로 바꿨다. 화면 그래프는 `alerts[].entities`로 프런트가 계산하고, `GraphNode`·`GraphEdge`는 L2 저장 경로라서다.
- 분할: 백엔드·프런트를 한 이슈·한 PR로 진행한다. 백엔드 단계 뒤 프런트 단계 순서이고 같은 브랜치에서 이어받는다.
- 응답 형식: Alert마다 `flow`·`direction`·`direction_confirmed`, Incident 단위로 서버가 모은 `attacker_entities`. 규칙을 서버 한 곳(`direction.join_keys`)에 두기 위해서다. 같은 엔티티가 Alert마다 다른 쪽이면 어느 Alert에서든 공격자 키일 때 공격자 측, `trusted`가 `weak`보다 우선한다.
- 화살표: `flow`가 있는 Alert의 IP–IP 화살표만 `flow` 방향이고 나머지는 지금의 역할 규칙이다.
- 엔티티 목록(이슈가 계획 단계로 미룬 결정): "측" 열 + 공격자 먼저 정렬 + "공격자 측만" 필터. 그래프 노드 시각 값은 프런트 단계에서 사람이 정한다.
- 방향 확인 안 됨: `flow`가 없고 소스도 방향을 정하지 않는 Alert만. modsecurity·guardduty가 소스 규칙대로 방향이 정해져 있다는 것은 가정이고 개발 단계에서 샘플로 확인한다.
- D-108이 정한 "시작한 쪽이 곧 공격자는 아니다"를 화면에도 적용한다. 화살표 방향과 공격자 표시는 같은 뜻이 아니다.
- 새 결정 D-110(화면 응답 필드와 표시 규칙). D-103·D-108의 판정은 바꾸지 않는다.

## 바뀐 점

