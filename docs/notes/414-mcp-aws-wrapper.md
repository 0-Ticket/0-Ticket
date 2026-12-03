---
issue: 414
date: 2026-12-02
owner: uptime-zero
plan: 414-mcp-aws-wrapper.md
supersedes: [397-aws-state-tools.md]
---

# AWS 관리형 원격 MCP 서버의 스크립트 도구를 레지스트리 도구로 감쌌다

## 한 일

- 레지스트리 도구 `run_aws_script`(`code` 하나, `src/soc/tools/aws.py`)를 만들었다. 모델이 쓴 파이썬 스크립트를 AWS 관리형 원격 MCP 서버의 `aws___run_script`로 보내고, 결과를 `aggregate`(`status`·`queried_at`·`result`)로 돌려준다. 이름·설명·인자는 코드에 고정했고 서버가 주는 설명·스키마는 모델에 보내지 않는다(D-023, D-092).
- MCP 연결(`src/soc/tools/aws_mcp.py`): 호출마다 새 이벤트 루프에서 새 세션을 열고 닫는다. 서명을 켜면 요청마다 botocore SigV4(서비스 `aws-mcp`)로 서명한다. 서버가 작업 ID(`working`)를 주면 같은 세션에서 `aws___get_tasks`를 마감 안에서 폴링한다.
- 자격증명은 D-090의 AssumeRole 경로를 이어 쓰고, AssumeRole에 세션 정책 두 겹을 붙인다: 설정 `managed_policy_arns`(`SecurityAudit`·`job-function/ViewOnlyAccess` 2종만)와 코드 고정 인라인 거부 정책(설정·비밀이 나오는 읽기 API 34개 `DENIED_ACTIONS`, `apigateway:GET`의 API 키 경로, 등록 리전 밖).
- 시작 점검이 서버 `list_tools()`로 두 도구와 `code` 스키마를 확인한다. 맞지 않으면 등록하지 않고, 일시 장애면 첫 호출 때 다시 본다.
- 재생 서버 `soc.tools.mcp_replay`(D-094)를 만들었다. 127.0.0.1에서 같은 도구 이름을 주고, 스크립트를 `ast`로 파싱만 해서 리터럴 `call_boto3` 호출을 기록된 응답으로 돌려준다.
- D-090의 조회 도구 3개와 그 조회 테스트를 지웠다(사람 승인). 기본 설정에서는 어느 태스크에도 AWS 도구가 없다.

## 계획과 달라진 점

- **같은 출처 안의 리다이렉트는 SDK가 따라간다.** `mcp` 2.3.0의 Streamable HTTP 클라이언트는 `httpx2` 클라이언트의 `follow_redirects` 설정을 보지 않고, 끝점과 같은 출처(스킴·호스트·포트가 같거나 같은 호스트의 http→https)이면서 메서드를 지키는 리다이렉트(POST는 307·308)만 스스로 따라간다. 다른 출처로 가는 리다이렉트는 따라가지 않고 오류다. 끌 수 있는 설정이 없어 그대로 두고 D-039 메모의 "리다이렉트를 따라가지 않는다"를 "다른 출처로는 따라가지 않는다"로 바로잡았다.
- **`managed_policy_arns`는 2종만 받는다(계획 "바뀐 점" 2026-12-02, 사람이 정함).** 계획은 `arn:aws:iam::aws:policy/`로 시작하면 받았지만 `AdministratorAccess`도 통과한다. 처음에는 이름이 `ReadOnlyAccess`로 끝나는 것까지 받았으나, `*ReadOnlyAccess`에 데이터 본문 읽기·부작용 있는 읽기가 들어 있어(아래 "정적 거부 정책의 한계") `SecurityAudit`·`job-function/ViewOnlyAccess`만 받는다(`MANAGED_POLICY_ARNS`, 1~2개, 중복 불가).
- **오류 reason 이름.** `script_error`(서버 `isError`), `task_error`(작업 응답을 읽지 못함), `throttled`(429), `auth`(401·403), `server`(그 밖의 4xx·5xx), `connection`(연결 실패·끊김), `deadline`(마감), `network`(요청 단위 시간 초과), `server_tools`(서버 도구 없음·스키마 불일치), `too_large`. 5xx는 `unavailable`, 그 밖의 4xx는 `failed`다.
- **시간 제한 기본값.** `read_timeout_seconds` 10 → 30, `deadline_seconds` 15 → 60. 한 호출에 세션 열기·서버 점검(첫 호출)·스크립트 실행·작업 대기가 들어가 기존 값으로는 짧다. 실제 서버의 실행 시간은 재 보지 못했다.
- **도구 설명에 "인자는 변수 대신 값을 바로 적는다"를 넣었다.** 재생 서버가 리터럴 인자만 재생하기도 하고, 사람이 CloudTrail에서 스크립트를 읽기도 쉽다.
- **결과 줄이기는 목록부터.** 기존 `shorten_record`만 쓰면 큰 결과에서 느려서, 가장 긴 목록을 뒤에서 절반씩 빼고(`omitted_items`에 경로별 수) 그래도 넘으면 문자열을 줄인다(`truncated_fields`).
- **절차.** `aws.py`·`aws_mcp.py`는 SDK 동작을 먼저 확인하며 코드를 쓰고 테스트를 뒤에 썼다(테스트 먼저 원칙과 다름). 재생 서버는 테스트를 먼저 썼다.

