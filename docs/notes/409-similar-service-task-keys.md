---
issue: 409
date: 2026-11-30
owner: uptime-zero
plan: 409-similar-service-task-keys.md
supersedes: []
---

# 유사 사례 공유 객체가 태스크 키 설정에서도 설치된다

## 한 일

- **원인.** `soc.similar.runtime.build_service`가 `[tools.allowed]`의 단계 키 `l1`·`l2`만 봤다(#313 때 만든 그대로). #382(PR #398, 2026-11-27 머지)가 키를 태스크 이름으로 바꾼 뒤(D-086) `config/default.toml`에는 단계 키가 없어서, 이 함수가 늘 `None`을 돌려줬다. 그래서 L1·L2 run에서 `search_similar_cases`가 숨겨졌고(`requires_service`), `l1/judge.py`가 L1 판정을 `ticket_verdicts`에 색인하지 않았다.
- **고친 것.** 허용 검사를 runner(`tools/registry.py`)·`case_index/runtime.py`와 같은 규칙으로 바꿨다. L1·L2 태스크마다 태스크 키가 있으면 그 목록을, 없으면 단계 키(태스크 이름의 접두어)의 목록을 본다. 태스크 목록 `TASKS`는 `soc.agent.types.TASK_NAMES`에서 `l1_`·`l2_`로 시작하는 이름이다(`l2_report` 포함).
- 공유 객체를 쓰는 쪽(`agent/executor.py`, `pipeline/__main__.py`, `l1/judge.py`, `tools/similar_cases.py`)과 `pipeline/check.py`는 바꾸지 않았다.

## 계획과 달라진 점

없음.

## 다음 사람이 알아야 할 것

- **빠진 색인은 재색인 명령으로 채운다.** #398 이후 L1 판정은 `ticket_verdicts`에 색인되지 않았을 수 있다. 운영 환경에서 돌릴지는 담당자가 정한다.
  - 명령은 `uv run python -m soc.similar reindex`이고, 환경변수 `DATABASE_URL`·`QDRANT_URL`이 있어야 한다.
  - `--recreate`는 필요 없다. 판정이 있는 Ticket을 모두 Ticket ID를 point ID로 upsert하므로 다시 돌려도 결과가 같고, 빠진 것만 새로 생긴다.
  - 출력은 `processed=… succeeded=… skipped=… failed=…` 건수뿐이다. `failed`가 0이 아니면 경고 로그(예외 종류)를 본다.
  - 고친 버전을 배포한 **뒤에** 돌린다. 그 전에 돌리면 배포 전까지의 판정이 다시 빠진다.
- **고치면 상주 메모리가 다시 늘어난다.** `python -m soc.agent`와 `python -m soc.pipeline`에 유사 사례용 BGE-M3 인스턴스(약 2.27GB)가 다시 올라간다. 분류·Case 색인 임베더와는 별개 인스턴스다. D-084의 "상주 모델은 둘로 유지된다"라는 원래 설계로 돌아가는 것이지만, #398 이후 운영 프로세스는 하나로 돌았을 수 있다. 모델은 처음 임베딩할 때 올라가므로 배포 뒤 첫 L1 판정이나 첫 검색이 느릴 수 있다.
- **`config/local.toml`은 태스크 키로 덮어써야 한다.** 단계 키 `l1`·`l2`에 도구를 넣어도, 기본 설정에 태스크 키가 있어서 그 태스크에는 반영되지 않는다(#382 기록의 "태스크 키가 이긴다"와 같다).
- **허용 검사가 세 곳에 따로 있다.** `similar/runtime.py`, `case_index/runtime.py`, 그리고 draft PR #410의 `tools/aws.py`가 같은 규칙을 각자 구현한다. 공통 함수로 합치는 일은 이번 범위 밖이다(계획 "범위 밖").
- **샘플 파일을 따로 두지 않았다.** 바뀐 것이 데이터가 아니라 설정 키 구조라서, 경우별 설정은 테스트 안에 적고 실제 `config/default.toml`을 샘플로 읽는다(계획 "토론으로 정한 것").

## 확인 방법

- 테스트를 먼저 쓰고 구현 전에 실패를 확인했다(7개 실패: 태스크 키 경우 5개, 섞인 설정 1개, 기본 설정 1개). 단계 키 대체 경우는 구현 전에도 통과했다.
- `tests/test_similar_text.py`
  - `test_service_is_built_when_an_l1_or_l2_task_allows_the_tool`: 태스크 키 5개 각각, 태스크 키가 없는 태스크의 단계 키 대체
  - `test_service_is_not_built_when_no_l1_or_l2_task_gets_the_tool`: 빈 설정, 도구 없음, l3 키에만 있음, 모든 L1·L2 태스크 키가 비어 있고 단계 키에만 있음(태스크 키가 이김)
  - `test_the_default_config_installs_the_service`: `default_config_dir`로 `config/default.toml`을 읽어 설치되는지 확인
  - 기존 단계 키 테스트는 그대로 통과한다
- `uv run ruff format --check .`, `uv run ruff check .`: 통과
- `uv run pytest`: 2869 passed, 889 deselected
- 운영 환경에서 `reindex`는 돌리지 않았다
