import { Fragment, type ReactNode } from "react";
import type { LlmItem } from "../api/generated/LlmList";
import type { LlmStatus } from "../api/generated/LlmStatus";
import { LineIcon } from "../components/line-icon";
import { taskName, workerName } from "./labels";

type Worker = LlmStatus["workers"][number];
const stateNames = {
  ready: "연결 완료",
  key: "키 확인 필요",
  missing: "미연결",
};

// Edges between the drawn workers, reaching across the ones that are not drawn.
function bridged({ edges }: LlmStatus, shown: Set<string>) {
  const next = (from: string, seen: Set<string>): string[] =>
    edges
      .filter((e) => e.from === from && !seen.has(e.to))
      .flatMap((e) => {
        seen.add(e.to);
        return shown.has(e.to) ? [e.to] : next(e.to, seen);
      });
  return new Set(
    [...shown].flatMap((from) =>
      next(from, new Set()).map((to) => `${from}>${to}`),
    ),
  );
}

// Workers in the order the edges give: longest path from a start.
function ordered({ workers, edges }: LlmStatus) {
  const depth = new Map(workers.map((w) => [w.name, 0]));
  for (let pass = 0; pass < workers.length; pass++)
    for (const edge of edges)
      depth.set(
        edge.to,
        Math.max(depth.get(edge.to) ?? 0, (depth.get(edge.from) ?? 0) + 1),
      );
  return [...workers].sort((a, b) => depth.get(a.name)! - depth.get(b.name)!);
}

export function StageRail({
  status,
  items,
}: {
  status: LlmStatus;
  items: LlmItem[];
}) {
  const slots = new Map(status.slots.map((s) => [s.key, s]));
  const names = new Map(items.map((i) => [i.id, i.name]));
  // Only the workers that call an LLM are drawn.
  const all = ordered(status).filter((w) => w.slots.length > 0);
  const edges = bridged(status, new Set(all.map((w) => w.name)));
  const hunt = all.filter((w) => w.stage === "l3");
  const norm = all.filter((w) => w.stage === "norm");
  const main = all.filter((w) => w.stage !== "l3" && w.stage !== "norm");
  const found = hunt.some((from) =>
    main.some((to) => edges.has(`${from.name}>${to.name}`)),
  );

  const state = (key: string) => {
    const slot = slots.get(key);
    return slot?.ready ? "ready" : slot?.llm_id ? "key" : "missing";
  };
  const body = (key: string, title: string) => {
    const llm = slots.get(key)?.llm_id;
    const task = taskName(key);
    return (
      <>
        <strong>{title}</strong>
        {task !== title && <span>{task}</span>}
        <em>{stateNames[state(key)]}</em>
        {llm && <small>{names.get(llm)}</small>}
      </>
    );
  };
  const card = (worker: Worker) =>
    worker.slots.length > 1 ? (
      <li className="llm-group" data-worker={worker.name}>
        <div>
          <span>{workerName(worker.name)} 워커</span>
          <small>{worker.slots.length}개 작업 필요</small>
        </div>
        <ul>
          {worker.slots.map((key) => (
            <li key={key} className="llm-card" data-state={state(key)}>
              {body(key, taskName(key))}
            </li>
          ))}
        </ul>
      </li>
    ) : (
      <li
        className="llm-card"
        data-worker={worker.name}
        data-state={state(worker.slots[0])}
      >
        {body(worker.slots[0], workerName(worker.name))}
      </li>
    );
  const arrow = (edge?: string) => (
    <li className="llm-rail-edge" role="presentation" data-edge={edge}>
      <LineIcon name="arrow-right" size={14} />
    </li>
  );
  const end = (type: string, title: string) => (
    <li className="llm-io">
      <em>{type}</em>
      <strong>{title}</strong>
    </li>
  );
  const row = (workers: Worker[], label: string, ends?: ReactNode[]) => (
    <ul className="llm-rail-row" aria-label={label}>
      {ends && (
        <>
          {ends[0]}
          {arrow()}
        </>
      )}
      {workers.map((worker, index) => {
        const edge = `${workers[index - 1]?.name}>${worker.name}`;
        return (
          <Fragment key={worker.name}>
            {edges.has(edge) && arrow(edge)}
            {card(worker)}
          </Fragment>
        );
      })}
      {ends && (
        <>
          {arrow()}
          {ends[1]}
        </>
      )}
    </ul>
  );

  return (
    <section className="card">
      <div className="llm-rail-head">
        <span aria-hidden="true">AI</span>
        <div>
          <h3>AI Stage Rail</h3>
          <p>
            파이프 단계와 LLM 연결 상태예요. 워커가 실행 중인지는 보여 주지
            않아요.
          </p>
        </div>
      </div>
      <div className="llm-rail">
        <h4>분석 파이프라인</h4>
        {row(main, "분석 파이프라인", [
          end("INPUT", "Ticket 컨텍스트"),
          end("OUTPUT", "분석 결과"),
        ])}
      </div>
      <div className="llm-rail-split">
        <div className="llm-rail">
          <h4>헌팅 파이프라인</h4>
          <div className="llm-rail-hunt">
            {row(hunt, "헌팅 파이프라인")}
            {found && <p>위협 발견 → L2 분석</p>}
          </div>
        </div>
        {norm.length > 0 && (
          <div className="llm-rail">
            <h4>룰 기반 정규화 실패 시 LLM 기반 정규화</h4>
            {row(norm, "정규화 보완")}
          </div>
        )}
      </div>
    </section>
  );
}
