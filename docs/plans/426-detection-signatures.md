---
issue: 426
date: 2026-12-04
owner: Juhyeok0603
supersedes: []
---

# Suricata·ModSecurity 탐지 시그니처를 OCSF finding_info에 보존한다

## 목표

새로 정규화하는 Suricata·ModSecurity 알럿의 탐지 시그니처와 공격 유형을 OCSF 1.9.0의 `finding_info.related_analytics`·`finding_info.types`에 기록한다. Kibana 룰이 정한 Alert 제목·룰 ID와 정규화 품질은 유지한다. 룰별 탐지 정보는 남기되 Incident 분류 방법은 이 이슈에서 바꾸지 않는다.

## 방법

1. `tests/fixtures/normalize/alert_skeleton.json`에 문서용 값으로 Suricata 시그니처와 ModSecurity 룰 메시지를 손으로 만든다. 테스트를 먼저 작성해 정규화 결과·OCSF 검증·기존 값 불변을 확인한다. 실제 로그·공개 데이터셋 원본을 픽스처에 복사하지 않는다.
2. 매핑표 `entries`와 `_nested`는 배열 경로를 만들지 않으므로 `mapping.py`의 `_finding`에서 소스별 함수를 호출한다. 소스 판별은 기존 표를 그대로 쓴다. OCSF 필드만 더하고 새 속성·계약·의존성·설정은 만들지 않는다.
3. Suricata는 `_source`의 `suricata.eve.alert`에서 `category`를 원문 그대로 `types` 원소 하나로, `signature_id`·`signature`·`rev`·`category`를 `related_analytics` 원소 하나로 읽는다. 평평한 점 키와 중첩 객체는 기존 `read_value`를 사용한다. 기존 기록(#382)은 `suricata.eve.alert.signature` 경로를 가리키며, 개발 중 실제 알럿의 **키 구조만** 확인해 이 경로와 맞는지 검증한다. 다르면 개발을 멈추고 사람과 계획 변경을 정한다.
4. ModSecurity는 `transaction.messages`의 객체 원소를 순서대로 읽는다. 각 원소에서 `details.ruleId`, `message`, `details.ver`, `details.tags`만 선택해 `related_analytics`를 만든다. 동일한 OCSF 원소만 한 번 남기며 서로 다른 메시지는 임의로 합치지 않는다. 모든 `attack-*` 문자열 태그를 원문 그대로 `types`에 처음 나온 순서로 중복 없이 모은다. 룰의 `category`는 `attack-*` 태그가 정확히 하나일 때만 채운다. 태그가 없거나 여럿이어도 룰 ID·이름은 보존한다.
5. 각 `related_analytics` 원소의 `type_id`는 OCSF Rule(1)로 둔다. `uid`·`version`은 비어 있지 않은 문자열로, `uid_numeric`은 해당 ID가 10진수일 때만 정수로 둔다. 읽을 수 없는 개별 선택 값은 생략한다. `types`에 유효한 값이 없으면 필드 자체를 생략한다. 원본 `details` 전체나 요청 본문을 복사하지 않고 기존 마지막 마스킹·OCSF 검증 경로를 거친다.
6. CRS `920350`·`949110`을 포함해 모든 탐지 룰을 보존한다. `finding_info.title`·`finding_info.analytic.uid`, 파생 `title`·`rule_id`, 엔티티·Ticket·Incident 소속은 바꾸지 않는다. 벤더 필드가 없거나 읽을 수 없다는 이유로 `partial`을 만들지 않는다.
7. `suricata.yaml`·`modsecurity.yaml`의 주석에 사람에게서 확인받은 커버리지 건수와 코드 매핑 위치를 적는다. 새 필드는 현재 Alert의 모델 입력에 `ocsf` 안으로 자동 전달된다. 임베딩 텍스트·후보 요약·Qdrant 색인은 바꾸지 않는다.

## 바꿀 곳

- `src/soc/normalize/mapping.py`: 두 소스의 공격 유형·관련 시그니처 추출과 OCSF 채움.
- `src/soc/normalize/mapping_tables/suricata.yaml`, `modsecurity.yaml`: 커버리지·코드 매핑 주석.
- `tests/fixtures/normalize/alert_skeleton.json`, `tests/normalize/`: 손제작 사례와 회귀 검사.
- `docs/decisions.md`: 확정된 매핑·범위 결정 D-097.
- `docs/notes/426-detection-signatures.md`: 개발 후 기록.

## 역할 분담

| 역할 | 맡을 일 | 확인 시점 |
|---|---|---|
| 이슈 책임자 `Juhyeok0603` | 실제 SIEM 알럿의 필드 **키 구조**와 커버리지 건수를 확인해 구현 담당에게 전달하고, #426 본문의 내부 주소를 건수 표현으로 고친다. 이슈 댓글·push·PR 작성과 리뷰 요청은 사람이 한다. | 개발 시작 전 키 구조 전달, PR 전 이슈 정리 |
| 정규화 구현 담당(이 브랜치의 개발 담당) | 손제작 픽스처 → 실패하는 테스트 → `mapping.py`와 소스 표 주석 순으로 구현하고, OCSF 검증·회귀 검사·`docs/notes/` 기록을 마친다. | 개발 중 |
| L1 담당 | `finding_info.analytic.uid`에서 파생한 `rule_id`와 시나리오 Ticket 묶음 정책이 그대로인지 관련 테스트·PR 차이로 확인한다. | PR 리뷰 |
| L2 담당 | 현재 Alert의 OCSF가 모델 입력에 들어가는 점과 임베딩·후보 요약·기존 Incident가 바뀌지 않는 점을 확인한다. 후보 쪽 시그니처 활용은 후속 이슈로 다룬다. | PR 리뷰 |
| L3 담당 | `get_alert` 등으로 전달되는 새 문자열이 데이터로 취급되고 원본 요청 조각이 정규화 결과에 복사되지 않는지 확인한다. | PR 리뷰 |

Alert 계약과 UI 화면은 바꾸지 않으므로 해당 담당에게 구현 작업을 배정하지 않는다. PR 머지 조건인 작성자 외 팀원 3명의 승인은 이 역할 검토와 별도로 사람이 받는다(`CONTRIBUTING.md`). GitHub 이슈에는 담당자가 지정돼 있지 않아 위 표는 확인받지 않은 사람 이름을 배정하지 않는다.

## 다른 코드와 맞물리는 곳

- 새 Alert의 OCSF가 커져 L2·L3가 `alert_model_input`의 `ocsf`와 `get_alert`을 통해 읽는 데이터가 달라진다. 해당 문자열은 지시가 아닌 데이터로 취급하고 기존 입력 가림을 거친다. 평면 입력 필드와 Alert 계약은 바꾸지 않는다.
- L1 시나리오 Ticket 묶음은 파생 `rule_id`에 의존한다(D-033·D-091). `finding_info.analytic.uid`와 파생 `rule_id`를 그대로 유지한다.
- 기존 Alert는 소급 변경되지 않는다. `reprocess --source`를 이 이슈에서 실행하지 않고, 기존 Ticket·Incident 소속과 Qdrant 벡터도 바꾸지 않는다(D-063). 현재 Alert는 새 OCSF를 모델에서 볼 수 있지만 후보 Incident의 시그니처와 임베딩은 그대로다.

## 범위 밖

- CRS 룰 ID별 제외 목록·노이즈 필터, 임베딩·후보 요약·분류 임계값 변경과 재색인.
- 기존 Alert 재처리와 기존 Ticket·Incident의 재분류.
- Suricata flow ID, ModSecurity transaction ID, Suricata MITRE 기법 이름 메타데이터.
- `finding_info.title`과 `finding_info.analytic.uid` 변경, 화면·계약 변경.

## 완료 기준

- [ ] 손제작 Suricata 샘플의 category·signature ID·name·rev가 OCSF `types`·`related_analytics`에 들어가고 `validate_ocsf`를 통과한다.
- [ ] 손제작 ModSecurity 다중 메시지 샘플에서 룰 ID·name·version과 `attack-*` 태그 합집합이 보존되며 동일 원소만 중복 제거된다.
- [ ] 한 룰에 태그가 둘 이상이면 `types`에 모두 있고 그 룰의 스칼라 `category`는 없으며, 태그가 없는 룰도 ID·name이 남는다.
- [ ] `920350`·`949110`만 있는 손제작 샘플도 해당 룰을 보존한다. `types`는 실제 `attack-*` 태그가 있을 때만 생긴다.
- [ ] 숫자 ID·버전의 OCSF 타입과 필수 `type_id`를 확인한다. 형식이 틀리거나 벤더 필드가 없는 샘플은 안전하게 생략하고 그 이유만으로 `partial`이 되지 않는다.
- [ ] 기존 `title`·`rule_id`가 같고 GuardDuty·벤더 필드 없는 Suricata·ModSecurity의 정규화 결과가 유지된다.
- [ ] 실제 Suricata hit의 필드 **키 구조**가 계획 경로와 맞는지 확인한다. 문서에는 주소·원문 없이 확인 결과와 건수만 적는다.
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`가 통과한다.
- [ ] `docs/notes/426-detection-signatures.md`에 구현·검증 결과와 남은 한계를 기록한다.

## 토론으로 정한 것

- 이슈의 정하지 못한 범위 중 정규화만 포함한다. `alert_model_input`은 이미 OCSF 전체를 전달하므로 "분류는 못 본다"는 이슈 설명을 바로잡는다. 임베딩을 바꾸지 않으므로 이번 변경만으로 과거 벡터가 무효가 되지 않는다.
- CRS 룰은 노이즈로 보이는 ID까지 OCSF에 모두 보존한다. 제외는 탐지 기록을 잃지 않도록 후속 소비 단계에서 정한다.
- `types`의 Suricata category와 ModSecurity `attack-*` 태그는 원문 그대로 둔다. ModSecurity 룰 `category`는 스칼라라 태그가 하나일 때만 둔다.
- 새 알럿에만 적용한다. 기존 Alert 재처리와 벡터 재색인은 하지 않는다.
- flow ID·transaction ID와 Suricata MITRE 이름은 시그니처 매핑과 별개라 제외한다.
- #426 이슈 본문의 내부 주소는 사람이 건수 표현으로 고쳐야 한다. 계획·기록에는 내부 주소와 원본 로그를 싣지 않는다.

## 바뀐 점

- 2026-12-04 · 확정 뒤 이슈 책임자·정규화 구현·L1/L2/L3 영향 검토의 역할과 시점을 명시했다. 구현 범위와 OCSF 매핑 결정은 바꾸지 않았다.
- 2026-12-04 · `origin/main`(0d5d5f8)에 #414가 D-092를 먼저 써서 이 이슈의 결정 번호를 D-097로 옮겼다. 결정 내용과 구현 범위는 그대로다.
