---
issue: 440
date: 2026-12-06
owner: uptime-zero
plan: 440-l2-classification.md
supersedes: []
---

# L2 분류 입력 정리, 후보 문맥 추가, 참고 ID 완화, 단일 승자 종료

## 한 일

- 분류 모델 입력에서 경로를 `candidates[].paths`(후보당 최대 5개)에만 두고 `graph`는 `coverage`·`reason`·`phase`만 담는다. `context.ticket.details`는 통째로 빼서 이전 `l2_branch` 기록과 L1 `scenario`가 모델에 가지 않는다. 워커의 진행 재개와 화면·조사에서 쓰는 저장 경로는 그대로다.
- 후보 순위를 정한 뒤 후보마다 `candidate_context()`가 SQL 한 번으로 연결된 모든 Alert(`LIMIT 20` 제거)에서 `id`·`time`·`title`·`entities`와 OCSF `finding_info.types`·`related_analytics`만 읽는다. 정규화·중복 제거·상한은 `summarize_alerts()`(순수 함수)가 한다. 저장 직전 재검증(`find_candidates(..., with_context=False)`)은 문맥을 조회하지 않는다.
- 후보 입력에 `first_seen_at`·`last_seen_at`(epoch 밀리초, Alert 없으면 생략), `destinations`, `attack_types`, `detection_names`가 생겼다. 새 목록은 5개·항목당 120자, 빈 키는 생략한다.
- `existing`의 참고 Ticket ID는 형식(계약)만 검사한다. 코드는 실제로 보여 준 경로 Ticket(후보당 5개 경로)과 대표 Ticket만 남기고 중복을 첫 등장 순서로 뺀다. `new`의 참고 목록은 무시한다. 계약에서 `uniqueItems`와 `new`의 `maxItems: 0`을 뺐다.
- 한 라운드가 끝났을 때 누적 승자가 한 명이면 마지막 묶음이 `new`여도 그 승자로 `_finish()`한다. 승자가 여럿이면 기존 최종 비교다. `max_candidates`는 2~5만 허용한다(묶음 크기 1이면 최종 비교가 줄지 않아 끝나지 않을 수 있다). `progress`에 `version`(`CLASSIFY_VERSION = 2`)과 `batch_size`를 저장하고, 없거나 다르면 `progress`만 비워 첫 묶음부터 한다(실패 횟수 유지).

## 계획과 달라진 점

