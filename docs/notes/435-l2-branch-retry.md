---
issue: 435
date: 2026-12-05
owner: uptime-zero
plan: 435-l2-branch-retry.md
supersedes: [370-l2-ticket-candidates.md, 433-l2-branch-stability.md]
---

# L2 분류 장애 격리와 보류 일괄 재개

## 한 일

- 현재 revision의 연결 Ticket 색인 실패를 `index_failed`로 기록한다. 분류 시작과 저장 직전의 준비 검사에 같은 색인 조건을 적용한다.
- `provider_error`, `rate_limited`, `log_error`, Qdrant `StoreError`는 기존 `failures`를 유지한 채 `escalated`에서 재시도한다. 기존 실패 횟수에 넣는 오류에도 실패를 확인한 시각부터 재시도 간격을 적용한다.
- 대기는 저장된 분류 상세에 병합한다. 저장 직전 색인 확인이나 후보 재조회가 실패하면 `progress`를 비워 복구 뒤 다시 분류한다. 대기를 기록한 뒤 사유 코드·Ticket ID·다음 재시도 시각을 경고로 남긴다.
- 폴링은 재시도 시각이나 `updated_at`을 기준으로 순서를 정한다. `resume --all`은 L2 분류 보류 행을 재개하며 `--reason` 필터와 `--dry-run` 미리보기를 지원한다.

## 계획과 달라진 점

없음.

## 다음 사람이 알아야 할 것

- #433에서 잡은 연결 Ticket 기준의 준비 조건과 파생 색인 정합성 검사를 이어 쓴다. 실패한 연결 Ticket의 색인 job은 현재 워커가 다시 시도한다.
- 일괄 재개와 미리보기의 표준 출력은 `count`와 정렬된 `ticket_ids`를 담은 JSON 한 줄이다. 두 모드는 같은 보류 조건과 사유 필터를 적용한다.
- #436 이전 코드가 이미 저장한 끝난 진행은 과거 데이터에 남아 있을 수 있다. 이 상태로 L2 분류에서 보류된 행은 `resume --all --reason empty_batch --dry-run`으로 확인하고, 같은 명령에서 `--dry-run`을 빼서 재개할 수 있다.
- Windows 기본 테스트는 `PYTHONUTF8=1`과 `PYTEST_DEBUG_TEMPROOT`을 사용했다. 임시 루트를 레포의 `.pytest_cache`로 잡으면 기존 재생 AST 테스트의 문자열에 `C:\Users`의 `\U`가 들어가는 문제를 피한다.
- 검증에는 가짜 LLM과 로컬 PostgreSQL·Qdrant를 사용했다. 실제 운영 LLM·Qdrant의 장애와 복구는 사람이 확인할 항목이다.

## 확인 방법

- 변경 전 DB 테스트에서 `provider_error`의 재시도 시각이 처리 시작을 기준으로 기록되는 것을 확인했다. `linked` 색인 실패는 기존 실패가 2회인 다른 Ticket을 `held`로 바꿨다. 같은 테스트의 일반 색인 대기는 통과했다.
- 변경 전 CLI는 `resume --all --reason … --dry-run`을 인식하지 못해 argparse 종료 코드 2를 반환했다.
- 최종 `uv run ruff format --check .`, `uv run ruff check .`, `git diff --check`가 통과했다.
- 최종 기본 테스트 `uv run pytest -q --tb=short`에서 3,391건이 통과했다. 재생 AST 테스트의 Windows 경로 이스케이프 경고 2건과 가짜 SSH 서버의 종료 진단 메시지가 출력됐다. 종료 코드는 0이었다.
- `uv run --no-sync --env-file .env pytest -q --tb=short -m db`로 `test_l2_branch_db.py`, `test_lab_cycle_db.py`, `test_l2_scenarios_db.py`, `test_l2_report_evidence_db.py`를 실행해 126건이 통과했다. 색인 복구, 반복 의존성 장애와 재시도 시각, 폴링 순서, 일괄 재개의 필터와 쓰기 없는 미리보기를 확인했다.

### 마무리 재검증

변경 전 `469b7e2`와 변경 후 `a4136dd`를 같은 잠금 파일과 Python 3.13.15 환경에서 검사했다. 관련 DB·Qdrant 검사는 위 DB 파일 네 개와 `test_store_qdrant.py`를 사용했다.

| 검사 | 변경 전 | 변경 후 |
|---|---:|---:|
| Ruff 포맷·린트 | 수정 0개, 위반 0건 | 수정 0개, 위반 0건 |
| 기본 pytest | 3,387 통과, 0 실패, 946 제외 | 3,391 통과, 0 실패, 956 제외 |
| 관련 DB·Qdrant | 139 통과, 0 실패, 8 제외 | 149 통과, 0 실패, 8 제외 |
| 동일 #435 회귀 | 7 통과, 11 실패, 69 제외 | 18 통과, 0 실패, 69 제외 |

동일 #435 회귀에서는 변경 전 작업 트리에 테스트 파일 두 개와 손 샘플 한 개를 복사해 테스트 18건을 양쪽 구현에 실행했다. 변경 전 11건의 실패는 재시도·폴링·일괄 재개에서 기존 문제를 재현한 결과다. 상세 수치와 실행 로그는 로컬 `OneDrive/Desktop/.result/435/summary.md`에 정리했다.
