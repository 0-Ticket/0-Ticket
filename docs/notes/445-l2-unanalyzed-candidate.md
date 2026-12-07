---
issue: 445
date: 2026-12-07
owner: uptime-zero
plan: 445-l2-unanalyzed-candidate.md
supersedes: []
---

# 분석 요약 없는 후보와 비교하는 L2 분류를 실제 LLM으로 재는 테스트를 만들었다(측정 전)

## 한 일

- `tests/test_l2_unanalyzed_candidate_llm.py`(`llm` 마커, CI 제외)와 샘플 `tests/fixtures/l2/unanalyzed_candidate.json`을 추가했다. Q4(SQL 삽입 3건 + 경로 조작 2건, 출발지 다름)와 Q5(같은 SQL 삽입 5건, 출발지만 다름)를 임시 DB에 넣고 `[executor.l2]` 바퀴를 5건이 모두 연결될 때까지 돌린다.
- 분류와 분석은 `run_agent`를 그대로 부른다. SIEM만 테스트 안의 가짜 ELK(`httpx.MockTransport`)다. 가짜 ELK는 index·시간 범위·term 조건대로 걸러 돌려주고 호출 수에 제한이 없다.
- 회차마다 `[445] {json}` 한 줄을 낸다. 묶음 결과, 유효 여부와 사유, 바퀴·호출·토큰 수, 분석 실패, 분류 후보의 요약 길이와 유사도, 모델 이유, 잰 코드(`commit`, `src_tree`)와 설정 해시가 들어간다.
- `src/`는 바꾸지 않았다. 실제 LLM 측정은 아직 하지 않았다.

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
