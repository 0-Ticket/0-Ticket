/* Generated. Do not edit. Run pnpm contracts. */

/**
 * OCSF 1.9.0 이벤트 문서. 클래스는 고정한 OCSF 클래스 중 알럿 전용 2004를 뺀 86개다. 우리 쪽 값은 모두 details에 있다. 최상위 time은 활동 발생 시각이고 severity_id가 심각도다. DB 컬럼 time(start_time 우선)·summary(message)·ocsf_class(class_uid)는 ocsf에서 파생한다
 */
export interface Event {
  /**
   * OCSF 클래스 번호. 고정한 1.9.0 클래스(Windows 확장 포함) 중 알럿 전용 2004를 뺀 86개다. 0은 Base Event이고 번호별 이름은 src/soc/normalize/ocsf/derived/classes.json에 있다
   */
  class_uid:
    | 0
    | 1001
    | 1002
    | 1003
    | 1004
    | 1005
    | 1006
    | 1007
    | 1008
    | 1009
    | 1010
    | 1011
    | 1012
    | 2001
    | 2002
    | 2003
    | 2005
    | 2006
    | 2007
    | 2008
    | 3001
    | 3002
    | 3003
    | 3004
    | 3005
    | 3006
    | 3007
    | 3008
    | 4001
    | 4002
    | 4003
    | 4004
    | 4005
    | 4006
    | 4007
    | 4008
    | 4009
    | 4010
    | 4011
    | 4012
    | 4013
    | 4014
    | 5001
    | 5002
    | 5003
    | 5004
    | 5006
    | 5007
    | 5008
    | 5009
    | 5010
    | 5011
    | 5012
    | 5013
    | 5014
    | 5015
    | 5016
    | 5017
    | 5018
    | 5019
    | 5020
    | 5021
    | 5022
    | 5023
    | 5040
    | 6001
    | 6002
    | 6003
    | 6004
    | 6005
    | 6006
    | 6007
    | 6008
    | 7001
    | 7002
    | 7003
    | 7004
    | 8001
    | 8002
    | 201001
    | 201002
    | 201003
    | 201004
    | 205004
    | 205005
    | 205019;
  /**
   * 활동 발생 시각(epoch 밀리초)
   */
  time: number;
  /**
   * OCSF 심각도. 0 Unknown, 1 Informational, 2 Low, 3 Medium, 4 High, 5 Critical, 6 Fatal, 99 Other
   */
  severity_id: 0 | 1 | 2 | 3 | 4 | 5 | 6 | 99;
  /**
   * 한 줄 요약. 공백이 아닌 글자가 하나 이상 있어야 한다. DB 컬럼 summary가 여기서 파생된다
   */
  message: string;
  /**
   * 우리 쪽 값. OCSF 속성 이름과 같은 키를 두지 않는다. 아래 4개는 필수이고 그 밖의 값은 더 올 수 있다
   */
  details: {
    id: string;
    raw_id: string;
    entities: Entity[];
    assets: Asset[];
    [k: string]: unknown;
  };
  [k: string]: unknown;
}
/**
 * 알럿·이벤트·Ticket·Incident에 나온 엔티티 하나
 */
export interface Entity {
  /**
   * 엔티티 종류
   */
  type: "ip" | "host" | "user" | "domain" | "url" | "file_hash" | "process";
  /**
   * 엔티티 값
   */
  value: string;
  /**
   * 역할. 모르면 null
   */
  role: ("src" | "dst" | "actor" | "target") | null;
}
/**
 * Lookup으로 붙인 자산 정보
 */
export interface Asset {
  /**
   * 어느 엔티티의 자산 정보인지. 조회에 쓴 정규화 키(Entity.type, 정규화한 Entity.value)
   */
  entity: {
    /**
     * 엔티티 종류
     */
    type: "ip" | "host" | "user" | "domain" | "url" | "file_hash" | "process";
    /**
     * 엔티티 값
     */
    value: string;
  };
  /**
   * 자산 이름
   */
  name: string | null;
  /**
   * 중요도 1~5. 5가 가장 중요
   */
  criticality: number | null;
  /**
   * 담당 부서·사람
   */
  owner: string | null;
}
