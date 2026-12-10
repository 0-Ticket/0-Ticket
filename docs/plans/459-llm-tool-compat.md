---
issue: 459
date: 2026-12-08
owner: Pandyo
supersedes: [446-llm-settings-db.md]  # "응답 본문은 남기지 않는다" 중 연결 확인의 오류 문구만
---

# Gemini 3 계열 도구 호출 서명(thought signature) 보존 및 연결 확인 오류 문구 표시

## 목표

Gemini와 Mistral로 연결 확인과 에이전트 실행이 도구 호출을 이어 가며 끝난다.
연결 확인이 실패하면 admin이 화면에서 공급자의 HTTP 상태와 오류 문구를 본다.

## 방법

1. **서명:** 새 코드를 만들지 않는다. `openai-agents` 0.24.0이 `tool_calls[].extra_content.google.thought_signature`를
   저장했다가 같은 도구 호출에 되돌려 보낸다(모델 이름에 `gemini`가 있을 때). 회귀 테스트로 고정한다.
2. **블록 배열 `content`:** `soc/agent/llm.py` `build_client`가 만든 클라이언트에서, SDK가 읽기 전에 응답을 고친다.
   `content`가 배열이면 **맨 위 단계의** `text` 블록 글자만 이어 붙인다(`thinking` 블록 안에 든 `text`는 쓰지 않는다. 샘플에 이 모양을 넣는다). `text`가 없으면 `None`이다.
   `thinking` 블록은 답에 섞지 않고 다음 요청에도 돌려보내지 않는다. 문자열 `content`는 그대로다.
3. **오류 문구:** 연결 확인이 HTTP 오류 응답을 받으면 공급자의 오류 문구를 뽑는다
   (본문이 객체인 경우와 배열인 경우 모두). 키를 먼저 가리고 200자로 자른다.
   `/api/llm/check` 응답과 저장 실패(`llm_check_failed`) 응답에 담고, 화면은 글자로만 보여 준다.

## 바꿀 곳

- `src/soc/agent/llm.py`: 클라이언트의 응답에서 블록 배열 `content`를 문자열로 바꾼다
- `src/soc/agent/check.py`: `CheckResult`에 오류 문구를 더하고, 모듈 설명을 고친다
- `src/soc/agent/llm_store.py`: `llm_check_failed`에 오류 문구를 담는다
- `src/soc/api/llm_models.py`, `src/soc/api/routes/llm.py`: 확인 결과에 오류 문구를 담는다
- `frontend/src/api/generated/`: 타입을 다시 생성한다
- `frontend/src/llm/form.tsx`: 오류 문구를 보여 준다
- `docs/security.md`: 연결 확인 오류 문구의 예외를 적는다
- `tests/`, `tests/fixtures/`, `frontend/src/llm.test.tsx`: 샘플과 테스트
- `tests/test_llm_settings.py`의 `test_http_failures_are_told_apart_without_the_body`: 새 동작에 맞춰 일부러 바꾼다.
  본문은 `message`에만 키를 가려 200자까지 나올 수 있다. 로그에 본문이 없고 본문 속 키가 가려지는 확인은 둔다

## 다른 코드와 맞물리는 곳

- `build_client`: 연결 확인과 `run_agent`가 함께 쓴다. 블록 배열 처리가 두 경로에 모두 적용된다.
- `/api/llm/check` 응답(`LlmCheckResult`)과 `llm_check_failed` 오류 본문에 `message` 필드가 늘어난다.
  admin 전용 API와 화면에만 보인다.
- 테이블과 설정 키는 바꾸지 않는다.

## 범위 밖

- 이름에 `gemini`가 없는 별칭 모델의 서명 처리. **지원하지 않는다.**
- 연결 확인의 시간 제한(60초, 확인 전체에 걸린다) 변경
- `reasoning_effort` 설정 변경
- `thinking` 블록 저장·재전송
- `dev_llm_seed` 출력에 오류 문구 더하기

## 완료 기준

- [ ] 가짜 응답으로, 도구를 두 번 이상 부를 때 서명이 같은 도구 호출에 되돌아간다. 연결 확인, 실제 가림(`build_redactor`)을 거치는 실행, 형식 오류 재요청에서 확인한다
- [ ] 서명이 없는 응답은 요청에 `extra_content`가 붙지 않는다
- [ ] 블록 배열 `content`가 최종 답과 도구 호출 응답 어느 쪽에 와도 연결 확인과 실행이 끝나고, `thinking`은 답과 다음 요청에 없다
- [ ] 연결 확인이 HTTP 오류면 화면에 상태와 오류 문구가 글자로 보인다(200자 이내)
- [ ] 오류 문구에 키가 섞여 와도 응답, 화면, 로그에 남지 않는다
- [ ] 담당자: 실제 `gemini-3.6-flash` 연결 확인 10번 중 10번 통과(수치를 PR에 적는다)
- [ ] 담당자: 실제 `mistral-large-4-0` 연결 확인 10번 중 10번 통과(수치를 PR에 적는다)
- [ ] 담당자: 두 모델 각각, 도구를 두 번 이상 부르는 L1 판정 1건이 400 없이 끝난다
- 10번 확인에서 시간 초과가 나면 횟수를 PR에 적고 다시 정한다

## 토론으로 정한 것

- **서명 보존 코드는 만들지 않는다.** SDK가 이미 한다. 2026-12-08에 실제 `gemini-3.6-flash`로 확인했다:
  `medium`은 서명을 붙인 요청 3번이 모두 200이었다. `low`는 첫 요청 200 뒤 두 번째 요청이 시간 초과였고(2번),
  제한을 180초로 늘린 한 번은 첫 요청부터 응답이 없었다.
- **이슈에 적힌 HTTP 400은 재현되지 않았고 원인을 모른다.** 다시 나면 오류 문구 표시로 확인한다.
- **#446의 "응답 본문은 남기지 않는다"를 연결 확인의 오류 문구에 한해 대체한다.** 원인을 화면에서 알기 위해서다.
  결정 목록은 기본 LLM(D-009) 메모에 적었다.
  로그, Agent Log, DB에는 여전히 남기지 않는다. admin은 `[llm] allowed_local_hosts`에 있는 내부 주소의
  오류 응답 일부도 보게 된다.
- 담당자의 curl 확인: `mistral-large-4-0`은 `reasoning_effort` `low`·`medium` 모두 200이고 도구 호출이 정상이다.
  `content`는 `thinking` 블록 배열로 온다. 다음 요청에 `thinking`을 넣어도, 빈 문자열을 보내도 200이다.

## 바뀐 점
