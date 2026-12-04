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

- 매핑 범위와 동작은 확정 계획 그대로다. `docs/decisions.md`의 결정 행이 표 안에 렌더링되도록 빈 줄 위치만 고쳤다.
- 숫자 ID·버전은 OCSF 문자열로 바꾼다. `uid_numeric`은 ASCII 10진수이면서 signed 64-bit 범위일 때만 넣는다. Python의 지나치게 긴 숫자 문자열 변환 오류도 건너뛴다.

## 다음 사람이 알아야 할 것

- 로컬 PostgreSQL `raw_records`를 읽기 전용으로 검사했다. Suricata 원본 29,019건 모두 `_source.suricata.eve.alert` 중첩 객체에 `signature_id`·`signature`·`category`·`rev`가 있었고, 네 경로 모두 기존 `read_value`가 읽었다. 평평한 점 키는 0건이었다. 실제 원문·값·주소는 출력하거나 저장하지 않았다.
- Suricata 네 필드의 29,019/29,019 건수는 위 DB에서 재확인했다. metadata 28,732/29,019와 ModSecurity messages 186/186(알럿당 1~19개)는 이슈에서 받은 수치이며 이번에 다시 세지 않았다.
- OCSF 1.9.0 로컬 정의 `src/soc/normalize/ocsf/objects.json`의 `analytic.uid_numeric`은 선택 `long_t`다. 새 샘플은 `validate_ocsf`를 통과한다.
- 룰 `message`는 벤더 문자열이며 요청 값이 확장되어 들어올 수 있다. 마지막 `mask_headers`와 모델 입력 가림 경로를 통과하지만 모든 요청 유래 문자열의 부재를 뜻하지는 않는다.
- 모든 룰을 보존한다는 확정 계획에 따라 임의 개수·길이 제한이나 운영 집계는 추가하지 않았다. 대량 메시지로 OCSF와 모델 입력이 커질 위험은 소비 단계에서 별도 검토할 수 있다. 기존 Alert 재처리, Ticket·Incident 재분류, 임베딩·Qdrant 변경은 하지 않았다.
- `db` 마커 테스트 `tests/normalize/test_alert_skeleton_db.py`의 `test_report_counts_outcomes_and_missing_fields_per_source`가 픽스처 건수를 하드코딩해 둬서 CI의 `db` 잡이 깨졌다. 손제작 Suricata 사례 2건이 늘어난 만큼 `total=6 ok=4` → `total=8 ok=6`, 누락 분모 `/6` → `/8`로 고쳤다. 기본 `pytest`는 이 마커를 빼고 돌아 로컬에서 안 보였다 — 이 파일을 바꿀 때는 `-m db`로 같이 돌려야 한다.
- 마무리 뒤 `origin/main`(0d5d5f8)을 브랜치에 머지했다. 충돌은 `docs/decisions.md` 두 곳(확정 표 끝 줄, 기록 목록 맨 위)뿐이고 양쪽 줄을 모두 남겼다. #414가 D-092를 먼저 써서 이 이슈의 결정은 **D-097**이다(#414·#427과 같은 선례). `src/soc/normalize/mapping.py`는 자동 머지됐다 — main의 #422가 바꾼 곳은 `EVENT_CATEGORIES` 삭제와 `seed_event_ocsf`의 `class_category()` 호출이고, 이 이슈가 더한 `_detection_signatures`와 겹치지 않는다.
- main의 #422가 OCSF 정의를 프로필까지 전체 고정으로 바꿨지만(D-095) `finding_info.types`·`related_analytics`·`analytic` 정의는 그대로여서 검증 결과가 같다.
- Claude Code 읽기 전용 검토를 두 번 받았다. 지적된 누락 필드 예외, 요청 조각 검사, 주석 출처, 경계 테스트를 수정했다. 지적 당시 미확인이던 실제 Suricata 키 구조도 위와 같이 확인했다.

## 확인 방법

- `uv run pytest tests/normalize/test_alert_skeleton.py -q`: 75 passed. 4개 손제작 추가 사례와 손상된 필드 검사를 포함한다.
- `uv run ruff format --check .`: 통과.
- `uv run ruff check .`: 통과.
- `uv run pytest -q`: 3,133 passed, 927 deselected. 기존 마커 설정에 따라 제외된 테스트다.
- 실제 Suricata 원본 29,019건의 키 구조 확인: 중첩 객체에서 네 필드 29,019/29,019, 점 키 0/29,019. 무작위 30건을 현 코드로 재정규화해 전 건 `types`·`related_analytics` 생성 및 `validate_ocsf` 통과.
