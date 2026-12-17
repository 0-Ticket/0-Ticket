---
issue: 489
date: 2026-12-16
owner: Pandyo
plan: 489-slack-notify-backend.md
supersedes: []
---

# Slack 알림 설정 API와 실행기 notify 단계를 만들었다

## 한 일

- 관리자 API `/api/notify`(설정·웹훅·이벤트 줄·실패 조회)를 만들었다. 조회는 `notify.read`, 변경은 `notify.update`이고 변경은 쓰기 연결을 쓴다. 권한 검사 뒤 `NOTIFY_MASTER_KEY`가 없으면 503이다. 응답 모양과 오류 코드는 계획 파일 "바뀐 점"의 "API 모양" 절이 원본이다.
- 웹훅 URL은 알림 전용 Fernet 모듈(`soc/notify/secret.py`)로 암호화해 `notify_webhooks.url_encrypted`에만 둔다. 응답에는 끝 4자(`url_hint`)만 있다. Slack 수신 웹훅 주소(`https://hooks.slack.com/services/…`, 포트 443, 계정·쿼리·조각 없음)만 저장·전송한다.
- 마이그레이션 0314가 `notify_webhooks`·`notify_rules`(종류 3줄, 기본 꺼짐)·`notify_settings`(단일 행)·`notify_events`(`UNIQUE (kind, target_id, occurrence)`)·`notify_summaries`(`UNIQUE (webhook_id, window_start)`)·`notify_changes`와 인덱스를 만든다. `soc_agent_reader`에는 권한을 주지 않는다.
- 실행기에 새 단계 `notify`를 더했다(`EXECUTOR_STAGES`, `[executor.notify]` interval 10초, poll_limit 20건). `python -m soc.agent`와 `python -m soc.pipeline` 둘 다 띄운다(파이프는 `[executor.notify]`를 그대로 넘긴다).
- 워커(`soc/notify/worker.py`)는 poll에서 켠 종류의 대상을 훑어 대기 행을 만들고, handle에서 대기 행과 그 웹훅 행을 `FOR UPDATE SKIP LOCKED`로 잡은 프로세스만 보낸다. 보내기 직전에 같은 훑기 쿼리로 대상이 아직 같은 상태인지, 그 종류가 아직 켜져 있고 하한 이상인지 확인한다.
- `agent/redact.py`가 `NOTIFY_MASTER_KEY` 값과 Slack 웹훅 URL 모양(`https://hooks.slack.com/services/` 뒤)을 가린다.

## 계획과 달라진 점

