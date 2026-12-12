---
issue: 475
date: 2026-12-11
owner: uptime-zero
plan: 475-l2-input-retry.md
supersedes: []
---

# L2 조사 입력을 요약해 도구 여유를 남기고, 복구 불가 보류는 자동 재시도하지 않는다

## 한 일

- L2 조사(`l2_investigate`) 입력의 Alert·Event는 `ocsf` 전문을 뺀 조사 전용 요약이다(`investigate_alert`·`investigate_event`). Alert 요약에는 `finding_info`의 `types`·`analytic` 이름·`desc`·`related_analytics`와 `ocsf.message`가 남는다. 분류 입력(`alert_model_input`)은 그대로다.
- 조사 입력은 멀티턴 도구 결과 여유로 24,000자(`INVESTIGATE_RESERVE_CHARS`)를 남기고 채운다. 보고는 기존 8,000자다(`fit_to_budget(..., reserve_chars=)`).
- 첫 Ticket도 통째로 들어가지 않으면 그 Ticket의 Alert를 시간순으로 예산까지만 싣고 `omitted_alerts`를 알린다. `window`는 생략 전 기준이고, 생략한 Alert ID는 허용 근거에서 빠진다. 이전 Artifact 근거 ID는 생략이 있어도 남는다(기존 결함 수정).
- 첫 호출 입력 초과(`budget_exceeded`이고 `turns == 0`)나 `unreadable_tickets`로 `held`가 되면 `auto_retry = false`와 `held_ticket_ids`를 남긴다. 이 Incident는 쿨다운이 지나도 다시 뽑히지 않고, `ticket_ids`가 달라지면 쿨다운 없이 바로 다시 뽑힌다.
- 수동 재개: `uv run python -m soc.l2.analyze resume <incident_id>`(`resumed`·`not_held` 출력).

## 계획과 달라진 점

- **결정 번호는 D-109다(계획에는 D-107).** `main`에 #466(D-107)과 #473(D-108)이 먼저 머지돼, `origin/main`을 병합하며 바꿨다. 코드 주석도 D-109로 고쳤다.
- **Alert 요약 필드를 늘렸다(계획 "바뀐 점" 2026-12-12).** 처음 확정한 필드(`types`·`analytic` 이름)만으로는 실제 LLM에서 판정이 흔들려, 품질 비교 뒤 `desc`·`related_analytics`·`message`를 더했다. 아래 "품질 비교"를 본다. 손 샘플 `tests/fixtures/l2/investigate_input.json`에 `related_analytics`를 더했고, 요약 테스트의 "전문의 절반 미만" 확인은 "전문보다 작음"으로 바꿨다.
- `AnalyzeContext.limited(ticket_count, alert_count=None)`로 넓혔다(별도 메서드 대신). `alert_count`가 없으면 기존과 같다. 조사 태스크 만들기는 `_investigate()` 헬퍼로 묶었다.
- 이전 Artifact가 인용한 `alt_`가 생략된 Alert와 같으면 허용 근거에 남는다. 모델 입력 `previous_artifact`에 그 ID가 보이기 때문이다.
- 재개 CLI는 재개했든 아니든 종료 코드 0이고, 예외만 1이다(`soc.l2.branch.index resume` 선례).
- 기존 테스트 값 조정(지우거나 건너뛰지 않음):
  - `test_big_incident_input_is_cut_to_the_budget_instead_of_held`: 가짜 한도에 여유 24,000을 더했다.
  - `test_one_ticket_is_sent_even_when_nothing_fits`: Alert 생략 경로(`omitted_alerts == 1`) 확인을 더했다.
  - `test_l2_report_evidence_db.py::test_no_remaining_budget_sends_no_excerpt_and_does_not_stop_the_run`: 보고 발췌 예산만 0으로 만들려던 가짜 측정기가 조사 입력에도 걸려, 조사가 Alert 0건으로 가고 가짜 조사 모델이 그 Alert를 인용해 실패했다. 측정기를 `l2_report`에만 걸게 고쳤다.
