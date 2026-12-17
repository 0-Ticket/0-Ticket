import { ApiError } from "../api/client";
export const kinds: Record<string, string> = {
  incident_awaiting_review: "Incident 승인 대기",
  incident_held: "분석 보류",
  l3_threat: "L3 위협 확인",
};
const messages: Record<string, string> = {
  notify_name_taken: "같은 이름의 웹훅이 있어요.",
  notify_url_not_allowed: "Slack 수신 웹훅 주소를 입력해 주세요.",
  notify_value_out_of_range: "운영 값의 허용 범위를 확인해 주세요.",
  notify_severity_not_supported: "이 이벤트는 심각도 하한을 받지 않아요.",
  notify_webhook_required: "켜려면 웹훅을 선택해 주세요.",
  notify_webhook_not_found: "웹훅이 없어요. 목록을 다시 확인해 주세요.",
  notify_master_key_missing:
    "서버에 마스터 키(NOTIFY_MASTER_KEY)가 없거나 형식이 틀려요.",
  invalid_body: "입력값을 확인해 주세요.",
  permission_denied: "변경하려면 notify.update 권한이 필요해요.",
  not_found: "대상을 찾을 수 없어요. 목록을 다시 확인해 주세요.",
};
// Never echo a server message, unknown field, kind, or URL from a rejected request.
export function refusal(error: unknown) {
  if (error instanceof ApiError) {
    if (error.code === "notify_webhook_in_use") {
      const names = Array.isArray(error.detail.kinds)
        ? error.detail.kinds.flatMap((k) =>
            typeof k === "string" && Object.hasOwn(kinds, k) ? [kinds[k]] : [],
          )
        : [];
      return `사용 중인 이벤트: ${names.join(", ") || "다른 이벤트"}. 연결을 해제한 뒤 삭제해 주세요.`;
    }
    if (Object.hasOwn(messages, error.code)) return messages[error.code];
  }
  return "요청을 처리하지 못했어요. 잠시 후 다시 시도해 주세요.";
}
export const time = (value: number | null) =>
  value === null ? "—" : new Date(value).toLocaleString("ko-KR");
export function failureName(value: string | null) {
  if (!value) return "없음";
  if (/^http_\d{3}$/.test(value)) return `${value} · Slack HTTP 오류`;
  if (value === "expired") return "expired · 알림 만료";
  if (value === "url_not_allowed")
    return "url_not_allowed · 허용되지 않은 주소";
  // Error classes are metadata, never response bodies.
  return /^[A-Za-z][A-Za-z0-9_]{0,79}$/.test(value)
    ? `${value} · 전송 예외`
    : "알 수 없는 오류";
}