- 계획 파일 "바뀐 점"에 적은 것: API 모델·권한·라우트 골격·생성 타입을 첫 커밋으로 먼저 확정(소유자 결정), #490 검토로 정한 API 모양(운영 값마다 현재·기본·하한·상한, `accepts_min_severity`, 실패 전체·웹훅별, 쓰이는 웹훅 삭제는 409 `notify_webhook_in_use`, 켜는 줄에는 웹훅 필요).
- 테이블 이름은 계획이 개발 때 정하라고 한 대로 위 6개로 정했다.
- 생성 타입에 응답 6개 말고 요청 본문 4개(`NotifySettingsBody`, `NotifyWebhookCreateBody`, `NotifyWebhookUpdateBody`, `NotifyRuleBody`)도 넣었다. LLM 설정은 요청 본문을 내보내지 않지만 화면(#490)이 같은 모양을 손으로 다시 쓰지 않게 했다.
- 영구 오류: 계획은 404·410을 바로 포기한다고 했다. 다시 보내도 결과가 같은 나머지 3xx(리다이렉트는 따라가지 않는다)·4xx(400 invalid_payload, 403 등)도 바로 포기한다. 다시 하는 것은 네트워크 오류·5xx·429뿐이다.
- 분당 한도는 웹훅별로 지난 60초 동안 보낸(`sent`) 건수로 센다(고정 분 경계가 아니라 이어지는 60초). 한도를 넘은 알림은 그 순간이 속한 분(`date_trunc('minute')`)의 요약 행에 종류별로 세고, 요약은 그 분이 끝난 뒤 한 건 나간다. 요약은 전송 간격은 지키지만 분당 한도에는 세지 않는다.
- L3 위협 확인은 상태로 범위가 좁혀지지 않는다(L3 Ticket은 곧 `linked`가 된다). 그래서 `origin = 'l3'`이고 `closed`가 아니며 알림 만료 시간(기본 30분) 안에 생긴 Ticket만 훑는다. 처음 켰을 때 지난 L3 Ticket이 한꺼번에 나가지 않는다. 이를 위해 부분 인덱스 `tickets_l3_created_idx`를 더했다.
- `notify.read`는 analyst 기본 권한(`ANALYST_DEFAULT`)에 넣지 않았다(계획: admin이 부여). 그래서 기존 analyst에게 권한을 주는 마이그레이션도 없다.
- 웹훅을 지우면 그 웹훅의 대기 행·요약은 `ON DELETE CASCADE`로 함께 지워진다(실패 건수에서도 빠진다).

## 다음 사람이 알아야 할 것

- 알림은 `NOTIFY_MASTER_KEY`가 있어야 나간다. 키가 없으면 워커는 훑지도 않고 WARNING 한 줄을 남긴다. `LLM_MASTER_KEY`와 다른 값이다. 마스터 키 교체는 없다.
- 전송 간격은 웹훅 행의 `last_sent_at`으로 지킨다. 간격이 남았으면 handle 안에서 웹훅 행 lock을 쥔 채 기다린다(최대 10초). 그동안 같은 웹훅의 다른 건은 SKIP LOCKED로 다음 라운드로 미뤄진다. 웹훅 수정·삭제 API도 그 lock을 기다린다(전송 시간 제한 최대 30초 + 간격).
- `Retry-After`는 초 숫자만 읽는다(HTTP 날짜 모양이면 지수 백오프). 상한을 두지 않았고 알림 만료가 끝을 정한다.
- 실패 기록(`last_error`)은 `http_<상태>`, 예외 클래스 이름, `expired`, `url_not_allowed`뿐이다. 응답 본문과 예외 메시지는 저장·로그하지 않는다.
- `llm_store.WORKERS`(LLM 설정 화면의 순서도)에는 notify를 넣지 않았다. LLM이 필요 없는 단계라 실행기의 LLM 대기 판단에도 걸리지 않는다.
- 분석 보류의 발생 키는 `details.l2_analyze.held_at`(epoch 밀리초 숫자)의 글자다. 숫자가 아닌 행은 훑지 않는다.
- 테스트의 분당 한도 요약 테스트는 이벤트 3건이 같은 분에 요약돼야 한다. 몇 ms 사이에 분 경계를 넘으면 요약 행이 둘이 될 수 있다(드묾).

## 확인 방법

- 테스트를 먼저 쓰고 구현 전에 돌렸다: `uv run pytest tests/test_notify.py tests/test_notify_db.py` → 수집 오류 2건(`ModuleNotFoundError: No module named 'soc.notify'`)으로 실패.
- 새 테스트: `tests/test_notify.py`(DB 없음 63건: 주소 검사, 운영 값 경계, 본문, 전송 결과 분류, 리다이렉트 안 따라감, 가림, 실행기 단계·설정 검증, 권한), `tests/test_notify_db.py`(db 55건: 마이그레이션 기본값·기존 DB 적용·reader 권한 없음, 실행 계획, 라우트별 권한·마스터 키 503, URL 평문 없음, 웹훅·줄·운영 값 API, 감지·하한·중복·재분석 재알림·두 워커 동시·재확인·끈 종류·키 없음, 전송 간격·분당 한도 요약, 429·5xx·네트워크 재시도, 404·410 즉시 포기, 최대 시도·만료 failed). 가짜 Slack은 `httpx.MockTransport`이고 fixture는 `tests/fixtures/notify/`다.
- 기존 테스트 `tests/test_api.py`·`tests/test_auth.py`의 라우트·권한 목록에 새 경로·권한을 더했다(권한 16 → 18).
- 단계·테이블 목록을 세는 기존 테스트를 함께 고쳤다(계획 "다른 코드와 맞물리는 곳"): `test_agent_executor.py`(기본 단계에 notify, 기본 resolver에 notify 워커), `test_pipeline_config.py`·`test_pipeline_main.py`·`test_pipeline_norm.py`(파이프 단계에 notify, 빠른 설정에 `[executor.notify]` 0.05초), `test_l3_hunt_worker.py`(L3만 보는 설정에서 notify도 끔), `test_db_tables.py`(0314와 테이블 6개, 마지막 번호 0314).
- 실행 계획(`SET enable_seqscan = off`, 빈 DB): 승인 대기·분석 보류는 `incidents_status_idx` Index Scan, L3는 `tickets_l3_created_idx` Index Scan(Index Cond `created_at > now() - 만료`), 대기 행은 `notify_events_due_idx` Index Scan. 테스트 `test_scan_queries_use_indexes`가 같은 것을 확인한다.
- 전체 검사(2026-12-16~17, `git checkout-index`로 내보낸 index 사본, `config/local.toml`·`.env` 없음): `ruff format --check`(702 files), `ruff check` 통과. `pytest` 기본 4230 passed. `pytest -m "db or qdrant"`(DB 이름 postgres, `QDRANT_URL=http://127.0.0.1:6333`) 1168 passed. `frontend/`에서 `pnpm contracts:check`(52개 일치)·`pnpm lint`·`pnpm build` 통과.
- `pnpm test`는 결과가 흔들렸다. db 검사를 함께 돌리는 동안 25 failed, 다시 돌려 8 failed(같은 시각 계획 커밋 c42932c 사본도 2 failed)였고, 다른 검사 없이 혼자 돌리면 292 passed였다. 이 브랜치의 `frontend/` 변경은 쓰는 곳이 없는 생성 타입 파일 추가뿐이다. 원인은 확인하지 않았다.
- 첫 커밋(dcda5fb, API 모양·권한·골격) 때는 같은 방식으로 `ruff`, `pnpm contracts:check`, `pytest` 기본 4167 passed를 확인했다.

### 전체 검사 결과와 재개 확인

- 개인 `.env`·`config/local.toml` 없는 임시 디렉터리에 인덱스를 내보내 검사했다(새 Git 클론은 아님). 재개 시 추적 파일을 바이트 비교했고 개발 기록 문서만 달랐다.
- `uv run ruff format --check .`: 702개 파일 통과. `uv run ruff check .`: 통과.
- `uv run pytest`: 4,230 passed, 1,190 deselected.
- `uv run pytest -m "db or qdrant"`: 1,168 passed, 4,252 deselected, 경고 2건. DB 이름 postgres와 로컬 Qdrant를 사용했다.
- `pnpm contracts:check`: 생성물 52개 일치. `pnpm lint`: 통과(기존 `flow-chart.tsx` Fast Refresh 경고 1건). `pnpm build`: 통과.
- `pnpm test`: 첫 전체 실행 25 failed / 267 passed, 재실행 8 failed / 284 passed. 기준 커밋 `c42932c`에서도 2 failed / 290 passed였다. 재개 후 같은 검사본에서 다시 실행하니 20개 파일, 292 passed였다. 실패 수가 달라진 원인은 확인하지 않았으며 테스트나 실행 옵션은 바꾸지 않았다.
- 최초 전체 Python 검사에서 새 단계·테이블을 세는 기존 테스트가 실패했고 목록과 테스트용 단계 설정을 갱신한 뒤 위 결과를 얻었다. 테스트를 지우거나 건너뛰지 않았다.

### 완료 기준 확인

- API CRUD·권한·경계값·L3 하한 거부·기본 꺼짐·하한 필터: 새 단위/DB 테스트 통과.
- 중복·재분석·두 워커 동시 처리·전송 직전 재확인: DB 테스트 통과.
- 전송 간격·분당 한도·요약·재시도·최대 시도·만료·실패 조회: 가짜 HTTP 전송 DB 테스트 통과.
- 최소 알림 본문·링크 생략·URL 암호화/가림·허용 URL·리다이렉트 거부·마스터 키 없음: 단위/DB 테스트 통과.
- 실행기 단계·설정 검증·인덱스 실행 계획·빈 DB/기존 DB 마이그레이션: 테스트 통과.
- L1·L2·L3 구현과 기존 계약 스키마를 바꾸지 않았다. 프런트 변경은 첫 커밋의 생성물뿐이다. 필수 검사 최종 실행은 모두 통과했다. 실제 Slack 호출은 하지 않았다.

### 화면 #490 전달 사항

- 계약 커밋은 `dcda5fb`이며 이후 요청·응답 모델은 바꾸지 않았다. 경로·메서드·모델·오류 코드 전체는 계획 파일 "API 모양" 표를 따른다.
- `/api/notify/settings` GET/PUT, `/webhooks` GET/POST, `/webhooks/{id}` PUT/DELETE, `/rules` GET, `/rules/{kind}` PUT, `/failures` GET을 구현했다.
- admin은 모두 사용할 수 있다. analyst 기본 권한에는 없으며 조회 `notify.read`, 변경 `notify.update`를 별도로 부여한다.
- 운영 값은 `limits`의 현재·기본·최소·최대 값을 사용한다. L3는 `accepts_min_severity: false`, 웹훅 응답은 `url_hint`만 제공한다. 실패는 전체와 웹훅별이며 삭제한 웹훅은 제외된다.
- 이벤트 줄 요청/응답 예시(시각은 epoch 밀리초, ID는 예시):

```json
{"enabled":true,"min_severity":3,"webhook_id":"00000000-0000-0000-0000-000000000001"}
```

```json
{"kind":"incident_awaiting_review","enabled":true,"min_severity":3,"webhook_id":"00000000-0000-0000-0000-000000000001","accepts_min_severity":true,"updated_at":1797408000000,"updated_by":null}
```

- 실패 조회 응답 예시:

```json
{"failed":0,"last_error":null,"last_failed_at":null,"by_webhook":[]}
```
