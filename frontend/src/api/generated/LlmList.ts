/* Generated. Do not edit. Run pnpm contracts. */

export type Id = string;
export type Name = string;
export type BaseUrl = string;
export type Model = string;
export type KeyHint = string | null;
export type Slots = string[];
export type CreatedAt = number;
export type UpdatedAt = number;
export type UpdatedBy = string | null;
export type Items = LlmItem[];

export interface LlmList {
  items: Items;
}
export interface LlmItem {
  id: Id;
  name: Name;
  base_url: BaseUrl;
  model: Model;
  key_hint: KeyHint;
  slots: Slots;
  created_at: CreatedAt;
  updated_at: UpdatedAt;
  updated_by: UpdatedBy;
}
