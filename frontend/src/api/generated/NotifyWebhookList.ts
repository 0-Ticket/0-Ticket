/* Generated. Do not edit. Run pnpm contracts. */

export type Id = string;
export type Name = string;
export type UrlHint = string | null;
export type CreatedAt = number;
export type UpdatedAt = number;
export type UpdatedBy = string | null;
export type Items = NotifyWebhookItem[];

export interface NotifyWebhookList {
  items: Items;
}
export interface NotifyWebhookItem {
  id: Id;
  name: Name;
  url_hint: UrlHint;
  created_at: CreatedAt;
  updated_at: UpdatedAt;
  updated_by: UpdatedBy;
}