## 다음 사람이 알아야 할 것

- **다른 코드와 맞물리는 곳.** 기본 `[tools.allowed]`의 `l2_investigate`·`l3_hypothesize`·`l3_verify`에서 D-090 도구 3개가 빠져 기본 설정에서는 L2·L3에 AWS 조회 도구가 없다. `[tools.aws]` 키도 바뀌었다(`list_max_items` 삭제, `mcp_url`·`mcp_signing_region`·`sign`·`managed_policy_arns` 추가). L2·L3 담당 확인이 필요하다(PR에서 알린다).

### 켜는 방법

`config/local.toml`(커밋 안 함)에 계정과 허용 목록을 적는다. 허용 목록은 표 하나를 통째로 바꾸므로 `config/default.toml`의 목록을 옮겨 적고 `"run_aws_script"`를 더한다.

```toml
[[tools.aws.accounts]]
id = "<12자리 계정 ID>"
role_arn_env = "AWS_TOOL_ROLE_ARN"
regions = ["ap-northeast-2"]

[tools.allowed]
l2_investigate = [ ...default.toml의 목록..., "run_aws_script" ]
# l3_hypothesize·l3_verify도 같게
```

### AWS 쪽 준비(코드 밖)

`docs/notes/397-aws-state-tools.md`의 "AWS 쪽 준비" 1(서버 기본 자격증명은 `sts:AssumeRole`만)·2(trust policy, 고정 세션 이름)와 "실행 환경별 기본 자격증명"은 그대로다. 3(권한 정책)만 바뀐다.

- 역할의 권한 정책에 `managed_policy_arns`와 같은 관리형 정책(기본 `SecurityAudit`, 또는 `job-function/ViewOnlyAccess`)을 붙인다. 실제 권한은 역할 정책 ∩ 세션 정책이라, 역할에 없으면 세션 정책에 있어도 안 된다.
- `aws-mcp:*` IAM 액션은 더 이상 효과가 없다(AWS 문서). 별도 MCP 권한은 필요 없다.
- 회사가 더 막고 싶으면 SCP나 역할 정책에 `aws:ViaAWSMCPService`(Boolean)·`aws:CalledViaAWSMCP` 조건을 써서 MCP를 거친 요청만 따로 막을 수 있다.

### 재생 서버로 실험하기

```bash
uv run python -m soc.tools.mcp_replay --data data/<파일>.json --port 8765 --region ap-northeast-2
```

설정은 `[tools.aws] sign = false`, `mcp_url = "http://127.0.0.1:8765/mcp"`로 바꾸고 계정 항목은 그대로 둔다(역할 ARN은 읽지 않는다). 데이터 형식은 `tests/fixtures/aws_mcp/replay.json`과 D-094. 가공 로직(필터·합치기·반복)은 재현하지 않고, 같은 호출이 반복문 안에 있어도 한 번만 읽는다. 재생 서버는 Host 헤더 보호를 켠 채 127.0.0.1에만 연다.

### 실제 계정에서 확인한 것(2026-12-02, 사람이 실행)

테스트 전용 계정에서 IAM 사용자(`sts:AssumeRole`만)와 역할(`SecurityAudit`만)을 만들고, 실행기 없이 도구를 직접 부르는 점검 스크립트(레포 밖 `data/aws-check/`)로 6개 항목을 돌렸다. 6개 중 6개가 기대대로였다(t5는 기대와 다른 경로로 막혔다, 아래).

