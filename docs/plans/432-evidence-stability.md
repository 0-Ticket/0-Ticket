---
issue: 432
date: 2026-12-05
owner: uptime-zero
supersedes: []
---

# 근거 발급·발췌 안정화

## 목표

DB 연결의 기본 행 형식과 관계없이 이미 발급한 근거를 재사용하고 발췌를 읽는다. SIEM 문자열 값에 NUL이나 짝 없는 서로게이트가 있어도 결과를 모델에 전달하고 Agent Log를 저장하며, 치환으로 저장할 수 있는 근거는 원문을 보존해 발급한다. 다른 계약 위반은 해당 근거 단위로 처리한다.

## 방법

### 근거 조회와 발급

1. `_existing()`과 `evidence_excerpts()`의 조회 커서에 `row_factory=tuple_row`를 지정한다. 현재 위치 인덱싱으로 값을 읽고 발췌의 입력 순서를 지킨다.
2. `escape_unstorable()`을 공용으로 빼서 기존 Alert 정규화와 근거 발급에 사용한다. D-049에 따라 NUL은 `\u0000`, 짝 없는 서로게이트는 소문자 16진수 `\udxxx` 여섯 글자로 표시한다. `serialize_original()`로 직렬화한 원문은 `raw_records.original_text`에 보존하고, `event_row(...)`가 만든 행 전체를 치환한 뒤 Event 계약을 검사한다. `ocsf.message`와 `summary`, 공통 매핑으로 채우는 `entities`가 같은 처리를 거친다.
3. `issue()`에 빈 `refs`가 오면 즉시 `Issued({}, 0)`을 반환한다. `refs`가 있으면 첫 조회 전에 `siem_profile`을 한 번 검사한다. 비어 있지 않은 문자열이며 NUL과 짝 없는 서로게이트가 없을 때 조회한다. 프로필 오류는 호출 전체의 설정 오류로 처리한다.
4. 문서별 `evidence_rows()` 호출에서 `ContractError`가 나면 `dropped`를 1 올리고 다음 문서로 넘어간다. 경고에는 계약 이름, 위반 건수, 위반별 `path: rule`을 남긴다. 발급 코드가 구성하는 계약 행에 한해 이 로그를 남긴다. 실패한 근거는 `dropped` 건수로 반환한다. 경고와 실패 반환에는 문서 참조, 원문, 입력 값을 싣지 않는다.

### 도구 결과, 모델 입력, Agent Log

1. `query_siem`의 필드 값과 `count_siem`의 버킷 값에 들어 있는 문자열은 핸들러가 결과 길이를 재고 자르기 전에 치환한다. 각 핸들러의 길이 검사와 레지스트리의 최종 검사가 같은 결과를 잰다. 객체 키 치환과 충돌 검사는 Agent Log의 저장 준비에서 수행한다. `siem_ref` 저장 키와 인용 검증에 쓰는 원문 조회 맵은 보존한다.
2. 도구 결과와 `task.data`의 JSON 텍스트는 짝 없는 서로게이트까지 이스케이프해 UTF-8로 전송할 수 있게 한다. 도구의 `dumped_len()`과 실제 도구 결과는 같은 직렬화 경로를 쓴다. 공통 모델 입력 필터에서 비밀 가림으로 다시 직렬화된 항목을 포함해 전송할 텍스트를 안전하게 만든 뒤 모델 입력 예산을 잰다. `first_call_size()`도 같은 입력 처리를 거쳐 L2 보고 발췌의 길이를 잰다. 저장 원문을 다시 읽는 발췌와 SIEM 외 도구 결과도 이 입력 경로를 거친다.
3. Agent Log 쓰기 직전의 `prepare()`에서 원래 키로 비밀을 가리고, D-049 치환을 적용한 다음 `agent_log` 계약을 검사한다. 도구 인자, 도구 결과, 모델 입출력과 `details`가 쓰기 경계를 거친다. `model.input`과 `records.output`에는 D-036·D-048에 따른 일치 규칙을 적용한다. `aggregate` 도구 로그는 핸들러 결과 구조를 사용하며, SIEM의 문자열 값은 모델과 로그가 같은 치환 결과를 쓴다.
4. Agent Log에서 두 객체 키가 치환 후 겹치면 기존 D-049의 `EscapeCollisionError`를 내고 쓰기 실패 경로에서 `log_error`로 마친다. 충돌 시 값 덮어쓰기와 별칭 생성은 하지 않는다.

## 바꿀 곳

- `src/soc/evidence/issue.py`, `src/soc/evidence/excerpt.py`의 조회 커서와 근거 발급 처리.
- `src/soc/normalize/run.py`와 공용 치환 함수의 위치. Alert 정규화는 공용 구현을 사용한다.
- `src/soc/tools/siem.py`의 조회·집계 값 변환과 `src/soc/tools/registry.py`의 모델 전달용 JSON 직렬화.
- `src/soc/agent/runner.py`의 모델 입력 처리와 길이 계산, Agent Log 쓰기 준비.
- `tests/fixtures/`의 손 샘플, `tests/test_evidence_issue_db.py` 및 SIEM 도구·Agent Log·L2 보고 입력 관련 테스트.

