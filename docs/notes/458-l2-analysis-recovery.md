---
issue: 458
date: 2026-12-08
owner: uptime-zero
plan: 458-l2-analysis-recovery.md
supersedes: []
---

# L2 분석 실패·복구 안정화

## 한 일

- `issue()` 직후 조사 산출물과 재사용 기준을 L2 전용 체크포인트에 저장하고, 보고 취소·실패 뒤 같은 기준이면 DB에서 근거 문맥을 다시 읽어 `l2_report`부터 재개한다. 크기 제한은 `[agent.l2].max_input_chars`를 쓰며 기본값은 64,000자다.
- 0203 마이그레이션으로 Incident당 한 체크포인트 행을 추가했다. `soc_agent_reader` 권한은 주지 않는다. 발췌 본문·이전 Artifact·자산·Incident 전체는 저장하지 않는다.
- 저장 계약과 후속 처리 오류를 안정된 코드로 실패 기록한다. 현재 시도에서 runner를 호출하지 않았으면 `run_id`는 `null`이고, runner가 만든 `run_id`가 있으면 모델 입력 전에 멈춘 경우에도 실패 기록에 보존한다. 성공·실패 결과에는 현재 시도의 `unreadable_tickets`를 기록한다.
- 입력 기준·라운드가 바뀐 오래된 워커는 최신 체크포인트를 저장·삭제하지 않는다. Ticket이 보고 중 추가되고 새 체크포인트가 예약되지 않은 경우에는 기존처럼 보고 결과를 저장하고 Incident를 `analyzing`으로 둔다.
- `l2_report`에는 빈 타임라인 또는 인용 가능한 근거 ID가 없을 때 `inconclusive`를 선택하라는 지침을 추가했다.
- 독립 코드 검토에서 발견된 run ID 재사용, stale 체크포인트 삭제 경쟁, 입력 키 검증 예외, 크기 기본값 누락을 보완했다. 단위 4건·DB 35건의 회귀 케이스를 추가했다.

## 계획과 달라진 점

- `runner.py`는 최종 변경에 포함하지 않았다. runner를 호출하기 전 실패만 `run_id: null`로 기록하며, 모델 입력 전에 실패해도 runner가 발급한 ID는 보존한다.
- 계획의 `tasks.py`는 수정하지 않았다. 기존 `make_report_task()` 인자로 재구성한 DB 문맥과 체크포인트 산출물을 전달할 수 있어 재개 조립을 `worker.py`에 유지했다.

## 다음 사람이 알아야 할 것

- 이 작업 환경에는 로컬 `.env` 파일이 없었다. 이미 실행 중이던 Docker Compose의 PostgreSQL 컨테이너에서 환경을 현재 셸에만 전달해 `docker compose up -d --no-recreate`와 DB 테스트를 실행했다. DB 값은 파일과 로그에 저장하지 않았다.
- Windows 기본 `cp949` 인코딩에서는 UTF-8 fixture JSON을 읽는 중 테스트 수집 오류가 났다. `PYTHONUTF8=1`로 다시 실행했다.
- 로컬 작업 트리의 전체 테스트에서는 `tests/ingest/unit/test_config.py`와 `tests/ingest/unit/test_main_warnings.py`의 56건이 기준·사후 실행에서 같은 이름으로 실패했다. 추적 기본 설정은 ingest source 7개지만 무시 파일 `config/local.toml`이 1개로 덮어쓴다. 사용자 파일은 수정하지 않았고, 해당 파일이 없는 임시 clean checkout의 전체 pytest는 통과했다.
- 개별 회귀 케이스로 크기 상한과 정확히 같은 입력, Agent Log SELECT 자체의 예외, 자산·이전 Artifact 본문 재조회는 분리하지 않았다. 크기 초과, Agent Log 결과 검증 오류, 실제 발췌 재조회와 이전 Artifact ID 변경은 확인한다. DB 전체 장애 중 실패 저장은 계획 범위 밖이다.
- 체크포인트 저장과 입력 재검증은 Incident 행 잠금 중 `read_context()`를 호출한다. 자산 조회의 statement timeout은 5,000ms이므로 경합이 있을 때 잠금 시간이 길어질 수 있다.

## 확인 방법

기준(구현 전)과 사후 결과:

| 검사 | 결과 |
|---|---:|
| Docker Compose PostgreSQL·Qdrant | 실행 중 / 실행 중 |
| `uv run ruff format --check .` | 통과 / 통과, 649개 파일 |
| `uv run ruff check .` | 통과 / 통과 |
| `PYTHONUTF8=1 uv run pytest tests/test_l2_analyze.py tests/test_agent_prompts.py` | 109 통과 / 113 통과, 1.89초 |
| `PYTHONUTF8=1 uv run pytest -m 'db and not qdrant' tests/test_l2_branch_db.py tests/test_l2_report_evidence_db.py tests/test_db_tables.py` | 172 통과, 1 제외, 87.70초 / 207 통과, 1 제외, 115.43초 |
| `PYTHONUTF8=1 uv run pytest` (현재 로컬 설정 포함) | 3,856 통과, 56 실패, 1,042 제외, 85.86초 / 3,860 통과, 56 실패, 1,077 제외, 84.68초 |
| `PYTHONUTF8=1 uv run pytest` (임시 clean checkout, 로컬 설정 없음) | — / 3,916 통과, 1,077 제외, 92.84초 |

전체 DB 마커(`uv run pytest -m db`) 실행은 66%에서 중단했다. 이 명령은 Qdrant 마커가 함께 붙은 테스트도 선택해 `tests/test_case_index_qdrant.py`의 4건이 설정 오류로 실패했고 이후 L3 영역의 장시간 실행이 이어졌다. PostgreSQL 관련 기준·사후 결과는 Qdrant를 제외한 위의 명령으로 확인했다.

기준·사후·clean checkout 로그는 저장소 밖 임시 폴더에 보존했다. DB 접속 정보는 로그에 남기지 않았다.

Final clean worktree run at commit 3e03c4a: 3,916 passed, 0 failed, 1,077 deselected in 92.84s (exit code 0).