- **세션 정책 결합(확인).** 인라인 거부 정책과 `PolicyArns`를 함께 붙여도 `ec2:DescribeSecurityGroups`가 허용됐다. 우려한 "모든 호출 거부"는 없다.
- **`AWS_REGION` 메타데이터(확인).** `region_name` 없이 부른 `ec2:DescribeAvailabilityZones`가 `ap-northeast-2`로 갔다. 요청 `_meta`의 `AWS_REGION`이 실제 서버의 기본 리전을 바꾼다.
- **리전 거부(확인).** `us-west-2` 호출이 `UnauthorizedOperation`(오류 문구 "explicit deny in a session policy")로 막혔다. MCP를 거친 요청에도 `aws:RequestedRegion`이 걸린다.
- **거부 목록(확인).** `lambda:ListFunctions`가 `AccessDeniedException`("explicit deny in a session policy")으로 막혔다.
- **쓰기(확인).** 실제 보안그룹에 `ec2:CreateTags`를 `DryRun`으로 부르면 `UnauthorizedOperation`("no identity-based policy allows")이다. 잘못된 모양의 ID를 쓰면 권한 검사 전에 `InvalidID`로 끝나 시험이 되지 않는다.
- **API Gateway(역할 정책 단계에서 막힘).** `GetRestApis`는 허용되고 `GetApiKeys(includeValues)`는 "no identity-based policy allows"로 막혔다. `managed_policy_arns`에 `ViewOnlyAccess`를 더한 뒤에도 결과가 같았지만, 역할에도 붙었는지는 확인하지 못했다. 원문을 다시 보니 `job-function/ViewOnlyAccess`(v49)는 `apigateway:GET`을 `/apis`·`/restapis`·`/domainnames` 등 정한 경로 40개에만 주고 `/apikeys`는 주지 않는다. `SecurityAudit`도 실제 결과로 보아 같다(처음 원문 대조 때 문서를 끝까지 받지 못해 놓쳤다). 그래서 두 정책 어느 쪽으로도 API 키 값은 나오지 않고, 우리 경로 거부(`API_KEY_RESOURCES`)는 지금은 걸릴 일이 없는 방어선이다(AWS가 정책을 넓힐 때 대비). 실제 계정에서 이 거부 문장이 걸리는 것은 확인할 수 없다.
- **실제 응답 모양.** 서버 결과는 `{"status": "success", "stdout", "stderr", "return_value", "api_calls": [{service, operation, status, n_items | error}]}`이고 우리 도구는 이것을 `result`에 그대로 담는다. 호출 하나의 시간은 재지 않았다(점검 사이 간격 약 16~17초는 프로세스 시작·AssumeRole·서버 점검을 포함한다).

### 아직 확인하지 못한 것

- **작업 응답 모양.** 짧은 조회는 작업 ID 없이 바로 끝나 폴링 경로를 타지 않았다. `aws___run_script`의 `{"task_id", "status": "working", "recommended_wait_seconds"}`와 `aws___get_tasks`의 `{"tasks": [{"task_id", "status", "result"}]}`는 도구 설명에서 짐작한 모양이다. `aws_mcp._find_task`가 `tasks`·`results`·`items`와 최상위를 모두 보지만, 실제 키가 다르면 `failed`(`task_error`)가 난다.
- **실행 시간.** `run_script`의 서버 쪽 실행 제한은 문서에 없다.

### 함정과 한계

- 스크립트 전체가 실패해 서버가 `isError`로 답하면 모델은 `failed`(`script_error`)만 본다. 반대로 스크립트 안에서 잡힌 AWS 오류는 서버가 `stderr`·`api_calls[].error`에 원문으로 넣어 결과에 담기므로 모델에게 간다. 이 원문에는 계정 ID, assumed-role ARN(`assumed-role/<역할>/soc-agent-readonly`), 자원 ARN, EC2의 "Encoded authorization failure message"(긴 인코딩 문자열)가 들어 있고, 모델 입력 가림은 assumed-role 모양을 가리지 않는다(`docs/security.md` 한계). 계정 ID는 AWS가 비밀로 보지 않지만 외부 LLM으로 나간다. 연속 2번 실패하면 그 run에서는 막힌다(레지스트리 규칙).
- 인라인 정책은 2048자 안이어야 한다(지금 리전 2개로 1,387자, 리전 5개로 1,428자, 테스트가 리전 5개로 확인). 문장은 셋이다: `DENIED_ACTIONS` 34개 거부, `apigateway:GET`의 API 키 경로 거부(`API_KEY_RESOURCES`), 등록 리전 밖 거부.

