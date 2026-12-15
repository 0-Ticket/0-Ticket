---
issue: 478
date: 2026-12-13
owner: Juhyeok0603, Pandyo
plan: 478-incident-attacker-side.md
supersedes: []
---

# Incident 그래프와 엔티티 표가 서버 기준으로 공격자 측을 표시한다

## 한 일

- 1단계 기록 `478-incident-attacker-side.md`를 이어받았다. 백엔드·API·계약·생성 타입·시드는 변경하지 않았다.
- 그래프와 직접 연결 목록은 같은 화살표 계산을 쓴다. flow가 있는 IP–IP만 연결 시작→받은 쪽이고 다른 종류 연결은 기존 role 규칙이다. 여러 Alert가 같은 방향의 선으로 합쳐지면 미확인 관측 하나라도 있을 때 미확인 표시를 보존한다.
- 서버와 같은 엔티티 정규화로 공격자 키를 비교한다. 표시 원문은 유지한다. host/domain/user/file_hash는 소문자, URL/process는 대소문자를 유지하고 IPv6는 표준 URL 호스트 파서로 축약한다.
- 표에는 측 열(공격자 측 / 공격자 측·근거 약함 / —), 측 정렬, 공격자 먼저·연결 수 내림차순 기본 순서, 공격자 측만 필터가 있다.
- 그래프에도 같은 강도의 라벨이 붙는다. 소유자가 실제 화면 후보 B를 확정했다: 종류 색 유지, 황토색 바깥 테두리(trusted 실선/weak 점선), 옅은 황토색 라벨, 미확인 화살표는 회색 점선. 범례는 시작한 쪽이 곧 공격자가 아니며 나간 연결에서 공격자 측이 화살표 머리일 수 있음을 설명한다.
- 손으로 만든 `tests/fixtures/frontend/incident_attacker_side.json`과 새 모델·표·그래프 테스트가 방향 뒤집힘, 비IP 역할 유지, IPv6·대소문자 정규화, outbound 공격자 머리, 미확인 선 병합, Incident별 측, 표 필터를 확인한다. 기존 개발 샘플에는 필수 응답 필드를 채웠다.

## 계획과 달라진 점

- 기존 기록은 보존하고 프런트 기록을 별도 파일로 남겼다.
- 소유자가 이번 로컬 화면의 로그인·탐색·수동 PNG 캡처에 Playwright 사용을 명시 허용했다. 저장소 의존성·설정 추가와 이미지 비교 도구 도입은 없다.
- 소유자가 표 모집단 유지와 Incident별 같은 IP 차이를 개발 DB 그래프 및 수동 fixture로 검증하도록 정했다. Incident 7의 incident.entities에는 공격자 IP 하나만 있어서 다른 IP 행은 표에 추가하지 않았다.

## 다음 사람이 알아야 할 것

- 표는 기존 incident.entities만 보여 주며 피해 쪽을 별도로 판정하거나 Alert 엔티티를 합쳐 새 행을 만들지 않는다. 그래프는 Alert 엔티티도 그리므로 같은 IP의 Incident별 차이를 볼 수 있다.
- 같은 선에 확인·미확인 Alert가 함께 있으면 회색 점선으로 보인다. 소속선·일반 연결선에는 이 처리가 없다.
- Pen MCP는 사용량 제한이었다. 소유자가 허용한 비파괴 JSON 읽기로 `design/0-Ticket.pen`의 `Incident 상세 · 관계 그래프` 프레임(THzQa, 1440×1000) 문구·구조만 확인했다. **시안 이미지와의 시각 대조는 미실시**다.
- 시안과 다른 점: 공격 출발지·도착 서버 대신 기존 packet role와 별도 공격자 측 표시, 시안에 없는 미확인 방향 범례. 위험 경로·HTTP 요청 선 라벨·4단계 경로·웹서버 자산 종류는 응답 근거가 없어 제외했다. 종류 색·아이콘·배치는 기존 D-096 구현을 유지한다.
- 전후 PNG는 `/tmp/478-screenshots/`에 있으며 저장소에 커밋하지 않았다. 사람이 PR에 첨부한다(D-075). `before-{6,7}-{graph,entities}.png`가 변경 전, `after-{6,7}-graph-admin.png`가 최종 Ticket 보기, `after-{6,7}-entity-graph-admin.png`가 최종 Entity 보기다. 관리자·분석가의 표 캡처는 `after-{6,7}-table-{admin,analyst478}.png`다.
- `after-final-sample.png`는 실제 API 응답 외형에 수동 fixture의 방향·강도 값을 브라우저에서만 합성한 검토용 화면이다. weak·미확인 점선을 보여 주며 실제 DB 결과로 세지 않는다. 후보 A/B 이미지·CSS도 같은 폴더에 있다.
- 기존 기본 병렬 프런트 테스트는 부하에 따라 실패한다. 이번 작업의 첫 전체 실행은 정책 화면 초기 checkbox 대기 1건(284 passed), 두 번째는 App 목록·Ticket 상세 초기 로드 2건(285 passed)이 실패했다. 정책 테스트는 현재 코드와 기준 HEAD에서 단독 8건 모두 통과했다. 수정 전 HEAD 1ce451a 전체 실행도 다른 7건의 timeout/초기 로드 실패(272 passed)를 재현했다. 동일 정책 실패 자체는 기준 HEAD에서 재현되지 않아 그 정확한 원인은 확정하지 않았다. 기존 병렬 UI 테스트 안정성 조사만 후속 이슈 후보로 보고하며 관련 제품 코드·테스트 대기 시간·설정은 바꾸지 않았다.
- 작업 트리의 개인 config/local.toml 때문에 Python 검사 6건이 실패한다. 1단계 기록과 같은 원인이며, 개인 설정과 .env를 제외한 최종 코드 복사본은 4107건 모두 통과했다. 원래 설정·DB는 바꾸지 않았다.

