---
issue: 490
date: 2026-12-17
owner: Pandyo
plan: 490-notify-settings-screen.md
supersedes: []
---

# 머지된 알림 백엔드와 전용 환경에서 실제 HTTP 연동을 확인했다

## 한 일

- PR #491의 MERGED 상태, mergeCommit `fec32269539b35c26d39d1df1064c3107c299466`, mergedAt `2026-12-17T05:47:36Z`를 GitHub 읽기 전용 조회로 확인했다. origin/main을 fetch해 이 이슈 브랜치에 통합했다. local main은 변경하지 않았다.
- 기존 c845611·c22b3b1·계획2e0528c와 보고서·MSW PNG11개를 유지했다. 선행 계약 커밋과 squash 머지의 add/add 충돌3개는 upstream 버전 그대로 선택했고 백엔드/API/계약 코드를 별도 수정하지 않았다.
- 기존 서비스/DB와 무관한 새 PostgreSQL14 클러스터를 `.local/490-live/pgdata`에 만들고 loopback55490만 사용했다. `SHOW data_directory`로 새 클러스터 경로를 확인한 뒤 전용DB `notify490_live`를 만들고 전체 마이그레이션과0314를 적용했다.
- 임시 API는 `http://127.0.0.1:18590`에서 실행했다. admin, notify권한없는 analyst, notify.read만 가진 analyst를 새로 만들고 실제 로그인 쿠키로 검증했다. 암호·세션·마스터 키는 런타임 메모리/자식프로세스 환경변수만 사용하고 출력하거나 파일에 쓰지 않았다.
- 실제 HTTP API 검증12개 묶음과, App/SettingsForm/RuleForm/WebhookForm/api-client를 실제HTTP에 연결한 jsdom DOM 테스트4개가 통과했다. 프런트 제품 코드 수정은 없었다.

## 계획과 달라진 점

- 목적·범위 변경 없음. 실제 API 1회 연결 확인을 머지된 백엔드로 수행했다.
- 브라우저 자동화 승인을 확대하지 않았다. Playwright/실제 브라우저 UI 자동화 없이 임시 Vitest/jsdom harness로 실제 컴포넌트와 API client의 네트워크 연동을 검증했다. 이는 실제 브라우저 시각/수동 확인과 다르다.

## 다음 사람이 알아야 할 것

- 외부 발송 통제: API만 실행하고 notify 워커·executor·pipeline을 시작하지 않았다. Python API 프로세스에 감사 훅을 설치해 loopback 외 DNS 조회와 socket.connect를 거부했다. 시작 전 hooks.slack.com DNS와 문서용 비loopback IP 연결이 PermissionError로 차단되는 자기검사를 수행했다. 네트워크 호출 전에 거부됐으며 이후 추가 외부시도는 없었다. 프런트 harness의 fetch도 /api 경로와 해당 loopback API로 제한했다. 시스템 전체 방화벽을 설치한 것은 아니다.
- API 검증에 쓰는 Slack URL·표시명·실패 이벤트는 모두 가짜다. worker 모듈 미로드와 추가 외부 연결 시도 없음을 확인했다. 실제 Slack 호출은 하지 않았다.
- 초기 전용DB 준비 실패2건: 긴 Unix socket 경로로 PostgreSQL 시작 실패, 이어 no-locale 기본 SQL_ASCII가 text를 bytes로 돌려줘 provenance 확인 실패. 짧은 전용 socket 경로와 UTF8 새 클러스터로 바로잡았다. 기존 서비스/DB나 제품 코드를 고치지 않았다. 초기 클러스터도 `.local/490-live/pgdata-ascii`로 보존했다.
- 실제API 브라우저 시각 확인·실제API PNG는 미확인이다. 기존 PNG11개는 MSW 화면 증거로 유지되며 실제API 캡처로 재분류하지 않는다. 시안 없이 기존 컴포넌트·토큰 사용 원칙과 레이아웃은 그대로다.
- 재현용 임시 harness와 비밀을 담지 않은 결과는 `.local/490-live/`에 보관했다. 인증 세션은 런타임 종료 후 사용하지 않는다. 추가 검토 시 환경을 임의 재사용하지 말고 별도 지시를 따른다.

## 확인 방법

- 실제 API: 빈 목록/기본꺼짐3줄/운영값7개, 웹훅 생성201·이름변경·URL교체·hint/암호화·삭제204, 이름중복409·URL422, 운영값 전체교체와 반영값, 운영7개×문자열/실수/bool21개 거부와fields, 범위/재시도순서/화면URL 오류.
- 실제 API: 심각도 문자열/실수/bool3개 거부와fields, 정수4/null 반영, L3 필드생략/심각도거부, 웹훅필요/없는웹훅, 사용중삭제409 kinds, 가짜failed이벤트 조회, 키없음503 네조회, 연결해제/삭제CASCADE 후실패0.
- 실제 로그인/권한: admin CRUD, notify미보유 analyst 네조회403, read-only analyst 네조회200·변경403, 실제 me의 권한목록 확인.
- DOM 실제HTTP: 서버bounds/실패/hint 로딩, SettingsForm 정수JSON·만료분→초와 재조회반영, RuleForm 정수/null/L3생략, WebhookForm CRUD, 화면주소 오류안내와입력유지, 권한없는계정403, read-only 비활성 표시.
- API와 임시 DOM 테스트 결과: `.local/490-live/results.json`, `run.log`, `frontend-result.log`. 임시 DOM 파일은 frontend에서 제거하고 `.local/490-live/notify-live.test.tsx`에 보관했다.
- 통합 작업 트리 필수검사: ruff format --check 708개 파일, ruff check 통과. pytest 4247 passed/1209 deselected, 경고17건(Qdrant 호환버전 조회 등). contracts52개 일치, lint 통과(기존 Fast Refresh 경고1건), 화면 전체314개 통과(maxWorkers=2), build 통과(기존 큰청크 경고). 이번 제품 검사에는 실패가 없었다.
- 임시 API는 검증 하네스 finally에서 종료했고, 전용 PostgreSQL도 pg_ctl로 종료해 no server running 상태를 확인했다. DB 파일과 비밀없는 검토자료는 남겨 두었다.
- 개인 `.env`·`config/local.toml` 없는 새 클론 `.local/490-integrated-check`에 통합 index 패치를 적용하고 프런트 코드 일치를 확인했다. frozen 설치 뒤 contracts52개·lint·전체314개(maxWorkers=2)·build 모두 통과했다. 설정/의존성/테스트 제한을 바꾸지 않았다.
- 실제API 기반 DOM 확인은 위4개 테스트 범위다. 키없음503은 실제HTTP로 확인했지만 해당 배너의 실제API DOM/브라우저 확인은 하지 않았다. 일시DB오류·빈목록·기타오류의 시각 상태는 기존MSW 증거이며 실제API 화면 증거가 아니다.
