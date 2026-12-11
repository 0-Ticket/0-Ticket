---
issue: 464
date: 2026-12-11
owner: Pandyo
plan: 464-executor-concurrency.md
supersedes: []
---

# 실행기 L1 판정·L2 분석을 단계별 설정 수만큼 동시에 처리

## 한 일

- `[executor.l1]`·`[executor.l2]`에 `concurrency`(기본 1, 1 이상 `poll_limit` 이하 정수)를 더했다. 다른 값은 설정 오류(종료 코드 2)다.
- 워커 클래스에 `concurrent = True`가 있는 것(L1 판정 `l1_judge`, L2 분석 `l2_analyze`)만, 값이 2 이상일 때 라운드 안에서 `poll`로 받은 ID를 데몬 작업 스레드 N개가 나눠 처리한다. 모두 끝나야 다음 워커·다음 라운드로 간다. L2 분류·Case 색인과 값 1은 지금과 같은 경로(단계 스레드에서 차례로)다.
- 작업 스레드마다 이벤트 루프를 만들어 단계가 기억하고, 종료 때 단계 루프와 함께 전부 취소한다. 종료 신호 뒤에는 새 건을 가져가지 않는다. 격리하지 않는 `BaseException`은 단계를 죽은 것으로 표시한다(원래 예외 종류 이름이 남는다).
- 같은 건 막기: `src/soc/agent/claim.py`의 `try_claim`이 handle 연결에서 `pg_try_advisory_lock(종류, hashtext(ID))`를 부른다(알럿 46401, Ticket 46402, Incident 46403). 못 잡으면 아무것도 하지 않고 끝낸다.
- 429: L1 판정과 L2 분석(조사·보고)의 `rate_limited`는 실패로 세지 않고 다음 라운드에 다시 한다. 같은 건 연속 10회째에 경고 로그(ID·횟수)와 일반 실패 1회. 다른 결과·예외는 0으로, 취소는 그대로.

## 계획과 달라진 점

- 이슈 완료 기준 "잡은 채로 프로세스가 죽은 건이 재기동 후 다시 처리"는 계획대로 "다른 연결이 lock을 쥔 건은 건너뛰고, 그 연결이 끊기면 처리한다" 테스트로 대신했다.
- 기존 테스트 두 개(`tests/l1/test_l1_judge_db.py`의 `test_concurrent_alert_decisions_create_one_ticket`, `test_concurrent_failures_do_not_lose_attempts`)는 두 handle이 모델 호출 안에서 `Barrier`로 만나게 했다. lock 뒤로는 둘째 handle이 모델까지 가지 않아 만날 수 없다. 지우지 않고 "lock을 잡은 하나만 실행·실패 기록" 기대로 바꿨다.
- `StageSettings`에 `concurrency` 필드를 기본값 1로 맨 뒤에 더했다(위치 인자로 만드는 곳이 `executor.py` 하나뿐).
- 개발 순서: 절차(`prompts/dev.md` 5단계)는 테스트를 먼저 쓰고 실패를 확인하라고 하지만, 이번에는 코드를 먼저 쓰고 테스트를 뒤에 썼다. 대신 HEAD(3493899) 임시 작업 트리에 새 테스트만 옮겨 돌려, 실행기 단위 테스트 13개 중 9개가 실패하고(남은 4개는 기본값 1·예외 격리·단계 죽음·라운드 순서처럼 이전에도 맞던 동작) DB 테스트 두 파일은 `soc.agent.claim`이 없어 모이지 않는 것을 확인했다.

## 다음 사람이 알아야 할 것

- lock은 handle이 연 연결의 세션에 걸리고 연결을 닫으면 풀린다. 연결 풀을 넣으면 반환 전에 `pg_advisory_unlock`을 불러야 한다(`claim.py` 설명).
- L1 handle 안에서 예외가 나면 첫 연결이 닫혀 lock이 풀린 뒤 새 연결로 실패를 기록한다(기존 구조). 그 짧은 틈에 다른 프로세스가 같은 건을 잡을 수 있다. 실패 기록은 행 잠금으로 직렬화되어 횟수는 잃지 않는다.
- L2 보고 단계의 429(즉시 1회 재시도 뒤에도)는 실패로 세지 않고 다음 라운드에 다시 한다. #460의 조사 체크포인트가 저장돼 있으면 다음 라운드는 보고만 다시 한다(체크포인트가 크기 초과로 저장되지 않았으면 조사부터).
- 429 횟수는 프로세스 메모리에 있어 재기동하면 0이다. `soc.agent`와 `soc.pipeline`을 함께 띄우면 각자 센다.
- `concurrency`는 모든 단계 표에서 읽고 검사하지만 `concurrent = True`인 워커(L1 판정, L2 분석)에만 효과가 있다.
- 한 프로세스 안에서는 한 번의 poll이 같은 ID를 두 번 주지 않으므로, 같은 건이 두 번 처리될 위험은 프로세스 사이(`soc.agent`와 `soc.pipeline`을 함께 띄울 때)다. 테스트는 다른 연결이 lock을 쥔 경우와 두 handle이 동시에 들어온 경우로 이를 대신한다.
- 실제 모델 경로(`run_agent`)는 run마다 OpenAI 클라이언트를 만들고 닫아 작업 스레드끼리 나누는 비동기 클라이언트가 없다. 다만 여러 작업 스레드가 동시에 부르는 공유 객체가 생겼다: L1 판정 뒤 유사 사례 색인(임베더·Qdrant 저장소), AWS 임시 자격증명. 테스트는 가짜 모델로만 돌렸고 동시 2 이상에서 이 객체들을 실제로 함께 부르는 확인은 서버 손 확인에 맡긴다.
- 같은 종류에서 `hashtext`가 겹치는 두 ID는 한쪽이 그 라운드를 건너뛴다(다음 라운드에 다시 잡는다).
- 남은 일(서버에서 손으로 확인): 시나리오 3개를 동시에 실행해 동시 수 1과 2(또는 3)를 비교한 표. 첫 Incident 생성~마지막 보고서 생성 시간(DB 시각), 라운드별 처리 건수(`round stage=… polled=… handled=…` 로그), `rate_limited` 건수, 상한 도달 건수(`연속 rate_limited 상한` 경고), `provider_error` 건수. 분류·분석 분리(B)를 후속으로 할지 판단 근거도 이 표에 적는다. 이 개발 환경에서는 하지 못했다.

