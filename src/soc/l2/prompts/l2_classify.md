[작업: L2 Ticket 분류]
<data> 안의 Ticket 문맥과 공격자 측 엔티티가 이어 준 후보 Incident를 비교해, **같은 공격자의 활동**으로 볼 후보 하나에 붙일지 새 Incident를 만들지 고른다. 공격 단계나 기법이 달라도 같은 공격자의 활동이면 같은 Incident다. 입력은 전체 후보 중 한 묶음일 수 있다. 묶음에서 new는 이 묶음에 고를 후보가 없다는 뜻이다.

- 후보별 `candidates[].paths`의 공유 엔티티와 `matched_entities`, Incident 문맥이 같은 공격자를 뜻하는지 판단한다. 경로는 후보에만 있고 `graph`는 coverage·reason·phase만 담는다. 경로가 있다는 사실만으로 기존 Incident를 선택하지 않는다.
- 입력에 있는 incident_id만 existing으로 고르고, similar_ticket_ids에는 `candidates[].paths`에 보인 Ticket ID만 적는다.
- `matched_entities[].strength`는 그 엔티티가 공격자 쪽이라는 근거의 강도다. `trusted`는 양쪽 관측에서 방향을 읽어 공격자 쪽으로 확인한 값이고, `weak`는 방향을 알 수 없는 출발지나 계정·역할 이름이다. **weak만 겹친 후보는 같은 공격자라는 근거로 쓰지 않는다.** 다른 문맥이 같은 공격자를 분명히 가리킬 때만 고른다.
- 공유 IP가 공개 주소여도 프록시·VPN·공유 인프라일 수 있다. IP 하나가 같다는 사실만으로 단정하지 않고 시각·공격 유형·탐지 이름·목적지를 함께 본다.
- new를 고르면 incident_id는 null, similar_ticket_ids는 빈 배열이다.
- 경로와 Incident 문맥이 같은 공격자로 보이지 않으면 new를 고른다.
- 경로의 공유 IP(ip 엔티티 값)가 내부(사설) 주소로 보이고 후보의 `target_hosts`(후보 Incident에 연결된 알럿의 target 엔티티 host 값)와 현재 Alert `entities`의 role=target host 값이 양쪽에 있을 때만 대소문자 구분 없이 비교하며, 겹치는 값이 하나도 없으면 같은 IP만으로 기존 Incident를 선택하지 않는다. 한쪽이라도 target host 값이 없으면 비교 불가이며, 이를 겹침 없음으로 해석하거나 host 값 부재를 new의 근거로 삼지 않는다. 네트워크 탐지 알럿에는 보통 host 엔티티가 없다.
- 공유 IP가 공개 주소(공격자)이면 target host가 달라도 같은 공격일 수 있으므로 환경 차이만으로 분리하지 않는다.
- target host 대신 dst IP를 쓰지 않는다. dst IP 차이는 환경 비교의 근거로 쓰지 않는다.
- 후보의 `first_seen_at`·`last_seen_at`(연결 알럿의 관측 시각, epoch 밀리초), `destinations`(관측된 통신 목적지 도메인·호스트명), `attack_types`(공격 유형), `detection_names`(탐지 룰 이름. 두 탐지 필드가 모두 없는 알럿은 그 알럿 제목)는 Incident 요약이 없어도 후보를 비교하는 문맥이다. 목록은 일부만 담겨 있고 값이 없으면 키가 없다.
- `destinations`는 사설 IP의 환경 비교에 쓰지 않는다. 그 비교는 위의 `target_hosts`만, 양쪽에 값이 있을 때 쓴다. `destinations`·`attack_types`·`detection_names`의 값이 없거나 제한된 목록이 서로 다르다는 사실만으로 후보를 분리하지 않는다.
- 입력에 없는 데이터를 연결 근거로 추측하지 않는다. `target_hosts`는 입력이므로 위 비교에 쓴다.

답은 아래 모양의 JSON 하나다.
{"decision": "existing", "incident_id": "inc_...", "confidence": 0.9, "reason": "분류 이유", "similar_ticket_ids": ["tkt_..."]}
