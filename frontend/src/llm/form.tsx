import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ApiError, send } from "../api/client";
import type { LlmCheckResult } from "../api/generated/LlmCheckResult";
import type { LlmItem } from "../api/generated/LlmList";
import type { LlmStatus } from "../api/generated/LlmStatus";
import { Button } from "../components/ui/button";
import { stageName, taskName } from "./labels";

const presets = {
  gemini: "https://generativelanguage.googleapis.com/v1beta/openai/",
  mistral: "https://api.mistral.ai/v1",
};
const failures: Record<string, string> = {
  auth_failed: "인증 실패",
  rate_limited: "호출 한도 초과",
  timeout: "시간 초과",
  http_error: "서버 오류",
  connection_failed: "연결 실패",
  tool_call_failed: "도구 호출 실패",
  url_not_allowed: "허용되지 않은 주소",
};
const refusals: Record<string, string> = {
  llm_key_required:
    "API 키를 입력해 주세요. 주소를 바꾸면 키를 다시 받아야 해요.",
  llm_url_not_allowed:
    "허용되지 않은 주소예요. 공인 https 주소만 쓸 수 있어요.",
  llm_slot_taken:
    "다른 LLM이 이미 쓰는 작업이 있어요. 창을 닫고 다시 열어 주세요.",
  llm_name_taken: "같은 이름의 LLM이 있어요.",
  llm_changed: "다른 사람이 먼저 바꿨어요. 창을 닫고 다시 열어 주세요.",
  llm_master_key_missing: "서버에 마스터 키가 없어요.",
  origin_not_allowed: "허용되지 않은 접속 주소예요.",
  invalid_body: "입력값을 확인해 주세요.",
};
// The provider's message is an outside string: React renders it as text only.
const failed = (kind: unknown, status: unknown, message: unknown) =>
  `연결 확인 실패: ${failures[String(kind)] ?? "알 수 없는 실패"}${typeof status === "number" ? ` (HTTP ${status})` : ""}${typeof message === "string" ? `: ${message}` : ""}`;
function refusal(error: unknown) {
  if (error instanceof ApiError) {
    if (error.code === "llm_check_failed")
      return failed(
        error.detail.failure,
        error.detail.status,
        error.detail.message,
      );
    if (refusals[error.code]) return refusals[error.code];
  }
  return "요청을 처리하지 못했어요. 잠시 후 다시 시도해 주세요.";
}