- 개발 순서: 세 갈래(입력 요약·여유 / 재시도 제외·CLI / 프롬프트)를 동시에 진행했다. 재시도 제외와 프롬프트는 테스트를 먼저 써서 실패를 확인했다. 입력 요약 쪽은 구현을 먼저 했고, 대신 `HEAD` 소스로 새 테스트를 돌려 수집 단계에서 실패하는 것만 확인했다.

## 다음 사람이 알아야 할 것

- **표식은 `held`가 되는 순간의 마지막 실패만 본다.** 일시 실패 2회 뒤 첫 호출 초과 1회로 `held`가 돼도 `auto_retry = false`다. 반대로 첫 호출 초과 2회 뒤 일시 실패로 `held`가 되면 표식 없이 쿨다운 뒤 다시 돈다.
- **보고(`l2_report`)의 `budget_exceeded`는 `turns == 0`이어도 제외하지 않는다.** 보고 입력은 발췌를 예산에 맞춰 싣기 때문에 계획대로 조사만 본다.
- **중간 턴 `budget_exceeded`에는 `max_turns` 초과(`MaxTurnsExceeded`)도 섞인다.** 둘 다 `turns > 0`이라 일시 실패로 다시 돈다. 측정할 때 Agent Log의 사유 문구로 나눠야 한다.
- **`unreadable_tickets`는 코드를 고쳐 배포하면 풀릴 수 있다.** 그때는 자동으로 돌아오지 않으니 재개 CLI를 쓴다.
- **`held_ticket_ids`는 순서까지 비교한다.** `ticket_ids`는 뒤에 붙이기만 하므로 지금은 문제없다. 누가 순서를 바꾸는 코드를 넣으면 한 번 다시 뽑힌다.
- **배포 직후 체크포인트(#458)는 한 번 버려질 수 있다.** 여유 값이 바뀌어 실리는 Ticket·Alert가 달라지면 재사용 키가 달라지고, 지금처럼 지운 뒤 다시 조사한다.
- **Alert 생략 fit은 Alert 수만큼 태스크를 만들어 잰다.** Alert 100건이면 100번 직렬화하고, `_input_key_matches`·`_save_checkpoint`에서도 같은 계산을 한다. 느려지면 이분 탐색으로 바꿀 수 있다(결과는 같다).
- **로컬 검사 환경.** Windows에서는 `PYTHONUTF8=1`이 필요하다. 커밋되지 않는 `config/local.toml`이 있으면 `tests/ingest/unit/test_config.py`·`test_main_warnings.py` 56건이 실패한다(#472와 같은 원인). 깨끗한 작업 트리에서는 58건 모두 통과했다.
- **기준의 첫 호출 초과 9건은 이미 #453이 없앤 것이다.** 모두 2026-12-05 run이고, #453(12-08)의 Ticket 단위 예산 맞춤 전이다. 지금 데이터를 변경 전 방식으로 맞춰도 첫 호출은 78,000을 넘지 않는다. 이 이슈의 효과는 첫 호출 크기 감소(최대 67,606 → 53,620)와 중간 턴 여유다.
- **실제 데이터에서는 Alert 생략이 한 번도 일어나지 않았다.** 대상 Incident는 모두 Ticket당 Alert 1건이었다. Alert가 몰린 시나리오 묶음은 단위 테스트(100건)로만 확인했다.
- **`max_turns` 초과는 그대로 남는다.** 실제 확인에서 12 run 중 2건이 12턴을 다 썼다. 예산이 아니라 조사가 끝나지 않는 문제라 이 이슈 범위 밖이다.
- **아래 "실제 LLM 확인 결과"의 Alert 글자 수 71% 감소는 처음 요약 기준이다.** 보강 요약은 Alert당 탐지 설명·시그니처·메시지만큼 늘었다. 기준 DB에서 조사 첫 호출 평균은 전문 39,150자, 처음 요약 37,372자, 보강 요약 37,940자였다.
- **확인하지 못한 것.** 실데이터에서 복구 불가 실패로 3회 연속 `held`가 된 건이 없었다. 그래서 표식이 붙은 보류가 다시 뽑히지 않는 것은 DB 테스트로만 확인했다.

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`: 통과
- `PYTHONUTF8=1 uv run pytest`: 3,953 통과, 56 실패(위 `config/local.toml` 원인의 ingest 테스트만), 1,101 deselected
- `uv run pytest -m db`(전체): 1,053 통과(약 12분)
- 깨끗한 작업 트리(`config/local.toml` 없음)에서 `tests/ingest/unit/test_config.py`·`test_main_warnings.py`: 58 통과
- 주요 테스트
  - `tests/test_l2_analyze.py`
    - 요약: `test_investigate_alert_summary_drops_ocsf_and_keeps_only_the_chosen_keys`, `test_investigate_event_summary_only_drops_ocsf`
    - 생략: `test_hundred_alerts_in_one_ticket_fit_with_the_investigate_reserve`(실제 `first_call_size`, 첫 호출 ≤ 한도 − 24,000), `test_omitted_alerts_leave_the_allowed_evidence_ids_but_other_evidence_stays`
    - 이전 근거 보존: `test_limited_alert_count_cuts_by_time_then_id_and_keeps_previous_evidence`
  - `tests/test_evidence_excerpt.py::test_reserve_chars_leaves_that_much_and_the_default_is_unchanged`
  - `tests/test_l2_branch_db.py`
    - `test_unreadable_tickets_hold_is_not_retried_until_a_ticket_is_attached`
    - `test_first_call_budget_exceeded_hold_is_not_retried_after_cooldown`
    - `test_auto_return_on_ticket_change_clears_marks_even_if_the_next_try_fails`
    - `test_mid_conversation_budget_exceeded_hold_is_retried_after_cooldown`
    - `test_resume_held_returns_the_incident_to_analyzing_and_clears_marks`
    - `test_analyze_resume_cli_prints_resumed_or_not_held`
  - `tests/test_agent_prompts.py::test_investigate_prompt_explains_summarized_and_omitted_input`

### 실제 LLM 확인 결과 (2026-12-11)

- **환경:** 로컬 개발 DB와 실습 ELK(루프백). L2 슬롯 3개에 같은 LLM을 연결했다. 측정 스크립트와 결과 파일은 저장소 밖 `.result/475/`에 있다.
- **대상:** 기준 Incident 13개 중 사람 검토 중인 1개를 뺀 12개. `held`이던 10개는 `python -m soc.l2.analyze resume`으로 되살렸다(10/10 `resumed`). 모두 워커 `handle()`을 1회씩 돌렸다.

| 같은 12개 Incident | 조사 run | 첫 호출 초과 | 중간 턴(입력 예산) | 중간 턴(`max_turns`) |
|---|---|---|---|---|
| 변경 전 | 46 | 9 | 11 (23.9%) | 2 |
| 변경 후 | 12 | 0 | 2 (16.7%) | 2 |

- **조사 첫 호출 입력(실제 `first_call_size`):**
  - 변경 전 방식으로 다시 맞추면 28,959~67,606자로, 한도 − 24,000 이하는 6/12다.
  - 변경 후는 25,914~53,620자로 12/12다.
  - Alert 글자 수는 약 71% 줄었다.
  - 10 Ticket Incident에서 생략된 Ticket은 4/6/5개에서 3/6/5개가 됐다. 여유가 커졌는데도 늘지 않았다.
- **결과:** `awaiting_review` 7, `analyzing` 5(조사 `budget_exceeded` 4, 보고 `evidence_id_error` 1). 조사 `evidence_id_error`·`missing_siem_query`는 0이다.
- **보고 `evidence_id_error` 1건:** 모델이 DB 어디에도 없는 `evt_` ID를 지어낸 것이다. 근거 검사가 막았고 Ticket 생략과는 무관하다.
- **판정:** 입력 예산 때문인 중간 턴 초과는 줄었다. 다만 변경 후 표본이 12 run(Incident당 1회)이라 줄어든 크기는 단정하지 않는다.

### 품질 비교 (2026-12-12)

- **방법:**
  - 개발 DB를 복제하고, 대상 Incident 12개의 이전 Artifact·제안·체크포인트를 지워 `analyzing`으로 되돌렸다. 입력 방식×반복마다 복제본을 따로 썼다.
  - 같은 12개를 세 입력으로 2회씩, 모두 72회 조사·보고했다. 세 입력은 전문(`ocsf` 그대로), 처음 요약, 보강 요약이다.
  - 여유 24,000자와 Alert 생략 규칙은 세 입력이 같다. 측정 스크립트는 입력 함수만 바꿨다(레포 코드 무변경). 스크립트와 원자료는 `.result/475/eval/`에 있다.

| 지표 | 전문 | 처음 요약 | 보강 요약 |
|---|---|---|---|
| 성공(검토 대기) | 18/24 | 20/24 | 21/24 |
| 조사 run 입력 토큰 평균 | 102,784 | 110,654 | 88,724 |
| 조사 run당 `get_raw` | 2.42 | 2.79 | 1.92 |
| 같은 입력 2회 판정 일치 | 7/8 | 4/8 | 7/9 |
| 전문과 판정 일치 | - | 18/30 | 25/31 |
| 타임라인 항목 평균(모두 근거 있음) | 4.56 | 4.80 | 6.10 |

- **처음 요약:** 첫 호출은 작아도 모델이 빠진 설명을 `get_raw`로 다시 읽어, 조사 토큰이 전문보다 많았다.
- **전문:** Ticket 10개 Incident 하나에서 Ticket 5개를 빼야 했고, 보고 `evidence_id_error`가 2회 모두 났다.
- **보강 요약:** 보고 입력 토큰은 근거 인용이 늘어 약 20% 많다(36,876 대 30,563).
- **한계:** 표본이 Incident 12개 × 2회로 작다. 어느 판정이 맞는지는 숫자로 알 수 없어, 입력을 가린 비교 파일(`.result/475/eval/blind/`)로 사람이 본다.

### 사람 확인 계획 (실제 LLM, 완료 기준 마지막 항목)

결과 문서와 측정 SQL은 레포 밖 `OneDrive/Desktop/.result/475/`에 둔다.

1. **기준(변경 전):** 사용자가 로컬 개발 DB에서 잰 `l2_investigate` `budget_exceeded`는 24건이다. 첫 호출 초과 9건(Incident 2개), 중간 턴 초과 15건(Incident 11개). 측정 SQL로 같은 수치가 나오는지 먼저 확인하고, 측정 시작 시각 T0를 기록한다.
2. **대상:** 위 Incident 13개. `held`이면 `python -m soc.l2.analyze resume <id>`로 재개한다.
3. **실행:** 이 브랜치로 워커 `handle()`을 Incident마다 1회 돈다(#456 방법 A와 같은 방식). 실습 ELK와 개발 DB만 쓴다.
4. **측정(T0 이후 run):**
   - 첫 호출 초과 수, 중간 턴 초과 수(사유가 입력 예산인지 `max_turns`인지 나눠서)
   - 결과 분포(`awaiting_review`, 실패 종류별 수)
   - 첫 호출 입력 글자 수
   - `omitted_alerts > 0`인 run 수
   - `evidence_id_error` 수(생략된 Alert를 확인 없이 인용했는지)
5. **판정:**
   - 첫 호출 초과 0건
   - 중간 턴 초과가 15건(Incident 11개) 기준보다 줄었음
   - `evidence_id_error`·`missing_siem_query`가 기준보다 늘지 않았음
   - 이 판정은 사람이 내리고 PR에 건수만 적는다.
6. **재시도 제외:** 3회째 실패로 `held`가 된 Incident가 있으면 `details.l2_analyze`의 `auto_retry`·`held_ticket_ids`를 보고, 쿨다운 뒤 `poll()`에 나오지 않는지 확인한다.
