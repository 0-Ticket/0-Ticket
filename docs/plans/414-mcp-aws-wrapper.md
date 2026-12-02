---
issue: 414
date: 2026-12-01
owner: uptime-zero
supersedes: [397-aws-state-tools.md]
---

# 레지스트리 기반 표준 MCP 래퍼로 AWS 관리형 원격 MCP 서버 붙이기

## 목표

AWS 관리형 원격 MCP 서버의 스크립트 실행 도구를 레지스트리 도구 `run_aws_script` 하나로 감싸, 기존 안전장치(태스크별 허용 목록, `agl_` 근거 장부, 결과 길이 상한, 모델 입력 가림, 연속 실패 차단, 기동 검사)를 그대로 받게 한다. 읽기 범위는 AssumeRole 세션 정책(관리형 읽기 정책 + 코드 고정 거부 정책)으로 막는다. 설정만 바꿔 로컬 재생(replay) MCP 서버로 바꿀 수 있다. 코드 고정 API로 만든 AWS 상태 조회 도구 3개(D-090)는 폐기한다. 기본 설정에서는 이 도구가 어느 태스크에도 붙지 않는다.

## 방법

### 1. 도구 `run_aws_script` (D-091)

- 레지스트리 도구 하나. 이름·설명·인자는 코드에 고정한다. 인자는 `code`(문자열, 필수, 길이 상한은 코드 상수) 하나다. 서버가 주는 도구 설명과 `inputSchema`는 모델에게 보내지 않는다(밖에서 온 문자열). 설명에는 `call_boto3` 사용법, 읽기 전용이라는 것, 결과 인용 방법(`call_id`만)을 우리 말로 적는다.
- 서버 쪽 도구 이름 `aws___run_script`·`aws___get_tasks`는 코드 상수다. 모델에게는 `run_aws_script`만 보이고 `get_tasks`·`get_presigned_url`은 보이지 않는다.
- `result_kind="aggregate"`, `bundle="aws"`, `requires_service="aws"`. 장부에는 `call_id`만 들어간다(D-087과 같은 뜻).
- 기본 허용 목록(`config/default.toml` `[tools.allowed]`)에는 넣지 않는다. 켤 때 넣을 태스크는 `l2_investigate`·`l3_hypothesize`·`l3_verify`이고, 켜는 방법은 설정 주석과 기록에 적는다.

### 2. 호출 한 번의 순서

1. 동기 핸들러가 호출마다 전용 데몬 스레드에서 돈다(D-055). 그 스레드 안에서 `asyncio.run`으로 새 이벤트 루프를 만든다. 단계 스레드의 루프에서는 비동기 클라이언트를 쓰지 않는다.
2. 공유 객체 `services["aws"]`에서 임시 자격증명을 받는다(만료 전 갱신은 기존 잠금 그대로).
3. `mcp` SDK(D-092)의 Streamable HTTP 클라이언트로 새 세션을 연다. 서명을 켜면 요청마다 botocore SigV4로 서명한다(서비스 이름 `aws-mcp`, 서명 리전은 설정). 리다이렉트는 따라가지 않는다.
4. `initialize` → `call_tool("aws___run_script", {"code": ...})`. 조회 기본 리전(등록 리전의 첫 값)을 서버 메타데이터 `AWS_REGION`으로 보낸다.
5. 응답이 작업 ID(`working`)면 같은 세션에서 `aws___get_tasks`를 `recommended_wait_seconds`대로 폴링한다. 호출 전체 마감(`deadline_seconds`)을 넘으면 `timeout`.
6. 세션을 닫는다. 호출 사이에 연결을 들고 있지 않는다.

### 3. 결과와 오류