### 정적 거부 정책의 한계와 허용 정책 2종

- AWS 문서로 대조한 결과(2026-12-02): `ReadOnlyAccess`(v192, 2026-11-13 수정)는 액션 3,228개이고 `s3:GetObject`·`dynamodb:Scan`·`logs:GetLogEvents`·`kinesis:GetRecords`·`athena:GetQueryResults`·`ecr:BatchGetImage`·`ecr:GetDownloadUrlForLayer`·`codecommit:GetFile`·`codecommit:GetBlob`·`states:GetExecutionHistory`·`ssm:GetDocument`·`sqs:ReceiveMessage`(`sqs:Receive*`)를 허용한다. `AmazonS3ReadOnlyAccess`(v3)는 `s3:Get*`다. `sqs:ReceiveMessage`는 받은 메시지를 표시 제한 시간 동안 실제 소비자에게서 숨기는 부작용이 있다.
- 2048자 안의 정적 거부 정책으로는 이런 경로를 AWS가 늘리는 속도로 따라잡을 수 없어, 허용 정책을 `SecurityAudit`(v95)·`job-function/ViewOnlyAccess`(v49, 1,063개)로 좁혔다. 위 9개(sqs·kinesis·athena·ecr 2·codecommit 2·states·ssm:GetDocument)는 두 정책 어디에도 없다.
- **확장성 한계.** 두 정책에 없는 서비스·API(예: `securitylake`, `vpc-lattice`, 일부 상세 조회)는 설정만으로 열 수 없다. 필요하면 고객 역할 쪽 화이트리스트 등 별도 검토를 새 이슈로 한다.
- **남은 위험.** AWS가 두 정책을 사람 검토 없이 넓힐 수 있다. 태그·설명처럼 정상 API 응답에 섞인 비밀은 IAM으로 막지 못한다. 두 정책에는 서비스 설정을 돌려주며 환경변수 같은 값이 평문으로 들어 있을 수 있는 조회 API도 있다. 후보 약 35개를 골라 두 정책 원문과 대조했고(전수 조사 아님) 처리는 아래와 같다(A안, 사람이 정함, 2026-12-02).
  - 거부(`DENIED_ACTIONS`에 더함): `elasticbeanstalk:DescribeConfigurationSettings`(앱 환경 속성)·`apprunner:DescribeService`(`RuntimeEnvironmentVariables`)·`batch:DescribeJobDefinitions`(컨테이너 환경변수)·`datapipeline:GetPipelineDefinition`(정의 속 접속 정보)·`sagemaker:DescribeTrainingJob`(`Environment`·`HyperParameters`).
  - 경로만 거부: `arn:aws:apigateway:*::/apikeys`·`…/apikeys/*`의 `apigateway:GET`만 거부한다(API 키 값 조회 `includeValue=true` 차단). 두 관리형 정책은 지금 `/apikeys`를 허용하지 않아(위 "실제 계정에서 확인한 것") 이 문장은 AWS가 정책을 넓힐 때를 대비한 방어선이다. 다른 API Gateway 조회(REST API·스테이지 등)는 남는다.
  - 열어 둠(남은 위험): `ecs:DescribeTasks`(태스크 실행 때 덮어쓴 환경변수 `overrides.containerOverrides[].environment`)·`cloudformation:DescribeStacks`(스택 출력값 `Outputs`. NoEcho 파라미터는 `****`). 사고 때 태스크 상태·IP·스택 상태를 보는 데 쓸모가 커서 열어 두었다.
  - 이 응답들은 비밀이 이름·값 쌍(`{"name": "DB_PASSWORD", "value": …}`, Beanstalk의 `OptionName`·`Value`)으로 들어 있어 모델 입력 가림(D-048)으로 대부분 가려지지 않는다(샘플로 확인. SageMaker의 `*_token`·`api_key` 모양 키만 가려졌다).
  - Step Functions 정의·CodePipeline 액션 설정처럼 대조하지 않은 다른 조회 API에도 설정 속 비밀이 있을 수 있다.

