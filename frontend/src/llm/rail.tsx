import { Fragment } from "react";
import type { LlmItem } from "../api/generated/LlmList";
import type { LlmStatus } from "../api/generated/LlmStatus";
import { LineIcon } from "../components/line-icon";
import { taskName, workerName } from "./labels";

type Worker = LlmStatus["workers"][number];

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
  const all = ordered(status);
  const hunt = all.filter((w) => w.stage === "l3");
  const norm = all.filter((w) => w.stage === "norm");
  const main = all.filter((w) => w.stage !== "l3" && w.stage !== "norm");
  const found = status.edges.some(
    (e) =>
      hunt.some((w) => w.name === e.from) && main.some((w) => w.name === e.to),
  );

  const card = (worker: Worker) => {
    const need = worker.slots.map((key) => ({ key, slot: slots.get(key) }));
    const state = !need.length
      ? "free"
      : need.every((n) => n.slot?.ready)
        ? "ready"
        : "waiting";
    return (
      <li data-worker={worker.name} data-state={state}>
        <strong>{workerName(worker.name)}</strong>
        {!need.length && <em>LLM 불필요</em>}
        {need.map(({ key, slot }) => (
          <div key={key}>
            <span>{taskName(key)}</span>
            <em data-ready={slot?.ready ?? false}>
              {slot?.ready
                ? "연결 완료"
                : slot?.llm_id
                  ? "키 확인 필요"
                  : "미연결"}
            </em>
            {slot?.llm_id && <small>{names.get(slot.llm_id)}</small>}
          </div>
        ))}
      </li>
    );
  };
  const row = (workers: Worker[], label: string) => (
    <ul className="llm-rail-row" aria-label={label}>
      {workers.map((worker, index) => {
        const edge = status.edges.find(
          (e) => e.from === workers[index - 1]?.name && e.to === worker.name,
        );
        return (
          <Fragment key={worker.name}>
            {edge && (
              <li className="llm-rail-edge" role="presentation">
                {edge.label}
                <LineIcon name="chevron-right" size={14} />
              </li>
            )}
            {card(worker)}
          </Fragment>
        );
      })}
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
        {row(main, "분석 파이프라인")}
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
          <div className="llm-rail">{row(norm, "정규화 보완")}</div>
        )}
      </div>
    </section>
  );
}
