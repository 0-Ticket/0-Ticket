---
issue: 453
date: 2026-12-08
owner: Juhyeok0603
plan: 453-l2-entity-candidates.md
supersedes: []
---

# L2 Ticket 분류가 벡터 유사도 대신 공격자 측 엔티티로 후보를 찾는다

## 한 일

**바뀐 것 한 줄**: L2가 Ticket을 Incident에 붙일 때, "글이 비슷한 Ticket"(Qdrant 벡터 유사도)을 후보로
고르던 것을 "같은 **공격자 측** 엔티티를 가진 Ticket"으로 바꿨다.

왜: 벡터 유사도는 글이 닮았는지만 보니 같은 공격자의 다른 단계(웹쉘 → C2 통신)를 놓치고, 글이 닮은 다른
공격을 후보로 올렸다. 또 어느 IP가 공격자 쪽인지 보지 않아 **침해된 우리 호스트의 IP로 서로 다른 공격을
묶을 위험**이 있었다. 그래서 Alert마다 통신 방향을 읽어 공격자 쪽 엔티티만 연결 근거로 쓰고, 그 근거가
얼마나 확실한지(trusted·weak)를 LLM에 함께 준다. 이와 함께 Incident당 Ticket 10개 상한을 없앴다.

계획(`docs/plans/453-l2-entity-candidates.md`)의 개발 순서대로 했다. D-103이 근거다.

1. **정규화가 방향 근거를 남긴다.** `src/soc/normalize/mapping.py`의 finding 경로가 Alert `details`에
   `source_kind`를, GuardDuty `networkConnectionAction.connectionDirection`이 `INBOUND`·`OUTBOUND`일 때
   `network_direction`을 소문자로 남긴다. 계약은 `details`가 `additionalProperties: true`라 그대로다.
   정규화 실패(fallback) 경로는 건드리지 않아 `source_kind`가 없고 추정 경로로 간다.
2. **공격자 쪽을 가리는 규칙은 새 모듈 하나다.** `src/soc/l2/branch/direction.py`의 `orientation()`과
   `join_keys()`. 방향은 `source_kind` → GuardDuty `network_direction` → 자산 조회 → 공인 IP 순으로 읽고
   모르면 `unknown`이다. 이을 수 있는 키는 `inbound`의 `src`·`outbound`의 `dst`(trusted)와 방향을 모르는
   `src`·`actor`(weak)뿐이다. `target`과 역할 없는 엔티티는 잇지 않는다.
3. **후보 조회는 기존 그래프 SQL을 고쳤다.** `graph.py`의 `_GRAPH_QUERY`가 열린 Incident 전체를 보고
   (`i.status = ANY(%s)`만 남았다) 양쪽의 공격자 측 키를 비교한다. 시간 창(`candidate_window_ms`),
   Incident당 Ticket 상한(`max_incident_tickets`·`incident_full`), 벡터가 고른 `incident_ids` 인자가 없다.
   후보마다 일치 엔티티를 최대 `MAX_MATCHED_ENTITIES`(5)개 싣고, 양쪽이 모두 trusted일 때만 trusted다.
4. **분류에서 Qdrant를 뺐다.** `candidates.py`의 `find_candidates`·`index_ready`, `index.py`의
   `L2IndexWorker`·`build_worker`, `outbox.py`(색인 대기 행을 만드는 호출 네 곳 포함)를 지웠다.
   `CLASSIFY_VERSION`을 3으로 올려 옛 진행 기록을 이어 쓰지 않는다. 운영자 명령(`reindex`·`check`·
   `resume`)과 `embed.py`, `l2_ticket_index_jobs` 표, Qdrant 컬렉션은 남겼다(폐기는 별도 작업이다).
5. **모델 입력·프롬프트.** 후보마다 `matched_entities`(type·value·strength)를 주고 `similarity_score`·
   `representative_ticket_id`를 뺐다. 프롬프트는 "같은 공격"이 아니라 "같은 공격자의 활동"을 묻고,
   weak만 겹친 후보로는 합치지 말라고, IP 일치만으로 단정하지 말라고 적었다.
6. **커진 Incident의 L2 분석 입력.** `read_context`가 Ticket별 묶음을 만들고 `worker.py`의 `_fit_context`가
   기존 `fit_to_budget`으로 예산에 들어가는 만큼만 싣는다. 뺀 수는 `omitted_tickets`로 모델에 보인다.
   `fit_to_budget`에는 `max_items`·`max_chars`를 `None`으로 끌 수 있는 인자를 더했다.
7. **설정.** `[l2.branch]`는 `max_candidates`·`max_calls_per_cycle`·`max_failures`·
   `failure_retry_delay_ms` 네 개만 남았고 `[executor.l2]`에서 색인 워커가 빠졌다.
   `l2_classify`의 `search_similar_cases` 허용도 빠졌다. 새 환경변수는 없다.
