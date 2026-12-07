-- 룰이 못 다룬 이벤트의 LLM 정규화(#424, D-102).
--
-- event_llm_mappings: 검증을 통과한 LLM 매핑. 소스 서명(signature)과 문서 모양(variant)마다 활성 매핑은 하나다.
--   reviewed_by가 NULL이면 사람이 아직 보지 않은 자동 활성 매핑이다. 재사용 검증이 연속으로 실패하면
--   자동 폐기(auto_failures)되고, 사람이 retire로 폐기(manual)한다.
-- event_llm_status: 원본마다 LLM 시도 상태와 임대. 시도한 원본은 다시 집지 않는다(retry만 다음 시각에 집는다).
--   last_errors는 마지막 시도의 검증 오류('경로 사유 코드')다. 원문 값은 담지 않는다.
-- event_llm_signatures: 서명마다 연속 실패 횟수. 한도를 넘으면 blocked이고 사람이 unblock으로 푼다.
-- normalize_status.mapping_id: 이 결과를 만든 LLM 매핑. source는 llm이다(0305의 이벤트 source 규칙).

CREATE TABLE event_llm_mappings (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    signature text NOT NULL CHECK (signature <> ''),
    variant text NOT NULL DEFAULT '',
    class_uid integer NOT NULL,
    mapping jsonb NOT NULL CHECK (jsonb_typeof(mapping) = 'object'),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retired')),
    run_id text,
    sample_raw_id text REFERENCES raw_records (id),
    reviewed_by text,
    uses integer NOT NULL DEFAULT 0 CHECK (uses >= 0),
    consecutive_failures integer NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    retired_at timestamptz,
    retired_reason text CHECK (retired_reason IN ('manual', 'auto_failures')),
    CHECK ((status = 'retired') = (retired_at IS NOT NULL)),
    CHECK ((status = 'retired') = (retired_reason IS NOT NULL))
);

CREATE UNIQUE INDEX event_llm_mappings_active_idx
    ON event_llm_mappings (signature, variant) WHERE status = 'active';

CREATE TABLE event_llm_signatures (
    signature text PRIMARY KEY,
    consecutive_failures integer NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
    blocked_at timestamptz
);

CREATE TABLE event_llm_status (
    raw_id text PRIMARY KEY REFERENCES raw_records (id),
    status text NOT NULL DEFAULT 'retry' CHECK (status IN ('retry', 'done', 'gave_up', 'blocked')),
    signature text,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_run_id text,
    last_errors text[] NOT NULL DEFAULT '{}',
    last_attempt_at timestamptz,
    next_try_at timestamptz,
    lease_owner text,
    lease_expires_at timestamptz
);

CREATE INDEX event_llm_status_attempt_idx ON event_llm_status (last_attempt_at);

-- 하루 모델 실행 상한을 셀 때 쓴다(norm 단계의 run 수, 같은 DB를 보는 모든 프로세스의 합).
CREATE INDEX agent_logs_norm_started_idx ON agent_logs (started_at) WHERE stage = 'norm';

ALTER TABLE normalize_status
    ADD COLUMN mapping_id bigint REFERENCES event_llm_mappings (id);
