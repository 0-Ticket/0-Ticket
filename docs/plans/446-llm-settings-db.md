---
issue: 446
date: 2026-12-07
owner: Pandyo
supersedes: []
---

# LLM 설정을 DB로 옮기기: 단계별 LLM 등록·암호화 저장·연결 확인·적용 (백엔드)

## 목표

admin이 API로 LLM을 등록해 소목차(코드 작업 이름 7개)에 연결하고, 실행기가 DB의 설정으로 모델을 부른다. API 키는 DB에 암호화해 둔다. 화면은 #447이다.

## 방법

### 소목차

키는 `soc.agent.types.TASK_NAMES` 7개 그대로다.

| 대목차 | 키 |
|---|---|
| L1 | `l1_alert_triage`(알럿 1차 판정), `l1_ticket_judgment`(Ticket 판정) |
| L2 | `l2_classify`(분류), `l2_investigate`(조사), `l2_report`(보고서) |
| L3 | `l3_hypothesize`(가설), `l3_verify`(검증) |

### 저장 (마이그레이션 0008)

- LLM 항목: 이름, base URL, 모델 ID, 암호화한 API 키(키 없는 로컬 모델은 비움), 만든·바꾼 시각과 사람
- 소목차 연결: 소목차 키가 유일하다. 한 LLM이 여러 소목차를 맡을 수 있다
- 변경 기록: 새 append-only 테이블. 소목차 연결 변경과 LLM 항목의 등록·수정·삭제를 누가 언제 했는지 남긴다. 키 값은 넣지 않는다
- `soc_agent_reader`에는 권한을 주지 않는다. 테이블·열 이름은 개발에서 정한다

### 키

- `cryptography`의 Fernet으로 암호화한다(D-101). 마스터 키는 환경변수 `LLM_MASTER_KEY`로만 받는다
- 키는 API 응답, 로그, Agent Log, 오류 메시지, 테스트 출력에 넣지 않는다. 조회에는 끝 몇 글자만 준다
- 수정 때 키 칸이 비면 기존 키를 유지한다. **base URL이 바뀌면 키를 다시 받아야 한다**(연결 확인도 같다)
- 가림(`build_redactor`)에 DB에서 푼 API 키와 `LLM_MASTER_KEY` 값을 더한다
- 마스터 키가 없거나 복호화에 실패하면 LLM 설정 API는 거부하고, 실행기는 그 LLM이 필요한 워커를 대기시키며, `soc.l3 hunt`는 안내하고 끝난다. 이유에는 키 값을 넣지 않는다

### API (admin만: `require_role("admin")`, 기존 Origin 검사)

- 상태 조회, LLM 목록·등록·수정·삭제, 연결 확인
- 등록·수정 요청 하나에 소목차 목록을 함께 받아 한 트랜잭션으로 저장한다. 다른 LLM이 이미 쓰는 소목차가 있으면 전체를 거부한다(409)
- 연결된 소목차가 있는 LLM은 삭제를 거부한다
- 상태 조회 응답:

```json
{
  "slots":   [{"key": "l2_classify", "stage": "l2", "llm_id": null}],
  "missing": ["l2_classify"],
  "workers": [
    {"name": "l1_judge",            "stage": "l1", "slots": ["l1_alert_triage", "l1_ticket_judgment"]},
    {"name": "l2_ticket_index",     "stage": "l2", "slots": []},
    {"name": "l2_branch",           "stage": "l2", "slots": ["l2_classify"]},
    {"name": "l2_analyze",          "stage": "l2", "slots": ["l2_investigate", "l2_report"]},
    {"name": "case_index",          "stage": "l2", "slots": []},
    {"name": "l3_hunt_hypothesize", "stage": "l3", "slots": ["l3_hypothesize"]},
    {"name": "l3_hunt_verify",      "stage": "l3", "slots": ["l3_verify"]}
  ]
}
```

`slots`는 7개 모두 낸다. `workers`의 배열 순서는 의미가 없다. 이 값은 필요한 소목차만 알려 주고 실행 여부는 알려 주지 않는다. 워커별 소목차 표는 코드 한 곳에 두고 실행기와 API가 같이 쓴다.

### 연결 확인

