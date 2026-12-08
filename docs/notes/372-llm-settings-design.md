---
issue: 372
date: 2026-12-08
owner: Pandyo
plan: 372-llm-settings-design.md
supersedes: []
---

# LLM 설정 화면이 바뀐 시안의 모양이 됐다

## 한 일

Rail이 INPUT → 워커 → OUTPUT 구조가 됐다. 작업이 있는 워커만 그리고, 작업이 2개 이상이면 묶는다.
배너는 미설정 수와 키 확인 필요 수를 나눠 보이고, 등록 창은 754px에 본문만 스크롤된다.
목록은 "첫 작업 외 N개"로 보인다. API는 바꾸지 않았다.

## 계획과 달라진 점

- 연결된 작업 칸은 마우스를 올리면 전체 작업 이름이 보인다(`title`).
- 작업 이름과 카드 제목이 같으면(이벤트 정규화) 작업 이름 줄을 생략한다.
- 공용 `components/line-icon.tsx`에 `arrow-right`를 더했다(추가만).
- 계획은 디자인 파일 비교를 첫 단계로 뒀지만, 비교할 문서가 열리지 않아 화면을 먼저 만들었다.

## 다음 사람이 알아야 할 것

- **`design/0-Ticket.pen`은 아직 반영하지 않았다.** pencil은 경로를 줘도 열린 문서를 읽어서 `main` 파일과 비교하지 못했다.
- Rail의 화살표는 `edges`를 숨긴 워커를 건너뛰어 잇는다(`rail.tsx` `bridged`). 선 라벨("사람 승인")은 그리지 않는다.
- 분석 줄 카드 폭 규칙은 목록의 `aria-label="분석 파이프라인"`을 CSS가 고른다. 이름을 바꾸면 같이 고친다.

## 확인 방법

- `frontend/`의 `pnpm contracts:check`·`lint`·`test`·`build`
- 새 확인: `frontend/src/llm.test.tsx`(숨긴 워커를 건너뛴 화살표, 묶음, 세 상태, 배너)
- 확인용 DB와 가짜 모델로 헤드리스 Chrome에서 봤다. 높이 700px에서 저장 버튼 아래 끝 659px, 본문만 스크롤
