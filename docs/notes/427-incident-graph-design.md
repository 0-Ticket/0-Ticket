---
issue: 427
date: 2026-12-04
owner: Pandyo
plan: 427-incident-graph-design.md
supersedes: []
---

# Incident 관계 그래프가 시안 모양(원형 아이콘 노드, 계층 배치, 곡선)이 된다

## 한 일

- 노드는 종류별 색·아이콘의 원(44px)과 두 줄 라벨(이름 / 보조 정보)이고 Incident는 보라 마름모다(D-092). 범례는 지금 그래프에 있는 종류만 같은 색으로 보인다.
- Ticket 보기는 Incident → Ticket → (펼친) Alert → 엔티티 층으로 놓이고, 층마다 한 줄 최대 7개로 감긴다(`graph-layout.ts`의 `tiers`). Entity 보기는 계획대로 힘 기반 배치를 유지한다.
- 선은 곡선(SVG `path`, 2차 곡선)이다. Incident–Ticket 선에만 "Incident 소속" 라벨이 있고, 같은 Alert의 `src`→`dst` 화살표가 Ticket 보기에도 그려진다.
- 탭 아래 전체 폭 캔버스(높이 680)에 왼쪽 위 안내, 왼쪽 아래 세로 버튼(확대·축소·화면에 맞추기)과 범례, 선택했을 때만 뜨는 오른쪽 패널(폭 240, X로 선택 해제)이 있다. 툴바는 Ticket·Alert 개수(Ticket 보기만), 개수 붙은 종류 필터, 검색, 보기 전환, 초기화, 전체화면이다.
- 화면 맞춤은 실제 캔버스 크기를 재고, 최소 배율 0.8이며, 더 크면 그래프 위쪽을 캔버스 위에 맞춘다.
- "분류 근거(고급)"는 개요 탭 맨 아래로 옮겼다.

## 계획과 달라진 점

- 계획 파일 "바뀐 점"에 하나를 적었다(2026-12-04, 사용자가 정함). 처음에는 첫 화면 뒤 모든 노드가 고정돼서, Ticket을 펼치면 Alert가 Ticket과 엔티티 사이가 아니라 첫 엔티티 줄 오른쪽에 놓였다. 이제 Ticket 보기에서 펼치거나 접으면 사람이 끈 노드만 두고 나머지를 층 순서대로 다시 놓는다. 위치 기억(`GraphMemory`)에 보기별 `dragged`(끈 노드 키)를 더했고, "초기화"는 그 보기의 위치와 `dragged`를 함께 비운다.
- 엔티티 부제·역할은 `buildGraph`가 노드에 `sub`·`roles`로 붙인다. 역할은 그 엔티티가 응답의 Ticket·Alert 어디에서든 가진 것을 모은다. 그래서 Ticket 보기와 Entity 보기의 부제가 같다.
- 엔티티 패널 수치 이름을 "연결 Alert"에서 시안대로 "관련 Alert"로 바꿨다(`facts`).
- 상세 패널의 판정은 지금처럼 원래 값(`malicious` 등) 칩이다. Ticket 부제도 같은 값을 쓴다(`Alert N개 접힘 · malicious`, 판정이 없으면 `판정 전`).
- 보기 전환 버튼 이름이 "Ticket"·"Entity"에서 시안대로 "Ticket 보기"·"Entity 보기"가 됐다. 종류 칩의 이름에는 개수가 붙는다(`ip 18`). 테스트를 이 이름으로 고쳤다.
- 종류 표시 이름(`typeName`)과 종류별 색·아이콘은 `Map`이다. 엔티티 종류는 응답에서 오므로 일반 객체 키로 쓰지 않는다(D-079).
- `ClassificationBasis`의 루트가 `<section className="incident-graph">`였는데 그래프 캔버스 스타일과 겹쳐서 `card incident-basis`로 바꿨다. 소제목 스타일도 `.incident-basis h4`로 옮겼다.
- 아이콘은 `components/line-icon.tsx`의 기존 표에 더했다(종류 10개와 확대·축소·화면 맞춤·초기화·전체화면·검색). 새 의존성은 없다.

## 다음 사람이 알아야 할 것