- 내장 가짜 도구 두 개를 이어서 2번 부르고 최종 답까지 받는지 본다. 입력은 고정된 짧은 문장이다
- 실제 run과 같은 설정(`strict_mode`, 병렬 도구 호출 끔, 선택한 단계의 `reasoning_effort`)을 쓰고 전체 시간 제한을 둔다
- 결과는 성공 또는 실패 종류(HTTP 코드, 인증 실패, 시간 초과, 한도 초과, 도구 호출 실패)만 낸다. 응답 본문은 남기지 않는다
- 저장 요청에서는 **주소·모델·키가 바뀌거나 소목차를 추가할 때** 서버가 다시 확인하고, 실패하면 저장하지 않는다. 소목차 해제와 이름 변경은 확인 없이 저장한다
- API 프로세스의 확인 경로에서도 트레이싱을 끈다(D-022)

### base URL

- 기본은 https만 받고, DNS 결과가 공인 IP가 아니면 거부한다. 저장할 때와 호출할 때 모두 본다
- 설정 `[llm]`의 로컬 허용 목록(`host:port`, 기본 비움)에 있는 것만 http·사설 주소와 키 없는 등록을 허용한다. 화면·API로는 이 목록을 못 바꾼다
- 모델 호출 클라이언트는 리다이렉트를 따라가지 않는다

### 실행

- `run_agent`는 run마다 `task`에 연결된 LLM을 DB에서 읽는다. 캐시하지 않는다. 시작한 run은 그 설정으로 끝난다
- 실행기는 라운드마다 워커가 쓰는 소목차를 확인하고, 하나라도 비면 그 워커는 일을 가져가지 않는다. "LLM 미설정"과 빈 소목차 이름은 상태가 바뀔 때만 로그에 남긴다
- 색인 워커 둘은 LLM 설정과 관계없이 돈다
- 가설 생성 워커가 대기하면 그 안의 뉴스 수집도 멈춘다(`soc.l3.intel` 수동 수집은 그대로)
- `soc.l3 hunt`는 L3 두 소목차가 모두 있어야 돈다
- `soc.pipeline` 준비 점검: L1·L2 소목차가 비어 있으면 LLM 점검은 SKIP이고 정규화·Ticket 생성은 돈다. 연결돼 있는데 호출이 실패하거나 마스터 키가 없으면 FAIL(종료 코드 4)이다
- `[llm]`에는 `strict_mode`, `timeout_seconds`, `rate_limit_retries`, 로컬 허용 목록만 남긴다. `base_url`, `model`, `api_key_env`, `LLM_API_KEY`는 없앤다
- 개발용 시드 명령: 개발 DB에 LLM 하나를 등록하고 소목차에 연결한다. 키는 환경변수에서 읽고 출력하지 않는다. 이름과 도움말에 개발 전용임을 적는다
- `dev_l1`은 `l1_alert_triage`에 연결된 LLM을 쓴다. `-m llm` 테스트는 시드 명령으로 DB에 등록한 LLM을 쓴다

## 바꿀 곳

