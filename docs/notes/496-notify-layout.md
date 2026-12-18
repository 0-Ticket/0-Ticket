---
issue: 496
date: 2026-12-18
owner: Pandyo
plan: 496-notify-layout.md
supersedes: []
---

# 알림 설정 화면의 legend 겹침·좁은 폭·한 열 운영 값을 고쳤다

## 한 일

- 이벤트 카드의 카드 모양(`.card`)을 fieldset을 감싸는 `div.notify-card.notify-rule`로 옮겼다. fieldset은 테두리·padding·`min-inline-size`를 초기화했고, legend는 float로 일반 흐름에 두어 테두리에 걸리지 않는다. `fieldset disabled`와 group 역할·이름은 그대로다.
- "이벤트별 알림"은 `.notify-rules` grid(`minmax(320px, 1fr)`, gap 16px)이고 제목은 전체 열을 차지한다. 카드 안은 gap 12px, 저장 버튼은 `margin-top: auto`로 바닥에 맞춘다.
- 운영 값·실패 상태 카드는 `policy-card`를 떼고 `notify-card`를 써서 전체 폭이다. 운영 값 7개는 `.notify-limits` grid(최소 200px, 최대 3열, gap 16px)이고 힌트는 4px·12px·muted다.
- 768px 이하에서 두 grid는 한 열이다. 새 규칙은 모두 `style.css` 끝 `/* Notify settings (#496) */` 아래 `.notify-*` 선택자에 있고 기존 규칙은 고치지 않았다.

## 계획과 달라진 점

- 운영 값 grid를 최대 3열로 제한했다(소유자 결정, 계획 "바뀐 점"). 필드는 7개다.
- 화면 래퍼에 `notify-page` 클래스를 더했다. 공유 `.llm-page .card`(정렬 `flex-start`, gap 14px)를 고치지 않고 같은 구체성으로 뒤에서 덮기 위해서다.
- 카드 안 `select`는 폭 100%·오른쪽 padding 40px에 더해, 테두리 없이 보이던 모양을 `.user-panel select`와 같은 테두리·화살표 아이콘으로 맞췄다. 공유 규칙을 고치지 않으려고 값을 `.notify-card select`에 복사했다.
- legend는 계획대로 `margin-bottom: 12px`이고 fieldset gap 12px이 더해져 legend 아래는 24px이다.

## 다음 사람이 알아야 할 것

- 레이아웃은 jsdom에서 확인할 수 없어(`css: false`) 새 테스트를 쓰지 않았다. 기존 `notify.test.tsx`(group 역할·disabled 확인)를 고치지 않고 통과시켰고, 화면 확인은 아래 수동 측정과 스크린샷으로 했다.
- 390px 폭은 `--window-size`로 찍으면 Chrome 최소 창 폭 때문에 가로 넘침이 있는 것처럼 보인다. 기기 폭 에뮬레이션(CDP `Emulation.setDeviceMetricsOverride`)으로 재야 한다.
- 변경 전 화면을 다른 worktree에서 띄울 때 `node_modules`를 심볼릭 링크로 두면 Vite 허용 경로 밖이라 글꼴이 안 불러와져 글자 폭이 달라진다. 그 worktree에서 따로 설치해야 한다.
- 웹훅 표는 기존 `.llm-table`(`min-width: 760px`, `overflow-x: auto`)이라 좁은 폭에서 표 안에서만 가로로 움직인다. 범위 밖이라 그대로 두었다.
- 스크린샷은 커밋하지 않았다. 작업 worktree의 `.local/496-screenshots/before|after/`에 있고 MSW와 같은 손 샘플(`tests/fixtures/frontend/*.json`)을 내려주는 임시 목 서버로 찍었다(저장소 밖, 커밋 안 함).

## 확인 방법

- 개발 서버 + 목 API에서 `/notify`를 1440·1024·768·600·390px로 측정: 문서 `scrollWidth`가 창 폭과 같고, 카드 밖으로 나간 요소 0개, 넘친 글자 0개, legend는 카드 안 위쪽(25px, 390px에선 19px), 제목과 첫 카드 사이 16px, 이벤트 grid 3·2·1·1·1열, 운영 값 grid 3·3·1·1·1열.
- 서버 거부(422, 칸 오류 8개) 상태와 읽기 전용(`notify.read`만, fieldset 4개 disabled·배너) 상태를 1440·1024·390px에서 확인: 가로 넘침 없음.
- `/llm`과 `/policy`의 전후 스크린샷 6쌍(3폭)이 바이트 단위로 같다.
- `frontend/`: `pnpm contracts:check`(52개 일치), `pnpm lint`(기존 flow-chart.tsx 경고 1개), `pnpm test`(21개 파일, 314개 통과), `pnpm build` 통과.
