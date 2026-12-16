---
issue: 490
date: 2026-12-17
owner: Pandyo
plan: 490-notify-settings-screen.md
supersedes: []
---

# 화면 주소 저장 오류를 해당 입력 문맥으로 안내한다

## 한 일

알림 설정의 화면 주소 저장이 `notify_url_not_allowed`로 거부되면 "화면 주소를 확인해 주세요. http 또는 https 주소를 입력해 주세요."를 표시한다.
SettingsForm에서만 이 코드를 구분해 공통 웹훅 안내를 유지했다. 입력값은 실패 뒤에도 남아 있다.
손으로 만든 작은 오류 응답 샘플과 MSW 회귀 테스트를 먼저 작성하고 실패를 확인한 뒤 수정했다.
이전 구현·기록은 `490-notify-settings-screen.md`, 기존 준비 보고서는 `.local/490-integration-readiness-2026-12-17.md`에 있다.

## 계획과 달라진 점

팀장이 승인한 오류 문구 수정만 수행했다(계획 "바뀐 점"). 시안 없이 기존 상태 표시를 사용하고 새 시각 값·컴포넌트·레이아웃 변경은 없다.

## 다음 사람이 알아야 할 것

- 기존 c22b3b1·2e0528c와 보고서·MSW PNG 11개는 보존했다. 새 PNG 캡처는 하지 않았다.
- 실제 API 연결·백엔드/공통 계약 변경·GitHub 쓰기를 하지 않았다. 실제 API 확인과 최종 검토는 여전히 별도 후속 작업이다.
- 기존 공통 `notify_url_not_allowed` 안내는 Slack 웹훅에 그대로 사용한다. 변경한 분기는 SettingsForm에만 있다.

## 확인 방법

- `tests/fixtures/frontend/notify-settings-url-error.json`을 사용하는 MSW 테스트: 수정 전 새 테스트 실패, 수정 후 알림 테스트 22개 통과. 화면 주소 안내와 입력 유지, Slack 문구 미표시를 확인했다.
- 기존 웹훅 URL 거부 테스트도 함께 통과해 "Slack 수신 웹훅 주소를 입력해 주세요."가 유지됨을 확인했다.
- `uv run ruff format --check .`(698 files), `uv run ruff check .`, `uv run pytest`(4167 passed, 1135 deselected) 통과.
- 개인 설정 없는 새 클론 `.local/490-url-check`에 변경을 적용해 `pnpm contracts:check`(52개 일치), `pnpm lint`, `pnpm build` 통과. 기존 flow-chart Fast Refresh 경고 1건·번들 크기 경고는 유지된다.
- 첫 새 클론 전체 화면 검사(maxWorkers=2)는 기존 App.test.tsx의 Case 대기 탭 1건이 요소를 찾지 못해 실패(313 passed). 수정 파일과 무관한 파일이며 이전에도 전체 화면 검사의 불안정이 기록돼 있다. App.test.tsx만 maxWorkers=1로 재실행해 26개 모두 통과했다. 테스트/timeout/린트 규칙은 바꾸지 않았다.
- 같은 새 클론에서 전체 화면 검사를 maxWorkers=2로 단독 재실행해 21개 파일, 314개 테스트가 모두 통과했다.