| 동시 수 | 첫 Incident~마지막 보고서 | 라운드별 처리 건수 | rate_limited | 상한 도달 | provider_error |
|---|---|---|---|---|---|
| 1 | (서버 확인 전) | | | | |
| 2 또는 3 | (서버 확인 전) | | | | |

## main(#460) 병합

- 2026-12-11 `origin/main` 9cbce82(#460, L2 분석 복구)를 이 브랜치에 merge했다(rebase 아님). 충돌은 `src/soc/l2/analyze/worker.py` 하나다.
- 합친 방식: #460의 `handle` 본문(FOR UPDATE 트랜잭션 안 문맥 읽기, 체크포인트 재사용·저장, `unreadable_tickets`, 새 `_save_failure` 인자)을 그대로 `_analyze`로 옮기고, #464 변경만 다시 얹었다. 연결 직후 advisory lock(못 잡으면 아무것도 안 함), 조사·보고의 `cancelled`·`rate_limited` 반환 표식, 이를 보고 429 횟수를 0으로 돌리는 바깥 `handle`, `concurrent = True`.
- 두 잠금의 관계: advisory lock은 세션 단위로 handle 전체를 쥐고, #460의 `FOR UPDATE`는 트랜잭션마다 행을 쥔다. 같은 연결에서 순서가 늘 advisory lock → 행 잠금이라 서로 막지 않는다.
- 공통 계약(스키마·테이블)은 바꾸지 않았다. `docs/decisions.md`는 main이 건드리지 않아 번호 충돌이 없다(D-105·D-106 그대로).
- 새 테스트: `test_rate_limited_report_keeps_the_checkpoint_and_next_round_reports_only`(보고 429 뒤 체크포인트가 남고 다음 라운드는 보고만 부른다).
- #460 테스트 5건(`tests/test_l2_branch_db.py`의 `test_repeat_investigation_cannot_overwrite_a_checkpoint_from_another_worker` 2건, `test_old_report_cannot_consume_another_workers_newer_checkpoint` 3건)은 첫 워커의 run 안에서 같은 Incident에 둘째 워커 handle을 불러 경쟁을 흉내 낸다. lock 뒤로는 둘째 handle이 아무것도 하지 않아 실패했다. assert는 그대로 두고, 안쪽 "다른 워커" 호출만 `handle_without_lock`(그 호출 동안만 `try_claim`이 True)으로 감쌌다. lock을 쥐지 않은 작업(구버전 프로세스, 연결이 끊긴 뒤의 틈)에 대한 #460 체크포인트 방어를 계속 검사하기 위해서다. lock이 있을 때 둘째 handle이 건너뛰는 것은 #464 테스트(`test_same_incident_is_analyzed_once_by_two_concurrent_handles`, `test_incident_locked_by_another_connection_…`)가 그대로 검사한다.

## 확인 방법

- `uv run pytest tests/test_agent_executor_concurrency.py`: 기본값 1, 틀린 값 설정 오류, 분석 동시 3에서 같은 단계 분류는 최대 1건, 라운드는 동시 작업이 모두 끝난 뒤 다음 워커로, 한 작업의 예외가 다른 작업·다른 단계를 멈추지 않음, 작업 스레드의 `KeyboardInterrupt`는 단계 죽음, 종료 때 동시 run 3개 모두 `cancelled`·남은 건 시작 안 함, 동시 가짜 run 2개의 Agent Log·사용량(`tokens_in`·`tokens_out`)이 run별로 섞이지 않음(`tests/fixtures/agent/concurrent_runs.json`).
- `uv run pytest -m db tests/l1/test_l1_concurrency_db.py tests/test_l2_analyze_concurrency_db.py`: 다른 연결이 lock을 쥔 Alert·Incident는 건너뛰고 연결이 끊기면 처리, 동시에 들어온 두 handle 중 하나만 모델 호출, 429 연속 9회는 실패 0·10회째 1·다시 0부터, 다른 결과가 횟수를 0으로, 취소·예외 뒤 다음 poll에 다시 나옴, 실행기 L1 동시 2에서 종료하면 두 run 모두 취소·대기 상태 유지, 같은 공격 Ticket 5건(`tests/fixtures/l2/same_attack_burst.json`)을 L2 동시 3으로 돌려도 Incident 하나.
