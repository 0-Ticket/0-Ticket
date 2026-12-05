---
issue: 432
date: 2026-12-05
owner: uptime-zero
plan: 432-evidence-stability.md
supersedes: []
---

# 근거 발급·발췌와 Agent Log 문자 처리

## 한 일

- 발급·발췌 조회에 튜플 커서를 지정했다. 빈 인용은 바로 반환하고, 발급 중 계약 위반이 난 문서는 실패 건수와 계약 경고를 남긴 뒤 건너뛴다.
- D-049 치환을 `soc.unstorable`에 모았다. `raw_records.original_text`는 원문으로 보존하고, 발급 Event에서 파생한 값에 치환을 적용한다.
- SIEM 조회 필드와 집계 버킷의 문자열 값은 각 핸들러가 길이를 재고 자르기 전에 치환한다.
- 모델 입력과 입력 예산 계산에 같은 UTF-8 처리를 적용한다. Agent Log는 비밀 가림 뒤에 치환하고 계약을 검사한다.

## 계획과 달라진 점

- `src/soc/agent/redact.py`도 고쳤다. 도구 값이 가림 전에 치환되는 경로에서도 기존 비밀 표시와 설정으로 읽은 비밀 값을 인식하도록 D-049 표현을 검사에 포함했다.

## 다음 사람이 알아야 할 것

- L1의 기본 커서는 `dict_row`이고, L2는 인용이 없을 때도 발급을 호출한다. Psycopg 3.3.7에서는 `conn.cursor(row_factory=tuple_row)`로 해당 조회의 행 형식을 지정한다. `conn.execute()`는 `row_factory` 인수를 받지 않는다.
- `soc.normalize.run`은 기존 호출에서 쓰는 D-049 함수와 예외 이름을 다시 내보낸다.
- D-049 치환은 원문에서 파생한 Event에 적용한다. 발췌는 저장된 JSON 원문을 역직렬화하므로 모델 입력에서도 UTF-8로 표현할 수 있는지 확인한다.
- SIEM 두 도구는 `aggregate`다. 핸들러와 레지스트리가 각각 길이를 검사하므로, 이미 한도를 맞춘 결과의 문자열을 더 길게 만들면 도구 실패가 된다.
- `records` 출력은 치환된 모델 표시 형식으로 한도를 계산한다. Agent Log는 원래 키를 기준으로 비밀을 가린 결과를 치환한다. 키가 겹친 객체는 원래 키를 보존해 로그 저장 단계의 충돌 검사가 값을 덮어쓰지 않고 실패하도록 한다.
- SIEM 테스트의 짝 없는 서로게이트는 이스케이프를 포함한 응답 본문으로 전달한다. HTTPX의 `Response(json=...)`는 역직렬화된 값을 UTF-8로 인코딩하다 먼저 실패한다.
- 모델이 도구 인자로 짝 없는 서로게이트를 내면 현재 Agents SDK가 인자를 읽어 호출 지문을 계산하는 단계에서, 기록기 훅보다 먼저 실패할 수 있다. 가짜 모델 종단 테스트는 SDK의 호출 처리를 통과하는 NUL 인자로 Agent Log 치환을 확인한다.
- SDK 구조 필드가 설정으로 읽은 비밀 값과 우연히 정확히 일치하는 경우의 가림은 기존 규칙을 따른다. 이 경우 모델 입력 필터가 보존한 구조 필드를 Agent Log의 쓰기 전 가림에서 가릴 수 있다.
- Windows에서는 일부 기존 테스트가 저장소의 UTF-8 파일을 기본 인코딩으로 읽어 `PYTHONUTF8=1`을 지정한다. MCP 재생 테스트가 만들어 쓰는 파이썬 문자열에 기본 임시 경로의 `\Users`가 들어가면 이스케이프 오류가 나므로, 검사 프로세스에 `PYTEST_ADDOPTS=--basetemp=…`로 별도 경로를 지정한다. DB 테스트에는 별도 임시 PostgreSQL을 사용한다.

- 실제 SIEM과 실제 모델의 연동은 사람이 확인한다. 아래 결과는 손 샘플, 가짜 모델, 로컬 PostgreSQL에서 확인한 값이다.

