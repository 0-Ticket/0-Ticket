---
issue: 397
date: 2026-11-30
owner: uptime-zero
plan: 397-aws-state-tools.md
supersedes: []
---

# L2·L3가 AWS 자원의 현재 상태를 읽기 전용 도구로 조회한다

## 한 일

- 읽기 전용 도구 세 개를 `src/soc/tools/aws.py`에 더했다. 모두 `aggregate` 결과이고 `call_id`(`agl_`)로 인용한다. 결과 머리에는 `status`(`ok`·`not_found`), `account_id`, `region`(IAM은 없음), `queried_at`, `query`가 있다.
  - `get_ec2_instance`: EC2 인스턴스의 현재 상태(`ec2:DescribeInstances`)
  - `get_security_group`: 보안그룹 규칙(`ec2:DescribeSecurityGroups`)
  - `get_iam_principal`: IAM 사용자·역할의 키·정책·그룹·MFA·trust policy(IAM 읽기 API 10개)
- 허용 태스크는 `l2_investigate`·`l3_hypothesize`·`l3_verify`뿐이다(D-086). 기본 설정은 `[tools.aws] accounts = []`라서 아무것도 등록되지 않는다.
- 인증 방식:
  - 서버의 기본 자격증명(AWS 표준 체인)으로는 `sts:AssumeRole`만 불러 soc-readonly를 빌린다.
  - 받은 임시 자격증명으로 `sts:GetCallerIdentity`를 불러 계정을 확인한 뒤에만 조회한다.
  - 임시 자격증명은 실행기·파이프가 시작할 때 설치하는 공유 객체(`services["aws"]`)에 프로세스당 한 벌 있고, 잠금 하나로 만료 5분 전에 갱신한다.
- boto3 재시도는 끈다. 요청마다 connect 5초·read 10초, 호출 전체에 15초 마감을 둔다. 마감은 하위 API를 부르기 전마다 확인한다.
- 모델 입력 가림(`redact.py`)이 `AWS_SECRET_ACCESS_KEY`·`AWS_SESSION_TOKEN` 환경변수 값도 가린다.

## 계획과 달라진 점

- **모듈**: 공유 객체(`AwsCredentials`·`AwsService`·`build_service`·`install_service`)도 `aws.py` 한 파일에 두었다(계획은 "또는 같은 모듈 안"을 허용).
- **조회 함수 모양**: `lookup_*(args, account, settings, service)`다. `service`는 자격증명과 시계를 담은 `AwsService`이고 `CallContext`가 아니다.
- **EC2 IP 필드**: `private_ip`·`public_ip` 한 칸이 아니라 모든 네트워크 인터페이스의 주소를 담은 `private_ips`·`public_ips` 목록으로 돌려준다. 보조 IP로 찾았을 때 결과에 그 IP가 보여야 해서다. 사설 IPv6로 찾으면 필터는 `network-interface.ipv6-addresses.ipv6-address`다.
- **보안그룹 규칙**: 출처마다 한 줄로 펼쳤다(`cidr`·`cidr_ipv6`·`group_id`·`prefix_list_id` 중 하나). 계획 표에 없던 prefix list도 담는다. 빼면 prefix list로 열린 규칙이 결과에서 사라져 "열린 포트 없음"으로 잘못 읽힌다. 규칙 설명(`Description`)은 담지 않는다.
- **역할 ARN 미리 확인**: 시작할 때 환경변수의 역할 ARN 모양과 ARN 속 계정 ID를 AWS를 부르기 전에 확인한다. 모양이 틀리면 WARNING `role_arn`, 계정이 다르면 `account_mismatch`이고 도구를 등록하지 않는다.
- **AssumeRole 오류**: 속도 제한을 뺀 AssumeRole·GetCallerIdentity의 `ClientError`는 모두 `unavailable`(reason `assume_rejected`)이다. `AccessDenied`와 `InvalidClientTokenId` 등이 여기에 든다. 시작 점검에서 이 사유면 도구를 등록하지 않는다.
- **설정 오류 종료**: 실행기(`soc.agent.executor`)와 파이프(`soc.pipeline`) `main`이 `ToolConfigError`를 받아 종료 코드 2로 끝낸다. 이전에는 이 예외를 잡는 곳이 없었다.
- **테스트 범위**: 파이프 `main`의 설치 순서와 종료 코드 2는 테스트하지 않았다. 실행기 `main`만 테스트했다. 파이프는 준비 점검(DB·Qdrant·LLM)을 먼저 통과해야 해서 가짜로 세우는 비용이 크다. 두 `main`의 코드는 같은 모양이다.

