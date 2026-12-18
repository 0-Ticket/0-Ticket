import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, get, send } from "../api/client";
import type { NotifySettings } from "../api/generated/NotifySettings";
import type {
  NotifyWebhookList,
  NotifyWebhookItem,
} from "../api/generated/NotifyWebhookList";
import type { NotifyRuleList } from "../api/generated/NotifyRuleList";
import type { NotifyFailures } from "../api/generated/NotifyFailures";
import { Banner } from "../components/banner";
import { Button } from "../components/ui/button";
import { useCan } from "../auth/session";
import { ErrorState } from "../error-state";
import { failureName, refusal, time } from "./common";
import { RuleForm, SettingsForm } from "./forms";
import { WebhookForm } from "./webhook-form";
function useNotify<T>(name: string) {
  return useQuery({
    queryKey: ["notify", name],
    queryFn: ({ signal }) => get<T>(`notify/${name}`, signal),
    refetchOnReconnect: false,
    refetchOnWindowFocus: false,
    staleTime: Infinity,
  });
}
export function NotifyPage() {
  const client = useQueryClient();
  const canEdit = useCan()("notify.update");
  const settings = useNotify<NotifySettings>("settings");
  const webhooks = useNotify<NotifyWebhookList>("webhooks");
  const rules = useNotify<NotifyRuleList>("rules");
  const failures = useNotify<NotifyFailures>("failures");
  const [editing, setEditing] = useState<
    NotifyWebhookItem | null | undefined
  >();
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const refresh = () => {
    void client.invalidateQueries({ queryKey: ["notify"] });
  };
  const errors = [settings.error, webhooks.error, rules.error, failures.error];
  const error =
    errors.find(
      (e) => e instanceof ApiError && e.code === "notify_master_key_missing",
    ) ?? errors.find(Boolean);
  if (error)
    return error instanceof ApiError &&
      error.code === "notify_master_key_missing" ? (
      <Banner tone="error" title="알림 설정을 쓸 수 없어요">
        서버에 마스터 키(NOTIFY_MASTER_KEY)가 없거나 형식이 틀려요. 서버 설정을
        확인해 주세요.
      </Banner>
    ) : (
      <ErrorState error={error} needs="notify.read" retry={refresh} />
    );
  if (!settings.data || !webhooks.data || !rules.data || !failures.data)
    return <p role="status">불러오는 중…</p>;
  const items = webhooks.data.items;
  async function remove(item: NotifyWebhookItem) {
    if (
      !window.confirm(`${item.name}을(를) 삭제할까요? 저장한 URL도 지워져요.`)
    )
      return;
    setBusy(true);
    setNotice("");
    try {
      await send("DELETE", `notify/webhooks/${encodeURIComponent(item.id)}`);
      refresh();
    } catch (e) {
      setNotice(refusal(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="llm-page notify-page">
      {!canEdit && (
        <Banner tone="info" title="읽기 전용이에요">
          변경하려면 notify.update 권한이 필요해요.
        </Banner>
      )}
      <section className="card llm-list">
        <h3>Slack 웹훅</h3>
        {notice && (
          <p role="alert" className="review-error">
            {notice}
          </p>
        )}
        {items.length ? (
          <div className="llm-table">
            <table>
              <thead>
                <tr>
                  <th>이름</th>
                  <th>URL 끝 4자</th>
                  <th>갱신 시각</th>
                  <th aria-label="동작" />
                </tr>
              </thead>
              <tbody>
                {items.map((w) => (
                  <tr key={w.id}>
                    <td>{w.name}</td>
                    <td>
                      {w.url_hint ? `••••${w.url_hint}` : "키를 풀 수 없음"}
                    </td>
                    <td>{time(w.updated_at)}</td>
                    <td>
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={!canEdit || busy}
                        aria-label={`${w.name} 수정`}
                        onClick={() => setEditing(w)}
                      >
                        수정
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={!canEdit || busy}
                        aria-label={`${w.name} 삭제`}
                        onClick={() => void remove(w)}
                      >
                        삭제
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p>등록한 웹훅이 없어요.</p>
        )}
        <Button disabled={!canEdit || busy} onClick={() => setEditing(null)}>
          웹훅 추가
        </Button>
      </section>
      <section className="notify-rules">
        <h3>이벤트별 알림</h3>
        {rules.data.items.map((r) => (
          <RuleForm
            key={r.kind}
            stored={r}
            webhooks={items}
            canEdit={canEdit}
            refresh={refresh}
          />
        ))}
      </section>
      <SettingsForm
        stored={settings.data}
        canEdit={canEdit}
        refresh={refresh}
      />
      <section className="card notify-card">
        <h3>실패 상태</h3>
        <p>전체 실패 {failures.data.failed}건</p>
        <p>마지막 오류: {failureName(failures.data.last_error)}</p>
        <p>마지막 실패 시각: {time(failures.data.last_failed_at)}</p>
        {failures.data.by_webhook.map((f) => (
          <div key={f.webhook_id}>
            <h4>
              {items.find((w) => w.id === f.webhook_id)?.name ??
                "목록에 없는 웹훅"}
            </h4>
            <p>
              실패 {f.failed}건 · {failureName(f.last_error)} ·{" "}
              {time(f.last_failed_at)}
            </p>
          </div>
        ))}
      </section>
      {editing !== undefined && canEdit && (
        <WebhookForm
          item={editing}
          refresh={refresh}
          onClose={() => setEditing(undefined)}
        />
      )}
    </div>
  );
}
