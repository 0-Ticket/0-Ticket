---
issue: 453
date: 2026-12-08
owner: Juhyeok0603
supersedes: []
---

# L2 Ticket 분류를 공격자 측 엔티티 후보 + LLM 방식으로 전환

## 목표

Ticket→Incident 후보를 벡터 유사도가 아니라 **공격자 측 엔티티 일치**로 찾는다. 방향을 읽어 공격자 쪽을 가린 뒤, 일치한 엔티티와 근거 강도를 LLM에 주어 기존 Incident 하나 또는 새 Incident를 고르게 한다. 분류에서 Qdrant·임베딩을 완전히 뺀다. Incident당 Ticket 상한을 없앤다.

## 방법

### 1. 정규화가 방향 근거를 남긴다

`src/soc/normalize/mapping.py`의 finding 경로(`alert_row(new_id("alt"), raw.id, mask_headers(ocsf), entities)`, 290행)에서 `details`에 값을 남긴다.

- `details.source_kind`: 소스 이름(`modsecurity`·`guardduty`·`suricata`·`unknown`).
- `details.network_direction`: GuardDuty의 `networkConnectionAction.connectionDirection`이 `INBOUND`·`OUTBOUND`일 때만 소문자로.

`alert_row`는 이미 `details` 인자를 받고 `contracts/alert.schema.json`의 `details`는 `additionalProperties: true`라 **계약 변경이 없다**. 정규화 실패(fallback) 경로(247행)는 그대로 두어 `source_kind`가 없고, 따라서 방향은 추정 경로로 간다.

### 2. 공격자 쪽을 가리는 규칙

Alert 하나의 방향을 읽고, 그 방향으로 "이을 수 있는 엔티티"와 근거 강도를 정한다.

| 방향을 읽는 순서 | 판단 |
|---|---|
| 1. `details.source_kind`가 `modsecurity` | `inbound`(웹 요청은 밖에서 온다) |
| 2. `source_kind`가 `guardduty`이고 `network_direction`이 있으면 | 그 값 |
| 3. `source_kind`가 `guardduty`이고 `network_direction`이 없으면 | `inbound`(`awsApiCallAction`의 remote IP) |
| 4. 그 밖(`suricata`·`unknown`·`source_kind` 없는 기존 Alert·Hunt) | 자산 조회가 붙은 쪽을 우리 쪽으로, 없으면 공인 IP가 있는 쪽을 바깥으로 추정. 둘 다 같으면 `unknown` |

| role | 방향 | 강도 |
|---|---|---|
| `src` | `inbound` | trusted |
| `src` | `unknown` | weak |
| `src` | `outbound` | 잇지 않음(우리 쪽이다) |
| `dst` | `outbound` | trusted(C2 등 나간 연결의 상대) |
| `dst` | `inbound`·`unknown` | 잇지 않음(맞은 쪽이다) |
| `actor` | 모두 | weak(계정·역할 이름) |
| `target`·role 없음 | 모두 | 잇지 않음 |

**weak만 겹친 후보는 LLM에 보여 주되, weak만으로 기존 Incident에 합치지 않는다.** 양쪽이 모두 trusted인 같은 (type, 정규화 값)일 때만 trusted다.

### 3. 후보 조회는 기존 SQL 그래프를 고친다

`src/soc/l2/branch/graph.py`의 `_GRAPH_QUERY`를 고쳐 1차 후보를 만든다. 지금은 양쪽 `role = 'src'`만 잇고(`OUTBOUND` GuardDuty의 원격 IP를 놓친다), 벡터가 고른 Incident만 본다.

- 양쪽의 **공격자 쪽 키**(위 표)를 비교한다. `role`만으로 고르지 않는다.
- `incident_ids` 인자를 받지 않고 **열린 Incident 전체**를 본다.
- `candidate_window_ms`(시간 창)와 `cardinality(i.ticket_ids) < max_incident_tickets` 조건을 뺀다.
- 종결 Incident는 조회와 저장 직전 검사 양쪽에서 제외한다(지금 동작 유지).
- lab1의 `entity_match.read_peers`(열린 Incident의 Alert·Hunt 전수를 파이썬으로 읽어 매칭)는 **옮기지 않는다**. 정규화 비교는 SQL에 남긴다.

### 4. LLM 입력과 프롬프트

