---
issue: 490
date: 2026-12-16
owner: Pandyo
supersedes: []
---

# 화면: 알림 설정 화면에서 Slack 웹훅과 이벤트별 알림 기준을 설정한다

## 목표

관리자가 알림 설정 화면에서 Slack 웹훅, 이벤트별 알림 기준, 화면 주소, 운영 값을 설정하고 실패 상태를 본다. 백엔드 #489의 API를 그대로 쓰고 화면에서 새 규칙을 만들지 않는다. 새 시각 값을 만들지 않고 기존 컴포넌트·토큰만 쓴다.

## 방법

### 순서

1. 계약 선행 커밋(`feat/489-slack-notify-backend`의 dcda5fb "feat(api): add notify settings api shape and permissions (#489)") 기준으로 시작한다. 이 커밋이 API 모델·오류 코드·권한(`notify.read`·`notify.update`)·생성 타입(`frontend/src/api/generated/Notify*.ts` 10개)을 확정했다. 라우트 본문은 501이고 백엔드의 다음 커밋이 채운다. 모양이 바뀌면 백엔드가 멈추고 알린다.
2. 샘플(손으로 만든 응답)·MSW 목(`http.get("*/api/notify/...")` 등, 기존 `App.test.tsx` 방식)·테스트 골격을 먼저 만들고 화면을 구현한다. 백엔드 라우트가 채워지기 전에는 목으로 개발한다.
3. 백엔드 라우트 본문이 들어오면 목 대신 실제 API로 한 번 확인한다. `pnpm contracts:check`가 통과해야 하고 생성 파일은 직접 고치지 않는다. 다시 만들어야 하면 백엔드가 한다.

### API (`/api/notify`, 시각은 epoch 밀리초)

| 경로 | 권한 | 화면이 쓰는 곳 |
|---|---|---|
| `GET /settings` → `NotifySettings` `{ui_base_url, limits: [{key, value, default, min, max}]}`(운영 값 7개, 순서 고정) | `notify.read` | 화면 주소·운영 값 |
| `PUT /settings` ← `NotifySettingsBody`(`ui_base_url`과 7개 값, 전체 교체) | `notify.update` | 운영 값 저장 |
| `GET /webhooks` → `NotifyWebhookList` `{items: [{id, name, url_hint, created_at, updated_at, updated_by}]}` | read | 웹훅 목록 |
| `POST /webhooks` ← `{name, url}`, 201 | update | 추가 |
| `PUT /webhooks/{id}` ← `{name, url?}`(url이 없으면 유지) | update | 이름 바꾸기·URL 교체 |
| `DELETE /webhooks/{id}`, 204 | update | 삭제 |
| `GET /rules` → `NotifyRuleList`(종류 3개, 순서 고정) | read | 이벤트 줄 |
| `PUT /rules/{kind}` ← `{enabled, min_severity?, webhook_id?}` → `NotifyRuleItem` `{kind, enabled, min_severity, webhook_id, accepts_min_severity, updated_at, updated_by}` | update | 이벤트 줄 저장 |
| `GET /failures` → `NotifyFailures` `{failed, last_error, last_failed_at, by_webhook: [{webhook_id, failed, last_error, last_failed_at}]}` | read | 실패 상태 |

오류 본문 `{error, ...}`: 403 `permission_denied`, 503 `notify_master_key_missing`, 422 `notify_url_not_allowed`·`notify_value_out_of_range`(`fields`)·`notify_severity_not_supported`·`invalid_body`(`fields`)·`notify_webhook_required`·`notify_webhook_not_found`, 409 `notify_name_taken`·`notify_webhook_in_use`(`kinds`), 404 `not_found`. 화면은 `ApiError`(`api/client.ts`)의 `body`에서 `kinds`·`fields`를 읽는다.

### 화면 (전부 텍스트로만 표시)