## 확인 방법

### 로컬 변경 전·후

변경 전 `14ab9c1`은 분리된 작업 트리에서, 구현 후 `e3ffe88`은 작업 브랜치에서 확인했다. Windows 로컬 환경과 테스트용 PostgreSQL 17.6에서 같은 기본 검사와 같은 DB 파일 선택을 사용했다. DB는 테스트마다 별도 임시 데이터베이스를 사용했다.

| 검사 | 변경 전 `14ab9c1` | 변경 후 `e3ffe88` |
|---|---|---|
| `uv run ruff format --check .` | 583개 파일 통과 | 587개 파일 통과 |
| `uv run ruff check .` | 오류 0건 | 오류 0건 |
| `uv run pytest` | 3,362건 통과, 0건 실패, 929건 미선택 | 3,387건 통과, 0건 실패, 933건 미선택 |
| 관련 DB 1차 (근거·Agent Log·정규화) | 77건 통과, 0건 실패, 634건 미선택 | 81건 통과, 0건 실패, 634건 미선택 |
| 관련 DB 2차 (L1·L2·L3) | 199건 통과, 0건 실패 | 199건 통과, 0건 실패 |
| 관련 DB 합계 | 276건 통과, 0건 실패 | 280건 통과, 0건 실패 |
| 동일 회귀 8건 (단위 4건, DB 4건) | 0건 통과, 8건 실패 | 8건 통과, 0건 실패 |

구현 후 `uv run ruff format .`에서 바뀐 파일은 0개였다. 기본 테스트와 관련 DB 테스트의 통과 건수가 각각 25건, 4건 늘어난 것은 새 테스트 추가분이다. 기본 테스트에서 변경 전 5건, 변경 후 12건의 경고가 있었다. 개발 중 가짜 모델에 전달한 결과와 PostgreSQL에 저장한 내용을 대조하는 확인 3건도 통과했다.

동일 회귀 비교는 변경 전의 기본·DB 검사가 끝난 뒤 별도 작업 트리에 변경 후 테스트 모듈 4개와 손 샘플 3개만 복사해 실행했다. 비교에 사용한 변경 전 구현은 `14ab9c1`이다. 아래 8건은 모두 수집과 테스트 준비를 마쳤고, 동작 검증 중 실패했다. 변경 후 같은 테스트에서 모두 통과했다.

| 회귀 사례 | 변경 전 실패 이유 |
|---|---|
| `dict_row` 근거 재사용과 발췌 (2건) | 두 조회에서 위치 인덱싱이 `KeyError`가 됐다. |
| 저장 가능한 Event 파생값과 원문 보존 (1건) | 저장 불가 문자가 Event 계약의 JSON 사전 검사에서 거부됐다. |
| 계약 위반 한 건만 격리 (1건) | `time: minimum` 위반이 전파돼 뒤의 정상 문서까지 처리하지 못했다. |
| 프로필을 첫 조회 전에 검사 (1건) | 잘못된 프로필로 DB 조회를 먼저 호출했다. |
| SIEM 조회 필드와 집계 버킷의 길이 계산 (2건) | NUL이 값에 남았고 조회 필드의 길이와 자르기 결과가 달랐다. |
| Agent Log의 키 충돌 처리 (1건) | 일반 계약 오류로 끝났고 치환 후 키 충돌을 구분하지 못했다. |

관련 DB 실행 명령은 다음과 같다. 두 번째에는 기본 프로필로 인용 0건을 처리하는 L2 워커 테스트가 포함된다.

```text
uv run pytest -m db tests/test_agent_log_db.py tests/test_agent_log_durability_db.py tests/test_agent_dev_l1_db.py tests/test_evidence_issue_db.py tests/normalize
uv run pytest -m db tests/l1/test_l1_judge_db.py tests/l1/test_l1_scenario_db.py tests/test_l2_report_evidence_db.py tests/test_l2_scenarios_db.py tests/test_l2_branch_db.py::test_analyze_worker_saves_artifact_proposals_and_incident_atomically tests/test_l3_hunt_db.py tests/test_l3_hunt_worker_db.py tests/test_l3_attempts_db.py tests/test_l3_intel_db.py
```
