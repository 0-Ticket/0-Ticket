/* Generated. Do not edit. Run pnpm contracts. */

export type UiBaseUrl = string | null;
export type SendTimeoutSeconds = number;
export type MaxAttempts = number;
export type RetryFirstSeconds = number;
export type RetryMaxSeconds = number;
export type ExpireSeconds = number;
export type PerMinuteLimit = number;
export type SendGapSeconds = number;

/**
 * 전체 교체. 운영 값은 bounds의 min~max 정수만 받는다.
 */
export interface NotifySettingsBody {
  ui_base_url: UiBaseUrl;
  send_timeout_seconds: SendTimeoutSeconds;
  max_attempts: MaxAttempts;
  retry_first_seconds: RetryFirstSeconds;
  retry_max_seconds: RetryMaxSeconds;
  expire_seconds: ExpireSeconds;
  per_minute_limit: PerMinuteLimit;
  send_gap_seconds: SendGapSeconds;
}
