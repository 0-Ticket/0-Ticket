/* Generated. Do not edit. Run pnpm contracts. */

export type Mode = "default" | "scenario";
export type Name = string;
export type RuleIds = string[];
export type WindowMinutes = number;
export type GroupBy = "src_ip" | "dst_ip" | "user" | "host";
export type Scenarios = ScenarioResponse[];

/**
 * Ticket 정책 API 응답 모양. 시나리오의 생략 값을 채워 돌려준다.
 */
export interface TicketingPolicyResponse {
  mode: Mode;
  scenarios: Scenarios;
}
export interface ScenarioResponse {
  name: Name;
  rule_ids: RuleIds;
  window_minutes: WindowMinutes;
  group_by: GroupBy;
}
