/* Generated. Do not edit. Run pnpm contracts. */

export type Key = string;
export type Stage = string;
export type LlmId = string | null;
export type Slots = LlmSlot[];
export type Missing = string[];
export type Name = string;
export type Stage1 = string;
export type Slots1 = string[];
export type Workers = LlmWorker[];

export interface LlmStatus {
  slots: Slots;
  missing: Missing;
  workers: Workers;
}
export interface LlmSlot {
  key: Key;
  stage: Stage;
  llm_id: LlmId;
}
export interface LlmWorker {
  name: Name;
  stage: Stage1;
  slots: Slots1;
}
