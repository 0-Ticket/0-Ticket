---
issue: 445
date: 2026-12-07
owner: uptime-zero
plan: 445-l2-unanalyzed-candidate.md
supersedes: []
---

# 분석 요약 없는 후보와 비교하는 L2 분류를 재는 테스트를 만들었다(스모크에서 분석 버그 발견, 본 측정 전)

## 한 일

- `tests/test_l2_unanalyzed_candidate_llm.py`(`llm` 마커, CI 제외)와 샘플 `tests/fixtures/l2/unanalyzed_candidate.json`을 추가했다. Q4(SQL 삽입 3건 + 경로 조작 2건, 출발지 다름)와 Q5(같은 SQL 삽입 5건, 출발지만 다름)를 임시 DB에 넣고 `[executor.l2]` 바퀴를 5건이 모두 연결될 때까지 돌린다.
- 분류와 분석은 `run_agent`를 그대로 부른다. SIEM만 테스트 안의 가짜 ELK(`httpx.MockTransport`)다. 가짜 ELK는 index·시간 범위·term 조건대로 걸러 돌려주고 호출 수에 제한이 없다.
- 회차마다 `[445] {json}` 한 줄을 낸다. 묶음 결과, 유효 여부와 사유, 바퀴·호출·토큰 수, 분석 실패, 분류 후보의 요약 길이와 유사도, 모델 이유, 잰 코드(`commit`, `src_tree`)와 설정 해시가 들어간다.
- `src/`는 바꾸지 않았다. 실제 LLM 스모크만 했고 본 측정은 아직 하지 않았다.

## 계획과 달라진 점