## 다른 코드와 맞물리는 곳

- L1·L2·L3는 공용 `issue()`에서 발급 결과를 받는다(D-085). `Issued.evidence_ids`에는 성공한 발급·재사용 ID를, `Issued.dropped`에는 실패 건수를 담는다. L2는 발췌와 Agent Log의 SIEM 결과를 보고 입력에 쓰므로 두 결과의 필드 구조를 보존한다.
- `first_call_size()`는 `fit_to_budget()`이 L2 보고 입력의 발췌를 고를 때 사용한다. 실제 전송과 길이 계산에 같은 입력 처리를 적용한다.
- 공통 계약, DB 스키마, 설정 키는 기존 형식을 사용한다.

## 범위 밖

- L2·L3 워커의 발급 외 저장 단계 예외 기록과 재시도 정책 변경.
- 저장 불가 문자열에 대한 `validate_contract()` 사전 검사 완화.
- 객체 키 충돌을 해소하기 위한 새 표현이나 별칭.

## 완료 기준

- [ ] `dict_row` 연결에서 최초 근거 발급, 같은 ID 재사용, 순서대로 읽는 발췌를 DB 테스트로 확인한다.
- [ ] 빈 인용은 기본 프로필을 쓰는 L2 경로에서도 발급 0건과 실패 0건으로 처리된다. 인용이 있는 호출에서 잘못된 프로필은 조회 전에 설정 오류가 된다.
- [ ] 치환으로 직렬화 길이가 늘어나는 `query_siem` 한도 경계 샘플에서 기존 자르기 규칙으로 결과가 한도에 들어가고 레지스트리 검사를 통과한다. `count_siem`의 버킷 값도 길이 계산 전에 치환된다.
- [ ] SIEM 문서의 모델 표시 필드에 NUL이나 짝 없는 서로게이트가 있어도 가짜 모델 실행이 완료되고 Agent Log가 저장된다. 가짜 비밀 값은 모델 전달 결과와 Agent Log에서 가려지고, Agent Log의 저장 준비는 원래 키를 기준으로 가린 뒤 치환한다.
- [ ] L2 보고 발췌와 SIEM 외 도구 결과가 모델 입력으로 전달될 때 저장 불가 문자가 UTF-8 전송이나 Agent Log 쓰기를 막지 않는다. 구조화된 도구 인자와 모델 응답의 Agent Log 기록에도 같은 저장 준비가 적용된다.
- [ ] `ocsf.message`에 쓰이는 `event.dataset` 또는 `event.module`과 `entities`에 쓰이는 `url.original` 등에서 치환으로 살릴 수 있는 근거는 발급된다. `json.loads(original_text)`의 결과가 가져온 원문과 같다.
- [ ] 치환과 무관한 계약 위반 샘플(예를 들어 `@timestamp = -1`)은 해당 근거만 `dropped`가 증가하고 같은 호출의 뒤 문서는 발급된다. 경고에 위반 경로와 규칙이 있으며, 경고와 실패 결과에 참조 원문이나 입력 값이 없다.
- [ ] Agent Log의 객체 키가 치환 후 겹치면 `log_error`로 끝나고 어느 값도 다른 값으로 덮어쓰지 않는다.
- [ ] 손 샘플로 위 동작을 확인하고 `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`, 관련 `uv run pytest -m db` 테스트가 통과한다.

## 토론으로 정한 것

- NUL과 짝 없는 서로게이트에 D-049 표현을 재사용한다. 원문 보존과 Event 파생값 치환을 각각 검증하고, 치환할 수 있는 근거는 반드시 발급한다.
- SIEM 두 도구는 `aggregate`다. `records.output`과 `model.input`의 일치 규칙을 구별하고, SIEM 값은 핸들러의 길이 계산 전에 치환한다. 모든 Agent Log는 비밀 가림을 먼저 하는 공통 저장 준비를 거친다(D-098).
- Agent Log의 키 충돌은 D-049처럼 실패 처리한다. 드문 충돌을 위해 키 별칭을 도입하면 기존 구조를 읽는 코드와 비밀 가림에 영향이 생긴다.
- 빈 `refs`는 설정 검사보다 먼저 처리한다. 실제 발급이 있을 때만 프로필을 검사해 L2의 빈 인용 경로를 보존한다.
- 문서별 계약 위반은 참조값 없이 위반 경로와 규칙을 경고로 남긴다. 치환 성공과 별도의 계약 위반 격리를 독립적으로 확인한다.

## 바뀐 점
