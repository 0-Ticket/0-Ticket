---
issue: 426
date: 2026-12-04
owner: Juhyeok0603
plan: 426-detection-signatures.md
supersedes: []
---

# Suricata·ModSecurity 탐지 시그니처를 OCSF에 보존

## 한 일

- `mapping.py`가 새 Suricata 알럿의 category를 `finding_info.types`에, signature ID·이름·rev·category를 관련 analytic 한 건에 넣는다. 기존 경로 읽기 함수로 평평한 점 키와 중첩 객체를 모두 받는다.
- ModSecurity `transaction.messages`에서 룰별 ID·이름·버전만 골라 관련 analytic을 만들고 `attack-*` 태그를 처음 나온 순서로 합친다. OCSF 원소가 완전히 같을 때만 중복 제거한다. 태그가 없거나 둘 이상이어도 룰은 남긴다.
- `920350`·`949110`도 보존한다. Kibana 제목·룰 ID, 파생 컬럼, 엔티티, 정규화 품질은 바꾸지 않았다. 요청 본문과 `details.data`·`match`, 헤더를 복사하지 않는 손제작 픽스처를 추가했다.

## 계획과 달라진 점

- 매핑 범위와 동작은 확정 계획 그대로다. `docs/decisions.md`의 D-092가 표 안에 렌더링되도록 빈 줄 위치만 고쳤다.
- 숫자 ID·버전은 OCSF 문자열로 바꾼다. `uid_numeric`은 ASCII 10진수이면서 signed 64-bit 범위일 때만 넣는다. Python의 지나치게 긴 숫자 문자열 변환 오류도 건너뛴다.

## 다음 사람이 알아야 할 것

- 이 작업 트리에는 실제 SIEM hit가 없다. 실제 Suricata hit의 **필드 키 구조**가 `suricata.eve.alert.*`와 맞는지 이슈 책임자가 값·주소 없이 확인해야 한다. 기존 #382 기록은 `suricata.eve.alert.signature` 경로를 가리키며, 손제작 테스트는 평평한 키와 중첩 객체를 확인한다. 실제 구조가 다르면 계획 변경 후 코드를 고쳐야 한다.
- YAML 주석의 커버리지는 이슈에서 전달받은 수치다: Suricata signature·category 29,019/29,019, metadata 28,732/29,019; ModSecurity messages 186/186, 알럿당 1~19개. 이 작업에서 실측을 다시 하지 않았다.
- OCSF 1.9.0 로컬 정의 `src/soc/normalize/ocsf/objects.json`의 `analytic.uid_numeric`은 선택 `long_t`다. 새 샘플은 `validate_ocsf`를 통과한다.
- 룰 `message`는 벤더 문자열이며 요청 값이 확장되어 들어올 수 있다. 마지막 `mask_headers`와 모델 입력 가림 경로를 통과하지만 모든 요청 유래 문자열의 부재를 뜻하지는 않는다.
- 모든 룰을 보존한다는 확정 계획에 따라 임의 개수·길이 제한이나 운영 집계는 추가하지 않았다. 대량 메시지로 OCSF와 모델 입력이 커질 위험은 소비 단계에서 별도 검토할 수 있다. 기존 Alert 재처리, Ticket·Incident 재분류, 임베딩·Qdrant 변경은 하지 않았다.
- Claude Code 읽기 전용 검토를 두 번 받았다. 지적된 누락 필드 예외, 요청 조각 검사, 주석 출처, 경계 테스트를 수정했다. 실제 키 구조 확인은 사람에게 남은 완료 기준이다.

## 확인 방법

- `uv run pytest tests/normalize/test_alert_skeleton.py -q`: 75 passed. 4개 손제작 추가 사례와 손상된 필드 검사를 포함한다.
- `uv run ruff format --check .`: 통과.
- `uv run ruff check .`: 통과.
- `uv run pytest -q`: 3,133 passed, 927 deselected. 기존 마커 설정에 따라 제외된 테스트다.
- 실제 SIEM hit 키 구조 확인: 이슈 책임자 답변 대기. 값과 내부 주소는 기록하지 않는다.
