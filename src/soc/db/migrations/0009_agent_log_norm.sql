-- Agent Log의 단계·대상에 이벤트 LLM 정규화를 더한다(#424). stage norm, subject_type raw(raw_ ID).
-- 허용 값만 넓힌다. 기존 행은 모두 새 CHECK를 통과한다. 공통 대역(D-035)이라 이미 0313까지 적용한 DB에서는
-- "기록된 가장 큰 번호보다 작은 파일"을 적용한다는 경고가 나오고 정상이다.

ALTER TABLE agent_logs DROP CONSTRAINT agent_logs_stage_check;
ALTER TABLE agent_logs DROP CONSTRAINT agent_logs_subject_type_check;

ALTER TABLE agent_logs
    ADD CONSTRAINT agent_logs_stage_check CHECK (stage IN ('l1', 'l2', 'l3', 'norm')),
    ADD CONSTRAINT agent_logs_subject_type_check
        CHECK (subject_type IN ('alert', 'ticket', 'incident', 'hunt', 'raw'));
