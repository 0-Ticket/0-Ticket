---
issue: 409
date: 2026-11-30
owner: uptime-zero
supersedes: []
---

# 유사 사례 공유 객체가 태스크 키 설정에서 설치되지 않는 문제 고치기

## 목표

`[tools.allowed]`에 태스크 키만 있는 지금 설정(`config/default.toml`)에서도 `soc.similar.runtime.build_service`가 `SimilarService`를 만든다(`QDRANT_URL`이 있을 때). 그래서 L1·L2 run에 `search_similar_cases`가 다시 보이고, L1 판정 뒤 `ticket_verdicts` 색인이 다시 돈다.

## 방법

1. 원인: `build_service`가 `allowed.get(stage, [])`로 단계 키 `l1`·`l2`만 본다(#313 때 만든 그대로). #382(PR #398, 2026-11-27)가 키를 태스크 이름으로 바꾼 뒤(D-086) 기본 설정에 단계 키가 없어 항상 `None`이다.
2. 허용 검사를 runner(`tools/registry.py`의 `task if task in table else stage`)·`case_index/runtime.py`와 같은 규칙으로 바꾼다. L1·L2 태스크마다 그 태스크 키가 `[tools.allowed]`에 있으면 그 목록을, 없으면 단계 키(`l1`·`l2`)의 목록을 보고, 어느 하나에 `search_similar_cases`가 있으면 만든다.
3. L1·L2 태스크 목록은 `soc.agent.types.TASK_NAMES`에서 `l1_`·`l2_`로 시작하는 이름을 고른다(`l2_report` 포함). 튜플을 따로 적지 않아 태스크가 늘어도 이 파일을 고칠 일이 없다. 태스크의 단계는 이름의 접두어다.
4. 그 뒤(설정 읽기·임베더·저장소 생성, 실패 시 `None`과 종류만 로그)는 바꾸지 않는다.
5. 테스트를 먼저 쓴다(`tests/test_similar_text.py`). 경우별 설정은 테스트 안에 직접 적고, 하나는 `default_config_dir` fixture로 `config/default.toml`을 읽어 확인한다.

## 바꿀 곳

- `src/soc/similar/runtime.py`: `build_service`의 허용 검사, docstring
- `tests/test_similar_text.py`: 태스크 키·단계 키·섞인 설정·기본 설정 테스트
- `docs/notes/409-similar-service-task-keys.md`: 원인, `reindex` 안내, 운영 영향

## 다른 코드와 맞물리는 곳

없음. 함수 이름·인자·반환값, 설정 키, 공유 객체 이름(`similar`)은 그대로다. 공유 객체를 쓰는 쪽(`agent/executor.py`, `pipeline/__main__.py`, `l1/judge.py`, `tools/similar_cases.py`)과 `pipeline/check.py`는 바꾸지 않는다. `check.py`는 l3가 아닌 키를 모두 펼쳐 보므로 런타임이 만드는 경우를 빠뜨리지 않는다(더 넓게 보는 것은 해가 없다).

## 범위 밖

- 허용 검사를 공통 함수로 뽑아 `case_index`·`tools/aws.py`(#410)와 합치기
- `search_similar_cases`의 허용 태스크 바꾸기
- 유사 사례 검색·색인 동작 바꾸기
- 유사 사례·분류 임베더 인스턴스 합치기(D-084의 후속)
- 운영 환경에서 `reindex` 실행(담당자가 정한다)

## 완료 기준

- [ ] 기본 설정(태스크 키만 있음)에서 `build_service`가 `SimilarService`를 만든다(`QDRANT_URL`이 있을 때). `config/default.toml`을 읽어 확인하는 테스트가 있다
- [ ] 단계 키(`l1`·`l2`)만 둔 설정에서도 지금처럼 만든다
- [ ] L1·L2 태스크 어디에도 도구가 없거나 l3 키에만 있으면 만들지 않는다
- [ ] 태스크 키와 단계 키가 함께 있으면 태스크 키가 이긴다: 태스크 키에 도구가 없고 단계 키에만 있으면 만들지 않는다
- [ ] 위 테스트가 `tests/test_similar_text.py`에 있다
- [ ] `docs/notes/`에 원인, `uv run python -m soc.similar reindex` 안내(`--recreate` 불필요, `DATABASE_URL`·`QDRANT_URL` 필요), 고친 뒤 운영 영향(모델 약 2.27GB 다시 상주, 첫 L1 판정 지연)이 있다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest` 통과

## 토론으로 정한 것

- 이슈 완료 기준에 "태스크 키와 단계 키가 섞이면 태스크 키가 이긴다" 경우를 더했다. runner 규칙과 같은지 확인하려면 이 경우가 필요하다.
- L1·L2 태스크 목록은 `TASK_NAMES`에서 접두어로 고른다(이슈 문장대로, `l2_report` 포함).
- 샘플: `tests/fixtures/`에 새 파일을 두지 않는다. 바뀌는 것은 데이터가 아니라 설정 키 구조이고, 실제 배포 설정(`config/default.toml`)을 샘플로 쓰는 편이 어긋나지 않는다. 경우별 설정은 테스트 안에 적는다(#392 `tests/test_case_index_runtime.py`와 같은 방식).
- `reindex`는 point ID가 Ticket ID인 upsert라 같은 명령을 다시 돌려도 결과가 같다. 빠진 색인을 채우는 데 `--recreate`가 필요 없다.
- 고치면 `soc.agent`·`soc.pipeline`에 유사 사례용 BGE-M3 인스턴스가 다시 올라간다. D-084("상주 모델은 둘로 유지된다")의 설계로 돌아가는 것이지만, #398 이후 운영 프로세스는 하나로 돌았을 수 있어 기록에 남긴다.
- 머지 순서: draft PR #410(#397)보다 먼저 머지한다. 운영 회귀를 고치는 작은 수정이고 두 PR은 바꾸는 파일이 겹치지 않는다.

## 바뀐 점
