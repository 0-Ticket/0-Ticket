import type { RawPage } from "./generated/RawPage";
import type { TicketPage } from "./generated/TicketPage";
import type { IncidentPage } from "./generated/IncidentPage";
import type { CasePage } from "./generated/CasePage";
import type { HuntPage } from "./generated/HuntPage";
import type { RawDetail } from "./generated/RawDetail";
import type { TicketDetail } from "./generated/TicketDetail";
import type { IncidentDetail } from "./generated/IncidentDetail";
import type { CaseDetail } from "./generated/CaseDetail";
import type { HuntDetail } from "./generated/HuntDetail";
export type Resource =
  "alerts" | "events" | "tickets" | "incidents" | "cases" | "hunts";
export type Page = RawPage | TicketPage | IncidentPage | CasePage | HuntPage;
export type Item = Page["items"][number];
export type Detail =
  RawDetail | TicketDetail | IncidentDetail | CaseDetail | HuntDetail;
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    public fields: string[] = [],
    public state: string | null = null,
    // The whole error body, for screens that show more than the code (#447).
    public detail: Record<string, unknown> = {},
  ) {
    super(
      status === 404
        ? "대상을 찾을 수 없습니다."
        : "데이터를 불러오지 못했습니다. 잠시 후 다시 시도하세요.",
    );
  }
}
async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  signal?: AbortSignal,
  auto = false,
): Promise<T> {
  const response = await fetch(
    new URL(`/api/${path}`, window.location.origin),
    {
      method,
      signal,
      headers: {
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        // The server keeps the idle time for these (D-083); everything the user starts omits it.
        ...(auto ? { "X-Auto-Refresh": "1" } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    },
  );
  if (!response.ok) {
    const error = await response
      .json()
      .then((v: { error?: unknown; fields?: unknown; status?: unknown }) => v)
      .catch(
        () => ({}) as { error?: unknown; fields?: unknown; status?: unknown },
      );
    throw new ApiError(
      response.status,
      typeof error.error === "string" ? error.error : "unknown",
      Array.isArray(error.fields) ? error.fields.map(String) : [],
      typeof error.status === "string" ? error.status : null,
      error as Record<string, unknown>,
    );
  }
  return response.status === 204
    ? (undefined as T)
    : (response.json() as Promise<T>);
}
export function get<T>(
  path: string,
  signal?: AbortSignal,
  auto = false,
): Promise<T> {
  return request<T>("GET", path, undefined, signal, auto);
}
export function send<T = void>(
  method: "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  body?: unknown,
): Promise<T> {
  return request<T>(method, path, body);
}
export function itemId(item: Item) {
  return "raw_id" in item ? item.raw_id : item.id;
}
export function itemTitle(item: Item) {
  return "title" in item && item.title
    ? item.title
    : "hypothesis" in item
      ? item.hypothesis
      : "raw_id" in item
        ? "원본 " + item.raw_id
        : item.id;
}
export function itemStatus(item: Item) {
  return "normalize_status" in item ? item.normalize_status : item.status;
}
export function itemSeverity(item: Item) {
  return "display_severity" in item
    ? item.display_severity
    : "severity" in item
      ? item.severity
      : null;
}
