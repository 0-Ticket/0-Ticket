---
issue: 466
date: 2026-12-11
owner: Interludeal
supersedes: [245-l3-hunt-executor.md]
---

# 수동 L3 헌팅 명령을 실행기와 같은 준비로 돌리고, run 뒤 예외로 같은 Hunt를 되풀이 검증하지 않게 하기

## 목표

`uv run python -m soc.l3 hunt`가 실행기와 같은 준비(근거 발급 설정, 도구 공유 서비스, 기동 도구 검사)를 거친다. 검증 run 뒤에 예외가 나면 시도 1회로 세고 예외 종류만 남겨, 같은 Hunt를 `max_attempts`를 넘겨 다시 검증하지 않는다.

기준 커밋은 `a8d610d`다. 이슈의 F1~F3는 `9cbce82`에서 가짜 연결·가짜 실행으로 재현했고, 그 뒤 `src/soc/l3/`는 바뀌지 않았다.

## 방법

### 1. 공통 준비 (`soc.agent.executor`)

- `check_tools(config, stages=None)`: `None`이면 지금처럼 `[executor]`에서 켠 단계를 보고, 값을 주면 그 단계만 본다(`[executor]`를 읽지 않는다).
- `prepare_tools(config, stages=None) -> str | None`: `check_tools` → 유사 사례 서비스 → Case 검색 서비스 → AWS 서비스 순서로 준비한다. 검사가 실패하면 문구를 돌려주고 아무것도 설치하지 않는다. `ToolConfigError`는 올린다.
- `main`은 지금의 검사와 설치 세 번을 `prepare_tools(config)` 호출 하나로 바꾼다. 기동 순서와 종료 코드는 그대로다.
- 파이프(`soc.pipeline`)는 L3를 돌리지 않으므로 바꾸지 않는다.

### 2. 수동 명령 진입점 (`soc.l3.__main__`)

- 순서: LLM 설정 확인(지금처럼 맨 앞) → `load_full_config()` 한 번 → `prepare_tools(config, stages=("l3",))` → `run_hunt(config, …)`.
- 도구 검사는 `[executor]` 설정과 관계없이 `l3`를 본다.
- 검사 실패와 `ToolConfigError`는 `도구 설정 오류: …`로 종료 코드 2, 설정 파일을 읽지 못하면 종료 코드 2다.
- 준비 호출은 `run_hunt`가 아니라 여기에 둔다. `run_hunt`를 부르는 테스트가 전역 서비스를 등록하지 않게 하기 위해서다.
- 유사 사례 서비스도 함께 만들어지지만 L3 도구는 쓰지 않는다. 임베더 모델은 처음 쓸 때만 올라간다.

### 3. 명령 본체 (`soc.l3.hunt.command`)

- `run_hunt`의 첫 인자를 `[l3]`에서 전체 설정으로 바꾼다. `soc.l3.config.load_config`는 다른 곳(API, 수집, 테스트)이 써서 남긴다.
- 검증기는 `build_worker(config, database_url=…, run=…, clock=…)`로 수집 전에 만든다. 설정 오류(`ConfigError`, `ToolConfigError`)는 종료 코드 2다.
- 검증 루프는 Hunt마다 `Exception`(`psycopg.Error` 포함)을 잡고 다음 Hunt로 간다. 끝에 `검증 오류: N건(<예외 종류> 건수)`를 stderr에 내고, 지금의 건수 줄을 낸 뒤 종료 코드 1이다. Hunt ID와 예외 메시지는 출력하지 않는다.
- DB가 죽었으면 마지막 건수 조회에서 지금의 `DB 오류(…)` 줄이 나온다. 일반 run 실패(`provider_error` 등)는 지금처럼 종료 코드에 영향이 없다.

### 4. 검증기 (`soc.l3.hunt.verify`)

**만들기.** `build_worker(config, *, database_url=None, run=run_agent, clock=…)`. 실행기는 지금처럼 `build_worker(config)`로 부른다.