export function LlmForm({
  item,
  status,
  items,
  onClose,
}: {
  item: LlmItem | null;
  status: LlmStatus;
  items: LlmItem[];
  onClose: () => void;
}) {
  const client = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState(item?.name ?? "");
  const [baseUrl, setBaseUrl] = useState(item?.base_url ?? "");
  const [model, setModel] = useState(item?.model ?? "");
  const [slots, setSlots] = useState(new Set(item?.slots));
  const [editKey, setEditKey] = useState(!item);
  // Only whether something was typed: the key itself stays in the input, never in state or a query cache.
  const [typed, setTyped] = useState(false);
  const [result, setResult] = useState<LlmCheckResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const keyInput = useRef<HTMLInputElement | null>(null);
  // Wipes the key however the input goes away: saved, cancelled, closed, navigated, or the page left.
  const attachKey = useCallback((input: HTMLInputElement | null) => {
    if (!input) return;
    keyInput.current = input;
    const wipe = () => {
      input.value = "";
    };
    window.addEventListener("pagehide", wipe);
    return () => {
      wipe();
      window.removeEventListener("pagehide", wipe);
      keyInput.current = null;
    };
  }, []);
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  const changed = () => {
    setResult(null);
    setError(null);
  };
  const chosen = status.slots.map((s) => s.key).filter((k) => slots.has(k));
  // The same rule as the server's save (#446).
  const needsCheck =
    !item ||
    baseUrl !== item.base_url ||
    model !== item.model ||
    typed ||
    chosen.some((key) => !item.slots.includes(key));
  const complete = name !== "" && baseUrl !== "" && model !== "";
  const connection = () => {
    const key = keyInput.current?.value.trim();
    return { base_url: baseUrl, model, ...(key ? { api_key: key } : {}) };
  };

  async function run(request: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await request();
    } catch (reason) {
      setError(refusal(reason));
    } finally {
      setBusy(false);
    }
  }
  const check = () =>
    run(async () => {
      setResult(null);
      setResult(
        await send<LlmCheckResult>("POST", "llm/check", {
          ...(item ? { llm_id: item.id } : {}),
          ...connection(),
          slots: chosen,
        }),
      );
    });
  const save = () =>
    run(async () => {
      try {
        await send(
          item ? "PUT" : "POST",
          item
            ? `llm/connections/${encodeURIComponent(item.id)}`
            : "llm/connections",
          { name, ...connection(), slots: chosen },
        );
        onClose();
      } finally {
        void client.invalidateQueries({ queryKey: ["llm"] });
      }
    });

  const owner = (llmId: string | null) =>
    llmId && llmId !== item?.id
      ? (items.find((i) => i.id === llmId)?.name ?? "다른 LLM")
      : null;
  const stages = [...new Set(status.slots.map((s) => s.stage))];
  function pick(keys: string[], on: boolean) {
    const next = new Set(slots);
    for (const key of keys) {
      if (on) next.add(key);
      else next.delete(key);
    }
    setSlots(next);
    changed();
  }

  return (
    <dialog
      ref={dialog}
      className="review-dialog llm-dialog"
      aria-labelledby="llm-form-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <h2 id="llm-form-title">{item ? "LLM 수정" : "LLM 등록"}</h2>
      <div className="llm-dialog-body">
        <fieldset disabled={busy}>
          <div className="field">
            <label htmlFor="llm-name">이름</label>
            <input
              id="llm-name"
              value={name}
              maxLength={100}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="llm-provider">제공업체</label>
            <select
              id="llm-provider"
              value={
                Object.entries(presets).find(
                  ([, url]) => url === baseUrl,
                )?.[0] ?? "custom"
              }
              onChange={(event) => {
                const url = presets[event.target.value as keyof typeof presets];
                if (url) {
                  setBaseUrl(url);
                  changed();
                }
              }}
            >
              <option value="custom">직접 입력</option>
              <option value="gemini">Gemini</option>
              <option value="mistral">Mistral</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="llm-url">base URL</label>
            <input
              id="llm-url"
              value={baseUrl}
              maxLength={2000}
              onChange={(event) => {
                setBaseUrl(event.target.value);
                changed();
              }}
            />
          </div>
          <div className="field">
            <label htmlFor="llm-model">모델 ID</label>
            <input
              id="llm-model"
              value={model}
              maxLength={200}
              onChange={(event) => {
                setModel(event.target.value);
                changed();
              }}
            />
          </div>
          {editKey ? (
            <div className="field">
              <label htmlFor="llm-key">API 키</label>
              <input
                id="llm-key"
                type="password"
                autoComplete="new-password"
                ref={attachKey}
                onChange={(event) => {
                  setTyped(event.target.value.trim() !== "");
                  changed();
                }}
              />
            </div>
          ) : (
            <div className="llm-key-kept">
              <span>
                API 키{" "}
                {item?.key_hint ? `••••${item.key_hint}` : "(끝자리 없음)"}
              </span>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setEditKey(true)}
              >
                변경
              </Button>
            </div>
          )}
          <fieldset className="llm-tasks">
            <legend>작업</legend>
            {stages.map((stage) => {
              const rows = status.slots.filter((s) => s.stage === stage);
              const free = rows
                .filter((s) => !owner(s.llm_id))
                .map((s) => s.key);
              const picked = rows.filter((s) => slots.has(s.key)).length;
              const allFree = free.every((key) => slots.has(key));
              return (
                <div key={stage}>
                  <label>
                    <input
                      type="checkbox"
                      checked={picked === rows.length}
                      disabled={!free.length}
                      ref={(box) => {
                        if (box)
                          box.indeterminate =
                            picked > 0 && picked < rows.length;
                      }}
                      onChange={() => pick(free, !allFree)}
                    />
                    {stageName(stage)}
                  </label>
                  {rows.map((s) => {
                    const used = owner(s.llm_id);
                    return (
                      <label key={s.key}>
                        <input
                          type="checkbox"
                          checked={slots.has(s.key)}
                          disabled={used !== null}
                          onChange={(event) =>
                            pick([s.key], event.target.checked)
                          }
                        />
                        {taskName(s.key)}
                        {used !== null && <small>{used} 사용 중</small>}
                      </label>
                    );
                  })}
                </div>
              );
            })}
          </fieldset>
        </fieldset>
      </div>
      {result &&
        (result.ok ? (
          <p role="status" className="llm-ok">
            연결 확인에 성공했어요
          </p>
        ) : (
          <p role="alert" className="review-error">
            {failed(result.failure, result.status, result.message)}
          </p>
        ))}
      {error && (
        <p role="alert" className="review-error">
          {error}
        </p>
      )}
      {busy && <p role="status">처리 중…</p>}
      <div className="review-dialog-actions">
        <Button variant="outline" disabled={busy} onClick={onClose}>
          취소
        </Button>
        <Button
          variant="outline"
          disabled={busy || !baseUrl || !model}
          onClick={() => void check()}
        >
          연결 확인
        </Button>
        <Button
          disabled={busy || !complete || (needsCheck && !result?.ok)}
          onClick={() => void save()}
        >
          저장
        </Button>
      </div>
    </dialog>
  );
}