`src/soc/l2/prompts/l2_classify.md`는 **현재 메인 문구를 기준으로** 고친다(#399·#440·#445가 넣은 문구를 보존한다).

- "같은 공격" → "같은 공격자의 활동". 공격 단계·기법이 달라도 같은 공격자면 같은 Incident.
- 일치 엔티티의 `strength`(`trusted`·`weak`) 뜻과 "weak만 있으면 같은 공격자라는 증거로 쓰지 않는다"를 더한다.
- 공유 IP가 공개 주소여도 프록시·공유 인프라일 수 있으므로 IP 일치만으로 단정하지 않는다는 단서를 더한다.
- 유사도 점수를 설명하는 줄을 지운다(벡터가 없어진다).

후보 payload는 `candidates.py`의 `candidate_context(conn, incident)`·`summarize_alerts()`를 **그대로 재사용**한다(#440이 만든 `first_seen_at`·`last_seen_at`·`destinations`·`attack_types`·`detection_names`). 거기에 일치 엔티티 목록과 강도만 더한다. `candidate_context`는 incident dict만 받으므로 엔티티 경로에서 고칠 것이 없다.

`CLASSIFY_VERSION`을 2에서 3으로 올려, 옛 방식으로 저장된 진행은 처음부터 다시 분류한다(#440이 만든 장치).

### 5. Incident당 Ticket 상한을 없앤다

`max_incident_tickets` 설정 키와 `incident_full` 경로를 없앤다. "0 = 무제한"처럼 쓰지 않는 설정은 남기지 않는다.

### 6. 분류용 Qdrant·임베딩 제거

- `candidates.py`의 `index_ready`·`find_candidates`·`IndexWriteFailed`, `embed.py`의 분류용 임베딩, `worker.py`의 색인 대기(`_mark_index_pending`)와 저장 직후 인라인 색인(`index_one`, #442)을 뺀다.
- `[executor.l2] workers`에서 `soc.l2.branch.index:build_worker`를 내린다.
- 분류용 색인 대기 행을 만드는 `outbox.enqueue` 호출 5곳(`l1/ticketing.py` 2곳, `l1/judge.py`, `l3/hunt/store.py`, `l2/branch/store.py`)을 중단한다.
- `[tools.allowed] l2_classify`에서 `search_similar_cases`를 뺀다.
- **유지한다**: 운영자 CLI `python -m soc.l2.branch.index resume|resume --all`(색인과 분리된 진입점으로 남긴다), 유사 사례 검색(`ticket_verdicts`, D-053), 승인 Case 색인(`confirmed_cases`, D-084), `runtime.get_service()` 공유 경로, L1·`l2_investigate`의 `search_similar_cases`, 자동 L2 Incident 분석 워커.
- 이미 만든 `l2_ticket_index_jobs` 표와 Qdrant `ticket_branch` 컬렉션은 이 작업에서 **지우지 않는다**. `check`·`reindex`의 폐기와 데이터 정리는 별도 작업이다.

### 7. 기존 안전장치

저장 직전 후보 재조회와 snapshot 비교, Ticket·Incident 행 잠금과 상태·소속 재검증, 분류 실패 재시도·보류와 운영자 재개(#433, #435), 사람 승인 흐름을 그대로 둔다. `index_failed`·Qdrant `StoreError`처럼 더는 분류에 해당하지 않는 대기 사유만 정리한다. DB 조회 장애는 실패로 기록해 재시도한다.

snapshot에는 후보 Incident와 **이어진 Ticket 전부**를 남긴다(엔티티 후보에는 유사도 점수가 없어 대표 Ticket 하나로는 소속 변경을 알 수 없다).

### 8. 분석 입력은 예산까지만 싣는다

상한이 없어지면 Incident가 커져 L2 분석 입력이 `[agent.l2] max_input_chars = 64000`을 넘을 수 있다. `budget_exceeded`는 분석의 재시도 사유가 아니라 3회에 `held`가 되고, 재시도해도 입력이 줄지 않아 그 Incident는 다시 분석되지 않는다.

`src/soc/evidence/excerpt.py`의 `fit_to_budget(items, build, measure)`와 `soc.agent.runner.first_call_size`를 **그대로 재사용**해, 예산에 들어가는 Ticket까지만 싣고 뺀 Ticket·근거 수를 모델 입력과 `details`에 `omitted`로 남긴다(`summarize_paths`가 쓰는 관례와 같은 모양). 설정 키는 더하지 않는다. **분석 단계의 재설계는 이번 범위가 아니다.**

### 9. 측정

`tests/test_l2_unanalyzed_candidate_llm.py`(#445, `llm` 마커·CI 제외)와 `tests/fixtures/l2/unanalyzed_candidate.json`을 재사용해 Q4(다른 공격 3+2)·Q5(같은 공격, 출발지만 다름)를 **전·후 10회씩** 잰다. 합성 데이터의 pairwise F1은 완료 기준으로 쓰지 않는다.

### 10. 개발 순서

1. 시나리오 fixture를 먼저 더한다(별도 커밋). 2. 테스트를 먼저 실패시킨다. 3. 정규화. 4. 후보 조회. 5. 판정·프롬프트. 6. Qdrant 제거. 7. 분석 입력 절단. 8. API·화면. 9. 측정. 10. 결정·계획·기록.

## 바꿀 곳

- `src/soc/normalize/mapping.py`: finding 경로에서 `details.source_kind`·`network_direction`을 남긴다
- `src/soc/l2/branch/graph.py`: 공격자 쪽 키 비교, 열린 Incident 전체, 시간 창·Ticket 상한 조건 제거, 근거 강도 반환
- `src/soc/l2/branch/candidates.py`: `index_ready`·`find_candidates`·`IndexWriteFailed` 제거. `candidate_context`·`summarize_alerts`는 남겨 엔티티 경로가 쓴다
- `src/soc/l2/branch/embed.py`, `src/soc/l2/branch/outbox.py`: 분류용 임베딩·대기 행 제거
- `src/soc/l2/branch/index.py`: 색인 워커를 내리고 운영자 `resume`·`resume --all`을 분리된 진입점으로 남긴다
- `src/soc/l2/branch/worker.py`: 후보 조회 교체, 색인 대기·인라인 `index_one` 제거, snapshot에 `ticket_ids` 추가, `CLASSIFY_VERSION` 3
- `src/soc/l2/branch/decide.py`: 후보 payload에 일치 엔티티·강도 추가
- `src/soc/l2/branch/store.py`: `max_incident_tickets`·`incident_full` 제거, `enqueue` 호출 제거
- `src/soc/l2/config.py`: `min_score`·`max_incident_tickets`·`candidate_window_ms` 키 정리
- `src/soc/l2/prompts/l2_classify.md`: 위 4번
- `src/soc/l2/analyze/worker.py`(또는 `context.py`): `fit_to_budget`으로 입력을 예산까지만 싣고 `omitted`를 남긴다
- `src/soc/l1/ticketing.py`, `src/soc/l1/judge.py`, `src/soc/l3/hunt/store.py`: 분류용 `enqueue` 호출 제거
- `config/default.toml`: `[l2.branch]` 키, `[executor.l2] workers`, `[tools.allowed] l2_classify`
- `src/soc/api/routes/workflow.py`, `src/soc/api/ui_models.py`, `frontend/src/incident/model.ts`: 엔티티 근거 표시와 과거 벡터 기록 표시
- `tests/fixtures/l2/scenarios/cases.json`: 새 케이스 추가, `2a`·`2b`·`4`·`6a`·`6c`·`7c` 기대값 재검토
- `tests/test_l2_scenarios*.py`, `tests/test_l2_branch_db.py`, `tests/test_l2_branch_batches.py`, `tests/test_l2_decide.py`, `tests/test_l2_config.py`
- 삭제: `src/soc/l2/branch/signals.py`, `tests/test_l2_signals.py`, `tests/fixtures/l2/signals.json`(커밋되지 않은 프로토타입)

## 다른 코드와 맞물리는 곳

- **Alert `details`에 키 두 개가 늘어난다.** 분류 입력의 `alert_model_input()`이 `details`를 모델에 전달하므로 L1·L3 담당 확인이 필요하다. 기존 Alert를 소급 재정규화하지 않는다.
- **`details.l2_branch` 형식이 바뀐다.** snapshot에 `ticket_ids`가 생기고 `score`가 없어진다. `src/soc/l2/analyze/context.py:ticket_graph()`가 `paths`·`coverage`·`reason`을 읽고, API `workflow.py`가 `vector_only`·`vector_score`를 만든다. 과거 기록(`score`가 있는 것)은 계속 벡터 분류로 읽어 표시한다.
- **API 응답 필드가 바뀌면 계약을 다시 생성한다**(D-003). `pnpm contracts:check`가 걸린다.
- **설정 키가 바뀐다.** `[l2.branch]`는 키 집합이 정확히 맞아야 통과하는 엄격 검증이라, 배포의 `config/local.toml`에 없어진 키가 남아 있으면 기동이 실패한다. 이 레포의 개발용 `config/local.toml`에는 `[l2.branch]`가 없지만 `[executor.l2] workers`가 `soc.l2.branch.index:build_worker`를 가리키므로 **사람이 그 줄을 고쳐야 한다**(커밋 대상이 아니다).
- **운영자 명령**: `python -m soc.l2.branch.index resume ...`을 쓰는 사람이 있다. 진입점을 유지하거나 같은 이름의 호환 진입점을 둔다.

## 범위 밖

- lab1의 다섯 모드 전환 설정(`candidate_mode`), 규칙 전용 모드, 실험 재생 스크립트
- lab1 `entity_match.read_peers`의 전수 조회 방식
- L2 분석 단계의 재설계(요약·분할·부하). 8번의 예산 절단까지만 한다
- `query_siem`의 `null` 선택 인자 때문에 `summarize_lookup()`이 조회를 버리는 버그(#445가 남긴 별건)
- 기존 Alert 소급 재정규화, 기존 Ticket·Incident 관계 변경
- `l2_ticket_index_jobs` 표·Qdrant `ticket_branch` 데이터 삭제, `check`·`reindex` 폐기
- #450 (별도 이슈로 둔다)
- 스크린샷 비교 도구(D-075 그대로, 사람이 전·후 스크린샷을 붙인다)

## 완료 기준

- [ ] 팀이 `docs/architecture.md`의 Incident 정의를 "관측 가능한 근거상 같은 공격 주체의 활동"으로 바꾸는 것과 Incident당 Ticket 상한 제거를 승인했다. 승인 전에는 머지하지 않는다
- [ ] ModSecurity·GuardDuty(INBOUND·OUTBOUND·방향 없음)·Suricata·`source_kind` 없는 기존 Alert·Hunt에서 방향과 근거 강도가 위 표대로 나오고, 정규화 → Ticket 생성 → 분류 경로가 오류 없이 돈다
- [ ] OUTBOUND GuardDuty에서 **원격 쪽 `dst`가 이어지고 우리 로컬 `src`로는 이어지지 않는다**
- [ ] 같은 공격자 측 엔티티가 이어지면 시간·피해 호스트·공격 단계가 달라도 열린 Incident가 후보가 된다. 종결 Incident는 후보도 저장 대상도 아니다
- [ ] Incident에 Ticket을 10개 넘게 연결할 수 있고 `incident_full`로 거부되지 않는다
- [ ] weak 근거만 겹친 후보는 LLM에 보이지만 weak만으로는 합치지 않는다. 서로 다른 IP에 다른 공통 근거가 없으면 새 Incident가 된다
- [ ] 후보가 있어도 LLM이 새 Incident를 고를 수 있다. 모든 적격 후보를 주기에 걸쳐 검토한다. 모델 오류·입력 예산·DB 장애는 조용히 신규 생성하지 않고 기록·재시도·보류한다
- [ ] 분류 워커가 Qdrant 없이 동작하고 분류용 색인 워커·새 색인 대기 행이 생기지 않는다. 유사 사례 검색, Case 색인, 운영자 `resume`, 자동 L2 분석은 유지된다
- [ ] L2 분석 입력이 예산을 넘으면 들어가는 만큼만 싣고 뺀 수를 `omitted`로 남긴다. 큰 Incident가 `budget_exceeded`로 영구 `held`가 되지 않는다
- [ ] 현재와 과거 분류 근거가 API·화면에 맞게 표시되고 기존 Ticket·Incident 관계는 소급 변경되지 않는다
- [ ] `tests/fixtures/l2/scenarios/cases.json`의 손제작 샘플로 위 사례와 저장 직전 후보 변경을 검증한다
- [ ] #445 하네스로 Q4·Q5를 전·후 10회씩 재서, 잘못 합침과 같은 공격 분리가 전보다 벌어지지 않음을 `docs/notes/`에 수치로 남긴다. 합성 F1은 완료 기준으로 쓰지 않는다
- [ ] 커밋되지 않은 프로토타입 3파일(`signals.py`·`test_l2_signals.py`·`signals.json`)이 정리돼 `uv run pytest`가 통과한다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest` 통과. 화면을 바꿨으면 `frontend/`에서 `pnpm contracts:check`, `pnpm lint`, `pnpm test`, `pnpm build`도 통과하고 사람이 전·후 스크린샷을 붙인다(D-075)
- [ ] 새 환경변수가 있으면 `.env.example`에 이름만 있다
- [ ] `docs/plans/453-l2-entity-candidates.md`와 `docs/notes/453-l2-entity-candidates.md`가 있다

## 토론으로 정한 것

이슈 본문과 달라진 점만 적는다. 결정은 D-103이다.

1. **측정을 완료 기준에 넣었다(이슈에 없던 것).** 폐기된 D-100이 "후보에 출발지 IP를 넣으니 같은 공격이 **더** 갈라졌다(맞게 묶음 3/3 → 1/3·2/3)"를 실측으로 기록한다. 이 이슈의 개입(공격자 측 엔티티 + 강도를 LLM에 제공)은 같은 종류라, #445 하네스로 Q4·Q5를 전·후 10회씩 재서 벌어지지 않음을 확인한다. 랩의 합성 F1 1.0은 "후보가 생길 때 항상 정답 후보 하나"인 조건의 값이라 근거로 쓰지 않는다.
2. **프롬프트와 후보 payload는 lab1을 옮기지 않고 메인을 고친다.** lab1 쪽은 #440 이전 판이어서 그대로 옮기면 #440(후보별 `paths`, 구조화 문맥 5개, `destinations` 단서)과 #445를 되돌린다. `candidate_context()`는 incident dict만 받아 엔티티 경로가 그대로 쓴다.
3. **lab1의 전수 `read_peers`를 옮기지 않는다.** 열린 Incident의 Alert·Hunt를 매 분류마다 전부 파이썬으로 읽는 방식이고, lab1 코드 자신도 "느려지면 SQL로 내린다"고 적어 뒀다. 기존 `graph.py` SQL에 방향 비교만 넣는다.
4. **커밋되지 않은 프로토타입 `signals.py`(+테스트·fixture)를 지운다.** 양쪽 `role='src'`만 보므로 OUTBOUND 구멍을 못 메운다. 지금 메인에서 실패하는 테스트가 이 3파일뿐이라 이 이슈에서 처분한다.
5. **Suricata의 방향 추정을 바로잡는다.** lab1은 모든 소스에 `source_kind`를 적는데 `_explicit_direction`이 modsecurity·guardduty가 아니면 바로 `unknown`을 돌려주어, 주석이 약속한 자산·공인 IP 추정으로 내려가지 않는다. 추정 경로로 되돌린다.
6. **Ticket 상한은 없애고(이슈대로), 대신 L2 분석 입력을 예산까지만 싣는다.** 상한을 유지하는 안을 권했지만 사용자가 제거로 정했다. 상한이 분석 입력의 유일한 크기 제한이었으므로(`docs/plans/399-*.md`, `433-*.md`), `fit_to_budget` 재사용으로 최소한만 막는다. 사용자 지시: "지금은 분류 단계니까 분석은 신경쓰지 않음. 잘리면 잘리는 대로." 잘린 입력으로 쓴 보고서는 Incident의 일부만 본 것이고, 그 사실은 `omitted`로 남긴다.
7. **`max_incident_tickets` 키와 `incident_full` 경로를 없앤다.** lab1처럼 "0 = 무제한"으로 두면 쓰지 않는 설정이 남는다.
8. **#450은 별도 이슈로 둔다.** 포함을 권했지만 사용자가 분리로 정했다. 이 이슈가 #450의 원인 경로(벡터 후보 + 출발지 근거)를 없애므로, 이슈 본문에 겹침을 적고 #450 쪽에도 사람이 한 줄 남긴다.
9. **Incident 정의 변경은 팀 승인이 전제다.** `docs/architecture.md`는 "바꾸려면 팀 논의가 필요하다"고 적혀 있다. 승인 전에는 머지하지 않는다.
10. **`CLASSIFY_VERSION`을 3으로 올린다.** #440이 만든 진행 호환 장치를 그대로 쓴다(새 장치를 만들지 않는다).
11. **저장 직후 인라인 색인(#442, `index_one`)도 제거 대상이다.** 이슈 본문의 제거 목록에 없던 지점이다.

## 바뀐 점