- `[tools.siem] evidence_siem_profile`이 없으면 `ConfigError`(지금과 같다). 수동 명령도 종료 코드 2다.
- `[tools.confirmed_cases]`를 `SEARCH_CONFIRMED_CASES.check_config`로 한 번 읽는다(`shape_input_case`와 같은 설정 함수다). 도구를 L3 허용 목록에서 빼서 기동 도구 검사가 지나치는 경우도 시작할 때 걸린다. `confirmed_cases.py`는 고치지 않는다.
- 실행기는 워커 생성 예외를 `ExecutorConfigError`로 감싸 종료 코드 2로 끝낸다(`…verify:build_worker가 워커를 만들지 못했다(ToolConfigError)`). 수동 명령도 2다. L3 단계를 끈 실행기는 워커를 만들지 않으므로 검사하지 않는다.

**run 뒤 예외.**

- 세는 범위: `_run`이 `cancelled`가 아닌 결과를 돌려준 뒤부터 `update_hunt`·`insert_ticket` 트랜잭션이 끝날 때까지 난 `Exception`. `BaseException`은 잡지 않는다. `cancelled`는 지금처럼 세지 않는다.
- 기록: 검증 전 `pending` Hunt를 바탕으로 `attempts`를 1 올리고 `details.verify_failures`에 `{attempt, failure: "post_run_error", error: 예외 클래스 이름, run_id}`를 남긴다. 예외 메시지는 남기지 않는다. `attempts`가 `max_attempts`에 닿으면 `failed`다.
- 이 기록도 `validate_contract("hunt")`를 거치고, `update_hunt(read_attempts=…)`를 별도 트랜잭션으로 한다. Ticket은 만들지 않는다. 기록한 뒤 원래 예외를 다시 올린다.
- 기록까지 실패하면 세지 않고 원래 예외를 올린다.
- `post_run_error`는 에이전트 `FAILURES`에 넣지 않는다. 예외 전에 발급한 `evt_` 행은 남고 다음 시도가 같은 행을 쓴다.

**run 전 예외**(설정 외의 DB 읽기 등)는 시도로 세지 않는다. LLM 비용이 없다.

### 5. 테스트 구성

| 확인 | 마커 | 방법 |
|---|---|---|
| `siem_refs`가 있어도 끝까지 돌고 `evt_`가 Hunt에 저장됨 | `db` | 가짜 실행. `soc.l3.hunt.verify.issue`를 감싸 가짜 fetch를 넣는다 |
| run 뒤 예외 두 번 → `failed`, 모델 호출 2회 | `db` | `build_worker`로 만든 검증기(실행기 경로)에서 예외를 낸다 |
| 기록된 `error`에 예외 클래스 이름만 있고 메시지가 없음 | `db` | 메시지가 있는 예외를 내고 `details`를 본다 |
| 기록까지 실패하면 `attempts` 그대로, 원래 예외 | `db` | `update_hunt`를 가짜로 바꾼다 |
| Hunt 하나가 실패해도 다음 Hunt 검증, 종료 코드 1 | `db` | `run_hunt` |
| 두 L3 세션에 `search_confirmed_cases`가 붙음 | 기본 | 임베더·저장소 가짜, 끝에 `services.clear()` |
| 틀린 도구 설정·프로필 없음 → 2, 모델 호출 0 | 기본 | `main(["hunt"])`에 설정을 주입한다 |
| 틀린 `[tools.confirmed_cases]`(도구를 L3 목록에서 뺀 경우) → 2, 모델 호출 0 | 기본 | 수동 명령과 실행기 |
| 실행기 기동 순서·종료 코드 유지 | 기본 | 기존 테스트 |

- `issue()`의 `fetch` 기본값은 함수를 정의할 때 묶이므로 `fetch_document`를 monkeypatch해도 바뀌지 않는다.
- 샘플은 `tests/fixtures/`에 손으로 만든다. 실제 모델·ELK·Qdrant는 부르지 않는다.
- `db` 테스트는 일회용 PostgreSQL 컨테이너로 한다. `/soc-dev` 시작 때 Docker 상태를 확인하고, 꺼져 있으면 멈추고 알린다. 개발 DB와 공용 DB는 쓰지 않는다.