## 확인 방법

- 구현 전 새 모델 테스트: 4 failed(새 정규화·측·flow 동작 미구현).
- 최종 `pnpm contracts:check`: 생성 타입 42개 일치.
- 최종 `pnpm lint`: 통과(기존 flow-chart.tsx 경고 1건).
- 최종 `pnpm test --maxWorkers=2`: **287 passed**, 19개 파일 전체. 테스트를 제외하거나 timeout을 바꾸지 않았다.
- 최종 `pnpm build`: 통과(기존 크기 제한 안내 경고).
- `uv run ruff format --check .`, `uv run ruff check .`, `git diff --check`: 통과.
- `uv run pytest`: 원 작업 트리 4101 passed/기존 개인 설정 실패 6건. 개인 설정을 제외한 복사본에서 4107 passed, 1126 deselected(저장소 기본 마커 설정).
- 새 표 테스트의 초기 실패는 측/최초 관측 버튼을 함께 찾는 테스트 선택자 문제였고 정확한 접근성 이름으로 수정했다. 첫 빌드의 새 테스트 타입 오류(ByRoleOptions에 없는 exact)도 수정하고 전체 검사에 포함했다.
- 관리자·분석가 계정 각각 개발 DB Incident 2건의 Ticket/Entity 그래프·공격자 필터를 확인했다. 같은 IP는 Incident 한쪽에서만 공격자 측이고 각각의 IP–IP 화살표는 1개다. 두 계정에서 브라우저 pageerror는 0건이다.
- 비로그인 접근은 실제 로그인 리다이렉트로 확인했다. 빈 그래프·표는 기존 개발 샘플, 서버 오류와 incident.read 권한 거부는 브라우저의 합성 응답으로 확인했다(실제 계정 권한 변경 없음). PNG: `empty-graph.png`, `empty-table.png`, `error.png`, `no-permission.png`, `unauthenticated.png`.

## 2026-12-13 후속: flow 기준 노드 부제

- 소유자가 부제 수정 보류를 취소하고 계획 56행의 D-110 대체 규칙에 따라 진행하도록 지시했다. 위 기록의 시안 차이 중 "기존 packet role" 부제 설명은 이 후속 변경으로 대체된다.
- flow가 있는 Alert의 IP는 패킷 출발지·목적지 대신 **연결 시작 쪽 / 받은 쪽**을 표시한다. 여러 flow에서 양쪽이면 **연결 시작 쪽·받은 쪽**을 두 문구 그대로 표시한다. 소유자가 제시한 문구만 사용했다.
- 접힌 Ticket의 엔티티가 같은 Alert의 packet role를 다시 더하지 않도록 소속 Alert의 flow를 사용한다. Ticket·Alert 값의 정규화가 같은 IP에도 적용된다. flow 없는 Alert 관측의 기존 역할과 IP 외 엔티티의 역할은 유지하며, flow와 flow 없는 관측이 함께 있으면 확인된 연결 역할과 기존 관측 역할을 모두 보존한다.
- 공격자 측 B 라벨·색·테두리와 화살표·범례·표는 바꾸지 않았다. 연결 시작 쪽을 공격자와 동일시하지 않는다. 선택 패널과 직접 연결 목록도 같은 부제 계산을 쓴다.
- 첫 정규화 오류는 별도 커밋 `180164b`로 먼저 처리했다. 세부 기록은 `478-incident-attacker-side-ipv6.md`다.
- 부제 회귀 테스트는 수정 전 4 failed, 수정 후 관련 30건 통과. 최종 `pnpm contracts:check` 42개 일치, `pnpm lint` 통과(기존 경고 1건), `pnpm test --maxWorkers=2` **292 passed / 20파일**, `pnpm build` 통과(기존 chunk 크기 안내)다. 이번 전체 실행에서는 간헐 실패가 없었다. maxWorkers=2가 항상 안정적이라는 뜻은 아니며, 기존 병렬 불안정은 검토자가 기준·최종 반복 실행으로 변경 무관 판정했다는 전달을 받았다.
- 관리자 개발 DB Incident 6/7의 Ticket·Entity 보기를 캡처하고 같은 IP가 각각 연결 시작 쪽 / 받은 쪽으로 표시되는 것을 확인했다. 바뀌기 전 PNG는 `/tmp/478-screenshots/before-subtitle-{6,7}-graph.png`, 바뀐 뒤는 `after-subtitle-{6,7}-graph.png`, `after-subtitle-{6,7}-entity-graph.png`다.
- 양쪽 flow를 가지는 합성 화면은 `/tmp/478-screenshots/after-subtitle-both-flow.png`, 선택 패널은 `after-subtitle-both-flow-inspector.png`다. 두 문구가 모두 보이며 기존 공격자 측 표시는 유지한다. 이 두 화면은 브라우저에서만 합성한 검토용 응답이고 실제 DB 결과로 세지 않는다. 시안 이미지 대조 미실시 및 이전 JSON 대조 범위는 그대로다.