- **브라우저로 확인하지 못했다.** jsdom에는 레이아웃이 없어 좌표·간격·곡선 모양·0.8 배율에서 라벨이 읽히는지는 보지 못했다. 시안과 나란히 비교한 전·후 스크린샷과 104개 샘플(`?sample=graph`) 확인은 사람이 한다(D-075).
- 측정이 안 되면(jsdom, 크기 0) 화면 맞춤은 시안 크기 1172×680을 쓴다. 처음 그릴 때는 이 크기로 맞추고, 마운트 직후 실제 크기를 재면 한 번 다시 맞춘다. 그 뒤 크기가 바뀌면(전체화면 등) 크기만 기억하고 화면은 그대로 두며, "화면에 맞추기"를 누르면 새 크기로 맞춘다.
- `tiers`는 이미 놓인 노드를 움직이지 않는다. 새 노드는 자기 층의 슬롯에 놓이고, 보이는 노드가 그 자리에 있으면 오른쪽 빈 자리로 간다. 자동 갱신으로 새 Ticket이 오면 이 규칙으로 놓인다(D-083). Ticket 펼침·접기는 예외로, 끈 노드만 두고 다시 놓는다(위 "계획과 달라진 점"). 끈 노드가 다시 놓인 노드의 슬롯에 있으면 그 노드가 오른쪽으로 비켜 간다.
- 필터·검색으로 숨었다가 다시 나타나는 노드는 기억된 자리로 돌아온다. 펼침과 달리 다시 놓지 않는다.
- 툴바는 줄을 바꿀 수 있다(`flex-wrap`). 종류 칩이 7개면 툴바 내용이 약 1,100px이라 1,172px보다 좁은 창에서는 두 줄이 된다. 시안 폭에서는 한 줄이다.
- 엔티티는 처음 나온 Ticket 자리에 한 번만 놓인다. 여러 Ticket에 걸친 엔티티의 다른 소속선은 위쪽 줄로 길게 올라간다.
- 전체화면 버튼은 `document.fullscreenEnabled`가 참일 때만 보인다. 그래프 `section` 전체(툴바 포함)가 전체화면이 된다. Esc는 브라우저가 먼저 받아 전체화면을 끝내고, 그 뒤 Esc가 선택 해제다.
- "초기화"는 그 보기의 기억 위치만 비운다. 다른 보기의 위치와 필터·검색·펼침은 그대로다.
- 시안과 다른 곳(PR에 적을 것): 빨강 Ticket·URL 노드 대신 종류별 한 색(D-092). 역할에 따라 바뀌는 URL 아이콘 대신 하나. 판정 글자색 초록 없음. "위험 경로" 범례·선 라벨("HTTP 요청" 등)·경로 단계 번호·역할 서사·설명 문장·자산 종류 칩·하단 경로 요약 없음. 세 번째 세로 버튼은 "이동 모드" 대신 "화면에 맞추기". 범례에 선 설명 두 줄(소속선, 화살표는 공격 순서가 아님)이 더 있음. 선택이 없으면 패널이 없음. 선은 시안의 S자 대신 한쪽으로 휜 2차 곡선.
- 로컬 `config/local.toml`의 `[tools.allowed]`가 옛 단계 키(`l1` 등)라서 `uv run pytest` 5건(`test_agent_task_tools.py` 2건, `test_tools_get_raw.py`, `test_tools_siem.py`, `test_tools_ssh.py`)이 이 컴퓨터에서 실패한다. 이 브랜치는 Python을 바꾸지 않았고, `local.toml`이 없는 깨끗한 작업 트리에서는 그 5건이 들어 있는 4개 파일 276건이 모두 통과했다. CI는 `local.toml`이 없어 영향이 없다.
- `pnpm lint`의 경고 1건(`flow-chart.tsx`)은 이 이슈 전부터 있다. `vitest run`은 기록 379·380·384처럼 `--maxWorkers=2 --testTimeout=30000`으로 돌렸다.

## 확인 방법

- `pnpm contracts:check`(37개 일치), `pnpm lint`(경고 1건은 기존), `pnpm build`: 통과. `pnpm exec vitest run --maxWorkers=2 --testTimeout=30000`: 254건 통과.
- `uv run ruff format --check .`, `uv run ruff check .`: 통과. `uv run pytest`: 이 컴퓨터에서 3,083건 통과, 5건 실패(위 `local.toml` 때문). 깨끗한 작업 트리에서 그 4개 파일 276건 통과.
- 주요 테스트: `incident/graph-model.test.ts`(역할 고정 순서·역할 없음, Ticket 부제의 접힘·펼침·판정 전·Alert 0개, Ticket 보기 화살표와 필터, 개수), `incident/graph-layout.test.ts`(층 순서, 7개 줄 바꿈, 고정 유지, 막힌 슬롯 피하기, 0.8·위쪽 정렬, 받은 크기 사용), `incident-graph.test.tsx`(곡선·"Incident 소속" 라벨만, 노드 모양과 범례 색 일치, 개수가 버튼 아님·Entity 보기에서 숨김, 선택할 때만 패널·X로 해제, 초기화, 전체화면, 처음 그린 뒤 펼쳐도 Alert가 Ticket과 엔티티 사이에 놓임, 끈 노드는 펼쳐도 그 자리), `incident-page.test.tsx`·`App.test.tsx`(분류 근거가 개요 탭 맨 아래, 그래프 탭에는 없음).
- 샘플: `tests/fixtures/frontend/incident_graph_roles.json`(Ticket 2개, Alert 3개, `src`와 `dst`를 함께 갖는 IP 1개, `actor`와 `target`을 함께 갖는 도메인 1개, 역할 없는 host 1개).
- 손으로 확인한 것은 아직 없다. 사람이 볼 스크린샷: 시안과 나란히 둔 Ticket 보기, 104개 샘플(0.8 배율), 104개 샘플에서 "샘플 Ticket 묶음"을 펼친 화면, 1,400px보다 좁은 창의 툴바, Ticket·Alert 개수가 버튼처럼 보이지 않는지.
