---
issue: 489
date: 2026-12-16
owner: Pandyo
supersedes: []
---

# 백엔드: Slack 알림 설정 저장·관리자 API와 알림 워커(감지·전송·재시도·중복·폭주 방지) 만들기

## 목표

관리자가 Slack 수신 웹훅과 이벤트별 알림 기준을 API로 설정하면, 실행기의 새 단계 `notify`가 DB 상태를 훑어 기준에 맞는 일을 Slack으로 보낸다. L1·L2·L3 코드, 후보 매칭, `contracts/`의 기존 계약은 바꾸지 않는다. 설정 화면은 #490이고 이 이슈가 끝난 뒤 시작한다.

지금은 알림이 없다(D-032 "알림: 추후 개발 예정"). 이 이슈의 결정(D-113)이 D-032를 대체한다.

## 방법

### 1. 마이그레이션 (0314부터)

번호는 D-035 대역(0001~0099 공통, 0100 수집·L1, 0200 L2, 0300 L3)에 알림이 맞는 곳이 없어 가장 큰 번호 다음부터 쓴다(0310 머리말과 같은 선례). 테이블 이름은 개발 때 정한다.

- 웹훅 목록: 이름, 암호화한 URL(Fernet)
- 이벤트별 설정: 종류(코드가 정한 고정 목록), 켜기, 심각도 하한(없음 가능), 보낼 웹훅
- 알림 설정 단일 행: 화면 주소(평문)와 운영 값
- 알림 대기 행: 종류, 대상 ID, 발생 키, 웹훅, 상태, 시도 수, 다음 시도 시각, 마지막 오류 종류. `UNIQUE (종류, 대상 ID, 발생 키)`
- 요약 대기 행: `UNIQUE (웹훅, 윈도우)`
- 변경 기록: 누가 언제 무엇을 바꿨는지(`llm_changes`처럼), 웹훅 URL은 넣지 않는다
- `soc_agent_reader`에는 권한을 주지 않는다

### 2. 관리자 API

- 웹훅 추가·교체·삭제. 응답에는 URL 끝 4자만 있다. URL을 바꾸려면 새로 입력한다
- 이벤트별 설정 조회·변경. L3 위협 줄은 심각도 하한을 받지 않는다(오면 거부)
- 화면 주소와 운영 값 조회·변경. 코드의 하한·상한을 벗어나면 거부한다
- 실패 건수와 마지막 오류 종류 조회(HTTP 상태나 예외 클래스 이름만, 응답 본문은 저장하지 않음)
- 권한 `notify.read`(조회)·`notify.update`(변경): `soc/auth/permissions.py`의 `PERMISSIONS`에 더하고, 모든 라우트에 `require_permission`을 붙인다. 변경은 쓰기 연결을 쓴다. 생성 타입(`PermissionName` 등)은 `pnpm contracts`로 `frontend/src/api/generated/`를 다시 만든다

### 3. 비밀과 전송 대상 제한

- 알림 전용 Fernet 모듈을 새로 둔다. `agent/llm_store.py`는 건드리지 않는다. 마스터 키는 환경변수 `NOTIFY_MASTER_KEY`로만 받는다. 없으면 알림 설정 API는 모두 거부하고 워커는 보내지 않는다
- `agent/redact.py`의 `_FIXED_SECRET_ENVS`에 `NOTIFY_MASTER_KEY`를 더하고 `.env.example`에 이름을 더한다. 풀린 웹훅 URL도 가림 대상이다
- 웹훅 주소는 https이고 Slack 수신 웹훅 주소(`hooks.slack.com`의 `/services/`)일 때만 저장·전송한다. 리다이렉트를 따라가지 않는다
- 로그·오류 메시지에 URL이 섞이지 않게 요청 라이브러리의 오류 문구를 그대로 쓰지 않는다
- `docs/security.md` 비밀 값 규칙에 이 예외를 적는다

### 4. 알림 워커 (`src/soc/notify/`)

실행기에 새 단계 `notify`를 둔다(`agent/executor.py`의 `EXECUTOR_STAGES`, `config/default.toml`의 `[executor.notify]`). `python -m soc.agent`와 `python -m soc.pipeline`이 같은 실행기를 쓰므로 둘 다 띄운다. 두 프로세스를 함께 띄워도 대기 행을 `FOR UPDATE SKIP LOCKED`로 집어 같은 알림을 두 번 보내지 않는다.

- 켠 종류만 훑는다. L1·L2·L3 코드는 건드리지 않는다
  - Incident 승인 대기: `incidents.status = 'awaiting_review'`, 발생 키 `analysis_round`, 심각도 `display_severity`(`COALESCE(assessed_severity, severity)`)
  - 분석 보류: `incidents.status = 'held'`, 발생 키 `details.l2_analyze.held_at`, 심각도 `display_severity`
  - L3 위협 확인: `tickets.origin = 'l3'`, 발생 키 Ticket ID. 심각도 하한은 없다
