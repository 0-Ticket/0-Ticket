---
issue: 489
date: 2026-12-17
owner: Pandyo
plan: 489-slack-notify-backend.md
supersedes: []
---

# 검토에서 찾은 로그 노출·이전 웹훅 전송·정수 자동 변환을 수정했다

## 한 일

- 이전 구현은 [489-slack-notify-backend.md](489-slack-notify-backend.md), 추가 검사는 [489-slack-notify-backend-validation.md](489-slack-notify-backend-validation.md)에 있다. `52e47cf`·`4f15a29` 뒤 검토 차단 세 건을 수정했다.
- `send.py`에서 httpx 로거에 Slack 웹훅 URL 필터를 붙였다. INFO·DEBUG 로그가 handler에 도달하기 전에 비밀 경로를 메시지와 인자에서 없앤다. 다른 HTTP 요청의 로그와 로깅 수준은 유지한다. 포트 443을 명시한 주소도 가린다.
- `worker.py`는 잠근 pending 이벤트 행에 현재 이벤트 설정의 웹훅을 적용한 뒤 그 웹훅을 잠그고 전송한다. A→B 변경 후 예전 poll 결과를 처리해도 B로 나간다. 발생 키와 행 ID, 생성 시각, 시도 횟수는 유지한다. 이미 sent인 행은 새로 보내지 않는다.
- 이벤트 설정 행도 `FOR SHARE SKIP LOCKED`로 잡는다. 설정 저장 중이면 전송을 다음 poll로 미루고, 전송 중에는 웹훅 선택과 상태 재확인 사이에 설정이 바뀌지 않게 한다. 여러 전송의 공유 잠금은 함께 잡을 수 있다.
- `notify_models.py`는 정수 필드 변환 전에 원래 JSON 타입을 검사한다. 운영 정수와 `min_severity`에 문자열·실수·bool을 넣으면 422 `notify_value_out_of_range`, `fields: [필드명]`으로 거부한다. 운영 값 범위 검사와 정수 심각도 0~6 검사는 기존대로다.

## 계획과 달라진 점

- 없음. 로그에 웹훅을 남기지 않기, 설정 즉시 반영, 정수와 범위 검사라는 확정 범위의 버그 수정이다. 공통 계약 스키마·DB 테이블·요청 및 응답 필드·생성 타입은 바꾸지 않는다.

## 다음 사람이 알아야 할 것

- 웹훅 재지정은 pending 이벤트 행에만 적용한다. 기존 웹훅의 이미 집계한 요약 행을 옮기거나, sent/failed/skipped 행을 되살리지 않는다. 재시도 횟수와 만료 기한도 초기화하지 않는다.
- 화면은 숫자를 JSON 정수로 보내야 한다. `min_severity: null`은 계속 하한 없음이다. 정수 `min_severity`가 -1 또는 7이면 기존 계약대로 422 `invalid_body`다. L3에 정수 하한을 보내면 기존 `notify_severity_not_supported`다.
- 테스트는 기존 손수 만든 가짜 웹훅 fixture와 새 `invalid_integers.json`을 사용한다. 실제 Slack은 호출하지 않는다.

## 확인 방법

- 코드 수정 전 `uv run pytest tests/test_notify.py -k httpx_logs`: 16 failed. caplog에 가짜 비밀 경로가 노출되는 것을 확인했다.
- 코드 수정 전 `uv run pytest -m db tests/test_notify_db.py -k 'integer_coercion or min_severity_coercion or changed_webhook'`: 10 failed. API의 자동 변환과 이전 웹훅 전송을 확인했다.
- 최초 수정 뒤 단위 테스트 79 passed, DB 테스트 65 passed. 이어 모든 운영 값의 하한·상한·밖의 값과 기존 심각도 정수 경계를 확인하는 API 테스트 8건을 추가했다.
- 첫 새 클론 전체 검사: 기본 pytest 4,246 passed. DB·Qdrant는 기존 `test_case_index_db.py::test_a_failure_to_build_the_embedder_or_store_is_recorded_and_backs_off` 1 failed / 1,185 passed(재시도 대기 시각이 기대한 25~30초 밖의 음수). 프런트 테스트는 `node_modules/vitest/vitest.mjs`를 찾지 못해 시작하지 못했다. 원인을 단정하지 않았다.
- 설정 잠금 보강 뒤 새 로컬 클론을 다시 만들고, 개인 `.env`·`config/local.toml`이 없음을 확인했다. 검사가 끝난 뒤 원본의 변경 파일과 검사본을 바이트 비교해 모두 일치함을 확인했다. Python 패키지는 copy 방식으로 설치하고, 프런트 패키지는 고정 lockfile로 다시 설치했다. 저장소 의존성이나 설정은 바꾸지 않았다.
- 최종 `uv run ruff format --check .`: 704개 파일 통과. `uv run ruff check .`: 통과.
- 최종 `uv run pytest`: 4,246 passed, 1,209 deselected.
- 최종 `uv run pytest -m "db or qdrant"`: 1,187 passed, 4,268 deselected, 경고 1건(Qdrant 서버 버전 확인 실패). DB 이름 postgres, `QDRANT_URL=http://127.0.0.1:6333`. 앞서 실패한 Case Index 묶음도 모두 통과했다.
- 최종 `pnpm contracts:check`: 생성물 52개 일치. `pnpm lint`: 통과(기존 Fast Refresh 경고 1건). `pnpm build`: 통과(큰 청크 경고). DB 검사 종료 뒤 단독 `pnpm test`: 20개 파일, 292 passed.
- 수정 완료 기준: 로그 회귀 16건은 INFO·DEBUG, 200·302·429·500, 기본 포트·명시한 443을 덮는다. 다른 HTTP 요청 로그는 남는지도 확인한다. 전체 단위 테스트에 포함돼 통과했다.
- 수정 완료 기준: DB 테스트 74건 중 `test_pending_event_uses_changed_webhook_without_duplicate_rows`는 첫 전송 전 변경과 실패 후 재시도 전 변경을, `test_pending_event_waits_for_rule_update_then_uses_new_webhook`은 설정 저장 중 처리와 다음 poll의 B 전송을 확인한다. 행 ID 유지·중복 행 없음·sent 재전송 없음도 확인했다.
- 수정 완료 기준: `test_api_refuses_integer_coercion_and_keeps_settings`, `test_api_refuses_min_severity_coercion`, `test_all_setting_boundaries_through_api`, `test_min_severity_integer_boundaries_keep_the_existing_contract`로 타입·API 상하한·오류 코드·거부 시 저장하지 않음을 확인했다. 모두 통과했다.
