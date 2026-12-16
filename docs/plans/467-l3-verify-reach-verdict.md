---
issue: 467
date: 2026-12-14
owner: Interludeal
supersedes: []
---

# L3 검증 run이 턴·형식·도구 오류로 버려지지 않고 판정에 닿게 하기

2026-12-14에 범위를 줄였다("바뀐 점"). 절 번호는 그대로 두었다.

## 목표

L3 검증 run이 서로 어긋난 지시를 받지 않는다. `provider_error`의 원인 종류를 Agent Log에서 알 수 있고, 문자열 `"null"`이 조용히 검색 조건이 되지 않는다. 기준 커밋은 `b64c0d9`다. 공용 마무리 장치는 #483이 맡는다.

## 방법

### 1. 프롬프트

`src/soc/agent/prompts/base.md`는 모든 run에 들어간다. 도구는 태스크마다 다르다.

| 태스크 | query_records·get_event | query_siem·get_raw |
|---|---|---|
| l1_alert_triage, l1_ticket_judgment, l2_investigate, l3_verify | 있음 | 있음 |
| l2_classify | 있음 | 없음 |
| l2_report, l3_hypothesize, norm_event | 없음 | 없음 |

- 6번을 아래 한 문장 묶음으로 바꾼다.
  > 6. 로그를 찾는 도구가 있으면, 수집·정규화한 Event는 DB에서 query_records·get_event로 읽고, 없거나 모자라면 SIEM 조회 도구가 있을 때 SIEM에서 찾는다. 저장된 원문은 get_raw가 있으면 그것으로 읽는다. 도구 목록에 없는 도구는 부르지 않는다.
