---
issue: 446
date: 2026-12-07
owner: Pandyo
plan: 446-llm-settings-db.md
supersedes: []
---

# LLM 연결을 DB로 옮기고 작업별로 연결한다

## 한 일

LLM의 주소·모델·키가 설정 파일·환경변수에서 DB(`llm_connections`·`llm_slots`·`llm_changes`, 마이그레이션 0008)로 옮겨졌다.
admin이 `/api/llm`으로 등록해 작업 7개에 연결하고, `run_agent`는 run마다 그 작업의 LLM을 읽는다.
실행기는 워커가 쓰는 작업이 비어 있으면 그 워커를 건너뛴다. 핵심 코드는 `soc/agent/llm_store.py`(저장·검사), `check.py`(연결 확인).

## 계획과 달라진 점

- 워커별 작업 표(`llm_store.WORKERS`)는 워커 이름으로 찾는다. 새 LLM 워커를 만들면 이 표에 넣어야 대기·상태 API에 반영된다.
- API 오류 코드: `llm_master_key_missing`(503), `llm_key_required`·`llm_url_not_allowed`·`llm_check_failed`(422, 뒤의 것은 `failure`·`status` 포함), `llm_slot_taken`·`llm_in_use`·`llm_name_taken`·`llm_changed`(409). #447이 쓴다.
- 조회의 키 끝자리(`key_hint`)는 12자 이상 키만 4자를 준다.
- 연결 확인의 실패 종류에 `connection_failed`, `url_not_allowed`를 더했다.

- 샘플의 "공인 IP"(`fixtures/llm_settings/connection.json`)는 문서용 대역이 아니라 `example.com`의 옛 공인 주소다. 문서용 대역은 공인이 아니라서 base URL 검사를 통과하는 샘플을 만들 수 없다(`docs/security.md` "데이터"의 예외, 사람 확인 필요). 테스트는 이 주소에 접속하지 않는다.

## 다음 사람이 알아야 할 것

- **배포할 때:** `LLM_MASTER_KEY`를 API·실행기·파이프·`soc.l3 hunt`에 같은 값으로 넣고, 마이그레이션 뒤 LLM을 등록해야 L1·L2·L3가 돈다. 개인 `config/local.toml`의 `[llm] base_url`·`model`·`api_key_env`는 이제 읽지 않는다.
- 마스터 키를 바꾸면 저장한 키를 풀 수 없다(교체 기능 없음). 워커가 대기하고 `key_hint`가 null이 된다. 키를 다시 입력해 저장한다.
- 실행 중에 연결을 풀면 그 라운드에 이미 가져간 건은 `provider_error`가 되고 L1은 실패 횟수에 센다.
- DNS 리바인딩은 막지 못한다(`llm_store.check_base_url`의 shortcut 주석).
- 개발 DB 등록: `uv run python -m soc.agent.dev_llm_seed --base-url <주소> --model <이름>`(키는 `LLM_DEV_API_KEY`). `-m llm` 테스트는 이 등록을 임시 DB로 복사해 쓴다.
- `config/local.toml`의 `[tools.allowed]`가 있으면 기본 테스트 5건이 실패한다. 검사할 때는 그 파일을 잠시 치우거나 사본에서 돌린다.
- 로컬 uv 0.6.6으로 `uv add`·`uv run`을 하면 `uv.lock` 전체가 옛 형식(revision 1)으로 다시 써진다. `UV_FROZEN=1`로 돌리고 `cryptography` 두 줄만 손으로 넣었다.

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, `uv run pytest -m "db or qdrant"`, `frontend/`의 `pnpm contracts:check`·`lint`·`test`·`build`
- 결과(2026-12-07): ruff 통과, 기본 테스트 3723개, `db`·`qdrant` 997개, 화면 테스트 262개 통과, 생성 타입 차이 없음
- 새 테스트: `tests/test_llm_settings.py`, `tests/test_llm_settings_db.py`
- 개인 `config/local.toml`의 `[tools.allowed]` 때문에 기본 테스트 5건이 실패해, 그 파일을 뺀 사본에서 돌렸다.
- 확인하지 못한 것: 실제 모델 등록 → 연결 확인 → Ticket 처리(완료 기준), `-m llm` 테스트, Gemini·Mistral 호환.
