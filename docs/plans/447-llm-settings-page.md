---
issue: 447
date: 2026-12-07
owner: Pandyo
supersedes: []
---

# 관리자 전용 LLM 설정 화면

## 목표

admin이 화면에서 LLM을 등록·수정·삭제해 작업 7개에 연결하고, 연결 확인을 거쳐 저장한다. 어떤 작업이 비어 어떤 워커가 기다리는지 배너와 순서도로 보인다.

## 방법

디자인을 `design/0-Ticket.pen`에 먼저 반영하고, 샘플·테스트·코드 순서로 만든다.

### 상태 API 확장 (`GET /api/llm/status`)

- `slots[].ready`: 연결돼 있고 저장한 키를 풀 수 있으면 `true`(키 없는 로컬 모델 포함). 실행기의 `llm_store.ready_slots`와 같은 판단을 쓰고 **외부 모델은 부르지 않는다**
- `missing`의 뜻(연결 안 된 작업)은 그대로다
- `workers`에 `normalize`, `ticketing`(작업 없음)을 더해 9개
- `edges`: `{"from": 워커, "to": 워커, "label": 문자열 또는 null}`. `llm_store.WORKERS`와 같은 곳에서 관리한다

| from | to | label |
|---|---|---|
| `normalize` | `ticketing` | |
| `ticketing` | `l1_judge` | |
| `l1_judge` | `l2_ticket_index` | |
| `l2_ticket_index` | `l2_branch` | |
| `l2_branch` | `l2_analyze` | |
| `l2_analyze` | `case_index` | 사람 승인 |
| `l3_hunt_hypothesize` | `l3_hunt_verify` | |
| `l3_hunt_verify` | `l2_ticket_index` | |

### 메뉴와 접근

- 사이드바 "관리" 그룹의 "LLM 설정"(`/llm`). admin 역할에게만 보인다(다른 관리 메뉴처럼 흐리게 두지 않고 숨긴다)
- analyst가 주소로 들어오면 기존 403 화면을 보이고 `/api/llm`을 부르지 않는다
- 마스터 키가 없으면(`llm_master_key_missing`, 503) 이유를 안내한다

### 화면

- 상단: 작업 7개의 연결 상태(연결됨 / 미연결 / 키 확인 필요)
- 배너: `ready=false`인 작업이 있으면 "LLM 미설정 작업 N개: 해당 워커 대기 중"과 대기 워커 이름. 이 화면에만 둔다
- 목록: 이름, 모델 ID, base URL, 키 끝자리, 연결된 작업. 모두 텍스트로만 표시한다
- 등록·수정 창: 이름, 제공업체, base URL, 모델 ID, API 키, 작업 선택
  - 제공업체 프리셋은 base URL만 채우고 고칠 수 있다. Gemini `https://generativelanguage.googleapis.com/v1beta/openai/`, Mistral `https://api.mistral.ai/v1`, 직접 입력
  - 수정에서 키는 "변경"을 눌러 넣을 때만 바뀐다. 키 없는 등록은 보내 보고 서버의 `llm_key_required`를 안내한다
- 삭제: 연결된 작업이 있으면 이유를 안내하고 막는다
- 갱신: 자동 갱신 없이 저장·삭제 뒤에만 다시 읽는다

### 작업 선택

- 대목차를 선택하면 비어 있는(또는 이 LLM의) 작업이 모두 선택되고 해제하면 모두 해제된다. 일부만 선택되면 중간 상태다
- 다른 LLM이 쓰는 작업은 선택할 수 없고 그 LLM 이름을 보인다

### 연결 확인과 저장

- 연결 확인 결과는 성공 또는 실패 종류만 보인다
- 주소·모델·키가 바뀌거나 작업을 추가할 때만 확인을 통과해야 저장이 켜진다. 이름 변경과 작업 해제는 바로 저장한다
- 주소·모델·키·작업을 바꾸면 확인 결과를 초기화한다
- 서버가 저장 때 다시 확인하므로 저장 실패(`llm_check_failed`, `llm_slot_taken`, `llm_name_taken`, `llm_changed` 등)도 안내한다

### 키 다루기

- 키 칸은 가려서 보인다. 값은 React state에 두지 않고 입력 칸(ref)에서 읽어 보낸다
- TanStack 캐시에 남지 않게 키를 `useMutation` 변수로 넘기지 않는다
- 저장 성공, 취소, 창 닫기, 페이지 이동 때 칸을 비운다. 연결 확인 뒤와 저장 실패 때는 남긴다
- 로컬 저장소, 주소, 콘솔 로그에 남기지 않는다

### 순서도

- API의 `workers`와 `edges`로 그린다. 노드에 필요한 작업, 연결된 LLM 이름, 상태를 보이고 막힌 워커를 눈에 띄게 한다
- 읽기 전용이다. 새 라이브러리 없이 CSS/SVG로 그린다
- LLM 준비 상태만 보인다. 워커 프로세스가 도는지는 보이지 않는다

## 바꿀 곳

