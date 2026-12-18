import { useState } from "react";
import { ApiError, send } from "../api/client";
import type { NotifySettings, Key } from "../api/generated/NotifySettings";
import type { NotifySettingsBody } from "../api/generated/NotifySettingsBody";
import type { NotifyRuleItem } from "../api/generated/NotifyRuleItem";
import type { NotifyRuleBody } from "../api/generated/NotifyRuleBody";
import type { NotifyWebhookItem } from "../api/generated/NotifyWebhookItem";
import { Button } from "../components/ui/button";
import { kinds, refusal } from "./common";

const labels: Record<Key, string> = {
  send_timeout_seconds: "전송 제한 시간 (초)",
  max_attempts: "최대 시도 (회)",
  retry_first_seconds: "첫 재시도 대기 (초)",
  retry_max_seconds: "재시도 대기 최대 (초)",
  expire_seconds: "알림 만료 (분)",
  per_minute_limit: "분당 한도 (건)",
  send_gap_seconds: "전송 간격 (초)",
};
export function SettingsForm({
  stored,
  canEdit,
  refresh,
}: {
  stored: NotifySettings;
  canEdit: boolean;
  refresh: () => void;
}) {
  const [url, setUrl] = useState(stored.ui_base_url ?? "");
  const [values, setValues] = useState(() =>
    Object.fromEntries(
      stored.limits.map((l) => [
        l.key,
        String(l.value / (l.key === "expire_seconds" ? 60 : 1)),
      ]),
    ),
  );
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  async function save() {
    const next: Record<string, string> = {};
    const body = { ui_base_url: url.trim() || null } as NotifySettingsBody;
    for (const l of stored.limits) {
      const v = Number(values[l.key]) * (l.key === "expire_seconds" ? 60 : 1);
      body[l.key] = v;
      if (
        values[l.key].trim() === "" ||
        !Number.isInteger(v) ||
        v < l.min ||
        v > l.max
      )
        next[l.key] = "허용 범위 안의 정수를 입력해 주세요.";
    }
    if (body.retry_first_seconds > body.retry_max_seconds)
      next.retry_first_seconds =
        "첫 재시도 대기는 재시도 대기 최대 이하여야 해요.";
    setErrors(next);
    setNotice("");
    if (Object.keys(next).length) return;
    setBusy(true);
    try {
      await send("PUT", "notify/settings", body);
      setNotice("운영 값을 저장했어요.");
      refresh();
    } catch (e) {
      if (e instanceof ApiError)
        setErrors(
          Object.fromEntries(
            e.fields
              .filter(
                (f) =>
                  stored.limits.some((l) => l.key === f) || f === "ui_base_url",
              )
              .map((f) => [
                f,
                "서버가 이 값을 거부했어요. 허용 범위를 확인해 주세요.",
              ]),
          ),
        );
      setNotice(
        e instanceof ApiError && e.code === "notify_url_not_allowed"
          ? "화면 주소를 확인해 주세요. http 또는 https 주소를 입력해 주세요."
          : refusal(e),
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="card notify-card">
      <h3>화면 주소와 운영 값</h3>
      <fieldset disabled={!canEdit || busy}>
        <div className="field">
          <label htmlFor="notify-base">화면 주소</label>
          <input
            id="notify-base"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            aria-invalid={!!errors.ui_base_url}
          />
          <small>비우면 알림에 화면 링크를 넣지 않아요.</small>
          {errors.ui_base_url && <p role="alert">{errors.ui_base_url}</p>}
        </div>
        <div className="notify-limits">
          {stored.limits.map((l) => {
            const factor = l.key === "expire_seconds" ? 60 : 1;
            return (
              <div className="field" key={l.key}>
                <label htmlFor={l.key}>{labels[l.key]}</label>
                <input
                  id={l.key}
                  type="number"
                  step={1 / factor}
                  value={values[l.key]}
                  onChange={(e) =>
                    setValues({ ...values, [l.key]: e.target.value })
                  }
                  aria-invalid={!!errors[l.key]}
                  aria-describedby={`${l.key}-help`}
                />
                <small id={`${l.key}-help`}>
                  기본 {l.default / factor} · 하한 {l.min / factor} · 상한{" "}
                  {l.max / factor}
                </small>
                {errors[l.key] && (
                  <p role="alert" className="field-error">
                    {errors[l.key]}
                  </p>
                )}
              </div>
            );
          })}
        </div>
        <Button className="notify-save" onClick={() => void save()}>
          운영 값 저장
        </Button>
      </fieldset>
      {notice && <p role="status">{notice}</p>}
    </section>
  );
}
export function RuleForm({
  stored,
  webhooks,
  canEdit,
  refresh,
}: {
  stored: NotifyRuleItem;
  webhooks: NotifyWebhookItem[];
  canEdit: boolean;
  refresh: () => void;
}) {
  const [enabled, setEnabled] = useState(stored.enabled);
  const [severity, setSeverity] = useState(
    stored.min_severity === null ? "" : String(stored.min_severity),
  );
  const [webhook, setWebhook] = useState(stored.webhook_id ?? "");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const id = stored.kind;
  async function save() {
    if (enabled && !webhook) {
      setNotice("켜려면 웹훅을 선택해 주세요.");
      return;
    }
    setBusy(true);
    setNotice("");
    const body: NotifyRuleBody = {
      enabled,
      webhook_id: webhook || null,
      ...(stored.accepts_min_severity
        ? { min_severity: severity === "" ? null : Number(severity) }
        : {}),
    };
    try {
      await send("PUT", `notify/rules/${id}`, body);
      setNotice("이벤트를 저장했어요.");
      refresh();
    } catch (e) {
      setNotice(refusal(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="card notify-card notify-rule">
      <fieldset disabled={!canEdit || busy}>
        <legend>{kinds[id]}</legend>
        <label htmlFor={`${id}-enabled`} className="notify-check">
          <input
            id={`${id}-enabled`}
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
          />
          켜기
        </label>
        {stored.accepts_min_severity && (
          <div className="field">
            <label htmlFor={`${id}-severity`}>심각도 하한</label>
            <select
              id={`${id}-severity`}
              value={severity}
              onChange={(e) => setSeverity(e.target.value)}
            >
              <option value="">없음</option>
              {[0, 1, 2, 3, 4, 5, 6].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </div>
        )}
        <div className="field">
          <label htmlFor={`${id}-webhook`}>보낼 웹훅</label>
          <select
            id={`${id}-webhook`}
            value={webhook}
            onChange={(e) => setWebhook(e.target.value)}
          >
            <option value="">없음</option>
            {webhooks.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
            {webhook && !webhooks.some((w) => w.id === webhook) && (
              <option value={webhook}>목록에 없는 웹훅</option>
            )}
          </select>
        </div>
        <Button className="notify-save" onClick={() => void save()}>
          이벤트 저장
        </Button>
        {notice && <p role="status">{notice}</p>}
      </fieldset>
    </div>
  );
}