- 결과는 `{"status": "ok", "queried_at": ..., "result": <서버 결과>}` 모양의 객체다. 서버 결과(`structuredContent` 또는 텍스트)는 JSON이면 풀어서 객체로 담아 모델 입력 가림(D-048)의 키 규칙을 받게 하고, JSON이 아니면 문자열로 담는다.
- 길이는 단계별 `max_tool_result_chars`(`ctx.fits`)에 맞춘다. 기존 `shorten_record`로 문자열·목록을 줄이고, 그래도 넘으면 `ToolError("failed", reason="too_large")`.
- 오류 코드:

  | 상황 | 코드 | reason |
  |---|---|---|
  | 서버가 `isError`로 답함(스크립트 오류 포함) | `failed` | `script_error` |
  | 429, 연결 실패·끊김, 5xx | `unavailable` | `throttled`·`connection` |
  | 접속·읽기 제한 또는 호출 전체 마감 초과 | `timeout` | |
  | SigV4 거부(401·403) | `failed` | `auth` |
  | 자격증명을 받지 못함(AssumeRole 실패 등) | `unavailable` | 기존과 같음 |

  재시도와 재연결은 하지 않는다. 오류 문구·응답 본문·ARN은 모델에게 보내지 않는다(기존 `ToolError` 규칙).

### 4. 자격증명과 세션 정책

- 기존 D-090의 자격증명 경로를 이어 쓴다: 서버 기본 자격증명으로는 `sts:AssumeRole`만 부르고, 받은 임시 자격증명으로 `GetCallerIdentity` 계정이 설정과 같은지 확인한 뒤에만 쓴다. AssumeRole이 실패해도 기본 자격증명으로 MCP에 서명하지 않는다.
- AssumeRole에 세션 정책 두 겹을 붙인다. 실제 권한은 고객 역할 정책과 이 세션 정책의 교집합이다.
  - `PolicyArns`: 설정 `managed_policy_arns`(기본 `["arn:aws:iam::aws:policy/SecurityAudit"]`). `arn:aws:iam::aws:policy/`로 시작하는 AWS 관리형 정책만 받고, 1~10개다.
  - `Policy`(인라인, 코드 상수): 비밀이 나오는 읽기 API 거부와 등록 리전 밖 거부.
    - 거부 대상의 기준: EC2 UserData·Launch Template 데이터·콘솔 출력·Windows 암호, Lambda 함수 설정·목록(환경변수), ECS 태스크 정의(컨테이너 환경변수), CodeBuild 프로젝트(환경변수), Secrets Manager 비밀 값, SSM Parameter 값, S3 객체 본문, KMS 복호화. 정확한 액션 목록은 개발 중 정해 기록에 남긴다.
    - 리전 거부: `aws:RequestedRegion`이 등록 리전이 아니면 거부한다. IAM·STS 같은 전역 서비스는 제외한다.
    - 평문 2048자 안에 들어가야 한다(테스트로 확인).
- 고객 역할에도 같은 관리형 정책을 붙여야 한다(교집합이라서). 준비 방법은 기록에 적는다.

### 5. 시작 점검

