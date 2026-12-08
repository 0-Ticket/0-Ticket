import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, get, send } from "../api/client";
import type { LlmItem, LlmList } from "../api/generated/LlmList";
import type { LlmStatus } from "../api/generated/LlmStatus";
import { Banner } from "../components/banner";
import { Button } from "../components/ui/button";
import { ErrorState } from "../error-state";
import { LlmForm } from "./form";
import { taskName, workerName } from "./labels";
import { StageRail } from "./rail";

// Not refreshed on a timer: only an admin changes these, and saving or deleting reads them again.
function useLlm<T>(name: string) {
  return useQuery({
    queryKey: ["llm", name],
    queryFn: ({ signal }) => get<T>(`llm/${name}`, signal),
    refetchOnReconnect: false,
  });
}

export function LlmPage() {
  const client = useQueryClient();
  const status = useLlm<LlmStatus>("status");
  const list = useLlm<LlmList>("connections");
  // undefined = closed, null = new
  const [editing, setEditing] = useState<LlmItem | null | undefined>(undefined);
  const [notice, setNotice] = useState<{ title: string; body: string } | null>(
    null,
  );
  const error = status.error ?? list.error;
  if (error)
    return error instanceof ApiError &&
      error.code === "llm_master_key_missing" ? (
      <Banner tone="error" title="LLM 설정을 쓸 수 없어요">
        서버에 마스터 키(LLM_MASTER_KEY)가 없거나 형식이 틀려요. 서버 설정을
        확인해 주세요.
      </Banner>
    ) : (
      <ErrorState
        error={error}
        needs="admin"
        retry={() => void client.invalidateQueries({ queryKey: ["llm"] })}
      />
    );
  if (!status.data || !list.data) return <p role="status">불러오는 중…</p>;
  const { slots, workers } = status.data;
  const items = list.data.items;
  const empty = new Set(slots.filter((s) => !s.ready).map((s) => s.key));
  const waiting = workers.filter((w) => w.slots.some((k) => empty.has(k)));
  const unset = slots.filter((s) => !s.ready && !s.llm_id).length;
  const counts = [
    unset && `미설정 ${unset}개`,
    empty.size - unset && `키 확인 필요 ${empty.size - unset}개`,
  ];

  async function remove(item: LlmItem) {
    setNotice(null);
    if (item.slots.length) {
      setNotice({
        title: "연결된 작업이 있어 삭제할 수 없어요",
        body: `먼저 수정에서 연결을 해제해 주세요: ${item.slots.map(taskName).join(", ")}`,
      });
      return;
    }
    if (!window.confirm(`${item.name}을(를) 삭제할까요? 저장한 키도 지워져요.`))
      return;
    try {
      await send("DELETE", `llm/connections/${encodeURIComponent(item.id)}`);
    } catch {
      setNotice({
        title: "삭제하지 못했어요",
        body: "목록을 다시 불러왔어요. 연결된 작업이 있는지 확인해 주세요.",
      });
    } finally {
      void client.invalidateQueries({ queryKey: ["llm"] });
    }
  }

  return (
    <div className="llm-page">
      {empty.size > 0 && (
        <Banner
          tone="warn"
          title={`LLM 대기 작업 ${empty.size}개: ${counts.filter(Boolean).join(", ")}`}
        >
          대기 중인 워커: {waiting.map((w) => workerName(w.name)).join(", ")}
        </Banner>
      )}
      <StageRail status={status.data} items={items} />
      <section className="card llm-list">
        <h3>등록한 LLM</h3>
        {notice && (
          <Banner tone="error" title={notice.title}>
            {notice.body}
          </Banner>
        )}
        {items.length ? (
          <div className="llm-table">
            <table>
              <thead>
                <tr>
                  <th>이름</th>
                  <th>모델 ID</th>
                  <th>base URL</th>
                  <th>키</th>
                  <th>연결된 작업</th>
                  <th aria-label="동작" />
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id}>
                    <td>{item.name}</td>
                    <td>{item.model}</td>
                    <td>{item.base_url}</td>
                    <td>{item.key_hint ? `••••${item.key_hint}` : "—"}</td>
                    <td title={item.slots.map(taskName).join(", ")}>
                      {item.slots.length ? taskName(item.slots[0]) : "—"}
                      {item.slots.length > 1 &&
                        ` 외 ${item.slots.length - 1}개`}
                    </td>
                    <td>
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-label={`${item.name} 수정`}
                        onClick={() => setEditing(item)}
                      >
                        수정
                      </Button>
                      <span aria-hidden="true">·</span>
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-label={`${item.name} 삭제`}
                        onClick={() => void remove(item)}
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
          <p>등록한 LLM이 없어요.</p>
        )}
        <Button onClick={() => setEditing(null)}>LLM 등록</Button>
      </section>
      {editing !== undefined && (
        <LlmForm
          item={editing}
          status={status.data}
          items={items}
          onClose={() => setEditing(undefined)}
        />
      )}
    </div>
  );
}