- `design/0-Ticket.pen`: LLM 설정 화면
- `src/soc/agent/llm_store.py`: `WORKERS`에 두 워커, `edges`, 준비 판단 재사용
- `src/soc/api/`: `llm_models.py`, `routes/llm.py`
- 생성 타입(`pnpm contracts`)
- `frontend/src/`: LLM 설정 화면, `layout.tsx`, `api/client.ts`(DELETE, 오류의 `failure`·`slots`·`status`), 스타일, 테스트
- `tests/test_llm_settings.py`, `tests/test_llm_settings_db.py`: 워커 9개에 맞게 수정(#446 테스트)

## 다른 코드와 맞물리는 곳

- `/api/llm/status` 응답: `slots[].ready`, `edges`, 워커 2개 추가
- `llm_store.WORKERS`: 항목 2개 추가. 실행기도 읽지만 작업이 없어 동작은 같다
- `frontend/src/api/client.ts`의 `ApiError`는 다른 화면도 쓴다. 필드를 더하기만 한다

## 범위 밖

- 파이프 켜고 끄기, 워커 실행 상태 표시
- 다른 화면의 미설정 배너, 자동 갱신
- 모델 ID 목록 조회, 마스터 키 교체

## 완료 기준

- [ ] admin에게만 메뉴가 보이고, analyst가 주소로 들어가면 403 화면이 나온다
- [ ] 작업 7개의 연결 상태와 미설정 배너가 보인다
- [ ] 대목차 선택은 비어 있는 작업 전체 선택·해제, 작업 선택은 그 하나만 선택된다
- [ ] 다른 LLM에 연결된 작업은 선택할 수 없고 그 LLM 이름이 보인다
- [ ] 주소·모델·키 변경이나 작업 추가는 연결 확인을 통과해야 저장할 수 있고, 값을 바꾸면 확인이 초기화된다. 이름 변경과 해제는 바로 저장된다
- [ ] 저장 성공, 취소, 창 닫기, 페이지 이동 때 키 입력 칸이 비워진다
- [ ] 키가 저장 후 입력 칸, 목록, 주소, 콘솔, 로컬 저장소, TanStack 캐시에 남지 않는다
- [ ] 수정은 새 키를 넣을 때만 키가 바뀌고, 연결된 LLM 삭제는 막힌다
- [ ] 상태 API의 `ready`는 복호화할 수 없는 키에서 `false`이고 외부 모델을 부르지 않는다
- [ ] 순서도의 워커·작업·순서는 API 응답으로 그리고, 작업을 연결·해제하면 노드 상태가 바뀐다
- [ ] `design/0-Ticket.pen`이 코드와 일치한다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, 관련 `-m db` 테스트, `frontend/`의 `pnpm contracts:check`·`lint`·`test`·`build` 통과
- [ ] 손으로 확인: 등록 → 연결 확인 → 저장 → 배너가 사라지는 것을 본다
- [ ] PR에 전·후 스크린샷(D-075)
- [ ] PR 설명에 "#446 선행, #446 테스트를 워커 2개 추가에 맞게 수정"을 적는다
- [ ] `docs/notes/447-llm-settings-page.md`에 개발 기록

## 토론으로 정한 것

- 배너: "파이프(L1~L3) 대기 중"은 실제와 달라 워커별 대기로 쓴다(#446)
- 저장 조건: 항상 확인을 요구하면 키가 폐기된 LLM의 연결을 풀 수 없다(#446)
- 순서 정보: API에 없어 이 이슈에서 백엔드에 더한다
- `ready` 추가: 저장한 키를 못 풀면 "연결됨"으로 보여도 워커가 기다린다
- 대목차: 일부가 사용 중이면 비어 있는 것만 선택한다
- 메뉴 "LLM 설정"(`/llm`), 자동 갱신 없음
- 완료 기준의 `frontend/AGENTS.md`는 없는 파일이라 루트 `AGENTS.md`의 검사로 바꿨다
- 브랜치: #446이 머지 전이라고 보고 446 브랜치에서 만들기로 했으나, 이미 머지돼(PR #448, 파일 차이 없음) `origin/main`에서 만들었다

## 바뀐 점

- 2026-12-07: 사람이 고친 디자인에 맞춰 작업 상태 칩 카드와 SVG 순서도를 "AI Stage Rail" 하나로 합친다. 작업별 상태와 LLM 이름은 Rail 카드에 보이고, LLM을 안 쓰는 워커는 "LLM 불필요"다
- 2026-12-07: 디자인의 "승인"·"Case 반영" 문구는 실제 동작과 달라 "위협 발견 → L2 분석"으로 쓴다
- 2026-12-07: main에 머지된 #424의 `event_llm`(작업 `norm_event`, 8번째)을 더한다. 헌팅 파이프라인 오른쪽의 "룰 기반 정규화 실패 시 LLM 기반 정규화" 상자이고, 순서는 `normalize → event_llm`이다. 작업은 8개, 워커는 10개가 된다
