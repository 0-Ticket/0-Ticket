---
issue: 462
date: 2026-12-10
owner: Pandyo
plan: 462-l3-hypothesize-materials.md
supersedes: [403-l3-hypothesize-window.md]
---

# L3 가설 생성은 데이터를 조회하지 않고, 검증은 인용 Case에서 출발한다

## 한 일

- `[tools.allowed] l3_hypothesize`는 `get_attack_technique`·`search_attack_techniques`·`get_cve`·`get_attack_actor`·`search_confirmed_cases`만 받는다. `l3_verify`는 그대로다.
- 가설 생성 입력에서 `window`를 뺐고(#403 되돌림) 프롬프트에서 조회 안내를 뺐다. 확정 Case를 뉴스와 같은 무게의 재료로 안내한다.
- 검증 run은 `details.sources.case_ids`의 Case를 입력 `data.cases`(id, title, summary, entities, confirmed_at)로 받는다. 인용 순서대로 DB에 있는 것 최대 5건이고, 없으면 빈 목록이다.
- 글자·목록 상한은 `[tools.confirmed_cases]`의 `text_max_chars`·`list_max_items`와 엔티티 값 상한을 쓴다(`confirmed_cases.shape_input_case`). 새 설정 키와 환경변수는 없다.

## 계획과 달라진 점

- `l3_verify.md`의 기존 검색 결과 문장("지난 사고의 기록이라 이번 window의 근거가 아니다")은 고치지 않았다. 그 문장이 가리키는 ID는 Case에 이미 포함된 활동이라 새 규칙과 어긋나지 않는다. D-088 문구와 그 테스트도 그대로다.
- `data.cases`의 `confirmed_at`은 `window`와 견줄 수 있게 epoch 밀리초로 넣었다(검색 도구 결과는 ISO 문자열이다).

## 다음 사람이 알아야 할 것

- **검증은 아직 판정 전에 끝날 수 있다.** 실측에서 검증 4건 중 1건만 판정에 닿았다(아래 "실측"). **후속 이슈 1개로 묶는다:** `l3_verify.md`에 종료 조건 넣기, SIEM 조회 인자 오류 줄이기, `provider_error`의 예외 종류를 Agent Log에 남기고 원인 확인하기.
- **확정 전에 같은 엔티티가 같은 경로로 다시 온 기록을 구분하지 못한다.** 프롬프트는 이것을 이미 포함된 활동으로 보고 새 위협의 근거에서 뺀다. 프롬프트로만 막으며 `decide()`는 근거 시각과 Case 소속을 보지 않는다. **후속 이슈: 인용 Case에 포함된 근거를 코드로 거르기.**
- **같은 Case에서 반복 가설이 생길 수 있다.** 가설 생성은 지난 Hunt를 보지 않는다. `confirmed`면 Ticket도 다시 생긴다.
- `config/local.toml`에서 `l3_hypothesize`를 덮어쓴 배포는 조회 도구가 남는다. 직접 고쳐야 한다. `run_aws_script`도 가설 생성에는 넣지 않는다.
- `data.cases`는 매 턴 다시 보내진다. `[agent.l3]` 예산 값은 바꾸지 않았다.

### 이 변경 전 실측 (2026-12-10, 사용자가 Agent Log로 확인)

- recur·no_trace 검증과 news_off 가설 생성은 `budget_exceeded`였다. 종료 줄 `input`이 `{}`라 `max_turns` 초과이고, 입력 글자 수 초과는 없었다.
- other_asset 검증은 예산이 아니라 `provider_error`였다(SIEM 결과 0건을 받은 뒤 Mistral 호출 실패). 재실측에서 다시 나면 별도 이슈로 본다.
- `invalid_argument`는 other_asset 검증, no_trace 검증, news_off 가설 생성에서 1회씩 있었다. recur 검증에는 없었다.

### 변경 후 실측 (서버, 이 브랜치, Mistral Large 4, 사람이 실행)

`전 → 후`는 이 변경 전후다. 시간은 변경 후 값이고 두 run으로 나눠 재지 않았다.

| 시나리오 | 가설 Case 인용 | 가설 생성 도구 / 입력 토큰 | 검증 도구 / 입력 토큰 | 검증 결과 | 시간(후) |
|---|---|---|---|---|---|
| recur(같은 공격자 재발) | O → O | 8 / 95k → 2 / 17k | 12 / 111k → 7 / 84k | pending → confirmed 0.95 | 135초 |
| other_asset(같은 수법·다른 자산) | O → O | 3 / 43k → 2 / 13k | 8 / 68k → 12 / 168k | pending → pending | 196초 |
| no_trace(흔적 없음) | O → O | 10 / 122k → 2 / 13k | 12 / 167k → 8 / 92k | pending → pending | 99초 |
| news_off(뉴스 0건) | 가설 0건 → O | `budget_exceeded` → 2 / 10k | 없음 → 12 / 140k | 없음 → pending | 91초 |

- 가설 생성 run의 도구는 4건 모두 `get_attack_technique`뿐이다. 4건 모두 시드 Case를 인용했고 뉴스 인용은 0건이다. 한자 섞임은 이번에는 없었다.
- 가설 생성 입력 토큰은 전 값이 있는 3건에서 70~89% 줄었다.
- 검증 입력 토큰은 recur·no_trace에서 줄고 other_asset에서는 68k → 168k로 늘었다.
- recur의 `confirmed` 근거 3개는 모두 이번 시나리오 이벤트이고 지난 Case 기록은 0개다. 인용 Case에 이미 포함된 활동은 근거가 아니라는 안내가 지켜졌다(1건).

실패 종류(Agent Log):

- 검증 실패 3건: `max_turns` 2건(other_asset, news_off), `provider_error` 1건(no_trace, `query_siem` 호출 직후 다음 모델 호출).
- `max_turns` 2건은 `get_event`로 근거 이벤트 3개를 읽은 뒤에도 SIEM 조회를 이어 가다 끝났다. 예산 부족보다 종료 조건이 약한 것으로 본다. 도구 호출은 둘 다 12번이다. 예산 값은 이번에 바꾸지 않았다.
- 실패한 3건 모두 그 전에 SIEM 조회 `invalid_argument`가 1번씩 있었다(`url_path`에 문자열 "null", evidence 대상에 허용되지 않은 `count_siem` field `event_module` 등). recur 검증은 오류가 없었다.
- `provider_error`는 변경 전 other_asset과 같은 모양이다(`query_siem` 직후, retries 0). 예외 종류가 Agent Log에 남지 않아 원인은 확인하지 못했다.
- 가설 생성은 4건 모두 오류가 없다.

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`
- 기본 테스트: `uv run pytest`
- DB 테스트: `DATABASE_URL`을 지정해 `uv run pytest -m db`
- 주요 테스트: `test_verify_input_has_the_cited_cases_in_cited_order`, `test_verify_input_keeps_at_most_five_cited_cases`, `test_the_verify_input_with_five_full_cases_leaves_room_for_lookups`, `test_the_hypothesize_prompt_has_no_lookup_guidance`

결과(2026-12-10, 개발 PC):

- 린트·포맷 통과.
- 기본 테스트: `config/local.toml`이 없는 작업본에서 3,924개 통과. 이 PC의 작업 폴더에서는 5개가 실패한다(`docs/notes/403-l3-hypothesize-window.md`에 적힌 `local.toml`의 옛 `l1` 키 때문).
- `uv run pytest -m "db or qdrant"`: 위 작업본에서 1,022개 통과. `DATABASE_URL`은 실제로 있는 DB를 가리켜야 하고 `QDRANT_URL`도 필요하다.
- `QDRANT_URL` 없이 `-m db`를 돌리면 실패 1건과 오류 7건이 난다. 값을 주면 그 8건은 이 브랜치와 `origin/main` 복사본 모두에서 통과한다.
