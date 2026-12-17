/* Generated. Do not edit. Run pnpm contracts. */

export type UiBaseUrl = string | null;
export type Key =
  | "send_timeout_seconds"
  | "max_attempts"
  | "retry_first_seconds"
  | "retry_max_seconds"
  | "expire_seconds"
  | "per_minute_limit"
  | "send_gap_seconds";
export type Value = number;
export type Default = number;
export type Min = number;
export type Max = number;
export type Limits = NotifyLimit[];

export interface NotifySettings {
  ui_base_url: UiBaseUrl;
  limits: Limits;
}
export interface NotifyLimit {
  key: Key;
  value: Value;
  default: Default;
  min: Min;
  max: Max;
}
