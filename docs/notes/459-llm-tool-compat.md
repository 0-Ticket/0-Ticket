---
issue: 459
date: 2026-12-08
owner: Pandyo
plan: 459-llm-tool-compat.md
supersedes: []
---

# Gemini·Mistral의 도구 호출이 이어지고, 연결 확인 실패 때 오류 문구가 보인다

## 한 일

LLM 응답의 `content`가 블록 배열이면 맨 위 `text` 블록만 이어 붙여 읽는다(`soc/agent/llm.py` `build_client`).
연결 확인이 HTTP 오류를 받으면 제공자의 오류 문구를 키를 가려 200자까지 API 응답과 등록 창에 보여 준다.
Gemini 도구 호출 서명은 SDK가 되돌려 보내므로 코드를 더하지 않고 테스트로 고정했다(`tests/test_llm_compat.py`).

## 계획과 달라진 점

- `CheckResult.message`는 `repr`에서 뺐다. 객체를 통째로 로그에 찍어도 문구가 남지 않게 하기 위해서다.
- 긴 문구가 창을 넘지 않게 LLM 등록 창의 오류 표시에만 `overflow-wrap: anywhere`를 더했다.

## 다음 사람이 알아야 할 것

- SDK의 서명 되돌리기는 모델 이름에 `gemini`가 있을 때만 된다. 별칭 모델은 지원하지 않는다. `openai-agents`를 올리면 `tests/test_llm_compat.py`가 이 동작을 다시 확인한다.
- 블록 배열 처리는 `client.chat.completions.create`를 감싼다. `build_client`를 거치지 않고 클라이언트를 만들면 적용되지 않는다.
- Gemini 서명은 입력 글자 수 예산(`max_input_chars`)에 함께 센다. 실제 크기는 재지 않았다.
- 2026-12-08 실제 `gemini-3.6-flash`: `medium` 연결 확인은 통과, `low`는 응답이 없어 시간 초과였다. 이슈의 HTTP 400은 재현되지 않았고 원인을 모른다.
- 연결 확인의 60초는 요청 하나가 아니라 확인 전체의 제한이다(바꾸지 않았다).
- 화면 테스트 `ticket-detail.test.tsx`의 "the original alert summaries come with the ticket"가 마무리 검사에서 한 번 실패했다. 다시 돌린 3번은 통과했고 `origin/main` 사본 5번도 통과했다. 원인은 확인하지 않았다(`447-llm-settings-page.md`에 `ticket-detail`이 가끔 실패한다고 적혀 있다).

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`(3922개), `uv run pytest -m "db or qdrant"`(1020개)
- `frontend/`: `pnpm contracts:check`, `lint`(경고 1개, 이 브랜치가 건드리지 않은 `flow-chart.tsx`), `test`(279개), `build`
- 기본·db 테스트는 개인 `config/local.toml`을 뺀 사본에서 돌렸다.
- 확인하지 못한 것: 실제 모델 10번 연결 확인과 L1 판정(담당자), `-m llm` 테스트, 화면의 실제 모양과 PR 전·후 스크린샷