### 기동 때 `assume_rejected` 원인 찾기

- 로그에는 `AWS 도구를 쓰지 않는다(assume_rejected)`만 남는다. AWS 오류 문구에 ARN이 들어 있을 수 있어 오류 원문과 ARN을 남기지 않으므로 trust policy 오류·권한 부족·정책 ARN 오류를 로그로는 구분할 수 없다.
- 원인은 고객 AWS 계정의 CloudTrail에서 `eventName = AssumeRole`이고 `errorCode`가 있는 기록(역할 ARN, 세션 이름 `soc-agent-readonly`)을 찾아 `errorCode`·`errorMessage`로 본다.
- 설정 검사는 ARN 모양(2종 중 하나인지)만 보고 AWS를 부르지 않는다. `sign = false`(재생 서버)에서는 AssumeRole을 부르지 않으므로 이 점검이 없다.
- 응답 크기는 전송 층에서 자르지 않는다. SDK의 SSE 이벤트 상한(1MB)과 호출 마감만 있고, 결과 단계에서 도구 결과 한도로 줄인다.
- 서명 헤더는 `host`·`content-type`·`x-amz-*`·`mcp-*`만 서명한다. 전송 층이 나중에 바꾸는 헤더는 넣지 않는다.
- `aws_mcp.py`는 `httpx2`·`anyio`를 직접 import한다. 둘 다 `mcp`가 끌어오는 패키지이고, 버전은 `uv.lock`이 고정한다.
- SDK는 HTTP 상태 코드를 JSON-RPC 오류 하나로 바꾸므로 `_Recording` 전송 래퍼가 상태 코드와 연결 예외를 적어 두고 그것으로 오류 코드를 고른다. SDK를 올리면 이 동작을 다시 본다.
- 서버 점검이 한 번 `server_tools`·`auth`로 실패하면 재시작할 때까지 그 프로세스에서는 거부한다(계정 불일치와 같은 규칙).
- 지난 Agent Log의 `get_ec2_instance`·`get_security_group`·`get_iam_principal` 줄은 그대로 남는다. 그 결과를 읽는 코드는 없었다.

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`, `uv run pytest`(`main`을 합친 뒤 3,120 통과)
- `tests/test_tools_aws.py`(51개 함수, 매개변수 포함 106개): 설정 검사(`test_bad_settings_are_config_errors`, `test_good_settings`: `*ReadOnlyAccess`·고객 정책 거부, 2종 허용), 정책 ARN 오류로 AssumeRole 거부 시 미등록·로그에 ARN 없음(`test_policy_arn_errors_at_start_are_not_installed`), 설정 속 비밀 조회 거부와 API 키 경로 거부(`test_session_policy_denies_secret_reads_and_other_regions`), 기본 설정에서 어느 태스크에도 없음, 도구 모양 고정·서버 설명 차단(`test_server_descriptions_never_reach_the_model`), 세션 정책(`test_session_policy_denies_secret_reads_and_other_regions`, Stubber로 AssumeRole의 `Policy`·`PolicyArns` 확인), SigV4 헤더와 비밀 미노출(`test_signed_requests_carry_sigv4_and_never_the_secret`), 시작 점검(`test_start_checks_the_server_tools`, 서버 다운·서명 거부), 재생 서버 끝까지(`test_replay_end_to_end_with_config_only`, 메타데이터 리전), 오류 코드(`test_http_errors_map_to_tool_codes`, 연결 실패, 스크립트 오류·연속 실패 차단), 결과 줄이기·`too_large`, 작업 폴링·마감·실패, D-048 가림
- `tests/test_mcp_replay.py`(38개 함수): 리터럴 재생, 비리터럴·위치 인자·`**kw`·문법 오류·길이·깊은 중첩 거부, 스크립트를 실행하지 않음(파일 쓰기·`os.system` 문장이 실행되지 않음), 데이터 검증, MCP 수준 호출, 127.0.0.1 서버
- 실제 AWS 관리형 MCP 서버와 테스트 계정으로 6개 항목을 확인했다(6개 중 6개 기대대로, 위 "실제 계정에서 확인한 것"). 작업 폴링과 API 키 경로 거부는 아직 확인하지 않았다
