---
issue: 496
date: 2026-12-18
owner: Pandyo
supersedes: []
---

# 알림 설정 화면 레이아웃과 반응형 겹침 수정

## 목표

알림 설정 화면(`/notify`)에서 이벤트 카드 제목 겹침, 좁은 고정 폭, 한 열로 길게 늘어선 운영 값을 고친다. 마크업과 CSS만 바꾸며 기능·API 호출·상태 관리는 그대로 둔다. `/llm`과 Ticket 정책 화면은 바뀌지 않는다.

## 방법

### 원인 (최신 main 37b99f5)

- 이벤트 카드는 `fieldset.card.policy-card` + `legend`다(`frontend/src/notify/forms.tsx` `RuleForm`). `.card`의 테두리가 fieldset 자신에 붙어 legend가 상단 테두리에 걸린다. `.policy-card fieldset` 초기화는 안쪽 fieldset에만 적용되고 카드 자체에는 적용되지 않는다.
- 약 640px 폭의 원인은 `.policy-card { max-width: 688px }`(`frontend/src/style.css` 1930행)다. 이벤트 카드, "화면 주소와 운영 값", "실패 상태" 카드가 모두 이 클래스를 쓴다. Ticket 정책 화면(`frontend/src/policy-page.tsx`)도 같은 클래스를 쓰므로 `.policy-card`는 고치지 않는다.
- "이벤트별 알림" `section`은 클래스가 없어 카드가 세로로 쌓이고 제목과 첫 카드 사이 간격이 없다(`frontend/src/notify/page.tsx` 141행).
- 운영 값은 `.field` 7개가 한 열이다. `.field small` 힌트 아래 간격이 없어 다음 라벨과 붙는다.

### 고칠 방법

1. 알림 화면의 `policy-card`를 알림 전용 클래스로 바꾼다(접두어 `notify-`). 공유 `.card`는 테두리·배경 때문에 그대로 쓰고, `.llm-page`·`.card`·`.policy-card`·`.field`의 공유 규칙은 고치지 않는다. 새 규칙은 모두 `.notify-*` 선택자 아래에 둔다.
2. 이벤트 카드는 `fieldset` + `legend`를 유지하되 카드 모양(`.card`)은 fieldset을 감싸는 `div`로 옮긴다. fieldset은 `min-inline-size: 0; border: 0; padding: 0; margin: 0`으로 초기화해 테두리가 없으므로 legend가 걸릴 곳이 없다. legend는 `float: left; width: 100%; padding: 0; margin: 0 0 12px`로 일반 흐름에 둔다. `section`+`h4`로 바꾸지 않는 이유는 아래 "토론으로 정한 것"에 적었다.
3. "이벤트별 알림" 제목 아래 간격은 12px 이상, 카드 3개는 `display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 16px`다. 카드 안은 `display: flex; flex-direction: column; gap: 12px`이고 순서는 체크박스 → 심각도 → 웹훅 → 버튼이다(현재 순서와 같다). 버튼은 `margin-top: auto`, 체크박스 라벨은 `display: inline-flex; gap: 8px`다. 카드 안 `select`는 `width: 100%`이고 화살표와 글자가 겹치지 않도록 오른쪽 padding을 둔다.
4. "화면 주소와 운영 값" 카드는 전체 폭이다. 화면 주소 칸은 한 줄 전체 폭이고, 숫자 필드 6개는 `display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px`로 감싼다(넓은 폭에서 2~3열). 각 필드는 라벨 → 입력 → 힌트 순서이고 힌트는 `margin-top: 4px; font-size: 12px; color: var(--muted)`다. 저장 버튼은 하단 왼쪽 정렬(`align-self: flex-start`)이다.
5. "실패 상태" 카드도 전체 폭이고 같은 간격 규칙을 쓴다.
6. `@media (max-width: 768px)`에서 두 grid는 `grid-template-columns: minmax(0, 1fr)`로 한 열이 된다. 모든 칸은 `min-width: 0`이라 가로 스크롤이 생기지 않는다.

### 확인

- `frontend/`에서 `pnpm build`(타입 검사 포함), `pnpm lint`, `pnpm test`를 실행한다. 기존 `frontend/src/notify.test.tsx`는 고치지 않고 통과해야 한다. 이 테스트는 이벤트 카드를 `getByRole("group", { name: "L3 위협 확인" })`로 찾는다.
- 개발 서버(`pnpm dev`, MSW 목)에서 `/notify`를 1440px·1024px·390px 폭으로 열어 겹침·가로 스크롤·텍스트 잘림이 없는지 본다. 운영 값 저장 실패로 칸 오류가 보이는 상태와 읽기 전용(`notify.read`만) 상태도 함께 본다.
- `/llm`과 Ticket 정책 화면을 같은 폭으로 열어 바뀌지 않았는지 본다.
- 전후 스크린샷을 PR에 붙인다.

## 바꿀 곳

