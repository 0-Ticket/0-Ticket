-- 이벤트 정규화를 되살리며(#423) 이벤트 수집을 다시 켠다. #382 전에 남은 이벤트 체크포인트에서
-- 이어 읽으면 그 뒤의 문서를 모두 가져오므로 지운다. 다음 수집은 첫 실행과 같이 지금부터
-- initial_lookback_seconds만 읽는다(D-057). 새 DB에는 지울 행이 없다.
-- 이미 03xx를 적용한 DB에서는 실행기가 "가장 큰 번호보다 작지만 적용한다"고 경고한다.
DELETE FROM ingest_checkpoints WHERE source_kind = 'event';

-- 근거 발급과 수집이 프로필과 관계없이 같은 SIEM 문서를 siem_ref로 찾는다(#423). 기존 유니크
-- 인덱스는 siem_profile이 앞이라 siem_ref만으로는 쓰지 못한다. 만드는 동안 raw_records 쓰기가
-- 대기한다(실행기가 CONCURRENTLY를 쓸 수 없다, 0006).
CREATE INDEX raw_records_siem_ref_idx ON raw_records (siem_ref);
