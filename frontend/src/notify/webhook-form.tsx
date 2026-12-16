import { useCallback, useEffect, useRef, useState } from "react";
import { send } from "../api/client";
import type { NotifyWebhookItem } from "../api/generated/NotifyWebhookItem";
import type { NotifyWebhookCreateBody } from "../api/generated/NotifyWebhookCreateBody";
import type { NotifyWebhookUpdateBody } from "../api/generated/NotifyWebhookUpdateBody";
import { Button } from "../components/ui/button";
import { refusal } from "./common";

export function WebhookForm({
  item,
  onClose,
  refresh,
}: {
  item: NotifyWebhookItem | null;
  onClose: () => void;
  refresh: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const urlInput = useRef<HTMLInputElement | null>(null);
  const [name, setName] = useState(item?.name ?? "");
  const [replace, setReplace] = useState(!item);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The secret lives only in this password input. No mutation variables/cache or React state.
  const attach = useCallback((input: HTMLInputElement | null) => {
    if (!input) return;
    urlInput.current = input;
    const wipe = () => {
      input.value = "";
    };
    window.addEventListener("pagehide", wipe);
    return () => {
      wipe();
      window.removeEventListener("pagehide", wipe);
      urlInput.current = null;
    };
  }, []);
  useEffect(() => {
    const el = dialog.current;
    el?.showModal();
    return () => el?.close();
  }, []);
  async function save() {
    setError(null);
    if (!name.trim()) {
      setError("이름을 입력해 주세요.");
      return;
    }
    if (replace) {
      try {
        const url = new URL(urlInput.current?.value.trim() ?? "");
        if (
          url.protocol !== "https:" ||
          url.hostname !== "hooks.slack.com" ||
          url.port ||
          url.username ||
          url.password ||
          !url.pathname.startsWith("/services/") ||
          url.search ||
          url.hash
        )
          throw new Error();
      } catch {
        setError("Slack 수신 웹훅 주소를 입력해 주세요.");
        return;
      }
    }
    setBusy(true);
    try {
      if (item) {
        const body: NotifyWebhookUpdateBody = {
          name: name.trim(),
          ...(replace ? { url: urlInput.current?.value.trim() } : {}),
        };
        await send(
          "PUT",
          `notify/webhooks/${encodeURIComponent(item.id)}`,
          body,
        );
      } else {
        const body: NotifyWebhookCreateBody = {
          name: name.trim(),
          url: urlInput.current?.value.trim() ?? "",
        };
        await send("POST", "notify/webhooks", body);
      }
      if (urlInput.current) urlInput.current.value = "";
      refresh();
      onClose();
    } catch (reason) {
      setError(refusal(reason));
    } finally {
      setBusy(false);
    }
  }
  return (
    <dialog
      ref={dialog}
      className="review-dialog llm-dialog"
      aria-labelledby="notify-form-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onClose();
      }}
    >
      <h2 id="notify-form-title">{item ? "웹훅 수정" : "웹훅 추가"}</h2>
      <div className="llm-dialog-body">
        <fieldset disabled={busy}>
          <div className="field">
            <label htmlFor="notify-name">이름</label>
            <input
              id="notify-name"
              value={name}
              maxLength={100}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          {replace ? (
            <div className="field">
              <label htmlFor="notify-url">웹훅 URL</label>
              <input
                id="notify-url"
                type="password"
                autoComplete="new-password"
                ref={attach}
              />
            </div>
          ) : (
            <div className="llm-key-kept">
              <span>
                {item?.url_hint ? `••••${item.url_hint}` : "키를 풀 수 없음"}
              </span>
              <Button variant="outline" onClick={() => setReplace(true)}>
                URL 교체
              </Button>
            </div>
          )}
        </fieldset>
      </div>
      {error && (
        <p className="review-error" role="alert">
          {error}
        </p>
      )}
      <div className="review-dialog-actions">
        <Button variant="outline" disabled={busy} onClick={onClose}>
          취소
        </Button>
        <Button disabled={busy} onClick={() => void save()}>
          웹훅 저장
        </Button>
      </div>
    </dialog>
  );
}
