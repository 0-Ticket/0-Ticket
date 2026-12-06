---
issue: 440
date: 2026-12-06
owner: uptime-zero
supersedes: []
---

# L2 분류 입력, 출력 검증, 종료 조건 정리

## 목표

L2 분류에서 중복 입력을 줄이고 요약이 없는 후보 Incident도 관측 시각·목적지·탐지 정보로 비교할 수 있게 한다. 참고 Ticket ID 때문에 유효한 판정을 버리는 경우를 줄이고, 묶음 비교에서 승자가 한 명이면 저장 전 검증으로 넘어간다.

## 방법

1. **모델 입력에서 경로 중복과 이전 기록 제거.** 경로는 `candidates[].paths`에만 두고 후보마다 최대 5개를 전달한다. `graph`에는 `coverage`·`reason`·`phase`를 둔다. 분류 프롬프트는 `candidates[].paths`를 가리킨다. 모델 입력의 `context.ticket.details`는 통째로 빼므로 이전 `l2_branch` 기록과 L1의 `scenario`가 모두 빠진다. 워커의 진행 재개와 조사·화면에서 쓰는 저장 경로는 유지한다.
2. **후보 문맥 조회와 계산.** 후보 순위와 대표 Ticket을 정한 뒤 후보마다 문맥을 한 번 계산한다. 후보에 연결된 모든 Alert에서 `a.id`·`a.time`·`a.title`·`a.entities`와 OCSF의 `finding_info.types`·`finding_info.related_analytics`만 후보별 SQL 한 번으로 읽는다. 기존 `LIMIT 20`을 제거하고 정규화·중복 제거·상한 적용은 Python에서 한다. 저장 직전 재검증에서는 문맥을 조회하지 않는다. `max_incident_tickets`는 기존처럼 설정에 따라 가변이다.

   | 후보 필드 | 계산 규칙 |
   |---|---|
   | `first_seen_at`, `last_seen_at` | 연결 Alert 전체의 `a.time` 최솟값과 최댓값을 epoch 밀리초 정수로 보낸다. 현재 Alert 입력의 `time`과 같은 기준이다. 연결 Alert가 없으면 두 키를 생략한다. 기존 `duration_ms`는 유지한다. |
   | `target_hosts` | 연결 Alert 전체의 `host`/`target` 엔티티에 기존 정규화와 최대 10개 제한을 적용한다. |
   | `destinations` | 연결 Alert와 Incident의 `dst` 엔티티에서 도메인과 URL의 hostname을 취한다. IP 리터럴과 `target_hosts`에 이미 있는 값은 제외한다. URL의 사용자 정보·경로·쿼리·프래그먼트를 전달하지 않는다. 120자를 넘는 hostname은 생략한다. |
   | `attack_types` | `finding_info.types`의 공격 유형을 담는다. |
   | `detection_names` | `finding_info.related_analytics[].name`의 탐지 이름을 담는다. `finding_info.types`와 `finding_info.related_analytics`가 둘 다 없거나 빈 Alert에만 해당 Alert의 제목(`a.title`, `alert_title()`에서 파생)을 대신 담는다. |

   - 새 목록 세 개는 각각 최대 5개·항목당 최대 120자로 하고 빈 키는 생략한다. Alert는 관측 시각 내림차순, 동률이면 Alert ID순으로 처리한다. 중복을 제거한 뒤 상한을 적용한다. `destinations`에는 Alert의 값을 먼저 담고 Incident 엔티티로 보충한다.
   - 프롬프트에서 `destinations`는 관측된 통신 목적지로 설명한다. 사설 IP의 환경 비교에는 양쪽에 값이 있는 경우에만 기존 `target_hosts`를 사용한다. 값이 없거나 제한된 목록이 서로 다르다는 사실만으로 분리하지 않는다. 새 문맥은 기존 `task.data`와 모델 입력 가림 경로를 거친다.
3. **참고 Ticket ID 처리.** `existing`의 `similar_ticket_ids`는 실제 표시한 후보 경로와 대표 Ticket ID를 기준으로 필터링하고, 중복은 첫 등장 순서대로 제거한다. `new`에서는 빈 목록으로 처리한다. 분류·저장에는 `decision`과 `incident_id`를 사용한다. 모델 응답의 Agent Log 기록 방식은 유지한다. 계약의 `similar_ticket_ids.uniqueItems`와 `new` 조건의 `maxItems: 0`을 제거한다. 필수 배열, Ticket ID 형식, 판정과 Incident ID의 조합 검사는 유지한다. 후보 밖 Incident는 계속 거부하고 프롬프트는 `new`에서 빈 배열을 요구한다.
4. **단일 승자와 분류 재개.** 한 라운드의 묶음 검토를 마쳤을 때 누적 승자가 한 명이면 그 ID를 담은 `Decision(winner, "agent", None)`으로 `_finish()`를 호출한다. 마지막 묶음이 `new`여도 앞 묶음의 유일한 승자를 사용한다. 승자가 여러 명이면 기존 최종 비교를 진행한다. 저장 전 후보 재조회와 잠금 검증을 유지한다. `[l2.branch].max_candidates`는 2~5만 허용하고 기본값은 5로 둔다. 저장하는 `progress`에 분류 방식 버전과 묶음 크기를 기록한다. 둘 중 하나가 없거나 현재 값과 다르면 `progress`만 비우고 첫 묶음부터 검토한다. 실패 횟수는 유지한다.

