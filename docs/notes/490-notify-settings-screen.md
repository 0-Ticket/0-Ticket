---
issue: 490
date: 2026-12-16
owner: Pandyo
plan: 490-notify-settings-screen.md
supersedes: []
---

# 알림 설정 화면에서 웹훅·이벤트·운영 값을 관리한다

## 한 일

- `/notify` 관리 메뉴와 notify.read 직접 진입 검사를 추가했다. 권한이 없으면 흐린 메뉴·403 화면이고 알림 API를 부르지 않는다. notify.read만 있으면 읽기 전용 배너와 비활성 변경 칸을 보인다.
- 웹훅 추가·이름 변경·URL 교체·삭제, 이벤트 3종 설정, 화면 주소·운영 값 7개와 실패 상태를 표시한다. L3에는 심각도 하한 칸·전송 필드가 없다.
- 웹훅 URL은 password 입력 ref에서 요청 시 읽으며 state·query/mutation 캐시에 넣지 않는다. 성공·취소·Esc·이동·pagehide 때 비우고 실패 때 유지한다. 오류 본문 원문은 표시하지 않는다.
- 운영 값의 기본·하한·상한은 API에서 읽고 범위·재시도 순서를 저장 전에 검사한다. 만료는 분으로 보여 주고 초로 전송한다. 서버 fields는 해당 입력 칸에 표시한다.
- 실패 현황은 현재 웹훅과 짝지어 표시하고, 목록 불일치는 삭제를 단정하지 않는 방어 문구로 표시한다. 모든 값은 텍스트로만 보인다.

## 계획과 달라진 점

- ApiError는 기존 detail·fields로 충분하여 client.ts를 바꾸지 않았다. 오류의 fields·kinds는 알려진 이름만 화면에 연결한다.
- 팀장 확정 보정: 웹훅 삭제 시 failed·대기·요약 행도 CASCADE로 삭제된다. 삭제된 ID 표시 대신 현재 웹훅과 실패 항목의 대응을 테스트한다(계획 바뀐 점).
- 시안 없이 기존 컴포넌트·클래스·토큰만 사용하고 연결 확인 버튼은 넣지 않았다(확정 범위).
- CUA는 browser access host unavailable로 사용할 수 없었다. 소유자가 #490 로컬 MSW 화면의 수동 검토용 PNG에 한해 기존 설치 Playwright를 허용했다. 의존성·비교/회귀 도구·저장소 설정을 추가하지 않았다. 새 화면이라 변경 전 PNG는 면제됐다(계획 바뀐 점).

## 다음 사람이 알아야 할 것

- **실제 API 확인 미완료.** 기준 dcda5fb는 라우트 본문이 501이다. 코디네이터가 백엔드 본문 커밋·0314 마이그레이션·검토 이후 격리 DB/API 정보를 받기로 했다. 이 worktree에서는 기존 DB·공유 체크아웃에 접근하지 않았다.
- generated 타입·백엔드·decisions 파일은 수정하지 않았다. 계획 0115a14는 이 브랜치에서 2e0528c로 cherry-pick했다. 기존 브랜치는 보존했다.
- 설정 조회는 자동 갱신 없이 저장·삭제 뒤 다시 읽는다. 저장 실패 때 입력은 유지한다. URL 변경을 선택하지 않은 이름 변경은 url 필드를 보내지 않는다.
- 초기 전체 화면 검사는 Python 검사와 동시에 돌린 maxWorkers=2에서 기존 App·auth·incident-graph 5개가 시간 초과로 실패했다. 해당 3개 파일을 maxWorkers=1로 돌렸을 때 App/auth는 통과했고 graph의 다른 2개가 시간 초과했다. Python 종료 후 개인 설정 없는 새 클론에서 전체 313개가 통과했다. 기존 테스트·제한 시간·린트 규칙은 바꾸지 않았다.
- PNG는 커밋하지 않고 작업 worktree의 `.local/490-screenshots/`에 보관했다. MSW 샘플뿐이며 실제 API 확인 증거가 아니다. 캡처용 임시 앱·서비스 워커는 제거했다.
- 최종 검토 및 수정 요청은 코디네이터가 진행한다. worktree는 별도 정리 지시까지 유지한다.

## 확인 방법

- 손으로 만든 `tests/fixtures/frontend/notify.json`과 MSW 기반 `frontend/src/notify.test.tsx`를 먼저 작성했다. 구현 전 테스트 14개 실패 확인 후 구현했고 최종 알림 테스트 21개를 포함한 화면 전체 313개가 통과했다.
- 테스트: 권한/직접 403/API 미호출, 읽기 전용, 빈 목록, URL hint 없음, 마스터 키 없음, CRUD 요청 모양, L3 하한 생략, 운영 값 전체 교체·초 환산·범위·재시도 순서, 서버 fields, 삭제 409 kinds, 이름 중복·URL·웹훅 필요 오류, 실패 현황 대응·텍스트 표시, 일반 조회 오류/재시도.
- 비밀 처리: 가짜 URL만 사용했다. typing·저장 실패·저장 성공 시 React props/state와 query/mutation 캐시, 주소·로컬 저장소·콘솔·오류 표시·DOM 직렬화에 남지 않는지 확인했다. 취소·Esc·pagehide·페이지 이동 시 입력 비움을 확인했다.
- `uv run ruff format --check .`: 698개 파일 통과. `uv run ruff check .`: 통과. `uv run pytest`: 4167 passed, 1135 deselected. 테스트 종료 시 기존 FakeSshServer pending task 문구가 있었지만 종료 코드는 0이었다.
- 개인 설정 없는 새 클론 `.local/490-clean-check`에 변경을 적용하고 `pnpm install --frozen-lockfile` 후 `pnpm contracts:check`, `pnpm lint`, `pnpm test --maxWorkers=2`, `pnpm build` 실행. 계약 생성 파일 52개 일치, 테스트 313개 통과. lint는 기존 flow-chart.tsx fast-refresh 경고 1개, build는 기존 번들 크기 경고가 있다.
- 수동 검토용 PNG: `admin.png`(전체), `webhooks.png`, `events.png`, `settings.png`, `failures.png`, `webhook-form.png`, `empty.png`, `denied.png`, `readonly.png`, `missing.png`, `error.png`. 모두 `.local/490-screenshots/` 아래다.
