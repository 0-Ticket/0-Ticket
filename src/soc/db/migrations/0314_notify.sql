-- Slack 알림(#489, D-113). API·알림 워커 전용 테이블이라 contracts/의 계약이 아니다.
-- soc_agent_reader에는 아무 권한도 주지 않는다(0003). 웹훅 URL은 Fernet 암호문만 둔다(NOTIFY_MASTER_KEY).
-- 운영 값의 기본·하한·상한은 코드(soc.notify.store.LIMITS)가 정하고 API가 검사한다. 여기 DEFAULT는 그 기본과 같다.
--
-- 이 파일 번호는 D-035의 대역에 맞는 곳이 없어 현재 가장 큰 번호 다음이다(0310 선례).

CREATE TABLE notify_webhooks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL UNIQUE CHECK (char_length(name) BETWEEN 1 AND 100),
    url_encrypted text NOT NULL,
    -- 마지막으로 보낸 시각(성공·실패 모두). 웹훅별 전송 간격을 지키는 데 쓴다
    last_sent_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid REFERENCES users (id),
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by uuid REFERENCES users (id)
);

-- 이벤트 종류마다 고정 한 줄. 종류는 코드가 정하고 이 마이그레이션이 행을 만든다(기본 꺼짐, 하한 없음)
CREATE TABLE notify_rules (
    kind text PRIMARY KEY
        CHECK (kind IN ('incident_awaiting_review', 'incident_held', 'l3_threat')),
    enabled boolean NOT NULL DEFAULT false,
    min_severity smallint CHECK (min_severity BETWEEN 0 AND 6),
    webhook_id uuid REFERENCES notify_webhooks (id) ON DELETE SET NULL,
    -- L3 위협 확인은 심각도 하한을 받지 않는다(D-113)
    CHECK (kind <> 'l3_threat' OR min_severity IS NULL),
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by uuid REFERENCES users (id)
);

INSERT INTO notify_rules (kind)
VALUES ('incident_awaiting_review'), ('incident_held'), ('l3_threat');

-- 단일 행. 화면 주소는 비밀이 아니라 평문이다
CREATE TABLE notify_settings (
    id boolean PRIMARY KEY DEFAULT true CHECK (id),
    ui_base_url text,
    send_timeout_seconds integer NOT NULL DEFAULT 5,
    max_attempts integer NOT NULL DEFAULT 5,
    retry_first_seconds integer NOT NULL DEFAULT 10,
    retry_max_seconds integer NOT NULL DEFAULT 600,
    expire_seconds integer NOT NULL DEFAULT 1800,
    per_minute_limit integer NOT NULL DEFAULT 10,
    send_gap_seconds integer NOT NULL DEFAULT 1,
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by uuid REFERENCES users (id)
);

INSERT INTO notify_settings DEFAULT VALUES;

-- 분당 한도를 넘어 묶인 알림의 요약. 웹훅·윈도우(1분)마다 한 건이다
CREATE TABLE notify_summaries (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    webhook_id uuid NOT NULL REFERENCES notify_webhooks (id) ON DELETE CASCADE,
    window_start timestamptz NOT NULL,
    counts jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(counts) = 'object'),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'failed')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_attempt_at timestamptz NOT NULL,
    -- HTTP 상태(http_503)나 예외 클래스 이름, expired만 남긴다. 응답 본문은 남기지 않는다
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    UNIQUE (webhook_id, window_start)
);

-- 알림 대기 행. 같은 일(종류, 대상, 발생 키)은 한 번만 만든다.
-- 발생 키: 승인 대기 analysis_round, 분석 보류 details.l2_analyze.held_at, L3 위협 Ticket ID
CREATE TABLE notify_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL,
    target_id text NOT NULL,
    occurrence text NOT NULL,
    webhook_id uuid NOT NULL REFERENCES notify_webhooks (id) ON DELETE CASCADE,
    severity smallint,
    occurred_at timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'sent', 'summarized', 'skipped', 'failed')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    last_error text,
    summary_id bigint REFERENCES notify_summaries (id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    UNIQUE (kind, target_id, occurrence)
);

-- 워커가 대기이면서 시각이 된 행만 집는다
CREATE INDEX notify_events_due_idx ON notify_events (next_attempt_at) WHERE status = 'pending';
-- 웹훅별 최근 1분 전송 건수(분당 한도)
CREATE INDEX notify_events_sent_idx ON notify_events (webhook_id, finished_at)
    WHERE status = 'sent';
-- L3 위협 확인 훑기(최근 Ticket만 본다)
CREATE INDEX tickets_l3_created_idx ON tickets (created_at) WHERE origin = 'l3';

-- 누가 언제 무엇을 바꿨는지(추가만 한다). 웹훅 URL은 넣지 않는다. 지운 웹훅의 기록이 남게 참조를 걸지 않는다
CREATE TABLE notify_changes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    changed_at timestamptz NOT NULL DEFAULT now(),
    changed_by uuid REFERENCES users (id),
    action text NOT NULL CHECK (
        action IN ('webhook_create', 'webhook_update', 'webhook_delete', 'rule_update', 'settings_update')
    ),
    target text,
    fields text[] NOT NULL DEFAULT '{}'
);