- **도구를 줄였다.** `l2_classify`에서 `search_similar_cases`를, `l2_investigate`에서 `count_siem`·`run_host_check`·`lookup_indicator`·ATT&CK/CVE·`search_similar_cases`를, `l2_report`에서 ATT&CK/CVE를 뺐다. 로컬 Qdrant의 개발 데이터나 외부 서비스를 읽지 않게 하고, 가짜 ELK가 집계(`count_siem`)를 흉내 내지 않기 때문이다. 두 버전에 똑같이 적용되지만 운영과는 다르다.
- **설정은 `config/default.toml`에 `config/local.toml`의 `[llm]`·`[agent]`만 얹는다.** 계획은 `[llm]`만 적었지만 로컬 `[agent.l2]`의 `reasoning_effort`가 모델에 맞춘 값이라 함께 쓴다.
- 분석 워커는 `build_worker(config)`로 만든 뒤 `_run`·`_clock`만 바꾼다(비공개 속성). 근거 발급(`issue`)과 `siem_tools`는 monkeypatch로 가짜 ELK에 연결한다.
- 바퀴 상한은 8이다(#442 전 코드는 5건에 5바퀴가 든다). 바퀴마다 시계를 `interval_seconds`만큼 앞으로 보낸다. 분류가 실패하면 재시도가 300초 뒤라 그 회차는 `classification_incomplete` 무효가 된다.
- 계획의 "테스트를 먼저 쓰고 실패 확인"은 적용하지 않았다. 구현 대상이 측정 테스트 자체다. 대신 가짜 모델로 배선을 확인했다(아래 "확인 방법").

## 다음 사람이 알아야 할 것

- **#442 전 코드를 재는 법.** 저장소 루트에서:
  ```bash
  git worktree add --detach ../0-Ticket-445-before 5a7612e   # 2162e44^1
  cp tests/test_l2_unanalyzed_candidate_llm.py ../0-Ticket-445-before/tests/
  cp tests/fixtures/l2/unanalyzed_candidate.json ../0-Ticket-445-before/tests/fixtures/l2/
  cp config/local.toml ../0-Ticket-445-before/config/
  ```
  그 폴더에서 `uv run --env-file <원래 저장소>/.env pytest …`를 돌린다. 출력의 `version`이 `before-442`인지 확인한다. `src`나 `config/default.toml`에 커밋하지 않은 수정이 있거나 `local.toml`이 없으면 테스트가 멈춘다.
- `.env`의 `ELK_URL`·`ELK_API_KEY`는 테스트가 가짜 값으로 덮어쓴다. 실제 ELK에는 요청이 가지 않는다.
- **두 버전을 동시에 돌리지 않는다.** 같은 Qdrant 컬렉션(`test_branch_445`)을 회차마다 지우고 만든다.
- **`null` 인자 보정.** 테스트는 `summarize_lookup()`에 넘기기 전에 `null` 인자를 뺀다(계획 "바뀐 점"). `src`가 고쳐지면 이 보정(`_without_null_arguments`)은 필요 없다. 이 측정은 고쳐진 뒤의 파이프라인을 잰 것이다.
- **판정에 세는 값.** Q4는 `wrong_merge`, Q5는 `split`만 센다. 한 회차에서 둘 다 참일 수 있다.
- **이 측정의 한계(결론을 쓸 때 함께 적는다).**
  - Q4의 두 공격은 제목·룰·공격 유형·출발지가 모두 달라, 요약 없이도 구별하기 쉬울 수 있다. 두 버전이 모두 잘 맞히면 "구조화 필드가 이미 다른 경우에는 차이가 구별되지 않음"으로 범위를 좁혀 적는다.
  - #442 전 쪽은 요약이 빈 후보가 들어간 회차를 버리므로, 운영에서 분석이 실패하는 경우를 뺀 낙관적인 값이다.
  - 가짜 ELK에는 정상 트래픽이 없다. `host_name`으로 조회하면 다른 공격의 로그가 결과의 큰 몫을 차지해, 분석 요약에 섞일 수 있다. 실제 ELK에서도 일어날 수 있지만 정도가 커진다.
  - 가짜 ELK는 문자열 필드를 대소문자 구분 없이 비교하고 `@timestamp`를 epoch 밀리초로 돌려준다.
  - 0건 조회도 분석을 통과시킨다. `siem_searches_with_hits`가 0이면 그 회차의 요약은 로그를 못 본 것이다.
  - 주소는 문서용 대역이라 모델이 시험 데이터로 읽을 수 있다.

## 확인 방법

- Opus 1차 리뷰를 반영했다. 샘플의 합성 데이터 표시 제거, 가짜 ELK의 index·CIDR 조건, 히트가 있는 검색 수 출력, `local.toml` 필수, `src_tree`·설정 해시 출력이다.
- 가짜 모델(저장소 밖 pytest 플러그인)로 두 버전을 한 회씩 돌려 배선을 확인했다. 실제 LLM 호출은 0회다.

  | 코드 | 바퀴 | 분석 | 분류 후보의 요약 | 근거 발급 |
  |---|---|---|---|---|
  | `5a7612e`(#442 전) | 5 | 5회 | 있음 | 5건 |
  | 이 브랜치(#442 후) | 1 | 1회 | 없음 | 5건 |

  BGE-M3 유사도는 Q4의 서로 다른 공격 사이 0.827(하한 0.7725), Q5 0.991~0.997이다.
- `PYTHONUTF8=1`로 `uv run ruff format --check .`, `uv run ruff check .` 통과. `uv run pytest`는 3624 통과·56 실패였고, 실패는 모두 `tests/ingest/unit/test_config.py`·`test_main_warnings.py`다. `config/local.toml`이 없는 worktree에서는 두 파일 58건이 통과한다(로컬 수집 설정 때문).

## 스모크 결과(2026-12-07, `gpt-6-luna`)

- **실제 L2 분석이 한 번도 요약을 만들지 못했다.** 두 버전 모두 `l2_report`까지 가지 못했다. 실패는 대부분 `missing_siem_query`이고 `evidence_id_error`가 일부 있었다.
- **원인(`missing_siem_query`).** `query_siem` 스키마는 모든 속성이 required이고 선택 인자는 null을 허용한다(`soc.tools.registry._json_schema`). 모델은 쓰지 않는 인자를 `null`로 보내고 Agent Log에도 그대로 남는다. `summarize_lookup()`(`src/soc/l2/analyze/worker.py`, #400)은 값이 `None`이거나 evidence 필터가 아닌 키(`rule_name` 등)가 있으면 그 조회를 버린다. 기록한 실제 인자를 그대로 넣으면 인정 0건, null만 빼면 1건이다. 기존 테스트의 샘플(`tests/fixtures/l2/lookup.json`)에는 null이 없어 통과한다.
- 로컬 개발 DB에서도 L2의 성공한 evidence 조회 94건이 모두 null 인자를 갖고 있었고, 분석 실패 기록에 `missing_siem_query`가 31건 있었다. 요약이 있는 Incident 5건이 어느 코드·모델로 만들어졌는지는 확인하지 않았다.
- #442 전 코드는 요약이 빈 후보 때문에 Q4·Q5 모두 4회 연속 무효가 되어 중단 규칙으로 멈췄다. #442 후 코드는 Q4·Q5 1회씩 유효였다.
- 분류 결과(참고, 판정에 쓰지 않는다): 10회 모두 맞게 묶었다(Q4 5회, Q5 5회). 분석이 실패해 모두 요약 없는 후보와 비교한 결과다.
- 비용: 진단 1회를 포함해 11회, 입력 917,644·출력 37,918 토큰.
- 로그: 저장소 밖(`smoke-after.log`, `smoke-before.log`, `smoke-diag-after-q5.log`).

## 보정 뒤 스모크(2026-12-07, `gpt-6-luna`)

두 버전 모두 Q4·Q5 1회씩 유효였고, 분석 실패와 실패한 에이전트 실행이 없었다. 네 회차 모두 맞게 묶었다. 본 측정의 10회에는 넣지 않는다.

| 코드 | 시나리오 | 바퀴 | 분류·조사·보고 실행 | 모델 호출 | 입력·출력 토큰 |
|---|---|---|---|---|---|
| #442 전 | Q4 | 5 | 4·5·5 | 22 | 138,057 · 8,136 |
| #442 전 | Q5 | 5 | 4·5·5 | 27 | 210,472 · 9,061 |
| #442 후 | Q4 | 1 | 4·2·2 | 10 | 55,447 · 3,274 |
| #442 후 | Q5 | 1 | 4·1·1 | 7 | 38,632 · 2,789 |

- #442 전 코드의 분류 후보 요약은 146~291자였고, #442 후는 비어 있었다.
- 첫 스모크(보정 전)의 분류 이유 가운데, 후보에 없는 "같은 출발지 IP"를 근거로 든 것이 Q5에서 보였다(그 회차의 묶음 결과는 맞았다).
- 본 측정 예상: 유효 10회씩이면 입력 약 440만·출력 약 23만 토큰, 모델 호출 약 660회, 40분 안팎(무효 재실행 제외).
- 로그: 저장소 밖(`smoke2-after.log`, `smoke2-before.log`).