8. **화면·API.** 저장되는 경로에 `strength`가 붙어 `GraphPath.strength`를 더하고 TS 계약을 다시
   만들었다(D-003). 분류 근거 화면(`incident/basis.tsx`)이 경로마다 "(근거 확인)"·"(약한 근거)"를
   붙이고, 후보가 없던 분류에는 `no_candidate` 문구를 보여 준다. 옛 벡터 기록의 `vector_score`·`representative_ticket_id`·
   `vector_only`는 그대로 두어 지난 Ticket의 표시가 바뀌지 않는다.

## 개발 중에 찾아 고친 것

- **방향을 모를 때 역할 없는 엔티티가 trusted로 이어졌다.** `join_keys()`가 바깥쪽 역할을
  `_OUTSIDE_ROLE.get(direction)`으로 구하는데 `unknown`에서는 그 값이 `None`이라 `role is None`인
  엔티티가 `role == outside`에 걸렸다. `role is None`을 먼저 걸러내고, 방향을 모르는 사례
  (`no-direction-evidence`)에 역할 없는 엔티티를 넣어 샘플로 막았다. 단위 테스트
  `test_non_attacker_entities_do_not_connect_tickets[None]`이 이 회귀를 잡는다.

## 계획과 달라진 점

- **`tests/fixtures/`의 문서용 IP 대역은 파이썬 `ipaddress`에서 `is_global`이 False다**(`203.0.113.0/24`도
  `is_private`가 True다). 그래서 방향 추정의 "공인 IP가 있는 쪽이 바깥" 가지는 규칙을 지킨 샘플로 밟을 수
  없다. 샘플은 자산 값이 어느 역할에 있는지로만 추정을 확인하고, 자산이 없으면 `unknown`이 기대값이다.
  공인 IP 가지는 `tests/test_l2_direction.py`에서 값 하나로만 확인한다(로그 샘플이 아니다).
- **자산(`contracts/common/asset.schema.json`)에는 `role`이 없다.** `entity`는 (type, 정규화 값)뿐이다.
  그래서 추정은 "자산 값과 같은 엔티티가 `src`에 있나 `dst`에 있나"로 한다.
- **같은 피해 호스트에서 나간 서로 다른 OUTBOUND 연결은 더 이상 합쳐지지 않는다.** 시나리오 샘플 5·5b가
  `paths_found`에서 `no_path`로 바뀌었다. D-103은 **공격자 측** 엔티티만 잇고 침해된 우리 쪽 호스트로는
  잇지 않기 때문이다. 같은 침해 호스트의 여러 C2 통신을 한 Incident로 묶고 싶으면 별도 안건이 필요하다
  (후보에 우리 쪽 자산을 넣는 것은 폐기된 D-100이 실측으로 더 갈라진다고 남긴 방향이다).
- **`src/soc/l2/branch/embed.py`는 남겼다.** 계획은 지우기로 적었지만 운영자 명령 `reindex`·
  `index_one`이 `embedding_text`를 쓴다. 분류는 이 모듈을 부르지 않는다. 운영자 명령과 함께
  폐기하는 것이 별도 작업이다.
- **"저장 직전 후보 변경"은 `cases.json`이 아니라 `tests/test_l2_branch_db.py`에서 확인한다.**
  계획은 `cases.json` 샘플로 적었지만, 그 자리에 있던 `6c-incident-fills-during-model-run`은 Ticket 상한
  경합이라 상한과 함께 없어졌고 시나리오 하네스에는 모델 실행 중 DB를 바꾸는 장치가 없다(`race_fill` 키는
  읽는 코드가 없었다). 대신 `branch.json` 손샘플로 `test_save_rechecks_the_candidate_members_it_read`
  (멤버 unlink·제외·Incident 종결·Ticket 추가 4가지)와 `test_candidate_closed_during_model_run_restarts_finish`
  를 두었다.
- **없어진 동작의 테스트는 지웠다.** 색인 대기(`index_pending`·`index_failed`)·`index_ready`·벡터 후보·
  저장 직후 인라인 색인·`incident_full` 테스트 13건이다. 운영자 `reindex`·`check`는 테스트 하나
  (`test_operator_reindex_and_check_still_repair_the_classify_index`, `qdrant` 마커)로 남겼다.

## 다음 사람이 알아야 할 것

- **배포 설정은 사람이 고친다.** `config/local.toml`(또는 배포용 설정)에 `[l2.branch]`의
  `candidate_window_ms`·`min_score`·`max_incident_tickets`가 남아 있으면 설정 읽기가 **모르는 키로 실패**한다.
  `[executor.l2]`의 `soc.l2.branch.index:build_worker` 줄도 지워야 한다.