- 이미 처리된 건은 알리지 않는다. 보내기 직전에 그 대상이 아직 같은 상태인지 다시 확인한다
- 중복은 `UNIQUE (종류, 대상 ID, 발생 키)`가 막는다. 반려 뒤 재분석으로 다시 승인 대기가 되면 `analysis_round`가 올라 알림이 다시 나간다
- 웹훅별 전송 간격(초당 1건 이하)과 분당 한도 N을 지킨다. 한도를 넘는 알림은 윈도우(1분)마다 종류별 건수와 Incident 목록 링크를 담은 요약 한 건으로 보낸다
- 재시도: 네트워크 오류·5xx·429는 재시도하고(429는 `Retry-After`가 우선, 그 밖은 지수 백오프), 404·410은 바로 포기한다. 최대 시도 횟수에 닿거나 알림이 만료되면 포기하고 `failed`로 남긴다. 알림 실패가 분석·판정 파이프라인을 막지 않는다
- 알림 내용: 이벤트 종류, 대상 ID, 심각도(L3는 없음), 발생 시각, 화면 링크. 로그·LLM에서 온 문자열은 싣지 않는다. 링크는 화면 주소가 있을 때만: Incident `<주소>/incidents/<id>`, L3 위협 `<주소>/tickets?selected=<Ticket ID>`, 요약 `<주소>/incidents`. 화면 주소로 서버가 요청하지 않고 사용자 정보가 든 주소(`user:pass@`)는 거부한다

### 5. 운영 값 (화면에서 코드의 하한·상한 안에서만 변경, 상수로 둔다)

| 운영 값 | 기본 | 하한 | 상한 |
|---|---|---|---|
| 전송 시간 제한(요청 하나) | 5초 | 1초 | 30초 |
| 최대 시도 횟수(처음 전송 포함) | 5회 | 1회 | 10회 |
| 첫 재시도 대기(지수 백오프 시작) | 10초 | 1초 | 300초 |
| 재시도 대기 최대 | 600초 | 10초 | 3600초 |
| 알림 만료(대기 시작부터) | 30분 | 5분 | 24시간 |
| 웹훅별 분당 한도 N | 10건 | 1건 | 60건 |
| 웹훅별 전송 간격 | 1초 | 1초 | 10초 |

- 코드 상수로 고정하고 화면에서 바꾸지 않는 값: 윈도우 길이 1분, 요약 한 건의 내용
- TOML(`[executor.notify]`): `interval_seconds` 10초, `poll_limit` 20건(초안). 실행기 단계 설정이라 DB가 아니다
- 이 수치는 모두 측정 근거가 없는 초안이다. 개발 중 실측으로 어긋나면 사람이 정해 "바뀐 점"에 적는다

## 바꿀 곳

- `src/soc/db/migrations/`(0314~): 위 테이블
- `src/soc/notify/`(새): 알림 워커와 Fernet·전송·훑기 모듈
- `src/soc/api/routes/`(알림 설정 라우트), `src/soc/api/`의 모델
- `src/soc/auth/permissions.py`: `notify.read`·`notify.update`
- `src/soc/agent/executor.py`: `EXECUTOR_STAGES`에 `notify`
- `src/soc/agent/redact.py`: `NOTIFY_MASTER_KEY`
- `config/default.toml`: `[executor.notify]`, `.env.example`
- `frontend/src/api/generated/`: `pnpm contracts`로 재생성
- 테스트·fixture, `docs/security.md`, `docs/decisions.md`(D-113)

## 다른 코드와 맞물리는 곳

- 공통 계약 변경(사람 승인 받음): 알림 설정 API 응답·요청 모양, 새 테이블, 새 권한 `notify.read`·`notify.update`, 새 환경변수 `NOTIFY_MASTER_KEY`. #490(화면)이 이 모양을 그대로 읽는다. 이 이슈가 `frontend/src/api/generated/`를 먼저 재생성하고 화면 이슈가 이어받는다
- 실행기 공용 코드(`EXECUTOR_STAGES`)가 바뀐다. 단계 목록을 세는 테스트가 있으면 함께 고친다
- `[api]` 설정 주석의 "쓰기 연결을 쓰는 라우트" 설명에 알림 설정 라우트를 더한다
- L1·L2·L3 코드와 `_GRAPH_QUERY`, 후보 매칭은 읽기만 하고 바꾸지 않는다

## 범위 밖