- 4번 끝에 "인자 오류(invalid_argument)면 인자를 고쳐 다시 부를 수 있다"를 더한다(#472 안내 문구와 맞춘다).
- `l2_investigate.md`의 "입력의 Event는 앞 단계가 근거로 저장한 것뿐" 문장을 고친다. 뜻: 수집·정규화한 Event는 DB에서 `query_records(kind=event)`·`get_event`로 먼저 읽고, 없거나 모자라면 `query_siem`(대상 evidence)으로 찾는다. "`query_siem`을 적어도 한 번 성공시킨다" 줄은 그대로 둔다.
- `l3.md`의 "가설 → 집계 → 레코드 순서", "반증", "레코드 근거" 세 줄을 `l3_verify.md`로 옮긴다. `l3.md`에는 ATT&CK·KEV 조회 줄만 남는다.
- `l3_verify.md`에 종료 조건을 넣는다. 뜻: 지지·반대 기록을 읽어 result를 정할 수 있으면 SIEM에서 다시 확인하지 말고 답한다. "비었다고 활동이 없다고 보지 말고 query_siem으로도 확인" 문장은 그대로다.
- `l3_verify.md` 예시 JSON에 `"siem_refs": []`를 넣는다. `"evt_…"` 자리표시자는 그대로 두고 테스트가 샘플 ID로 바꿔 계약을 검사한다.

### 2·3. 도구 끄기와 max_turns — 뺐다

공용 마무리 장치는 #483이 맡는다. `runner.py`의 마무리 부분, `compose.py`, `config/default.toml`의 `[agent.*]`는 건드리지 않는다.

### 4. `provider_error` 원인 기록

- 예외 객체가 있는 `provider_error` 경로(모델 호출 실패, 예상하지 못한 예외, 시작 전 실패)에서 Agent Log 마지막 model 줄 `details`에 `error`(예외 클래스 이름)와 `status_code`(HTTP 상태가 있을 때만)를 남긴다. 모든 단계에 적용된다.
- 제공자 오류 문구와 예외 메시지는 남기지 않는다. Hunt `verify_failures`에는 더하지 않는다(`run_id`로 찾는다).
- `[llm] timeout_seconds = 60`은 바꾸지 않고 기록부터 한다.

### 5. 문자열 "null" 거부

`src/soc/tools/registry.py`의 인자 검사에서, 문자열 인자 값의 앞뒤 공백을 뺀 값이 대소문자와 관계없이 `null`이면 `invalid_argument`(`reason=null_string`, `arg`=그 인자 이름)로 거부한다. 다른 문자열 검사보다 먼저 한다. 모든 도구에 적용된다(`query_siem`·`count_siem` 필터, `query_records`의 `summary_contains`·`rule_id`·`entity_value` 등). 진짜 값 `"null"`은 검색할 수 없다.

### 6. 테스트

샘플은 손으로 만든다.

| 구분 | 내용 |
|---|---|
| 기본 | 8개 태스크 합성 지시문에 옛 전제가 없고 6번이 조건 문장 / 가설 생성 지시문에 `l3.md`의 옛 세 줄이 없음 / `l2_investigate.md`에 옛 전제가 없음 / `l3_verify.md` 예시가 계약 통과 |
| 기본 | `APITimeoutError`·`APIConnectionError`·400·5xx의 `error`·`status_code` 기록, 메시지 없음 |
| 기본 | `"null"`·`" NULL "` 거부와 사유, 값이 모델 문구와 `details`에 없음, 보통 문자열은 통과 |
| db | provider 오류의 `error`·`status_code`가 `agent_logs`에 남고 계약 검사를 통과 |

### 7. 손 확인 — 뺐다

`tool_choice`를 쓰지 않으므로 할 것이 없다.

### 8. 실측 (사람, 서버)

8절 실측은 #483 머지 뒤 main에서 한다.

- #462의 4개 시나리오(recur, other_asset, no_trace, news_off)를 `uv run python -m soc.l3 hunt`로 다시 잰다.
- 시나리오를 심는 절차는 레포에 없다. #462 때와 같은 방법으로 한다(담당 확인).
- 시나리오 이벤트는 서버 Kibana에서, 실행 결과는 서버 SOC 화면과 서버 DB에서 사람이 본다. AI 도구는 두 화면과 서버 DB에 접속하지 않고 쿼리를 실행하지 않는다.
- `docs/notes/467-l3-verify-reach-verdict.md`에 #462와 같은 표 모양으로 건수와 코드만 적는다. 서버 주소, IP, DB 주소는 쓰지 않는다.

| 표의 열 | 보는 곳 |
|---|---|
| 시나리오 | 시나리오를 심은 사람이 적음 |
| 가설 Case 인용 | 서버 SOC 화면(Hunt 상세 `details.sources.case_ids`) |
| 검증 결과 | 서버 SOC 화면(Hunt 상태·확신도) |
| 실패 코드 | 서버 SOC 화면(실행 요약 `failure`) |
| 실패 종류(`max_turns` / 입력 예산 / 형식 / 근거 / provider / `rate_limited`) | 서버 DB `agent_logs` 조회 |
| provider `error`·`status_code` | 서버 DB `agent_logs` 조회 |
| 도구 호출 수·인자 오류 수(가설 생성·검증) | 서버 DB `agent_logs` 조회 |
| 입력 토큰(run별) | 서버 SOC 화면(실행 요약 `tokens_in`) |
| 시간 | 서버 SOC 화면(실행 요약 `duration_ms`) |

쿼리는 사람이 서버에서 읽기 전용(`SELECT`만)으로 돌린다. 입력·출력 본문은 뽑지 않는다. 시각 범위(또는 `run_id`)로 좁힌다. `psql -v since=... -v until=...`로 시각을 준다. 이 쿼리는 계획 단계에서 실행해 보지 않았다.

run별 요약. `input ? 'chars'`는 입력 예산 초과 줄인지(참·거짓)만 본다.

```sql
BEGIN TRANSACTION READ ONLY;
SELECT run_id,
       max(details->>'task') AS task,
       count(*) FILTER (WHERE kind = 'tool') AS tool_calls,
       count(*) FILTER (WHERE kind = 'tool' AND details->>'failure' = 'invalid_argument') AS invalid_args,
       max(details->>'failure') FILTER (WHERE kind = 'model') AS failure,
       max(details->>'validation') FILTER (WHERE kind = 'model') AS validation,
       bool_or(kind = 'model' AND input ? 'chars') AS input_budget,
       max(details->>'error') FILTER (WHERE kind = 'model') AS error,
       max(details->>'status_code') FILTER (WHERE kind = 'model') AS status_code
FROM agent_logs
WHERE stage = 'l3' AND started_at >= :'since' AND started_at < :'until'
GROUP BY run_id
ORDER BY min(started_at);
ROLLBACK;
```

`failure`가 `budget_exceeded`일 때: `input_budget`이 참이면 입력 예산, `validation`이 `format_error`·`evidence_id_error`면 재요청 턴 부족, 둘 다 아니면 `max_turns`다.

## 바꿀 곳

모두 "담당 확인 필요"다.

| 경로 | 무엇을 | 담당 |
|---|---|---|
| `src/soc/agent/prompts/base.md` | 4·6번 | Interludeal, Juhyeok0603, uptime-zero, Pandyo |
| `src/soc/agent/prompts/l3.md`, `src/soc/l3/prompts/l3_verify.md` | 조회 지시 이동, 종료 조건, 예시 | Pandyo, Interludeal |
| `src/soc/l2/prompts/l2_investigate.md` | 수집 Event 문장 | uptime-zero, Juhyeok0603, Interludeal |
| `src/soc/agent/runner.py`, `agent_log.py` | `error`·`status_code` | Interludeal, uptime-zero, Juhyeok0603, Pandyo |
| `src/soc/tools/registry.py` | `null_string` | Interludeal, uptime-zero |
| `tests/` | 위 표. `fake_model.py`에 400·5xx 오류 추가 | Interludeal |
| `docs/decisions.md` | `provider_error` 기록 규칙 | Interludeal |
| `docs/notes/467-l3-verify-reach-verdict.md` | 개발 기록, 실측 결과 | Interludeal |

## 다른 코드와 맞물리는 곳

- 모든 태스크의 `prompt_version`이 바뀐다. #483의 L2 실모델 전·후 비교에 섞이지 않게 #467을 먼저 머지한다.
- `runner.py`와 `l2_investigate.md`는 #483도 고친다. 나중에 머지하는 쪽이 rebase한다.
- Agent Log `details`에 새 키 `error`·`status_code`가 생긴다. 계약(`additionalProperties: true`)은 바뀌지 않고, 화면 API는 이 값을 읽지 않는다.
- 모든 도구가 문자열 `"null"`을 거부한다. L2 보고의 `lookup`에는 그 조회가 빠지고 `lookup_errors`에 센다.

## 범위 밖

- 도구 끄기, `max_turns`, 마무리 안내(공용 마무리 장치는 #483이 맡는다)
- L3 검증의 429(`rate_limited`)가 시도 1회로 세지는 것(후속 이슈)
- 수동 명령의 준비와 run 뒤 예외(#466, 머지됨), 반복 가설과 이미 처리한 활동(#468)
- `timeout_seconds` 변경, L3 검증의 병렬 도구 호출
- SOC 화면에 `details` 칸 더하기

## 완료 기준

- [ ] L3 검증·L2 조사 지시문(`compose_instructions` 결과)에 "DB에 미리 들어 있지 않다" 전제가 없고, L2 조사 프롬프트에 "앞 단계가 근거로 저장한 것뿐" 전제가 없다
- [ ] `base.md` 6번이 도구 유무 조건 문장이고, 4번에 인자 오류 재호출이 있다
- [ ] 가설 생성 run 지시문에 조회 순서·레코드 근거 지시(`l3.md`의 옛 세 줄)가 없다
- [ ] `l3_verify.md` 예시 JSON(`evt_…` 자리를 샘플 ID로)이 `hunt_verification` 계약 검사를 통과한다
- [ ] 가짜 모델이 `APITimeoutError`·`APIStatusError`(4xx·5xx)를 내면 Agent Log에 `error`·`status_code`가 남고 메시지는 남지 않는다
- [ ] `invalid_argument` 사유가 값 없이 남는다 — 이미 됨(#472). `"null"` 문자열은 `reason=null_string`으로 거부한다
- [ ] 실측(사람, 서버, #483 머지 뒤 main): 4개 시나리오의 검증 결과, 실패 종류, 도구 호출 수, 입력 토큰, 시간을 위 8절 표대로 `docs/notes/`에 적는다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest` 통과, 바꾼 동작의 `db` 테스트 통과
- [ ] `docs/plans/`에 확정 계획, `docs/notes/`에 개발 기록, `docs/decisions.md`에 결정

## 토론으로 정한 것

이슈 본문과 달라진 점:

- **F9는 대부분 #472로 끝났다.** 사유를 모델에게도 보내는 질문은 #472로 정해진 것으로 보고, 문자열 `"null"`만 남긴다.
- **`max_turns` 처리(F7)는 #483이 맡는다.** 공용 마무리 장치는 #483이 맡는다. L3 검증이 턴 한도에서 답을 받는 효과는 #483 머지 뒤에 생긴다.
- **L2 조사 프롬프트와 `base.md` 4번을 함께 고친다.** `l2_investigate.md`의 옛 전제(#423 기록에 L2 담당 몫으로 남음)와 #472 안내와의 어긋남이다.
- **L3 검증의 429는 후속이다.** D-106은 L1 판정·L2 분석만이고 L3는 `cancelled`만 빼고 센다.
- **`"null"`은 값 없음으로 바꾸지 않고 거부한다.** 바꾸면 Agent Log에 `"null"`이 남아 L2 보고가 그 조건으로 조회했다고 쓴다.
- **실측은 화면과 DB를 함께 본다.** SOC 화면 실행 요약은 failure·토큰·시간만 보여 준다.
- 이슈 본문의 `{{I1}}`은 #466이다.

결정: `docs/decisions.md`에 하나를 쓴다. 번호는 쓰기 직전에 origin/main과 열린 PR에서 다시 확인한다(#483이 먼저 쓰면 다음 빈 번호). 기존 행과 `docs/security.md`는 고치지 않는다.

> `provider_error`로 끝난 run은 Agent Log에 예외 클래스 이름과 HTTP 상태 코드만 남긴다.

## 바뀐 점

- 2026-12-14: 도구 끄기(`tool_choice="none"`), 400 재호출, `max_turns` +1, 자동 층 문장, 손 확인을 뺐다. 공용 마무리 장치는 #483이 맡는다. 8절 실측은 #483 머지 뒤 main에서 한다.
