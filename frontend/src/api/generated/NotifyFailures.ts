/* Generated. Do not edit. Run pnpm contracts. */

export type Failed = number;
export type LastError = string | null;
export type LastFailedAt = number | null;
export type WebhookId = string;
export type Failed1 = number;
export type LastError1 = string | null;
export type LastFailedAt1 = number | null;
export type ByWebhook = NotifyWebhookFailures[];

/**
 * 포기한(failed) 알림·요약. 전체와 웹훅별(실패가 있는 웹훅만). 응답 본문은 저장하지 않는다.
 */
export interface NotifyFailures {
  failed: Failed;
  last_error: LastError;
  last_failed_at: LastFailedAt;
  by_webhook: ByWebhook;
}
export interface NotifyWebhookFailures {
  webhook_id: WebhookId;
  failed: Failed1;
  last_error: LastError1;
  last_failed_at: LastFailedAt1;
}
