---
issue: 447
date: 2026-12-07
owner: Pandyo
plan: 447-llm-settings-page.md
supersedes: []
---

# admin이 화면에서 LLM을 등록해 작업에 연결한다

## 한 일

admin에게만 "LLM 설정"(`/llm`)이 보이고, 여기서 LLM을 등록·수정·삭제해 작업 7개에 연결한다.
미설정 배너, 작업 상태, 읽기 전용 파이프 순서도가 `/api/llm/status`의 `ready`·`workers`·`edges`로 그려진다.
화면 코드는 `frontend/src/llm/`, 디자인은 `LLM 설정`·`LLM 설정 - 등록 창` 두 화면과 사이드바 메뉴다.

## 계획과 달라진 점

- 연결이 없는 LLM의 삭제에도 확인 창을 한 번 띄운다. 저장한 키가 함께 지워지기 때문이다.
- 작업·워커의 한국어 이름은 화면(`llm/labels.ts`)이 갖는다. 목록과 순서는 API 값이고, 모르는 키는 그대로 보인다.

## 다음 사람이 알아야 할 것

- 새 LLM 워커는 `llm_store.WORKERS`와 `EDGES` 둘 다에 넣는다.
- 키 입력 칸은 값을 state에 두지 않고, ref 콜백의 정리 함수가 칸이 사라질 때 비운다. 이 콜백은 `useCallback`으로 고정해야 한다. 렌더마다 새로 만들면 입력 중에 지워진다.
- 키가 TanStack 캐시에 남지 않는 것은 구조로 지킨다(`useMutation`을 쓰지 않고 보낼 때 ref에서 읽는다). 따로 확인하는 테스트는 없다.
- 순서도는 7열이 카드에 겨우 들어간다. 워커가 한 단계 늘면 가로 스크롤이 생긴다.
- 반려 창(`.review-dialog`)도 Tailwind 초기화 때문에 가운데 정렬이 안 될 수 있다. 확인하지 않았고 고치지 않았다.
- pen.dev의 `execute`는 레포 경로를 `uri`로 줘도 열려 있는 문서에 썼다. 저장 뒤 레포 파일이 바뀌었는지 확인한다.
- `design/0-Ticket.pen`의 diff가 큰 것은 pen.dev가 새 파일 버전으로 다시 저장했기 때문이다. 이 디자인 파일을 같이 고치는 브랜치가 있으면 충돌하므로 한쪽에서 다시 그려야 한다.
- 로컬 `.env`의 DB(`zt_dev`)가 없어 db 테스트는 DB 이름을 `postgres`로 바꾸고 `QDRANT_URL`을 넣어 돌렸다.

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, `uv run pytest -m "db or qdrant"`, `frontend/`의 `pnpm contracts:check`·`lint`·`test`·`build`
- 결과(2026-12-07): ruff 통과, 기본 테스트 3723개(`config/local.toml` 없는 사본. 있으면 5건 실패), db·qdrant 998개, 화면 테스트 275개 통과
- 새 테스트: `frontend/src/llm.test.tsx`, `tests/test_llm_settings_db.py`의 상태 응답 확인
- 가짜 응답으로 Chrome에서 화면과 등록 창의 배치를 봤다
- 확인하지 못한 것: 실제 서버·모델로 등록 → 연결 확인 → 저장(완료 기준), Gemini·Mistral 호환, PR 전·후 스크린샷