## 다음 사람이 알아야 할 것

### AWS 쪽 준비(코드 밖)

세 정책은 아래 모양이다. `<…>`는 실제 값으로 바꾼다. 실제 계정 ID·ARN은 레포에 적지 않는다.

1. **서버 기본 자격증명의 권한 정책**: soc-readonly를 빌리는 것만 허락한다.

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Action": "sts:AssumeRole",
         "Resource": "arn:aws:iam::<조회 대상 계정>:role/soc-readonly"
       }
     ]
   }
   ```

2. **soc-readonly의 trust policy**: 서버 주체만, 고정 세션 이름으로만 빌릴 수 있다. 세션 이름은 `[tools.aws] role_session_name`과 같게 둔다.

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Principal": {"AWS": "<서버 주체 ARN: 인스턴스·태스크 역할 또는 IAM 사용자>"},
         "Action": "sts:AssumeRole",
         "Condition": {"StringEquals": {"sts:RoleSessionName": "soc-agent-readonly"}}
       }
     ]
   }
   ```

3. **soc-readonly의 권한 정책**: 도구가 부르는 읽기 API만 적는다. 관리형 `ReadOnlyAccess`·`SecurityAudit`은 쓰지 않는다. EC2 Describe는 자원 단위 제한을 지원하지 않아 `*`다. `sts:GetCallerIdentity`는 권한이 필요 없다.

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Action": ["ec2:DescribeInstances", "ec2:DescribeSecurityGroups"],
         "Resource": "*"
       },
       {
         "Effect": "Allow",
         "Action": [
           "iam:GetUser", "iam:ListAccessKeys", "iam:GetAccessKeyLastUsed",
           "iam:ListAttachedUserPolicies", "iam:ListUserPolicies",
           "iam:ListGroupsForUser", "iam:ListMFADevices"
         ],
         "Resource": "arn:aws:iam::<조회 대상 계정>:user/*"
       },
       {
         "Effect": "Allow",
         "Action": ["iam:GetRole", "iam:ListAttachedRolePolicies", "iam:ListRolePolicies"],
         "Resource": "arn:aws:iam::<조회 대상 계정>:role/*"
       }
     ]
   }
   ```

   권한이 하나라도 빠지면 그 도구 호출은 `failed`(reason `denied`)다. `get_iam_principal`은 부분 결과를 돌려주지 않는다.

### 실행 환경별 기본 자격증명

코드와 설정은 어디서든 같다. 기본 자격증명은 boto3 표준 체인이 찾는다. 어느 경우든 `AWS_TOOL_ROLE_ARN`(soc-readonly ARN)을 환경변수로 넣고 `config/local.toml`에 `[[tools.aws.accounts]]`를 적는다.

- **AWS 위(EC2·ECS·EKS)**: 인스턴스 프로파일, ECS 태스크 역할, EKS IRSA·Pod Identity의 역할에 정책 1만 붙인다. trust policy(정책 2)의 `Principal`은 그 역할 ARN이다. `AWS_ACCESS_KEY_ID`·`AWS_SECRET_ACCESS_KEY`는 넣지 않는다.
- **AWS 밖 서버**: 정책 1만 붙인 전용 IAM 사용자를 만들고 그 키를 `.env`의 `AWS_ACCESS_KEY_ID`·`AWS_SECRET_ACCESS_KEY`에 넣는다(커밋하지 않음). `Principal`은 그 사용자 ARN이다. 키는 주기적으로 바꾼다.
- **개발자 로컬**: `aws configure sso`로 만든 프로필을 `aws sso login --profile <이름>`으로 로그인하고, `AWS_PROFILE=<이름>`으로 실행한다. 이 프로필의 권한이 넓어도 코드는 기본 자격증명으로 AssumeRole만 부른다. `Principal`은 SSO 권한 집합이 만드는 역할 ARN(`…:role/aws-reserved/sso.amazonaws.com/…`)이다. 개발용으로 soc-readonly를 따로 두는 것을 권한다.

### 시작 로그와 조치

실행기·파이프 시작 때 `soc.tools.aws` 로그에 사유만 남는다(ARN·자격증명은 남기지 않음).

| 로그 | 뜻 | 조치 |
|---|---|---|
| (없음) | 등록됨, 또는 계정·환경변수가 없어 조용히 미등록 | `AWS_TOOL_ROLE_ARN`과 `[[tools.aws.accounts]]`를 확인한다 |
| `AWS 도구를 쓰지 않는다(role_arn)` | 환경변수 값이 역할 ARN 모양이 아니다 | 값을 고치고 재시작 |
| `AWS 도구를 쓰지 않는다(account_mismatch)` | ARN 속 계정이나 GetCallerIdentity 계정이 `id`와 다르다 | 설정·ARN을 고치고 재시작 |
| `AWS 도구를 쓰지 않는다(no_credentials)` | 기본 자격증명을 찾지 못했다 | 위 "실행 환경별" 준비 후 재시작 |
| `AWS 도구를 쓰지 않는다(assume_rejected)` | AssumeRole이 거부됐다(trust policy·정책 1·세션 이름·키 오류) | AWS 설정을 고치고 재시작 |
| `AWS 시작 점검을 끝내지 못했다. 첫 호출 때 다시 한다(unavailable, network)` 등 | 일시 장애. 도구는 등록됐다 | 조치 없음. 첫 호출 때 다시 받고 계정을 확인한다 |

세 도구 중 하나라도 어떤 태스크에 허용돼 있으면, 계정이 2개 이상이거나 `[tools.aws]` 값이 틀릴 때 `도구 설정 오류`로 종료 코드 2다. `AWS_TOOL_ROLE_ARN`이 없어도 같다.

### 함정과 한계

- **실제 AWS로 확인하지 못했다.** 응답 모양은 botocore 서비스 모델(Stubber가 응답을 모델로 검증한다)과 손으로 만든 샘플 기준이다. 사람이 한 번 실제 계정에서 세 도구를 불러 결과 건수와 시간을 여기에 채운다.
- **속도 제한 코드**: AWS 속도 제한(`Throttling`·`ThrottlingException`·`RequestLimitExceeded`)은 `unavailable`이다. `query_siem`은 429를 `failed`로 돌려주므로 두 도구가 다르다(토론으로 정함). 모델에게 가는 문구는 같다.
- **권한 없음 코드**: EC2는 `UnauthorizedOperation`, IAM은 `AccessDenied`이고 둘 다 `failed`(reason `denied`)다.
- **reason 이름**: `throttled`, `denied`, `network`, `no_credentials`, `assume_rejected`, `account_mismatch`, `deadline`, `aws_error`, `too_large`, `config`. Agent Log tool 줄 `details.reason`에만 남는다.
- **계정 불일치는 되돌아오지 않는다.** 실행 중 자격증명을 갱신하다 계정이 다르면, 그 프로세스에서는 재시작할 때까지 계속 `failed`다. AssumeRole도 다시 하지 않는다.
- **결과는 조회 시점의 상태다.** 다시 조회하면 달라질 수 있다. 근거로 되짚을 때는 Agent Log tool 줄 `output`이 유일한 기록이다.
- **soc-readonly ARN이 모델 입력에서 가려진다.** `role_arn_env`가 가리키는 값이라서(D-048)다. CloudTrail에서 우리 조회는 assumed-role ARN의 세션 이름 `soc-agent-readonly`로 구분한다(가려지지 않음).
- **trust policy 조건 값(`sts:ExternalId` 포함)은 가리지 않는다**(토론 5, `docs/security.md`).
- **`config/local.toml`에서 `[tools.allowed]`의 세 태스크 목록을 따로 정의했으면** 세 도구 이름을 직접 더해야 한다.
- **IP 조회는 한 페이지(`MaxResults=1000`)만 본다.** 같은 IP를 가진 인스턴스가 그보다 많은 경우는 없다고 봤다. `limit`(기본 20, 상한 100)을 넘는 수는 `omitted`에 적는다(`truncated`는 크기 때문에 줄였을 때만 `true`).
- **IAM 목록 API는 페이지를 끝까지 따라간다.** 마감 시간(15초)이 상한이다. 항목 수는 `list_max_items`(50)에서 자르고 `<목록>_omitted`에 적는다.
- **pytest를 Windows에서 돌릴 때**: 기존 테스트 몇 개(`test_api_ui.py` 등)가 인코딩 없이 fixture를 읽어 cp949에서 수집이 실패한다. 이번 변경과 관계없다. `PYTHONUTF8=1`로 돌렸다.
- **uv.lock의 시각 형식 변화**: `uv add boto3==1.44.13`을 이 PC의 uv 0.9.30으로 돌렸더니 다른 패키지(argon2 등)의 `upload-time` 값이 마이크로초 6자리에서 밀리초 3자리로 바뀌었다. 해시·버전은 그대로다. uv 버전 차이로 보인다.
- **기존 문제(이번에 고치지 않음)**: `soc/similar/runtime.py`가 단계 키(`l1`·`l2`)로만 허용 여부를 봐서, 태스크 키만 둔 기본 설정에서는 유사 사례 공유 객체가 설치되지 않는다. 별도 이슈로 올린다.

### 나중에 넓히는 방법(이번에는 만들지 않음)

**여러 계정으로 넓힐 때(조직 조회 포함)**

- 조회 함수는 이미 "등록된 계정 항목 하나"(`AwsAccount`)를 받는다. 전역 값을 쓰지 않는다.
- 할 일:
  - `read_settings`의 "하나만" 제한을 푼다.
  - 각 도구에 `account` 인자를 더한다. 등록된 계정 ID만 받고, 아니면 `invalid_argument`다.
  - 계정마다 soc-readonly 역할과 `role_arn_env`를 둔다.
  - `AwsCredentials`를 계정마다 하나씩 만든다. 시작 점검과 임시 자격증명도 계정마다 따로 한다.
- 계정 이름·환경·중요도·담당자는 도구 설정에 두지 않고 자산 정보(`asset_lookup`, #241)로 다룬다. AWS 계정을 자산으로 등록하려면 자산 식별자의 Entity 타입에 계정 ID가 들어갈 수 있는지 먼저 확인한다. 안 되면 다른 코드가 쓰는 계약을 바꾸는 일이므로 따로 안건으로 올린다.
- 계정이 많아 자산 등록으로 관리하기 어려울 때만 조직 조회 도구(`get_aws_account`)를 더한다.
  - 조직 관리 계정(또는 위임된 관리자 계정)의 읽기 전용 역할로 `organizations:DescribeAccount`·`ListParentsForChild`·`DescribeOrganizationalUnit`을 부른다.
  - 기존 도구는 바꾸지 않는다.
- 계정 등록을 화면에서 관리해야 하면 SIEM 프로필처럼 DB 설정으로 옮긴다(architecture 원칙 7). 이것도 새 이슈로 다룬다.

**MCP 입구를 붙일 때**

- 다른 클라이언트(분석가의 Claude Code 등)가 같은 조회를 써야 할 때만 한다. 도구 구현 방식(D-023) 변경을 안건으로 올린다.
- `lookup_*` 함수는 그대로 두고 MCP용 어댑터만 더한다. 에이전트는 계속 레지스트리 도구를 쓴다.
- 코드보다 "누가 이 도구를 부를 수 있는가"(외부 클라이언트 인증, 허용 범위, 기록)를 정하는 일이 크다.

## 확인 방법

- `uv run ruff format --check .`, `uv run ruff check .`: 통과
- `PYTHONUTF8=1 uv run pytest`: 2960건 통과, 889건 제외(마커). Windows 11에서 실행했다
- 새 테스트 `tests/test_tools_aws.py`(실제 AWS 호출 없음, `tests/fixtures/aws/` + botocore `Stubber`). 확인한 것:
  - 설정·등록
    - 기본 설정 값과 허용 태스크
    - 계정 0개면 미등록, 2개면 역할 환경변수가 없어도 설정 오류
    - 잘못된 설정 14가지(액세스 키 항목 포함)
    - 역할 환경변수 없음, 도구 미허용(이때 AWS를 부르지 않음)
    - 태스크 키·단계 키 설치
    - 공유 객체가 없으면 도구가 숨겨짐
    - 도구 설명의 현재 상태 경고
    - 조회 함수 서명에 `CallContext`가 없음
  - 자격증명
    - 기본 자격증명 클라이언트는 AssumeRole 한 번뿐이고, 다른 API는 임시 자격증명 클라이언트만 부름
    - 역할 ARN의 계정 불일치·모양 오류
    - 시작 점검의 계정 불일치·AssumeRole 거부·기본 자격증명 없음은 미등록
    - 접속 실패는 등록하고 첫 호출에서 다시 점검
    - 만료 전 재사용, 만료 5분 전 갱신
    - 8개 스레드 동시 호출에서 AssumeRole 1회
    - 갱신 때 계정 불일치는 `failed`이고 이후에도 계속 거부
    - 기본 클라이언트 팩토리가 임시 자격증명·재시도 끔·제한 시간을 씀
  - 도구
    - EC2: ID·사설 IPv4·IPv6·공인 IP 필터, `limit`, 없음, 잘못된 인자 12가지는 AWS를 부르지 않음, 리전 인자
    - 보안그룹: 규칙 펼치기, 없음 2가지, 잘못된 ID
    - IAM: 사용자·역할 전체 필드, trust policy 원문(ExternalId 포함), 목록 페이지 따라가기, 없음, 하위 API 4곳 부분 실패는 전체 `failed`, 잘못된 인자
    - 오류 코드: ClientError 7가지, 전송 오류 4가지, API 사이 마감 초과
  - 비밀·크기·연결
    - 결과·Agent Log·로그에 임시 자격증명·역할 ARN 없음
    - 지시처럼 보이는 태그·설명이 데이터로 전달되고 `</tool_result>`를 닫지 못함
    - 큰 결과 줄이기(`truncated_fields`·`tags_omitted`), 뒤 인스턴스 빼기(`omitted`), 항목 상한
    - AWS 도구 호출이 `summarize_lookup`의 SIEM 조회로 세지지 않음(`missing_siem_query` 유지)
    - 호출 ID가 근거 장부에 들어감
    - `.env.example`
    - 실행기 `main`이 계정 2개면 종료 코드 2이고, 워커를 만들기 전에 AWS 공유 객체를 설치함
- `tests/test_agent_redact.py`: `AWS_SECRET_ACCESS_KEY`·`AWS_SESSION_TOKEN` 값 가림, 액세스 키 ID는 가리지 않음, 8자 미만은 가리지 않음
- 기존 테스트 기대값을 고쳤다(지우거나 건너뛴 것은 없다): `tests/test_agent_config.py::test_default_tools_config`, `tests/test_tools_registry.py::test_default_registry_has_the_production_tools`

실측 결과: (아직 없음. 실제 AWS 계정에서 세 도구를 한 번씩 불러 건수와 시간만 적는다)