- L1 `escalated`·`promoted` 알림(건수를 잰 뒤 후속)
- 분류 보류(Ticket `held`) 알림(보류 시각이 없어 발생 키를 코드 변경 없이 만들 수 없음, 후속)
- L3 심각도를 새로 정하는 것
- 제목·요약 같은 로그·LLM 문자열 전송
- Slack 앱·봇 토큰 방식
- 마스터 키 교체
- 설정 화면(#490)

## 완료 기준

- [ ] 관리자가 웹훅을 등록·교체·삭제하고 이벤트별 설정과 화면 주소를 저장하면 바로 반영된다. 조회는 `notify.read`, 변경은 `notify.update`이고 모든 라우트가 권한 검사 테스트를 통과한다
- [ ] 운영 값이 하한·상한을 벗어나면 API가 거부한다(위 표의 경계값 테스트). L3 줄에 심각도 하한이 오면 거부한다
- [ ] 기본값은 모든 종류 꺼짐·심각도 하한 없음이고, 켠 종류만 알림이 나가며 하한 아래는 나가지 않는다
- [ ] 같은 일에는 알림이 한 번만 나가고, 반려 뒤 재분석으로 다시 승인 대기가 되면 한 번 더 나간다. `soc.agent`와 `soc.pipeline`을 함께 띄워도 같은 알림이 한 번만 나간다
- [ ] 보내기 직전 상태 재확인으로 이미 처리된 건은 나가지 않는다
- [ ] 웹훅별 전송 간격과 분당 한도가 지켜지고, 한도를 넘는 알림은 윈도우마다 요약 한 건으로 묶여 나가며 중복되지 않는다
- [ ] 429(`Retry-After`)·5xx·네트워크 오류는 재시도하고 404·410은 바로 포기하며, 최대 시도·만료 뒤 `failed`로 남고 실패 건수·마지막 오류 종류만 조회된다. 응답 본문은 저장되지 않는다. 알림 실패가 분석·판정 파이프라인을 막지 않는다
- [ ] 알림 본문은 종류·대상 ID·심각도(L3는 없음)·시각·링크만 담고 로그·LLM 문자열이 없다. 화면 주소가 없으면 링크 없이 나간다
- [ ] 웹훅 URL이 API 응답(끝 4자 제외)·로그·Agent Log·오류 메시지·변경 기록에 평문으로 남지 않는다. Slack 수신 웹훅 주소가 아니거나 http이면 저장되지 않고 리다이렉트를 따라가지 않는다
- [ ] `NOTIFY_MASTER_KEY`가 없으면 알림 설정 API가 거부하고 워커가 보내지 않는다. `.env.example`과 `docs/security.md`에 반영돼 있다
- [ ] 새 단계 `notify`가 실행기에서 돌고 `[executor.notify]` 설정 검증이 있다
- [ ] 훑는 쿼리가 인덱스를 타는지 실행 계획으로 확인한다. `incidents_status_idx`·`tickets_status_idx`가 있고 `origin = 'l3'`·`details`의 `held_at` 조건은 필요하면 부분 인덱스를 더한다
- [ ] 새 마이그레이션이 빈 DB와 기존 DB 모두에서 적용된다
- [ ] 손으로 만든 fixture와 가짜 Slack(HTTP 스텁)으로 감지·중복·재확인·전송·재시도·요약·실패를 덮는 DB 테스트가 있다. 실제 Slack은 부르지 않는다
- [ ] L1·L2·L3 코드를 바꾸지 않았고 기존 호출자·계약 검사와 전체 필수 검사가 통과한다

## 토론으로 정한 것

- 이슈 본문에서 사람과 정한 8가지: 수신 웹훅(여러 개 등록), 이벤트별 고정 한 줄(켜기·심각도 하한·웹훅), 화면 + DB 설정과 운영 값은 코드 상·하한 안에서만, `NOTIFY_MASTER_KEY`의 Fernet 암호문과 Slack 웹훅 주소만 https, DB 상태를 훑는 알림 워커와 `UNIQUE(종류, 대상, 발생 키)`, 전송 간격 + 분당 한도 요약 + 재시도·포기, 최소 알림 내용과 화면 주소, 이전 이슈 #109는 참고하지 않음.
- 분류 보류(Ticket `held`)는 넣지 않는다. 처음 종류는 Incident 승인 대기·분석 보류(Incident `held`)·L3 위협 확인 셋이다. 이슈 본문의 "분석·분류 `held`"를 "분석 `held`"로 정정했다(분류 보류는 보류 시각이 없어 발생 키를 코드 변경 없이 만들 수 없다).
- L3 줄은 심각도 하한을 받지 않고 알림에 심각도를 싣지 않는다(L3 Ticket은 Alert가 없어 `TICKET_SEVERITY`가 항상 0이라 하한 칸이 효과 없이 혼동을 만든다).
- 알림 워커는 실행기의 새 단계 `notify`에서 자기 스레드로 돈다. LLM 분석에 막히지 않게 하려는 것이고 실행기 공용 코드(`EXECUTOR_STAGES`)가 바뀌는 비용을 받아들였다.
- 운영 값의 기본·하한·상한은 위 표대로 상수로 둔다.
- 기획자가 정하고 사람이 승인한 것: 마이그레이션은 0314부터(D-035 대역에 맞는 곳이 없어 가장 큰 번호 다음, 0310 선례, 예외를 결정 목록에 남김), 알림 전용 Fernet 모듈(`llm_store` 미수정), 브랜치·계획 파일 이름.
- 새 결정 D-113이 D-032를 대체한다. `docs/security.md` 비밀 값 규칙에 예외(웹훅 URL, `NOTIFY_MASTER_KEY`)를 적는다.

## 바뀐 점