- `src/soc/db/migrations/0008_*.sql`: 새 테이블
- `src/soc/agent/`: `llm.py`, `runner.py`, `config.py`, `executor.py`, `redact.py`, `dev_l1.py`, LLM 설정 읽기·암호화
- `src/soc/api/`: LLM 설정 라우트와 응답 모델
- `src/soc/pipeline/check.py`, `src/soc/l3/`(hunt 명령)
- `contracts/`·`scripts/generate_contracts.py`: API 응답 타입(#447이 쓴다)
- `pyproject.toml`: `cryptography` 직접 의존 추가
- `config/default.toml`, `.env.example`
- `docs/architecture.md`(원칙 7, 변경 이력), `docs/security.md`(비밀 값 예외, `LLM_API_KEY` 언급, 키 가림)
- `tests/`: `[llm]`·`LLM_API_KEY`를 쓰는 테스트

## 다른 코드와 맞물리는 곳

- `run_agent` 호출부(L1·L2·L3)는 그대로이고 모델을 고르는 곳만 바뀐다. L1·L2·L3 담당 확인이 필요하다
- 설정 키: `[llm] base_url`·`model`·`api_key_env` 삭제, 로컬 허용 목록 추가
- 환경변수: `LLM_API_KEY` 삭제, `LLM_MASTER_KEY` 추가. 실행기·파이프·API·`soc.l3 hunt` 프로세스에 필요하다
- 이미 띄운 환경은 머지 후 마이그레이션을 적용하고 LLM을 등록해야 L1·L2·L3가 돈다
- 상태 조회 응답 모양은 #447이 쓴다

## 범위 밖

- 화면(#447), 파이프 순서도의 순서 정보
- 소목차 하나에 LLM 둘 이상(라우팅)
- 임베딩 모델 설정, 마스터 키 교체

## 완료 기준

- [ ] 소목차 하나에 LLM이 하나만 연결되고, 두 번째 연결은 DB가 거부한다. 한 LLM을 여러 소목차에 연결할 수 있다
- [ ] DB의 키가 입력 값과 다르다. 키가 API 응답, 로그, Agent Log, 오류 메시지, 테스트 출력에 없다는 테스트가 있다
- [ ] 마스터 키가 없으면 LLM 설정 기능이 거부되고 메시지에 키 값이 없다
- [ ] analyst는 403, 로그인 안 한 요청은 401
- [ ] base URL을 바꾸면서 키를 주지 않으면 거부되고, 저장된 키가 새 주소로 가지 않는다
- [ ] 가짜 전송 계층으로 성공, 도구 호출 실패, 인증 실패, 시간 초과, 한도 초과를 구분하고 응답 본문을 남기지 않는다
- [ ] 주소·모델·키 변경이나 소목차 추가는 확인에 실패하면 저장되지 않는다. 소목차 해제와 이름 변경은 확인 없이 저장된다
- [ ] http·사설·루프백 주소가 거부되고(허용 목록 제외), 리다이렉트를 따라가지 않는다
- [ ] 워커가 쓰는 소목차가 비면 그 워커가 일을 가져가지 않고, 연결되면 동작한다. 색인 워커는 계속 돈다
- [ ] 상태 조회 응답에 7개 소목차, 미설정 목록, 워커 7개와 필요 소목차가 있다
- [ ] 진행 중이던 run은 기존 설정으로 끝나고 다음 run부터 새 설정을 쓴다
- [ ] `soc.pipeline`은 LLM 미설정이어도 정규화·Ticket 생성이 돈다
- [ ] 연결된 소목차가 있는 LLM 삭제가 거부된다
- [ ] 설정 변경 기록이 남고 키가 없다
- [ ] `[llm]`의 연결 키와 `LLM_API_KEY` 사용이 없고 테스트가 가짜 모델로 통과한다. `.env.example`과 문서를 고쳤다
- [ ] 개발용 시드 명령으로 LLM을 등록하고 연결할 수 있다
- [ ] 손으로 확인: 실제 모델 하나로 등록 → 연결 확인 → 실행기가 Ticket 1건 처리. 건수만 PR에 적는다
- [ ] L1·L2·L3 담당 확인을 받았다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, `db` 테스트 통과
- [ ] `docs/notes/446-llm-settings-db.md`에 개발 기록

## 토론으로 정한 것

- 소목차: 이슈 표는 6개였고 "auto 모드"는 지금 `default`다. L1 판정 작업은 모드로 나뉘지 않아 코드 작업 이름 7개를 키로 쓴다
- 대기 단위: "7개 모두 연결"에서 워커별 필요 소목차로 바꿨다. 기본으로 꺼진 L3를 연결하지 않아도 L1·L2가 돈다
- `soc.pipeline`은 L1·L2를 포함하므로 "그대로 돈다"가 아니라 LLM 점검을 SKIP하고 L1·L2만 대기한다(D-054)
- `[llm]`은 통째로 지우지 않고 호출 설정을 남긴다
- 암호화는 Fernet(D-101). 잘못 쓸 여지가 적다
- 주소를 바꾸면 키를 다시 받는다. 저장된 키가 새 주소로 가는 것을 막는다
- 로컬 모델은 설정 파일의 허용 목록으로만 연다
- 등록과 연결은 요청 하나로 저장한다(#447의 입력 흐름)
- 변경 기록은 새 테이블에 LLM 항목 수정까지 남긴다. 모델 ID만 바꿔도 연결된 단계가 모두 바뀐다
- 연결 확인은 필요할 때만 한다. 항상 확인하면 키가 폐기된 LLM의 연결을 풀 수 없다
- 상태 조회 응답에 워커별 필요 소목차를 넣는다(색인 워커는 빈 목록)

## 바뀐 점