- 마스터 키 없음(503 `notify_master_key_missing`): 이유를 안내하고 나머지 화면은 그리지 않는다(`llm_master_key_missing` 선례). `url_hint`가 null이면 "키를 풀 수 없음"을 보인다.
- 웹훅 목록: 이름, URL 끝 4자(`url_hint`), 갱신 시각. 추가(이름·URL), 이름 바꾸기·URL 교체, 삭제. 삭제가 409 `notify_webhook_in_use`면 `kinds`의 종류 이름으로 이유를 안내하고 막는다. `notify_name_taken`, `notify_url_not_allowed`(Slack 수신 웹훅 주소가 아님)를 안내한다.
- 이벤트 줄 3개(순서 고정): `incident_awaiting_review` "Incident 승인 대기", `incident_held` "분석 보류", `l3_threat` "L3 위협 확인". 줄마다 켜기·끄기, 심각도 하한(0~6 또는 없음, `accepts_min_severity`가 false인 L3 줄은 칸을 숨기고 값을 보내지 않음), 보낼 웹훅 선택. 켜려면 웹훅이 필요하다(`notify_webhook_required`는 저장 전에 막고 서버 오류도 보여 준다). 기본은 모두 꺼짐이다.
- 화면 주소(`ui_base_url`, 비우면 링크 없음)와 운영 값 7개: `limits[]`의 `default`·`min`·`max`를 칸 옆에 보인다. 범위 밖과 `retry_first_seconds > retry_max_seconds`는 저장 전에 막고, 서버 거부(`notify_value_out_of_range`의 `fields`)는 해당 칸에 보인다. 키 이름의 한글 라벨과 단위(초·회·건, 알림 만료는 분으로 환산해 보이되 전송 값은 초)는 화면이 가진다. `PUT /settings`는 전체 교체라 저장 때 화면 주소와 7개 값을 모두 보낸다.
- 상태: `GET /failures`의 전체 실패 건수·마지막 오류 종류·마지막 시각과 실패가 있는 웹훅별. 오류 종류(`http_<상태>`·예외 클래스 이름·`expired`·`url_not_allowed`)는 짧은 설명과 함께 글자로만 보인다. 응답 본문은 없다. `by_webhook`에 목록에 없는(삭제된) 웹훅 ID가 나오면 "삭제된 웹훅"으로 보이고, 실패가 없는 웹훅은 목록에서만 보인다.
- 갱신: 자동 갱신 없이 저장·삭제 뒤에만 다시 읽는다(LLM 설정 화면과 같음).

### 웹훅 URL 다루기 (LLM 키 규칙 #447)

입력 칸은 가려서 보이고 값은 React state에 두지 않고 칸(ref)에서 읽어 보낸다. `useMutation` 변수로 넘기지 않아 TanStack 캐시에 남지 않게 한다. 저장 성공·취소·창 닫기·페이지 이동 때 칸을 비우고 저장 실패 때는 남긴다. 로컬 저장소·주소·콘솔 로그에 쓰지 않고 오류 표시에 URL을 넣지 않는다.

### 메뉴와 권한

- `layout.tsx`의 `adminMenu`에 `/notify` "알림 설정" 한 줄을 더한다(`notify.read` 기준). 권한이 없으면 흐리게 두고 누를 수 없다(`NoAccess`). 기존 아이콘을 재사용하고 새 아이콘 자산을 만들지 않는다.
- 주소로 직접 들어와도 `notify.read`가 없으면 기존 403 화면을 보이고 알림 API를 부르지 않는다.
- `notify.read`만 있으면 화면은 보이고 변경 칸은 비활성이며 Ticket 정책 화면처럼 "읽기 전용이에요" 배너를 보인다(`notify.update` 필요 안내).

## 바꿀 곳

- `frontend/src/notify/`(새): 페이지, 웹훅 목록·창, 이벤트 줄, 운영 값 폼, 실패 상태
- `frontend/src/layout.tsx`: 메뉴, 권한 연결, 직접 진입 403
- `frontend/src/api/client.ts`: `ApiError.body`에서 `kinds`·`fields`를 읽는 데 필요하면 최소 변경
- 스타일(기존 토큰 재사용), 손으로 만든 샘플, MSW 목 테스트
- 읽기만 하는 것: `frontend/src/api/generated/Notify*.ts`와 `PermissionName`(백엔드 소유)

## 다른 코드와 맞물리는 곳

- 같은 파일을 두 사람이 고치는 곳: `frontend/src/api/generated/Notify*.ts`·`PermissionName`은 백엔드 커밋 dcda5fb가 확정했고 화면은 고치지 않는다. 다시 만들어야 하면 백엔드가 하고 화면에 알린다. 그 밖(`layout.tsx`, `frontend/src/notify/`)은 화면만 고친다. `docs/decisions.md`는 이 계획이 바꾸지 않는다.
- 백엔드 #489의 API 모양에 기댄다. 모양이 바뀌면 백엔드가 멈추고 알리며 화면 계획도 맞춰 고친다.
- 공통 계약 변경 없음(백엔드가 정한 모양을 읽기만 함). 새 결정 번호 없음(D-113이 설정 화면 + DB를 이미 정했고 화면은 규칙을 새로 만들지 않는다).

## 범위 밖

- 연결 확인(테스트 전송) 버튼(후속)
- `design/0-Ticket.pen` 시안 반영(후속)
- 새 시각 값
- 자동 갱신
- 알림 이력·대기 행 조회 화면
- L1 알림, 분류 보류 알림

