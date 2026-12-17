/* Generated. Do not edit. Run pnpm contracts. */

export type Kind = "incident_awaiting_review" | "incident_held" | "l3_threat";
export type Enabled = boolean;
export type MinSeverity = number | null;
export type WebhookId = string | null;
export type AcceptsMinSeverity = boolean;
export type UpdatedAt = number;
export type UpdatedBy = string | null;
export type Items = NotifyRuleItem[];

export interface NotifyRuleList {
  items: Items;
}
export interface NotifyRuleItem {
  kind: Kind;
  enabled: Enabled;
  min_severity: MinSeverity;
  webhook_id: WebhookId;
  accepts_min_severity: AcceptsMinSeverity;
  updated_at: UpdatedAt;
  updated_by: UpdatedBy;
}