- 실행기·파이프가 시작할 때 설치하는 `install_service`(기존 함수)가 자격증명 점검 다음에 서버의 `list_tools()`로 `aws___run_script`·`aws___get_tasks`가 있는지, `aws___run_script`의 `inputSchema`가 `code` 문자열을 받는지 확인한다. 서버가 준 설명은 읽지 않는다.
- 계정 불일치·자격증명 거부·도구 없음·스키마 불일치면 도구를 등록하지 않는다. 연결 실패 같은 일시 장애면 등록한 뒤 첫 호출에서 다시 점검한다(D-090과 같은 규칙).
- 레지스트리의 도구 이름은 정적이므로 기동 검사(`check_allowed`, #411)는 바꾸지 않는다.

### 6. 설정 `[tools.aws]`

| 키 | 뜻 |
|---|---|
| `mcp_url` | MCP 서버 주소. 기본 `https://aws-mcp.ap-northeast-1.api.aws/mcp` |
| `mcp_signing_region` | SigV4 서명 리전. 기본 `ap-northeast-1` |
| `sign` | 서명 여부. 기본 `true`. `false`는 `mcp_url`이 `127.0.0.1`·`localhost`일 때만 받는다(재생 서버용) |
| `managed_policy_arns` | 세션 정책으로 붙일 AWS 관리형 정책 ARN 목록 |
| `connect_timeout_seconds`·`read_timeout_seconds`·`deadline_seconds` | 기존 키 그대로 |
| `role_session_name`, `[[tools.aws.accounts]]`(`id`·`role_arn_env`·`regions`) | 기존 키 그대로. `regions`는 이제 메타데이터 기본 리전과 리전 거부 조건에 쓴다 |
| `list_max_items` | 지운다(기존 도구 전용) |

`sign = false`이면 AWS 자격증명이 없어도 도구를 등록한다(재생 서버로 실험할 때). 이때도 `[[tools.aws.accounts]]`의 `regions`는 메타데이터 기본 리전으로 쓴다. 새 환경변수는 없다.

### 7. 재생 MCP 서버 `soc.tools.mcp_replay` (D-093)

- 실행: `uv run python -m soc.tools.mcp_replay --data <JSON 파일> [--port N]`. `127.0.0.1`에만 열고 인증은 없다. Streamable HTTP로 `aws___run_script`·`aws___get_tasks`를 제공한다(실제 서버와 같은 이름·인자).
- 스크립트를 실행하지 않는다. `ast.parse`로 파싱만 해서 `call_boto3(...)` 호출을 찾고, `service_name`·`operation_name`·`region_name`·`params`가 모두 리터럴(`ast.literal_eval`)이면 데이터 파일에서 같은 항목을 찾아 응답한다. 하나라도 리터럴이 아니거나 파싱이 실패하면(길이 상한, 깊은 중첩 포함) `isError`로 답한다.
- 응답은 실제 서버와 비슷하게 `{"api_calls": [...], "return_value": [<호출별 응답>]}`이다. 기록에 없는 호출은 그 호출 자리에 `not_recorded`를 둔다. 스크립트의 가공 로직(필터, 합치기, 반복)은 재현하지 않는다.
- `aws___get_tasks`는 작업을 만들지 않으므로 항상 "없는 작업"으로 답한다.
- 데이터 형식(JSON):

  ```json
  {
    "format": "soc-aws-replay/1",
    "responses": [
      {"service": "ec2", "operation": "DescribeInstances", "region": "ap-northeast-2",
       "params": {"InstanceIds": ["i-0123456789abcdef0"]}, "response": {"Reservations": []}}
    ]
  }
  ```

  `region`이 없으면 기본 리전과 맞춘다. `params`는 JSON 값으로 같아야 맞는다. 실제 파일은 `data/`(커밋 안 됨)에 두고, 테스트는 `tests/fixtures/aws_mcp/`의 손으로 만든 샘플을 쓴다. 나중에 공개 데이터셋이 확정되면 이 형식으로 바꿔 `--data`로 재생한다.

### 8. 폐기

`get_ec2_instance`·`get_security_group`·`get_iam_principal`과 그 조회 함수, `[tools.allowed]`의 항목, 조회 테스트를 지운다. `AssumeRole`·계정 확인·자격증명 갱신과 그 테스트는 남겨 MCP 서명 경로에 맞게 옮긴다(사람 승인).

## 바꿀 곳

- `pyproject.toml`, `uv.lock`: `mcp==2.3.0` 직접 의존성(이미 lock에 있는 버전)
- `src/soc/tools/aws.py`: 조회 도구 3개 삭제, 세션 정책을 붙인 AssumeRole, MCP 호출 핸들러, 시작 점검에 `list_tools` 확인, 설정 검사 키 변경. 파일이 커지면 MCP 클라이언트 부분을 `src/soc/tools/aws_mcp.py`로 나눈다
- `src/soc/tools/mcp_replay.py`(새 파일): 재생 서버
- `src/soc/tools/__init__.py`: `AWS_TOOLS`를 새 도구로 바꿈
- `config/default.toml`: `[tools.aws]` 키 변경, `[tools.allowed]`에서 AWS 도구 3개 삭제와 켜는 방법 주석
- `tests/test_tools_aws.py`: 조회 테스트 삭제, 자격증명 테스트 유지·이동, 새 테스트 추가
- `tests/test_tools_registry.py`, `tests/test_agent_config.py`: 지운 도구 이름 참조 정리
- `tests/fixtures/aws_mcp/`(새 폴더): 재생 데이터, 서버 응답 샘플, 스크립트 샘플
- `.env.example`: 주석을 새 도구에 맞게 고침(새 변수 없음)
- `docs/security.md`: "모델 입력" 한계의 AWS 항목과 "에이전트 도구의 한계"의 AWS 항목을 다시 씀
- `docs/decisions.md`: 아래 "토론으로 정한 것"의 결정 반영(확정 때 함께 커밋)
- `docs/notes/414-mcp-aws-wrapper.md`: 개발 기록, 역할·정책 준비 방법, 알려진 한계

## 다른 코드와 맞물리는 곳

- 설정 `[tools.aws]` 키: `list_max_items` 삭제, `mcp_url`·`mcp_signing_region`·`sign`·`managed_policy_arns` 추가. 배포의 `config/local.toml`은 `[[tools.aws.accounts]]`를 그대로 쓸 수 있다.
- `[tools.allowed]`: `l2_investigate`·`l3_hypothesize`·`l3_verify`에서 AWS 도구 3개가 빠진다. L2·L3 담당에게 PR에서 알린다(기본 설정에서 AWS 조회 도구가 없어짐).
- 도구 결과 모양: 기존 3개 도구의 결과(Agent Log tool 줄 `output`)를 읽는 코드는 없다(확인함). 지난 Agent Log는 그대로 남는다.
- `soc.tools.aws.install_service`의 이름과 호출 위치(`executor.py`, `pipeline/__main__.py`)는 그대로다.
- 레지스트리(`registry.py`)와 `ArgType`은 바꾸지 않는다.

## 범위 밖

- 레지스트리 `ArgType`의 배열·객체 확장(후속 이슈)
- 설정만으로 아무 MCP 서버의 도구를 붙이는 일반화(도구 정의를 TOML에 두는 것)
- 스크립트를 실제로 실행하는 재생, 공개 데이터셋 선택·변환
- 여러 AWS 계정, 사내·타 클라우드 MCP 서버 연결
- 스크립트 오류 문구를 모델에게 보여 주는 것(지금은 `failed`만 보인다. 스크립트 성공률이 낮으면 새 이슈로 다룬다)
- 실제 AWS 계정에서 확인(테스트는 실제 AWS를 부르지 않는다. 사람이 확인하면 기록에 건수로만 남긴다)

## 완료 기준

- [ ] `docs/decisions.md`에 D-023 수정, D-090 폐기, D-091·D-092·D-093 추가, D-039·D-055·D-089 메모 보강이 있다
- [ ] `run_aws_script`가 레지스트리를 거쳐서만 등록·호출되고, 기본 설정의 어느 태스크에도 붙지 않는다. 허용 목록에 넣으면 그 태스크에서만 보이고, 목록 밖에서 부르면 `not_allowed`다
- [ ] 모델에게 보이는 도구 설명·인자 스키마는 코드에 고정한 것이고, 서버가 준 설명이 섞이지 않는다(테스트: 가짜 서버가 다른 설명을 줘도 FunctionTool의 설명·스키마가 같다)
- [ ] 정상 호출은 `aggregate` 결과와 `call_id`를 장부에 남기고, 결과 길이 한도·`too_large`, D-048 가림(결과 JSON 안의 비밀 키), 연속 실패 차단이 동작한다
- [ ] 작업 ID 응답이면 핸들러가 `get_tasks`를 폴링해 결과를 받고, 마감을 넘으면 `timeout`이다
- [ ] `isError`·429·연결 실패·서명 거부·마감 초과가 위 표의 코드로 바뀌고, 오류 문구가 모델에게 가지 않는다
- [ ] AssumeRole 요청에 설정의 관리형 정책 ARN과 코드 고정 인라인 거부 정책이 붙고(botocore Stubber로 요청 확인), 인라인 정책은 2048자 이하이며, AWS 관리형이 아닌 ARN·빈 목록·10개 초과는 설정 오류다
- [ ] 계정 불일치·자격증명 거부·도구 없음·스키마 불일치면 등록하지 않고, 일시 장애면 등록한 뒤 첫 호출에서 다시 점검한다. `sign = false`는 루프백 주소에서만 받는다
- [ ] 서명을 켜면 MCP 요청에 SigV4 서명 헤더가 붙고, 임시 자격증명·서명 값이 결과·Agent Log·로그에 들어가지 않는다
- [ ] 재생 서버가 `tests/fixtures/aws_mcp/` 샘플로 리터럴 `call_boto3` 호출에 기록된 응답을 돌려주고, 비리터럴·파싱 실패·기록 없음을 위 규칙대로 답하며, 스크립트를 실행하지 않는다(테스트: 부작용이 있는 코드가 실행되지 않음)
- [ ] 설정의 `mcp_url`·`sign`만 바꿔 재생 서버로 `run_aws_script`가 끝까지 동작한다(테스트로 재생 서버를 띄워 확인)
- [ ] 기존 AWS 도구 3개와 그 조회 테스트가 지워졌고, AssumeRole·계정 확인·자격증명 갱신 테스트는 남아 통과한다
- [ ] `docs/security.md`와 기록에 알려진 한계(아래 "토론으로 정한 것" 끝)가 적혀 있다
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`가 통과한다

## 토론으로 정한 것

원래 이슈와 달라진 점과 이유.

1. **기본 비활성.** 래퍼와 AWS 연결은 만들되 기본 허용 목록에는 넣지 않고 배포에서 설정으로 켠다. 모델이 쓴 코드가 AWS에서 도니 고객 역할과 세션 정책을 확인한 배포에서만 연다.
2. **읽기 범위는 세션 정책으로 막는다(D-091).** 이슈 원안은 고객 역할에만 맡겼다. 새 AWS 서비스마다 코드를 고치지 않도록 AWS 관리형 읽기 정책(설정, 기본 `SecurityAudit`)을 세션 정책으로 붙이고, 코드 고정 인라인 거부 정책을 함께 붙인다. `SecurityAudit`(v95, 2026-11-13 확인)에는 `ec2:Describe*`(UserData), `lambda:GetFunctionConfiguration`·`lambda:List*`(환경변수), `ecs:Describe*`, `codebuild:BatchGetProjects`가 들어 있어 거부 정책 없이는 비밀이 외부 LLM으로 갈 수 있다.
3. **D-090 도구 3개 폐기.** 이슈의 "변경 또는 대체" 중 대체를 골랐다. D-089(boto3)는 AssumeRole·서명에 계속 쓰므로 대체하지 않는다(이슈 원안과 다름).
4. **연결은 `mcp` SDK + botocore SigV4를 직접 붙인다(D-092).** `mcp-proxy-for-aws` 라이브러리는 `fastmcp`·`botocore[crt]`가 새로 들어오고, 프록시 프로세스는 넘긴 임시 자격증명이 만료되면 다시 띄워야 한다. `mcp==2.3.0`은 이미 `openai-agents`를 통해 `uv.lock`에 있다.
5. **호출마다 새 루프·새 세션.** D-055의 동기 핸들러 모델에 맞춘다. 오래 사는 연결은 단계 스레드마다 루프가 달라 공유할 수 없다. D-055·D-039 메모에 MCP 예외를 적는다.
6. **`get_tasks`는 핸들러가 폴링한다.** 모델에는 `run_aws_script`만 보인다. 그래서 배열 인자가 필요 없고 `ArgType` 확장은 후속 이슈로 미룬다(이슈 원안과 다름).
7. **도구 정의는 코드에 고정한다.** 이슈 원안의 "설명 고정"에 인자 스키마까지 더했다(인자 설명도 모델 지시에 들어간다). 설정에는 서버 주소·서명 리전·서명 여부·정책 ARN만 둔다. `list_tools()`는 시작 점검에만 쓴다. 그래서 기동 검사(#411)를 바꾸지 않는다.
8. **재생 서버를 이번에 포함한다(D-093).** 모델이 쓴 코드를 우리 기계에서 실행하지 않으려고 `ast` 파싱으로 리터럴 `call_boto3` 호출만 재생한다. 데이터는 우리 JSON 형식이다(확정된 AWS 상태 데이터셋이 없다).
9. **기본으로 정한 것(사람 동의).** 모델용 이름 `run_aws_script`, 켤 때 태스크 `l2_investigate`·`l3_hypothesize`·`l3_verify`, `aggregate` 결과, 위 오류 코드 표, 시간 제한 세 키, `sign = false`는 루프백만, 시작 점검 규칙.
10. **이슈 사실 확인.** `aws-mcp:*` IAM 액션이 효과 없음, 서울 엔드포인트 없음(지원 리전 8개, 도쿄 포함), PrivateLink 미지원, 도쿄 엔드포인트로 다른 리전 자원 조회 가능(기본 리전 us-east-1이라 메타데이터 지정 필요), 컨텍스트 키 `aws:ViaAWSMCPService`·`aws:CalledViaAWSMCP`를 IAM 정책·SCP에 쓸 수 있음은 AWS 문서로 확인했다. `aws___call_aws` 제거 날짜(2026-08-31)와 `awslabs.aws-api-mcp-server` 개발 종료 날짜(2026-07-15), `--read-only`가 `run_script`를 빼는지는 출처를 찾지 못해 문서에 사실로 적지 않는다. 이슈 "왜"의 "`mcp_servers`로 넘기면 D-048 가림을 못 한다"는 틀렸다(가림은 모델 입력 필터라 적용된다). 레지스트리로 감싸는 이유는 장부·길이 상한·실패 차단·허용 목록·설명 고정이다.

알려진 한계(문서에 적는다)

- 서울 엔드포인트가 없어 요청과 결과가 국외 리전(기본 도쿄)의 AWS 서비스를 거친다. PrivateLink를 지원하지 않는다.
- 관리형 정책은 AWS가 고치므로 권한이 사람 검토 없이 넓어질 수 있다. 인라인 거부 정책은 알려진 비밀 경로만 막는다.
- 모델이 쓴 코드가 무엇을 부를지는 로그 내용의 영향을 받을 수 있다(밖에서 온 문자열). 막는 것은 세션 정책뿐이다.
- `aws:RequestedRegion` 리전 거부가 MCP를 거친 요청(forward access sessions)에 적용되는지는 실제 계정에서 확인하지 못했다.
- 고객 CloudTrail에 스크립트 원문과 응답이 남는다(`invokedBy` `aws-mcp.amazonaws.com`).
- 속도 제한은 계정·리전당 초당 10건이고 늘릴 수 없다. CloudFront·WAF 앞단이 본문 없는 429·403을 줄 수 있다.
- 재생 서버는 스크립트의 가공 로직을 재현하지 못한다.

## 바뀐 점

- 2026-12-02 · `managed_policy_arns`는 `arn:aws:iam::aws:policy/SecurityAudit`·`arn:aws:iam::aws:policy/job-function/ViewOnlyAccess` 2종만 받는다(1~2개, 중복 불가, 기본 `SecurityAudit`). `ReadOnlyAccess`와 모든 `*ReadOnlyAccess`는 설정 오류다. 이유: `*ReadOnlyAccess`에는 데이터 본문 읽기(`s3:GetObject`·`dynamodb:Scan`·`kinesis:GetRecords` 등)와 부작용 있는 읽기(`sqs:ReceiveMessage`)가 들어 있고 AWS가 계속 넓히므로(`ReadOnlyAccess` v192, 3,228개 액션), 2048자 안의 정적 거부 정책으로는 따라잡을 수 없다. 대가로 두 정책에 없는 서비스·API는 설정만으로 열 수 없다. `DENIED_ACTIONS`는 그대로 둔다. 정책 ARN 오류로 AssumeRole이 거부되는 경우의 테스트를 더한다. 사람이 정함.
- 2026-12-02 · 허용한 두 관리형 정책에도 서비스 설정 속 비밀(환경변수 등)이 평문으로 나오는 조회가 있어 인라인 거부 정책을 넓힌다(A안). `DENIED_ACTIONS`에 `elasticbeanstalk:DescribeConfigurationSettings`·`apprunner:DescribeService`·`batch:DescribeJobDefinitions`·`datapipeline:GetPipelineDefinition`·`sagemaker:DescribeTrainingJob`을 더하고(29 → 34개), `apigateway:GET`은 API 키 경로(`arn:aws:apigateway:*::/apikeys`, `…/apikeys/*`)만 거부한다. `ecs:DescribeTasks`·`cloudformation:DescribeStacks`는 사고 조사에 쓸모가 커서 열어 두고 남은 위험으로 문서에 적는다. 앞 항목의 "`DENIED_ACTIONS`는 그대로 둔다"를 바꾼다. 사람이 정함.
- 2026-12-02 · 사실 바로잡음(결정은 그대로): 바로 위 항목의 `apigateway:GET` 경로 거부는 "두 관리형 정책이 API 키 값을 읽게 한다"는 전제였지만, 실제 계정 확인과 원문 재확인 결과 `SecurityAudit`·`job-function/ViewOnlyAccess` 모두 `apigateway:GET`을 정한 경로에만 주고 `/apikeys`는 주지 않는다. 경로 거부는 AWS가 정책을 넓힐 때를 대비한 방어선으로 남긴다.
