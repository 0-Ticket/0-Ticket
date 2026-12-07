/* Generated. Do not edit. Run pnpm contracts. */

export type Key = string;
export type Stage = string;
export type LlmId = string | null;
export type Ready = boolean;
export type Slots = LlmSlot[];
export type Missing = string[];
export type Name = string;
export type Stage1 = string;
export type Slots1 = string[];
export type Workers = LlmWorker[];
export type From = string;
export type To = string;
export type Label = string | null;
export type Edges = LlmEdge[];

export interface LlmStatus {
  slots: Slots;
  missing: Missing;
  workers: Workers;
  edges: Edges;
}
export interface LlmSlot {
  key: Key;
  stage: Stage;
  llm_id: LlmId;
  ready: Ready;
}
export interface LlmWorker {
  name: Name;
  stage: Stage1;
  slots: Slots1;
}
export interface LlmEdge {
  from: From;
  to: To;
  label: Label;
}