- `frontend/src/notify/forms.tsx`: `RuleForm`의 fieldset을 카드 `div`로 감싸고 fieldset에서 `card policy-card`를 뗀다. `SettingsForm`의 `policy-card`를 알림 전용 클래스로 바꾼다. 운영 값 숫자 필드 6개를 grid 묶음으로 감싸고 저장 버튼 자리 클래스를 더한다.
- `frontend/src/notify/page.tsx`: "이벤트별 알림" `section`에 grid 클래스를 더한다. "실패 상태" 카드의 `policy-card`를 알림 전용 클래스로 바꾼다.
- `frontend/src/style.css`: `/* Notify settings (#496) */` 아래에 `.notify-*` 규칙과 768px 미디어 쿼리를 더한다. 기존 규칙은 고치지 않는다.

## 다른 코드와 맞물리는 곳

없음. API·생성 타입·권한·테스트 선택자(fieldset의 group 역할과 legend 이름)를 바꾸지 않는다. 공유 CSS 클래스는 읽기만 하고 고치지 않는다. `docs/decisions.md`는 바꾸지 않는다. 새 결정 번호도 없다.

## 범위 밖

- 기능·API 호출·상태 관리·문구 변경
- 공유 `.llm-page`·`.card`·`.policy-card`·`.field` 규칙 변경
- `/llm`·Ticket 정책 화면의 레이아웃 개선
- Slack 웹훅 목록 표와 웹훅 추가·수정 창
- `design/0-Ticket.pen` 시안 반영과 새 디자인 토큰

## 완료 기준

- [ ] 이벤트 카드의 legend가 상단 테두리와 겹치지 않는다. 카드 테두리는 감싸는 `div`에 있고 fieldset의 `min-inline-size`·테두리·padding은 초기화했다. "이벤트별 알림" 제목 아래 간격이 12px 이상이다.
- [ ] 이벤트 카드 3개가 `repeat(auto-fit, minmax(320px, 1fr))`, `gap: 16px`로 놓이고 Slack 웹훅 카드와 같은 전체 폭을 쓴다. 카드 안은 체크박스 → 심각도 → 웹훅 → 버튼 순서이다. 내부 간격 12px, 버튼 `margin-top: auto`, 체크박스와 라벨 간격 8px이다. `select`는 폭 100%이고 화살표와 글자가 겹치지 않는다.
- [ ] 운영 값 카드는 전체 폭이다. 화면 주소는 한 줄 전체 폭이고 숫자 필드 6개는 `repeat(auto-fit, minmax(200px, 1fr))`로 2~3열이다. 필드 간격은 16px 이상이고 힌트는 `margin-top: 4px`, 12px, muted 색상이다. 저장 버튼은 하단 왼쪽이다. 실패 상태 카드도 같은 폭과 간격이다.
- [ ] 768px 이하에서 모두 한 열이고 가로 스크롤이 없다.
- [ ] `/notify`를 1440px·1024px·390px에서 확인해 겹침·가로 스크롤·텍스트 잘림이 없다. `/llm`과 Ticket 정책 화면은 바뀌지 않았다.
- [ ] `pnpm build`·`pnpm lint`·`pnpm test`가 통과하고 `notify.test.tsx`는 고치지 않았다. 전후 스크린샷을 준비했다.
- [ ] 최신 main 기준 작은 커밋 하나다.

## 토론으로 정한 것

- 방향·수치·세 폭·회귀 범위·커밋 단위는 소유자가 이슈에 직접 확정했다. 다시 묻지 않았다.
- 이벤트 카드는 이슈가 허용한 두 안 중 `fieldset` + `legend`(float) 안을 고른다. `section`+`h4`로 바꾸면 `fieldset disabled`가 하던 권한 없음·저장 중 입력 잠금이 사라진다. 또 기존 테스트가 쓰는 group 역할과 이름도 사라진다. 그러면 마크업·CSS만 바꾸고 기능은 유지한다는 조건을 지키려고 코드를 더 고쳐야 한다.
- 이슈는 공유 `.llm-page`·`.card`만 적었다. 실제 640px 폭의 원인은 Ticket 정책 화면과 같이 쓰는 `.policy-card`의 `max-width: 688px`이다. 그래서 `.policy-card`도 고치지 않고 알림 화면에서 떼어 낸다. 이슈의 "알림 화면 전용 클래스" 방향 안에서 정했다.
- 저장 버튼은 이슈가 허용한 왼쪽·오른쪽 중 왼쪽으로 정했다. 현재 버튼 위치와 같아 변화가 작다.

## 바뀐 점

- 2026-12-18: 운영 값 grid가 계획 수치(`minmax(200px, 1fr)`)대로면 1440px에서 5열이 되어 "2~3열"과 맞지 않았다. 소유자가 최대 3열 제한(최소 200px·gap 16px 유지)을 골랐다. 운영 값 필드는 6개가 아니라 7개(전송 간격 포함)이며 7개 모두 grid에 넣는다.