- **`l2_ticket_index_jobs` 표와 Qdrant `ticket_branch` 컬렉션은 그대로 남는다.** 분류는 읽지 않고 새 행도
  만들지 않는다. 폐기와 데이터 정리는 별도 작업이다. 유사 사례 검색(D-053)과 승인 Case 색인(D-084)은
  Qdrant를 계속 쓰므로 `soc.pipeline.check`의 벡터 사전 점검은 그대로다.
- **#445 하네스 측정은 사람이 돌린다.** `tests/test_l2_unanalyzed_candidate_llm.py`는 이제 옛 코드와 새
  코드 양쪽에서 돈다(`HAS_CLASSIFY_INDEX`로 색인 워커·대기 행·Qdrant 준비를 건너뛴다). 출력 `version`이
  `after-453`이면 이 코드, `after-442`·`before-442`면 그 전 코드다. 완료 기준의 Q4·Q5 전·후 10회 측정은
  실제 모델 호출이 드니 사람이 돌리고 수치를 이 파일에 덧붙인다.
- **머지 전에 팀 승인이 필요하다.** `docs/architecture.md`의 Incident 정의를 "관측 가능한 근거상 같은
  공격 주체의 활동"으로 바꾸는 것과 Incident당 Ticket 상한 제거가 승인 전제다(D-103). 이 브랜치는
  `architecture.md`를 바꾸지 않았다. 승인되면 그 문서를 고치는 것이 다음 사람의 일이다.
- **운영자 색인 명령의 테스트는 한 건만 남았고 `qdrant` 마커다.**
  `test_operator_reindex_and_check_still_repair_the_classify_index`는 기본 실행에서 빠지므로
  Qdrant를 띄우고 `-m qdrant`로 돌려야 확인된다. `reindex`·`check`·`index_one`을 폐기할 때 함께 지운다.
- **Incident가 커질 수 있다.** 상한이 없어 Ticket이 10개를 넘고, L2 분석 입력은 예산까지만 들어간다.
  `omitted_tickets`가 자주 0이 아니면 분석 입력 선별이 새 안건이다(지금은 Ticket 순서대로 자른다).

## 이 레포에서 막힌 것

- **5432 포트에 다른 PostgreSQL이 떠 있어 `docker compose up -d postgres`가 실패했다.** 그 서비스는
  건드리지 않고 `postgres:17.6` 컨테이너를 127.0.0.1:55432에 따로 띄워(`POSTGRES_HOST_AUTH_METHOD=trust`,
  이 컴퓨터에서만 열린다) `DATABASE_URL`로 가리켜 db 테스트를 돌렸다. 컨테이너 이름은 `soc-453-testdb`다.
  `docker rm -f soc-453-testdb`로 지운다. 레포 설정은 바꾸지 않았다.
- **`frontend`에서 `pnpm lint`의 prettier가 48개 파일에서 실패한다.** 손대지 않은
  `src/style.css`에서도 실패하고 커밋된 blob 자체가 CRLF다. 이 변경과 무관한 기존 상태이므로
  48개 파일을 다시 포맷하지 않았다. 이 PR이 고친 두 파일(`incident/basis.tsx`, `incident/model.ts`)은
  prettier를 통과한다. 줄바꿈 정리는 별도 작업으로 올리는 것이 맞다.
- **`pnpm test`는 이 컴퓨터에서 파일을 병렬로 돌리면 시간 초과로 무더기 실패한다.**
  `pnpm exec vitest run --no-file-parallelism`으로 275/276이 통과하고, 남는 하나는 이 변경과 무관한
  `src/llm.test.tsx`의 5초 초과다(단독 실행하면 통과한다).

## 확인 방법

```bash
docker compose up -d                      # 개발용 PostgreSQL
uv run pytest -m "db and not qdrant" tests/test_l2_branch_db.py tests/test_l2_scenarios_db.py
uv run pytest tests/test_l2_direction.py tests/normalize/test_when_and_guardduty.py
uv run ruff format --check . && uv run ruff check . && uv run pytest
cd frontend && pnpm contracts:check && pnpm lint && pnpm test && pnpm build
```

- 방향·강도 규칙: `tests/fixtures/l2/direction.json`(12건) + `tests/test_l2_direction.py`.
- 분류 전체 흐름: `tests/fixtures/l2/scenarios/cases.json`(33건) + `tests/test_l2_scenarios_db.py`.
  `2b-guardduty-outbound-c2`가 OUTBOUND의 원격 `dst`만 잇는 것을, `8a-trusted-and-weak-candidates`가
  trusted·weak 후보가 함께 올라가는 것을, `6a-no-ticket-limit`이 상한 없음을 본다.
- 상한 제거: `test_eleventh_ticket_can_join_incident`.