순서: 샘플 → 테스트 → 코드 → 문서.

## 바꿀 곳

- `src/soc/agent/executor.py`: `check_tools`의 `stages` 인자, `prepare_tools`, `main`의 호출 교체. 담당 확인 필요: Pandyo, uptime-zero, Interludeal
- `src/soc/l3/__main__.py`: 전체 설정 읽기, 준비 호출, 종료 코드 설명. 담당 확인 필요: Pandyo, Interludeal
- `src/soc/l3/hunt/command.py`: `run_hunt` 첫 인자, 검증기 만들기, Hunt별 예외 처리, docstring. 담당 확인 필요: Pandyo, Interludeal
- `src/soc/l3/hunt/verify.py`: `build_worker` 선택 인자와 설정 검사, run 뒤 예외 기록. 담당 확인 필요: Pandyo, Interludeal
- `config/default.toml`: L3 주석(수동 명령이 하는 준비)
- `tests/`: `test_l3_hunt_db.py`(`command` 도우미와 새 `db` 테스트), L3 수동 명령 기본 테스트, `tests/fixtures/`의 새 샘플
- `docs/decisions.md`: D-107과 기록 줄
- `docs/notes/466-l3-hunt-command-setup.md`: `supersedes: [245-l3-hunt-executor.md]`

D-107 문장:

> L3 수동 명령(`soc.l3 hunt`)은 실행기와 같은 도구 준비를 거친다. 검증 run 뒤 예외는 시도 1회로 센다(`post_run_error`, 예외 클래스 이름만). run 전 예외는 세지 않는다. 검증 입력 Case 설정은 시작할 때 검사한다(#466, D-030 보완).

결정 번호는 개발 때 docs/decisions.md에 쓰기 직전 origin/main에서 다시 확인하고, 그사이 쓰였으면 다음 빈 번호로 옮겨 개발 기록에 적는다.

## 다른 코드와 맞물리는 곳

- `check_tools(config)`: 선택 인자 `stages`를 더한다. 기존 호출은 그대로다.
- 새 함수 `soc.agent.executor.prepare_tools`.
- `run_hunt`의 첫 인자가 전체 설정이 된다. 부르는 곳은 `soc.l3.__main__`과 `tests/test_l3_hunt_db.py`다.
- `soc.l3.hunt.verify.build_worker`: 선택 인자를 더한다. 실행기 등록 모양은 그대로다.
- `hunt.details.verify_failures`: `failure` 값 `post_run_error`와 `error` 키가 생긴다. 읽는 곳은 `verify.py`뿐이고 계약 파일은 바꾸지 않는다.
- 수동 명령: `검증 오류` 줄이 생기고, Hunt 검증 예외도 종료 코드 1이다. 도구·근거 발급 설정 오류는 2다.
- 같은 파일: #464(`909507d`)가 `executor.py`의 동시 실행 부분을 바꿨고 머지됐다. `main`·`check_tools`·`_build_worker`의 구조와 L3의 1건씩 처리는 그대로다. 2026-12-11 기준 열린 PR은 없다. #467이 `verify.py`를 건드릴 수 있다(제목 기준).

담당 확인 (영역 담당은 `docs/notes/` 머리말 기준):

| 담당 | 확인받을 것 |
|---|---|
| Pandyo, Interludeal | L3 헌팅(`__main__.py`·`command.py`·`verify.py`), 실행기 준비 함수, 유사 사례 서비스 등록, `post_run_error` 규칙 |
| uptime-zero, Interludeal | `check_tools`의 `stages` 인자, 수동 명령의 AWS 서비스 설치 |
| Interludeal | Case 검색 서비스 등록, `[tools.confirmed_cases]` 시작 검사 |

- `issue()`는 바꾸지 않아 근거 발급 담당 확인은 없다.
- Pandyo에게 #462 실측을 `soc.l3 hunt`와 `soc.agent` 중 어느 쪽으로 했는지 묻는다. 답을 기다리지 않는다.

## 범위 밖

- 수동 명령과 실행기를 동시에 돌릴 때 가설이 두 번 생기는 것(#245)
- 검증 run의 턴·형식·도구 오류와 프롬프트(#467), 반복 가설(#468)
- run 전 예외를 시도로 세는 것
- `failed` Hunt를 `pending`으로 되돌리는 길
- 파이프에 L3 준비를 붙이는 것, `issue()` 동작 변경

## 완료 기준

- [ ] 검증 출력에 `siem_refs`가 있어도 수동 명령이 끝까지 돌고, 발급한 `evt_`가 Hunt `evidence_ids`에 들어간다(가짜 실행·가짜 fetch, `db`)
- [ ] LLM run이 끝난 뒤 `handle` 안에서 예외가 나도 정한 대로 기록되고, 같은 Hunt를 끝없이 다시 검증하지 않는다(`db`)
- [ ] 실행기 경로에서도 run 뒤 예외를 같게 기록하고, 예외 메시지는 남기지 않는다(`db`)
- [ ] 기록까지 실패하면 `attempts`가 그대로이고 원래 예외가 올라간다(`db`)
- [ ] Hunt 하나에서 예외가 나도 뒤 Hunt를 검증하고, 건수 줄을 낸 뒤 종료 코드 1이다(`db`)
- [ ] Qdrant 설정이 있으면 수동 명령의 `l3_hypothesize`·`l3_verify` 세션에 `search_confirmed_cases`가 붙는다
- [ ] L3 도구 설정이 틀리면 수동 명령이 모델을 부르기 전에 종료 코드 2로 끝난다
- [ ] 근거 발급 프로필이 없으면 종료 코드 2다
- [ ] `[tools.confirmed_cases]`가 틀리면(도구를 L3 목록에서 뺀 경우 포함) 수동 명령과 L3를 켠 실행기가 시작할 때 종료 코드 2로 끝나고 모델을 부르지 않는다
- [ ] 실행기 기동 순서와 종료 코드가 그대로다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest` 통과
- [ ] `db` 테스트 통과(일회용 PostgreSQL 컨테이너)
- [ ] D-107(번호는 위 규칙)과 기록 줄이 `docs/decisions.md`에 있다
- [ ] `docs/plans/`에 확정 계획, `docs/notes/`에 개발 기록(`supersedes` 포함)

## 토론으로 정한 것

- **준비 방식.** 실행기와 수동 명령이 `prepare_tools`를 함께 쓴다. 두 곳이 따로 준비해 갈라진 것이 원인이다. 파이프는 L3를 돌리지 않아 뺐다.
- **검증기를 만드는 곳 하나.** 수동 명령도 `build_worker`를 쓴다.
- **run 뒤 예외는 시도로 센다.** 기록만 하면 반복이 남고, 바로 `failed`는 일시 오류에 너무 크다. 코드 버그가 원인이면 두 번 뒤 `failed`가 되고 `pending`으로 되돌리는 길이 없는 것은 받아들인다. 개발 기록 "다음 사람이 알아야 할 것"에 후속 항목으로 적는다.
- **Hunt 하나의 실패는 다음 Hunt를 막지 않는다.** 실행기와 같다. 이슈의 "`psycopg.Error` 밖의 예외도 잡을지"는 건별로 전부 잡는 것으로 정했다.
- **AWS 서비스도 등록한다.** 계정 설정이 없으면 아무것도 부르지 않는다.
- **이슈에 없던 것: `[tools.confirmed_cases]` 시작 검사.** run 전 예외를 세지 않기로 하면서 남는 틈(도구를 L3 목록에서 뺀 설정)을 막는다.
- **완료 기준을 더했다.** 위 목록 가운데 실행기 경로 기록, 기록 실패, 뒤 Hunt 검증, 프로필 없음, Case 설정 검사, 실행기 동작 유지, D-107이다.
- **결정 번호.** 처음 후보는 D-105였으나 #464가 D-105·D-106을 써서 D-107로 옮겼다.
- **개발 기록에 남길 운영 메모.** `QDRANT_URL`이 있는 PC에서는 수동 명령도 Case 검색을 처음 쓸 때 bge-m3(약 2.27GB)를 올리고, 없으면 내려받는다.

## 바뀐 점
