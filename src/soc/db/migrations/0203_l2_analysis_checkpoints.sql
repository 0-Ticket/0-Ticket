-- L2 보고 재개에 필요한 조사 산출물만 보존한다(#458).
-- 이 표는 워커만 사용하며 soc_agent_reader에는 읽기 권한을 주지 않는다.
CREATE TABLE l2_analysis_checkpoints (
    incident_id text PRIMARY KEY REFERENCES incidents (id) ON DELETE CASCADE,
    resume_round integer NOT NULL CHECK (resume_round >= 0),
    checkpoint jsonb NOT NULL CHECK (jsonb_typeof(checkpoint) = 'object')
);

REVOKE ALL PRIVILEGES ON l2_analysis_checkpoints FROM soc_agent_reader;
