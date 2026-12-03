-- 시나리오 묶음 Ticket(#415, D-091).
-- 1) ticketing_policy.scenario_rule_ids(룰 ID 목록)를 scenarios(시나리오 목록, jsonb)로 바꾼다.
--    룰 ID 하나가 시나리오 하나가 된다(이름은 룰 ID, 창 15분, 묶음 키 src_ip).
-- 2) Alert당 Ticket 하나를 0104의 유일 인덱스(alert_ids[1]) 대신 ticket_alerts(alert_id PK)로 지킨다.
--    scenario Ticket은 alert 1~10개, auto·l1은 1개다.
-- 파이프·API·python -m soc.l1.ticketing을 멈춘 뒤 적용한다. 새 코드는 옛 컬럼을, 옛 코드는 새 컬럼을 읽지 못한다.

-- 검사부터 제약 추가까지 다른 실행기가 정책과 Ticket을 바꾸지 못하게 한다.
LOCK TABLE ticketing_policy, tickets IN ACCESS EXCLUSIVE MODE;

ALTER TABLE ticketing_policy ADD COLUMN scenarios jsonb NOT NULL DEFAULT '[]'::jsonb;

-- 같은 룰 ID가 두 번 있으면 처음 것만 남긴다(시나리오 이름이 겹치지 않게).
UPDATE ticketing_policy AS p
SET scenarios = COALESCE(
    (
        SELECT jsonb_agg(
            jsonb_build_object(
                'name', r.rule_id,
                'rule_ids', jsonb_build_array(r.rule_id),
                'window_minutes', 15,
                'group_by', 'src_ip'
            )
            ORDER BY r.first_position
        )
        FROM (
            SELECT u.rule_id, min(u.position) AS first_position
            FROM unnest(p.scenario_rule_ids) WITH ORDINALITY AS u(rule_id, position)
            GROUP BY u.rule_id
        ) AS r
    ),
    '[]'::jsonb
);

ALTER TABLE ticketing_policy ALTER COLUMN scenarios DROP DEFAULT;
ALTER TABLE ticketing_policy DROP COLUMN scenario_rule_ids;
-- 항목 형식은 읽을 때 soc.ticketing.parse_policy가 검사한다.
ALTER TABLE ticketing_policy
    ADD CONSTRAINT ticketing_policy_scenarios_check CHECK (jsonb_typeof(scenarios) = 'array');

DO $$
BEGIN
    IF EXISTS (
        SELECT u.alert_id
        FROM tickets AS t
        CROSS JOIN LATERAL unnest(t.alert_ids) AS u(alert_id)
        WHERE t.origin IN ('auto', 'scenario', 'l1')
        GROUP BY u.alert_id
        HAVING count(*) > 1
    ) THEN
        RAISE EXCEPTION
            '0111_scenario_grouping: an alert_id is referenced by multiple auto, scenario, or l1 Tickets; resolve existing rows before retrying';
    END IF;
END
$$;

DROP INDEX tickets_auto_scenario_l1_alert_uidx;
ALTER TABLE tickets DROP CONSTRAINT tickets_auto_scenario_l1_single_alert_check;
ALTER TABLE tickets
    ADD CONSTRAINT tickets_origin_alert_count_check CHECK (
        origin = 'l3'
        OR cardinality(alert_ids) = 1
        OR (origin = 'scenario' AND cardinality(alert_ids) BETWEEN 1 AND 10)
    );

CREATE TABLE ticket_alerts (
    alert_id text PRIMARY KEY,
    ticket_id text NOT NULL REFERENCES tickets (id) ON DELETE CASCADE
);
CREATE INDEX ticket_alerts_ticket_id_idx ON ticket_alerts (ticket_id);

INSERT INTO ticket_alerts (alert_id, ticket_id)
SELECT u.alert_id, t.id
FROM tickets AS t
CROSS JOIN LATERAL unnest(t.alert_ids) AS u(alert_id)
WHERE t.origin IN ('auto', 'scenario', 'l1');

-- tickets.alert_ids를 바꾸는 모든 쓰기가 같은 트랜잭션에서 ticket_alerts를 맞춘다.
-- 다른 Ticket이 이미 가진 alert면 ticket_alerts_pkey 위반으로 그 쓰기 전체가 실패한다.
CREATE FUNCTION tickets_sync_alerts() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM ticket_alerts
    WHERE ticket_id = NEW.id
      AND (NEW.origin NOT IN ('auto', 'scenario', 'l1') OR NOT (alert_id = ANY (NEW.alert_ids)));
    IF NEW.origin IN ('auto', 'scenario', 'l1') THEN
        INSERT INTO ticket_alerts (alert_id, ticket_id)
        SELECT u.alert_id, NEW.id
        FROM unnest(NEW.alert_ids) AS u(alert_id)
        WHERE NOT EXISTS (
            SELECT 1 FROM ticket_alerts AS a WHERE a.alert_id = u.alert_id AND a.ticket_id = NEW.id
        );
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER tickets_sync_alerts
    AFTER INSERT OR UPDATE OF alert_ids, origin ON tickets
    FOR EACH ROW EXECUTE FUNCTION tickets_sync_alerts();
