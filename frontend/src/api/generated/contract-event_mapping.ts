/* Generated. Do not edit. Run pnpm contracts. */

/**
 * 이벤트 LLM 정규화 run의 출력(#424). OCSF 값이 아니라 매핑이다: target OCSF 경로 ← from 원문 경로 또는 const 상수. 정규화 내부 출력 계약이고 다른 단계는 읽지 않는다. OCSF 경로와 enum 값이 맞는지는 코드가 1.9.0 정의로 검사하므로 여기에 적지 않는다
 */
export interface EventMapping {
  /**
   * OCSF 클래스 번호
   */
  class_uid: number;
  /**
   * 매핑 항목. 값을 만들지 않는다. from의 원문 값을 옮기거나 const를 쓴다
   *
   * @maxItems 120
   */
  entries: EventMappingEntry[];
}
export interface EventMappingEntry {
  /**
   * OCSF 경로. 점으로 잇는다(예: src_endpoint.ip). 배열 속성은 쓰지 않는다
   */
  target: string;
  /**
   * 원문 경로 목록(앞에서부터 처음 있는 값). 점 표기이고 원문 바깥은 $.로 시작한다. from과 const 중 하나만 쓴다
   *
   * @minItems 1
   * @maxItems 8
   */
  from?:
    | [string]
    | [string, string]
    | [string, string, string]
    | [string, string, string, string]
    | [string, string, string, string, string]
    | [string, string, string, string, string, string]
    | [string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string];
  /**
   * 상수. enum 속성에만 쓰고 enum 안의 값이어야 한다. from과 const 중 하나만 쓴다
   */
  const?: string | number | boolean;
  /**
   * 등록된 변환 이름. 없으면 원문 값을 그대로 옮긴다
   */
  transform?: string;
  value_map?: EventMappingValueMap;
}
/**
 * 원문 값 → enum 값 대응표(activity_id·severity_id·status_id 등). 대소문자를 구분하지 않고 맞춘다. 표에 없는 값은 otherwise다
 */
export interface EventMappingValueMap {
  map: {
    [k: string]: number;
  };
  otherwise: number;
}
