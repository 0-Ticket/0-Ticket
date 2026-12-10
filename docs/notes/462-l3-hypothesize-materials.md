---
issue: 462
date: 2026-12-10
owner: Pandyo
plan: 462-l3-hypothesize-materials.md
supersedes: [403-l3-hypothesize-window.md]
---

# L3 가설 생성은 데이터를 조회하지 않고, 검증은 인용 Case에서 출발한다 (실측은 아직)

## 한 일

- `[tools.allowed] l3_hypothesize`는 `get_attack_technique`·`search_attack_techniques`·`get_cve`·`get_attack_actor`·`search_confirmed_cases`만 받는다. `l3_verify`는 그대로다.
- 가설 생성 입력에서 `window`를 뺐고(#403 되돌림) 프롬프트에서 조회 안내를 뺐다. 확정 Case를 뉴스와 같은 무게의 재료로 안내한다.
- 검증 run은 `details.sources.case_ids`의 Case를 입력 `data.cases`(id, title, summary, entities, confirmed_at)로 받는다. 인용 순서대로 DB에 있는 것 최대 5건이고, 없으면 빈 목록이다.
- 글자·목록 상한은 `[tools.confirmed_cases]`의 `text_max_chars`·`list_max_items`와 엔티티 값 상한을 쓴다(`confirmed_cases.shape_input_case`). 새 설정 키와 환경변수는 없다.

## 계획과 달라진 점

- `l3_verify.md`의 기존 검색 결과 문장("지난 사고의 기록이라 이번 window의 근거가 아니다")은 고치지 않았다. 그 문장이 가리키는 ID는 Case에 이미 포함된 활동이라 새 규칙과 어긋나지 않는다. D-088 문구와 그 테스트도 그대로다.
- `data.cases`의 `confirmed_at`은 `window`와 견줄 수 있게 epoch 밀리초로 넣었다(검색 도구 결과는 ISO 문자열이다).

## 다음 사람이 알아야 할 것

- **실측 전에는 효과를 모른다.** 검증이 더 적은 턴으로 판정에 닿는지는 실제 모델로만 안다.
- **확정 전에 같은 엔티티가 같은 경로로 다시 온 기록을 구분하지 못한다.** 프롬프트는 이것을 이미 포함된 활동으로 보고 새 위협의 근거에서 뺀다. 프롬프트로만 막으며 `decide()`는 근거 시각과 Case 소속을 보지 않는다. **후속 이슈: 인용 Case에 포함된 근거를 코드로 거르기.**
- **같은 Case에서 반복 가설이 생길 수 있다.** 가설 생성은 지난 Hunt를 보지 않는다. `confirmed`면 Ticket도 다시 생긴다.
- `config/local.toml`에서 `l3_hypothesize`를 덮어쓴 배포는 조회 도구가 남는다. 직접 고쳐야 한다. `run_aws_script`도 가설 생성에는 넣지 않는다.
- `data.cases`는 매 턴 다시 보내진다. `[agent.l3]` 예산 값은 바꾸지 않았다.

### 이 변경 전 실측 (2026-12-10, 사용자가 Agent Log로 확인)

- recur·no_trace 검증과 news_off 가설 생성은 `budget_exceeded`였다. 종료 줄 `input`이 `{}`라 `max_turns` 초과이고, 입력 글자 수 초과는 없었다.
- other_asset 검증은 예산이 아니라 `provider_error`였다(SIEM 결과 0건을 받은 뒤 Mistral 호출 실패). 재실측에서 다시 나면 별도 이슈로 본다.
- `invalid_argument`는 other_asset 검증, no_trace 검증, news_off 가설 생성에서 1회씩 있었다. recur 검증에는 없었다.

### 실측 (사람이 한다, 아직 안 함)

확정 Case를 시드하고 4개 시나리오를 1회 이상 돌려 채운다. 실패 종류는 `max_turns` 초과와 입력 글자 수 초과를 나눠 적는다. 검증이 아직 `budget_exceeded`면 호출 수를 적고 예산 조정은 후속 이슈로 남긴다.

| 시나리오 | Case 인용 | 검증 결과 | 실패 종류 | 도구 호출(생성/검증) | 입력 토큰(생성/검증) | 시간(생성/검증) |
|---|---|---|---|---|---|---|
| 같은 공격자 재발 | | | | | | |
| 같은 수법·다른 자산 | | | | | | |
| 흔적 없음 | | | | | | |
| 뉴스 0건 | | | | | | |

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