- `Decision`에 `similar_ticket_ids: tuple[str, ...] = ()`를 더했다. 걸러 낸 참고 목록을 저장하지는 않지만(계획대로 Agent Log에만 남는다) 걸러내기 규칙을 테스트로 확인하려고 반환값에 둔다.
- `VectorCandidate`·`Candidate`에 문맥 필드를 평평하게 더했다(`first_seen_at`, `last_seen_at`, `destinations`, `attack_types`, `detection_names`). 기존 위치 인자(`target_hosts`)는 그대로다. `find_candidates`에 `with_context: bool = True`를 더했다.
- `attack_types`·`detection_names`·Alert 제목은 120자를 넘으면 자르고, `destinations`의 hostname은 120자를 넘으면 버린다(잘린 호스트명은 틀린 값이라서).
- 도메인·URL 모두 같은 규칙으로 hostname만 취한다. 공백·`/`·`?`·`#`·`@`·`\`가 남는 값은 hostname이 아니라 보고 버린다. IPv6 리터럴도 IP로 보고 뺀다. `destinations`에서 빼는 `target_hosts`는 모델에 보이는 상한 10개 값이다.
- `first_call_size()` 측정 샘플(후보 5개·경로 7개 중 5개 전달·새 목록 5개씩)은 25,672자(한도 64,000)다. 이전 분류 기록은 아예 입력에서 빠지므로 "이전 기록을 붙인 재시도" 입력도 같은 크기다(테스트가 `details`에 기록을 붙여 확인).
- D-027은 계획 커밋에서 이미 갱신돼 있어 `docs/decisions.md`는 더 바꾸지 않았다.
- 계획 밖이지만 사용자 요청으로 `tests/test_mcp_replay.py::test_script_is_never_executed`를 고쳤다. 테스트가 만드는 스크립트 문자열 두 곳(`system(...)`, `exec(...)`)이 raw 문자열이 아니라 Windows 경로의 `\U`가 유니코드 이스케이프로 읽혀 파싱에 실패했다. 두 곳을 raw 문자열로 바꿨고, 검사 내용(스크립트를 실행하지 않는다)은 그대로다. 경로에 역슬래시가 없는 Linux에서는 동작이 같다.

## 다음 사람이 알아야 할 것

- `max_candidates = 1`로 둔 배포 설정은 서버를 띄울 때 `ConfigError`가 난다. 배포 전에 2~5로 바꾼다. 이전 버전이 저장한 진행(`version` 없음)은 한 번 비워지고 첫 묶음부터 다시 검토한다(분류 호출이 더 든다).
- 후보마다 SQL이 한 번씩 나간다. 후보 수가 많으면(테스트에서 101건) 후보 수만큼 조회한다. 후보 간 일괄 조회는 계획의 범위 밖이다.
- `time` 컬럼은 `start_time`에서 파생된 값이라 현재 Alert 입력의 `time`과 같은 기준이다. 연결 Alert가 없는 후보(Incident에 Ticket이 있지만 Alert 행이 없는 경우)는 시각 키가 생략된다.
- `detection_names`에 제목이 들어가는 조건은 "types와 related_analytics가 둘 다 없거나 빈 목록"이다. 한쪽에 값이 있으면 제목은 넣지 않는다. 두 필드의 항목이 문자열·`name`이 아니어서 걸러지면 목록이 비어도 제목으로 보충하지 않는다.
- Windows(CRLF 자동 변환) 작업 트리에서는 `frontend/`의 `pnpm contracts:check`가 모든 생성 파일 줄바꿈 차이로 실패한다(이 이슈와 무관한 기존 현상). `--ignore-cr-at-eol` 기준 차이는 `contract-branch_decision.ts` 한 줄뿐이었고 그 파일만 다시 생성해 커밋했다. CI(Linux)에서 확인한다. 같은 이유로 `pnpm lint`(Prettier)도 109개 파일에서 실패하지만 `contract-branch_decision.ts`는 목록에 없다. `pnpm test`(262 passed)와 `pnpm build`는 통과했다.
- 실제 모델의 분류 정확도는 측정하지 않았다. 자동 검사는 모델에 전달한 데이터와 분류 흐름만 본다.

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`: 통과.
- `uv run pytest`: 3,424 passed, 960 deselected(`test_mcp_replay` 수정 뒤, Windows).
- `uv run pytest -m db tests/test_l2_branch_db.py tests/test_l2_scenarios_db.py`: 통과(새 DB 테스트 3개 포함: 25개 Alert 문맥, 모델 입력·재검증 무조회, 진행 초기화와 실패 횟수 유지).
- `uv run python scripts/generate_contracts.py`로 Python·TS 생성 결과를 갱신. `tests/test_contracts*.py` 429 passed.
- 전체 `uv run pytest -m db`: 915 passed(구현 전 911). `-m qdrant`: 35 passed(변화 없음). `generate_contracts.py --check`: 통과.
- 구현 전·후 측정(가짜 LLM, 로컬 스크립트, 커밋하지 않음):

  | 항목 | 전 | 후 |
  |---|---|---|
  | 재시도 샘플(후보 5 × 경로 5, 이전 기록 포함, 후에는 새 목록을 5개 × 120자로 채움)의 `first_call_size()` | 74,043자 | 38,907자 |
  | 같은 경로가 입력에 나오는 횟수 | 9 | 3(후보 경로 안의 노드·엣지) |
  | 참고 ID 응답 8가지 중 기대와 같은 처리 | 5/8 | 8/8 |
  | 후보 6개, 첫 묶음만 승자일 때 `_finish()`까지 분류 호출 | 3 | 2 |
  | 묶음 크기 1로 저장한 진행을 5로 재개 | 앞 승자 누락, `new` | 처음부터 검토, 승자 유지 |
  | 21~25번째 Alert에만 있는 host·목적지 | 반영 안 됨 | 반영 |
- 주요 테스트: `tests/test_l2_candidate_context.py`, `tests/test_l2_decide.py`(실제 `run_task()` 계약 검증 경로 포함), `tests/test_l2_branch_batches.py`(6개 후보 두 주기·진행 초기화).