## 완료 기준

- [ ] 웹훅 추가·교체·삭제와 이벤트 줄·화면 주소·운영 값 저장이 `Notify*` 모양대로 오가고 저장 뒤 URL은 끝 4자만 보인다
- [ ] L3 줄은 심각도 하한 칸이 없고 하한 값을 보내지 않는다
- [ ] 운영 값 7개의 기본·하한·상한이 칸 옆에 보이고, 범위 밖과 첫 재시도 대기 > 재시도 대기 최대는 저장 전에 막힌다. 서버 거부는 해당 칸에 보인다
- [ ] 삭제 409(`notify_webhook_in_use`, 종류 이름 안내)·이름 겹침·URL 형식·범위 밖·웹훅 필요·마스터 키 없음(503) 안내가 테스트로 덮인다
- [ ] 권한: `notify.read`가 없으면 메뉴가 흐리고 직접 진입은 403 화면이며 API를 부르지 않는다. `notify.read`만 있으면 변경 칸이 비활성이고 읽기 전용 배너가 보인다
- [ ] 실패 건수·마지막 오류 종류가 전체와 웹훅별로 보인다. 삭제된 웹훅 ID는 "삭제된 웹훅"으로 보인다
- [ ] 웹훅 URL이 React state·TanStack 캐시·로컬 저장소·주소·콘솔·오류 표시에 남지 않는다(테스트)
- [ ] 로그·LLM에서 온 문자열을 보여 주지 않는다. 화면의 모든 값은 텍스트로만 표시된다
- [ ] 손으로 만든 샘플과 MSW 목 테스트가 있고, 백엔드 라우트 본문이 들어온 뒤 실제 API로 한 번 확인했다
- [ ] `pnpm contracts:check`, `pnpm lint`, `pnpm test`, `pnpm build`가 통과하고 전·후 스크린샷을 붙인다(D-075)

## 토론으로 정한 것

- 이슈 본문에서 정정한 곳: "함께 반영할 이슈"의 #489 번호, L3 줄 하한 없음, 운영 값 7개와 화면에서 바꾸지 않는 값(윈도우 길이·스캔 주기), 마스터 키 없음 안내 추가, 시안 필요 여부는 "필요 없음(기존 토큰 재사용)", "연결 확인 버튼을 둘지"는 "두지 않음(후속)", URL 입력 규칙은 #447의 LLM 키 규칙을 따른다.
- 계약: 백엔드가 API 모델·권한·라우트 골격·생성 타입을 선행 커밋(dcda5fb)으로 먼저 확정하고 화면은 그 모양으로 MSW 목·샘플·테스트를 만들어 병렬로 진행한다. 계약 선행 커밋이 나왔으므로 본 연결 개발을 시작해도 된다(별도 worktree, dcda5fb 기준).
- 시안 없이 기존 컴포넌트·토큰만으로 만들고 사람이 PR의 전·후 스크린샷을 보고 다듬는다. `.pen` 반영은 후속이다.
- 연결 확인 버튼은 넣지 않는다. 형식 오류만 즉시 안내하고 도달 여부는 실패 상태 표시로 대신한다.
- 관리 메뉴에 `/notify`를 `notify.read` 기준으로 더하고, 권한이 없으면 흐리게·직접 진입은 403·API 미호출, `notify.read`만 있으면 읽기 전용이다.
- 새 결정 번호와 공통 계약 변경은 없다.

## 바뀐 점

- 2026-12-16 · 팀장 확정: 웹훅 삭제 시 대기·failed·요약 행은 ON DELETE CASCADE로 함께 삭제되며 전체 실패 건수에서도 제외된다. `failures.by_webhook`은 현재 웹훅 목록과 짝지어 표시한다. 삭제된 ID 표시 분기·테스트·완료 기준을 이 기준으로 대체한다. 응답 계약 모양은 그대로다.
- 2026-12-16 · 소유자 명시 승인(#490 한정): CUA 연결 불가로 로컬 MSW 목 화면(127.0.0.1)의 탐색·수동 검토용 PNG 캡처에만 기존 설치 Playwright 사용을 허용한다. 비교·회귀 도구·의존성 추가 및 Playwright 설정/패키지 커밋은 하지 않는다. 새 화면이므로 변경 전 PNG는 필요 없으며 변경 후 각 영역·권한·오류 상태를 캡처한다. 실제 API 화면은 이 예외 범위 밖이다.
- 2026-12-17 · 팀장 승인: SettingsForm의 notify_url_not_allowed 안내를 화면 주소 문맥으로 수정한다. Slack 웹훅 폼 안내·백엔드·공통 계약은 그대로 두며 회귀 테스트로 구분을 확인한다.
