---
issue: 478
date: 2026-12-13
owner: Juhyeok0603, Pandyo
plan: 478-incident-attacker-side.md
supersedes: []
---

# Incident 상세 응답이 Alert 방향과 공격자 측 엔티티를 싣는다 (1단계 백엔드)

## 한 일

**바뀐 것 한 줄**: `GET /api/incidents/{id}`의 `alerts[]`에 `flow`·`direction`·`direction_confirmed`가,
응답 최상위에 `attacker_entities`가 붙는다. 값은 L2 분류와 같은 함수(`soc.l2.branch.direction`의
`flow_ends`·`orientation`·`join_keys`)로 서버가 계산한다(D-110).

- `ui_read.incident_alerts`가 `details`도 읽어 Alert마다 방향 값을 붙인다. `details` 원문은 응답에 싣지 않는다
  (`routes/workflow.py`가 Alert 키를 골라 싣는다).
- `ui_read.attacker_entities`가 Alert별 `join_keys`를 모은다. 어느 Alert에서든 공격자 키면 넣고 `trusted`가
  `weak`보다 우선한다. 정렬은 trusted 먼저, 그다음 (type, value)다. 상한은 없다(L2의 `_matched_entities`는
  상한이 있어 쓰지 않았다).
- `direction_confirmed`는 `flow`가 있거나 `source_kind`가 modsecurity·guardduty면 true다. 그 목록은
  `direction._FIXED_DIRECTION`을 그대로 import한다(화면용 규칙을 따로 두지 않는다).

## 계획과 달라진 점

- `dev_seed.py`와 `ui_seed.json`은 고치지 않았다. 계획은 갱신을 적었지만 `dev_seed`는 `details`를 그대로 넣어
  코드 변경이 필요 없고, `ui_seed.json`의 기존 Alert를 바꾸면 이미 시드를 넣은 개발 DB에서 `SeedConflict`로
  시드 전체가 거절된다. 새 행을 덧붙이는 방법은 충돌하지 않지만 `test_api_ui`의 건수 기대값이 바뀔 수 있어
  이 단계에서 하지 않았다(조정자 판단 대기). 그래서 개발 DB 시드의 Alert는 모두 `source_kind`가 없어 화면에서
  `flow: null`, `direction_confirmed: false`로 보인다(2단계 스크린샷에 영향). 방향 샘플은 새 파일 `tests/fixtures/api/incident_direction.json`을 테스트에서 `UPDATE`로
  덮어쓰는 방식(기존 `incident_panel`·`incident_page`와 같다)으로 두었다. 화면용 개발 샘플은 2단계의
  `dev-sample.ts`·`graph-sample.ts`가 맡는다.
- 기존 테스트 `test_incident_detail_lists_each_alert_once_with_time_and_entities`의 Alert 전체 일치 검사를
  "키 집합이 정확히 6개 + 기존 세 필드 값 일치"로 바꿨다. 승인된 필드 추가 때문이고 기존 값 검사는 그대로다.

## 다음 사람이 알아야 할 것

- **`attacker_entities[].value`는 정규화한 값**(`normalize_entity_value`, IPv6 축약·소문자 등)이고
  `alerts[].entities[].value`는 원래 값이다. 프런트가 엔티티와 맞출 때 같은 정규화를 해야 한다.
- 새 필드는 모두 필수다(기본값 없음). 생성된 `IncidentDetail.ts`에서도 필수로 나온다. 지금 프런트 샘플은
  캐스트·`Partial`로 만들어 `tsc --noEmit`이 통과하지만 새 필드 값이 없다. 2단계에서 채운다.
- 재생성으로 `IncidentDetail.ts`의 자동 이름 일부가 밀렸다(`Strength`→`Strength1`, `Type1`→`Type2` 등).
  `grep -rnE "\b(Strength|Strength1|Type[0-9]|Value[0-9])\b" frontend/src`(generated 제외)로 프런트가 이 별칭을
  import하지 않음을 확인했다.
- guardduty에 `network_direction`이 inbound·outbound가 아닌 값이면 `direction`은 unknown인데
  `direction_confirmed`는 계획대로 true다. 정규화(`mapping._direction_details`)는 그 두 값만 남기므로 실제
  정규화 경로에서는 나오지 않는다.
- modsecurity·guardduty 화살표 가정(패킷 src→dst = 연결 시작→받은 쪽)은 정규화 표로 확인했다.
  modsecurity는 `transaction.client_ip`→src, `transaction.host_ip`→dst. guardduty 네트워크 연결은
  `connectionDirection`에 따라 INBOUND면 remote→src·local→dst, OUTBOUND면 local→src·remote→dst라 어느 쪽이든
  src가 연결을 시작한 쪽이다. guardduty API 호출(`awsApiCallAction`)은 IP가 remote src 하나뿐이라 IP–IP
  화살표가 없다. `test_fixed_direction_sources_put_the_starting_side_on_src`가 실제 정규화로 확인한다.
- `db` 테스트는 `DATABASE_URL`이 가리키는 서버에 임시 DB를 만든다. 이 작업 트리의 `.env`는 없는 DB 이름을
  가리켜, 같은 서버의 있는 DB 이름으로 바꿔 돌렸다(값은 출력하지 않음).

## 확인 방법

구현 전(테스트만 쓴 상태, `src/` 변경 없음):

- `uv run pytest tests/test_api_incident_direction.py -q` → 17 failed (`ui_read.alert_direction` 없음)
- `uv run pytest -m db tests/test_api_detail.py -q` → 7 failed, 16 passed (새 필드 없음, 기존 Alert 키 검사)

구현 뒤:

- `uv run pytest tests/test_api_incident_direction.py -q` → 17 passed
- `uv run pytest -m db tests/test_api_detail.py -q` → 23 passed
- `uv run ruff format --check .`, `uv run ruff check .` → 통과
- `uv run pytest` → 이 작업 트리(개인 `config/local.toml` 있음)에서는 설정·도구 테스트 6건이 실패한다
  (`test_every_task_name_has_a_key` 등, 이 변경과 무관). `local.toml`·`.env`를 뺀 복사본에서 4104 passed.
- `uv run pytest -m "db or qdrant"` → 같은 복사본, `DATABASE_URL`(있는 DB 이름)·`QDRANT_URL`을 지정해 1101 passed
- `frontend/`: `pnpm contracts`로 `IncidentDetail.ts`만 재생성, `pnpm contracts:check` 42개 일치,
  `pnpm lint`·`pnpm build` 통과, `pnpm test` 279 passed(첫 실행에서 `ticket-detail.test.tsx` 1건이 실패했고 단독 실행과
  전체 재실행에서 통과했다. 원인은 확인하지 않았다. 프런트 변경은 생성된 타입 선언뿐이라 실행 코드에 닿지 않는다)
- 주요 테스트: `test_attacker_entities_equal_the_merged_join_keys_of_each_alert`,
  `test_incident_attacker_entities_equal_the_join_keys_of_its_alerts`,
  `test_one_ip_is_attacker_side_only_in_one_of_two_incidents`, `test_alert_direction_reads_flow_direction_and_confirmation`,
  `test_fixed_direction_sources_put_the_starting_side_on_src`, `test_incident_detail_does_not_return_alert_details`
