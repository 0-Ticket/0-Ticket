-- LLM 연결 설정(#446, D-009·D-101). API 전용 테이블이라 contracts/의 계약이 아니다.
-- soc_agent_reader에는 권한을 주지 않는다(0003).
-- API 키는 Fernet 암호문만 둔다. 키 없는 로컬 모델은 NULL이다.

CREATE TABLE llm_connections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL UNIQUE CHECK (char_length(name) BETWEEN 1 AND 100),
    base_url text NOT NULL,
    model text NOT NULL,
    api_key_encrypted text,
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid REFERENCES users (id),
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by uuid REFERENCES users (id)
);

-- slot은 soc.agent.types.TASK_NAMES다. 기본 키라 작업 하나에 LLM 하나만 연결된다.
-- 새 작업이 생겨도 마이그레이션이 필요 없게 이름 목록은 코드가 검사한다
CREATE TABLE llm_slots (
    slot text PRIMARY KEY,
    llm_id uuid NOT NULL REFERENCES llm_connections (id)
);

-- 누가 언제 무엇을 바꿨는지(추가만 한다). 지운 LLM의 기록이 남게 llm_id에는 참조를 걸지 않는다.
-- changed_by가 NULL이면 개발용 시드 명령이다. 키 값은 넣지 않는다
CREATE TABLE llm_changes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    changed_at timestamptz NOT NULL DEFAULT now(),
    changed_by uuid REFERENCES users (id),
    action text NOT NULL CHECK (action IN ('create', 'update', 'delete', 'assign', 'unassign')),
    llm_id uuid NOT NULL,
    llm_name text NOT NULL,
    slot text,
    fields text[] NOT NULL DEFAULT '{}'
);