## 바꿀 곳

- `src/soc/l2/branch/candidates.py`, `worker.py`, `decide.py`: 후보 순위와 문맥 조회, 입력 구성, 참고 목록 처리, 분류 종료 및 진행 재개.
- `src/soc/l2/config.py`, `src/soc/l2/prompts/l2_classify.md`: 묶음 크기 검증과 분류 지침.
- `contracts/branch_decision.schema.json`: 참고 목록 제약 완화. Python·TypeScript 생성 결과와 계약 샘플도 확인한다.
- `tests/fixtures/l2/`, `tests/fixtures/contracts/`, `tests/test_l2_decide.py`, `tests/test_l2_config.py`, `tests/test_l2_branch_batches.py`, `tests/test_l2_branch_db.py`, `tests/test_l2_scenarios.py`: 손으로 만든 샘플과 회귀 검사. 묶음 크기 1을 직접 쓰던 DB 테스트는 2 이상의 크기와 충분한 후보 수로 검사 목적을 유지한다.
- `docs/decisions.md`: 분류 방식(D-027)에 묶음 크기 범위와 단일 승자 종료를 기록한다. 개발 후 `docs/notes/440-l2-classification.md`에 검증 결과와 한계를 남긴다.

## 다른 코드와 맞물리는 곳

- L2 분류 모델 입력과 분류 프롬프트 해시가 바뀐다. Ticket 상세·Incident 상세 API와 L2 조사·보고 입력은 기존 모양을 유지한다.
- `branch_decision`은 L2 분류 출력 계약이다. 계약 원본에서 생성 결과를 갱신하고, 공통 실행기의 계약 검증과 분류 워커의 후보 검증을 모두 확인한다.
- `max_candidates = 1`을 사용한 환경은 배포 전에 2~5로 바꾼다. 이전 버전에서 저장한 진행은 위의 재개 규칙을 적용한다. DB 스키마와 환경변수는 추가하지 않는다.

## 범위 밖

- 연결 Ticket 즉시 색인과 분류 큐 소진 후 분석, 후보 간 Alert 일괄 조회, 그래프 경로 계산 최적화, 코드로 target host 겹침 계산, L2 조사·보고 프롬프트 수정.
- 기존 Alert 재정규화, 모델 입력 예산 변경, 현재 Ticket의 큰 Alert·Event 본문 때문에 생기는 예산 초과의 일반적인 해결. 같은 입력에서 예산 초과가 반복되면 기존 실패 한도에 따라 보류될 수 있다.
- 실제 모델의 분류 정확도 개선 측정. 자동 검사는 모델에 전달한 데이터와 분류 흐름을 확인한다.

## 완료 기준

- [ ] 후보 5개, 후보당 경로 5개, 새 목록을 상한까지 채우고 이전 분류 기록을 붙인 재시도 샘플에서 경로가 한 번만 전달되고 `context.ticket.details`가 없다. `first_call_size()`로 측정한 첫 호출은 64,000자 이하이다.
- [ ] 요약이 없는 후보도 관측 시각·목적지·유형·탐지 이름을 전달한다. 21번째 이후 Alert의 시각과 목적지가 반영된다. Alert 없는 후보의 두 관측 시각은 생략된다. URL은 hostname만 노출된다.
- [ ] Suricata의 탐지 이름과 ModSecurity의 공격 유형이 각각 남는다. 두 탐지 필드가 모두 없거나 빈 Alert에서만 그 Alert의 제목을 대신 쓰며, 한쪽 필드만 있는 경우에는 제목을 넣지 않는다.
- [ ] 형식이 유효한 미표시·중복 참고 ID나 `new`의 비어 있지 않은 참고 목록 때문에 유효한 판정이 폐기되지 않는다. 잘못된 판정 조합과 후보 밖 Incident는 거부된다. 실제 `run_task()` 계약 검증을 통과하는 경로를 검사한다.
- [ ] 후보 6개를 두 주기에 걸쳐 검토할 때 첫 묶음의 승자 한 명을 분류 호출 두 번으로 `_finish()`에 넘긴다. 이전 묶음 크기로 저장한 진행은 처음부터 검토하며 현재 버전·설정으로 저장한 진행은 이어진다. `max_candidates = 1`은 `ConfigError`로 거부된다.
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, 관련 `-m db`, `uv run python scripts/generate_contracts.py --check`, `frontend/`의 `pnpm contracts:check`가 통과한다.

## 토론으로 정한 것

- 경로는 후보에만 싣고 그래프에는 상태 메타데이터를 둔다. 입력 크기는 실제 첫 호출과 같은 기준으로 샘플에서 확인한다.
- 연결 Alert 전체를 필요한 열과 OCSF 경로만 조회한다. 관측 시각은 Incident 수명주기 시각으로 대체하지 않는다. `destinations`와 `target_hosts`의 용도를 구분하고, 공격 유형과 탐지 이름을 별도 목록에 담는다. 두 탐지 필드가 모두 비어 있을 때의 보조값은 해당 Alert 제목으로 정했다.
- 미표시·중복 참고 ID를 걸러내는 방식으로 하고, 워커 이전의 출력 계약도 함께 완화한다.
- 묶음 크기나 분류 방식이 달라졌을 때 기존 진행을 한 번 비워 앞 묶음의 승자가 누락되는 재개 경로를 막는다.

## 바뀐 점
