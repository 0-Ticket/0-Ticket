import type { LlmStatus } from "../api/generated/LlmStatus";
import type { LlmItem } from "../api/generated/LlmList";
import { taskName, workerName } from "./labels";

const W = 132;
const H = 112;
const GAP_X = 28;
const GAP_Y = 20;

// Column = longest path from a start, then a side chain slides right up to where it joins; row = order of appearance within the column.
function place({ workers, edges }: LlmStatus) {
  const column = new Map(workers.map((w) => [w.name, 0]));
  for (let pass = 0; pass < workers.length; pass++)
    for (const edge of edges)
      column.set(
        edge.to,
        Math.max(column.get(edge.to) ?? 0, (column.get(edge.from) ?? 0) + 1),
      );
  for (let pass = 0; pass < workers.length; pass++)
    for (const { name } of workers) {
      const next = edges
        .filter((e) => e.from === name)
        .map((e) => column.get(e.to) ?? 0);
      if (next.length) column.set(name, Math.min(...next) - 1);
    }
  const used = new Map<number, number>();
  return new Map(
    workers.map((w) => {
      const x = column.get(w.name) ?? 0;
      const y = used.get(x) ?? 0;
      used.set(x, y + 1);
      return [w.name, { x: x * (W + GAP_X), y: y * (H + GAP_Y) }];
    }),
  );
}

export function PipelineFlow({
  status,
  items,
}: {
  status: LlmStatus;
  items: LlmItem[];
}) {
  const at = place(status);
  const spots = [...at.values()];
  const width = Math.max(0, ...spots.map((p) => p.x)) + W;
  const height = Math.max(0, ...spots.map((p) => p.y)) + H;
  const slots = new Map(status.slots.map((s) => [s.key, s]));
  const names = new Map(items.map((i) => [i.id, i.name]));
  return (
    <div className="llm-flow-scroll">
      <div className="llm-flow" style={{ width, height }}>
        <svg width={width} height={height} aria-hidden="true">
          <defs>
            <marker
              id="llm-arrow"
              viewBox="0 0 8 8"
              refX="7"
              refY="4"
              markerWidth="8"
              markerHeight="8"
              orient="auto"
            >
              <path d="M0 0 8 4 0 8Z" />
            </marker>
          </defs>
          {status.edges.map((edge) => {
            const from = at.get(edge.from);
            const to = at.get(edge.to);
            if (!from || !to) return null;
            const x1 = from.x + W;
            const y1 = from.y + H / 2;
            const y2 = to.y + H / 2;
            return (
              <g key={`${edge.from}-${edge.to}`}>
                <path
                  d={`M${x1} ${y1} C${x1 + GAP_X} ${y1} ${to.x - GAP_X} ${y2} ${to.x} ${y2}`}
                  markerEnd="url(#llm-arrow)"
                />
                {edge.label && (
                  <text x={(x1 + to.x) / 2} y={Math.min(y1, y2) - 62}>
                    {edge.label}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
        <ul aria-label="파이프 워커">
          {status.workers.map((worker) => {
            const need = worker.slots.map((key) => slots.get(key));
            const waiting = need.some((s) => !s?.ready);
            const llms = [
              ...new Set(need.map((s) => names.get(s?.llm_id ?? ""))),
            ].filter(Boolean);
            const state = !need.length
              ? "LLM 불필요"
              : !waiting
                ? llms.join(", ")
                : need.some((s) => s?.llm_id && !s.ready)
                  ? "키 확인 필요로 대기"
                  : "미연결로 대기";
            const spot = at.get(worker.name)!;
            return (
              <li
                key={worker.name}
                data-state={waiting ? "waiting" : "ready"}
                style={{ left: spot.x, top: spot.y, width: W, height: H }}
              >
                <strong>{workerName(worker.name)}</strong>
                <span>
                  {worker.slots.map(taskName).join(", ") || "LLM 안 씀"}
                </span>
                <em>{state}</em>
              </li>
            );
          })}
        </ul>
      </div>
      <ul className="llm-edges">
        {status.edges.map((edge) => (
          <li key={`${edge.from}-${edge.to}`}>
            {`${workerName(edge.from)} → ${workerName(edge.to)}${edge.label ? ` (${edge.label})` : ""}`}
          </li>
        ))}
      </ul>
    </div>
  );
}
