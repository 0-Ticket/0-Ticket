/* Generated. Do not edit. Run pnpm contracts. */

export type Enabled = boolean;
export type MinSeverity = number | null;
export type WebhookId = string | null;

export interface NotifyRuleBody {
  enabled: Enabled;
  min_severity?: MinSeverity;
  webhook_id?: WebhookId;
}
