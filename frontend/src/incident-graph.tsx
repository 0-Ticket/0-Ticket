import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { PointerEvent } from "react";
import type { IncidentDetail } from "./api/generated/IncidentDetail";
import { LineIcon, type LineIconName } from "./components/line-icon";
import { sideText } from "./incident/model";
import { criticalityLabel } from "./criticality";
import {
  R,
  curve,
  fit,
  layout,
  tiers,
  type Point,
} from "./incident/graph-layout";
import type { GraphMemory } from "./incident/graph-memory";
import {
  ENTITY_CAP,
  buildGraph,
  counts,
  facts,
  arrowLinks,
  directNeighbours,
  matches,
  typeName,
  type GNode,
  type GraphView,
} from "./incident/graph-model";

// Half a node's label width; the circle sits in its middle. The incident's title is wider, as in the design.
const half = (n: GNode) => (n.kind === "incident" ? 150 : 80);
// "화면에 맞추기" keeps the nodes under the guide line and above the zoom buttons and legend.
const BAND = { top: 60, bottom: 140 };
// Above this many lines they are drawn quiet and only the hovered or chosen node's own lines are strong (#427).
const DENSE_LINES = 40;
// The "Incident 소속" labels pile up above this many tickets.
const LABELLED_TICKETS = 7;
const VIEW_W = 1172; // the design's canvas, used until the real one is measured
const VIEW_H = 680;
const MIN_K = 0.2;
const MAX_K = 3;
const LINKS_SHOWN = 8;
// The lines between entities of one alert can be too dense to read. Set to false to draw only the src → dst arrows
// and show the other lines when a node is chosen (plan 380, "선 밀집").
const PLAIN_LINES_BY_DEFAULT = true;

// One colour and one icon a kind (D-096). Keyed by a Map since entity types come from the response (D-079).
const LOOK = new Map<string, { color: string; icon: LineIconName }>([
  ["incident", { color: "#6C4CD6", icon: "shield" }],
  ["ticket", { color: "#EB6834", icon: "ticket" }],
  ["alert", { color: "#D9A21B", icon: "triangle-alert" }],
  ["ip", { color: "#2A78D6", icon: "network" }],
  ["host", { color: "#1BAF7A", icon: "server" }],
  ["url", { color: "#52514E", icon: "link" }],
  ["domain", { color: "#0E9AA7", icon: "globe" }],
  ["user", { color: "#C2417A", icon: "user" }],
  ["file_hash", { color: "#7A6A55", icon: "file" }],
  ["process", { color: "#3D4F7C", icon: "cpu" }],
]);
const OTHER = { color: "#85847F", icon: "circle-alert" as LineIconName };
const KIND: Record<GNode["kind"], string> = {
  incident: "Incident",
  ticket: "Ticket",
  alert: "Alert",
  entity: "Entity",
};
const lookKey = (n: GNode) => (n.kind === "entity" ? n.type! : n.kind);
const lookOf = (n: GNode) => LOOK.get(lookKey(n)) ?? OTHER;
const legendName = (key: string) =>
  key in KIND ? KIND[key as GNode["kind"]] : typeName(key);
const nodeText = (n: GNode) =>
  n.kind === "entity" ? `${n.type}: ${n.value}` : `${KIND[n.kind]} ${n.label}`;

type Vt = { x: number; y: number; k: number };
type Drag = {
  kind: "pan" | "node";
  x: number;
  y: number;
  key: string;
  from: Point;
  vt: Vt;
  moved: boolean;
};

function Glyph({ node, small }: { node: GNode; small?: boolean }) {
  const look = lookOf(node);
  return (
    <i
      className={[
        "glyph",
        node.kind === "incident" ? "diamond" : "",
        small ? "small" : "",
      ]
        .filter(Boolean)
        .join(" ")}
      style={{ background: look.color }}
      aria-hidden="true"
    >
      <LineIcon name={look.icon} size={small ? 12 : 20} />
    </i>
  );
}

export function IncidentGraph({
  detail,
  view,
  onView,
  memory,
  onMemory,
  start,
}: {
  detail: IncidentDetail;
  view: GraphView;
  onView: (view: GraphView) => void;
  memory: GraphMemory;
  onMemory: (memory: GraphMemory) => void;
  // JSON [type, value] of an entity to open chosen (the entity table's "그래프에서 보기"); read once when the graph opens.
  start?: string;
}) {
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [types, setTypes] = useState<Set<string>>(new Set());
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(() => {
    try {
      const [type, value] = JSON.parse(start ?? "null") as unknown[];
      return typeof type === "string" && typeof value === "string"
        ? JSON.stringify(["entity", type, value])
        : null;
    } catch {
      return null;
    }
  });
  const [hovered, setHovered] = useState<string | null>(null);
  const [vt, setVt] = useState<Vt | null>(null);
  // The view arrives from the address a render after its button is pressed, so the fit is kept per view: a fit taken
  // while the old view was still drawn is dropped when the new one comes.
  const [fitted, setFitted] = useState(view);
  if (fitted !== view) {
    setFitted(view);
    setVt(null);
  }
  const [size, setSize] = useState({ w: VIEW_W, h: VIEW_H });
  const section = useRef<HTMLElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag | null>(null);
  const suppressClick = useRef(false);
  const zoomRef = useRef<(factor: number, px: number, py: number) => void>(
    () => {},
  );

  const graph = useMemo(
    () =>
      buildGraph(detail, view, {
        expanded,
        types,
        query,
        include: selected ?? undefined,
      }),
    [detail, view, expanded, types, query, selected],
  );
  const totals = useMemo(() => counts(detail), [detail]);
  const chosen = graph.nodes.find((n) => n.key === selected) ?? null;
  const shown = graph;
  const pinned = memory[view];
  const placed = useMemo(
    () =>
      view === "ticket"
        ? tiers(shown.nodes, pinned)
        : layout(shown.nodes, shown.edges, pinned),
    [view, shown, pinned],
  );
  const current: Vt = vt ?? fit([...placed.values()], size.w, size.h, BAND);
  // The graph is drawn once and then only grows (D-083, since the page reads the incident again on a timer): the first
  // picture's node places and view are kept, so nodes that arrive later do not push the others around.
  // "화면에 맞추기" empties `vt`, and this puts the fit for what is shown now back.
  if (!vt && placed.size) setVt(current);
  useEffect(() => remember());

  // The canvas size "화면에 맞추기" fits to. jsdom has no layout, so tests keep the design's size.
  useLayoutEffect(() => {
    const el = viewport.current;
    if (!el) return;
    const read = () => {
      if (!el.clientWidth || !el.clientHeight) return false;
      setSize({ w: el.clientWidth, h: el.clientHeight });
      return true;
    };
    // the first picture was fitted to the design's size; fit it again to the real one
    if (read()) setVt(null);
    if (typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(() => read());
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  // Before anything changes what is shown, the places the nodes have now are remembered, so they do not move.
  function remember(extra?: [string, Point]) {
    const next = new Map(pinned);
    let changed = false;
    for (const [key, at] of placed)
      if (!next.has(key)) {
        next.set(key, at);
        changed = true;
      }
    if (extra) {
      next.set(...extra);
      changed = true;
    }
    if (!changed) return;
    const dragged = extra
      ? {
          ...memory.dragged,
          [view]: new Set(memory.dragged[view]).add(extra[0]),
        }
      : memory.dragged;
    onMemory({ ...memory, [view]: next, dragged });
  }
  const change = (apply: () => void) => {
    remember();
    apply();
  };
  const toggle = (set: Set<string>, value: string) => {
    const next = new Set(set);
    if (!next.delete(value)) next.add(value);
    return next;
  };

  function zoom(factor: number, px = 0, py = 0) {
    const k = Math.min(MAX_K, Math.max(MIN_K, current.k * factor));
    const r = k / current.k;
    setVt({ k, x: px - (px - current.x) * r, y: py - (py - current.y) * r });
  }
  useEffect(() => {
    zoomRef.current = zoom;
  });
  useEffect(() => {
    const el = viewport.current;
    if (!el) return;
    // Only Ctrl/⌘ + wheel zooms, so a plain wheel keeps scrolling the page. React's onWheel is passive, hence the native listener.
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      const box = el.getBoundingClientRect();
      zoomRef.current(
        e.deltaY < 0 ? 1.15 : 1 / 1.15,
        e.clientX - box.left - box.width / 2,
        e.clientY - box.top - box.height / 2,
      );
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  function onPointerDown(e: PointerEvent<HTMLDivElement>) {
    const target = e.target as HTMLElement;
    if (
      e.button !== 0 ||
      target.closest("button, input, .incident-graph-overlay")
    )
      return;
    suppressClick.current = false;
    const el = target.closest<HTMLElement>("[data-node]");
    const key = el?.dataset.node ?? "";
    remember();
    drag.current = {
      kind: el ? "node" : "pan",
      x: e.clientX,
      y: e.clientY,
      key,
      from: placed.get(key) ?? { x: 0, y: 0 },
      vt: current,
      moved: false,
    };
    setVt(current);
    // Capture on the node itself, or the click that follows a press without moving would land on the viewport.
    (el ?? e.currentTarget).setPointerCapture?.(e.pointerId);
  }
  function onPointerMove(e: PointerEvent<HTMLDivElement>) {
    const d = drag.current;
    if (!d) return;
    const dx = e.clientX - d.x;
    const dy = e.clientY - d.y;
    if (!d.moved && Math.hypot(dx, dy) < 3) return;
    d.moved = true;
    suppressClick.current = true;
    if (d.kind === "pan") setVt({ ...d.vt, x: d.vt.x + dx, y: d.vt.y + dy });
    else
      remember([
        d.key,
        { x: d.from.x + dx / d.vt.k, y: d.from.y + dy / d.vt.k },
      ]);
  }
  // Back to the first picture: the view's remembered places are dropped and the view is fitted again.
  function reset() {
    onMemory({
      ...memory,
      [view]: new Map(),
      dragged: { ...memory.dragged, [view]: new Set() },
    });
    setVt(null);
  }
  // Unfolding or folding a ticket puts the ticket view back in tier order, so its alerts sit between the tickets and
  // the entities; only the nodes the person dragged keep their place (#427, plan change).
  function unfold(ticketId: string) {
    const kept = [...pinned].filter(([key]) => memory.dragged[view].has(key));
    onMemory({ ...memory, [view]: new Map(kept) });
    setExpanded(toggle(expanded, ticketId));
  }
  const canFullscreen =
    typeof document !== "undefined" && document.fullscreenEnabled === true;
  function fullscreen() {
    if (document.fullscreenElement)
      void document.exitFullscreen().catch(() => undefined);
    else void section.current?.requestFullscreen().catch(() => undefined);
  }

  const lit = (n: GNode) => !query.trim() || matches(n, query);
  const litKeys = new Set(shown.nodes.filter(lit).map((n) => n.key));
  const entityView = view === "entity";
  const arrowsOnly = entityView && !chosen && !PLAIN_LINES_BY_DEFAULT;
  const lines = shown.edges.filter((e) => !arrowsOnly || e.arrow);
  const dense = lines.length > DENSE_LINES;
  const labelled =
    shown.nodes.filter((n) => n.kind === "ticket").length <= LABELLED_TICKETS;
  // What the pointer is on wins over the choice; everything outside it stays on screen and is only faded.
  const focus = hovered ?? chosen?.key ?? null;
  const near = focus ? directNeighbours(shown, focus) : null;
  const incidentKey = JSON.stringify(["incident", detail.incident.id]);
  const legend = [...LOOK.keys()].filter((k) =>
    shown.nodes.some((n) => lookKey(n) === k),
  );
  const ticket =
    chosen?.kind === "ticket"
      ? detail.tickets.find((t) => t.id === chosen.id)
      : undefined;
  const importance =
    chosen?.kind === "entity"
      ? detail.entity_criticality.find(
          (c) => c.type === chosen.type && c.value === chosen.value,
        )?.criticality
      : null;
  const links =
    chosen?.kind === "entity" ? arrowLinks(detail, chosen.key) : null;
  const roleChips = chosen?.roles ?? [];
  const select = (key: string | null) => change(() => setSelected(key));

  return (
    <section className="incident-graph" ref={section}>
      <div className="incident-graph-toolbar">
        {!entityView && (
          <div className="incident-graph-counts" role="group" aria-label="개수">
            <span>Ticket {totals.tickets}</span>
            <span>Alert {totals.alerts}</span>
          </div>
        )}
        <div
          className="incident-graph-chips"
          role="group"
          aria-label="종류 필터"
        >
          {graph.types.map((t) => (
            <button
              key={t}
              type="button"
              aria-pressed={types.has(t)}
              onClick={() => change(() => setTypes(toggle(types, t)))}
              // the strip scrolls sideways; a chip reached with Tab is brought fully into view
              onFocus={(e) =>
                e.currentTarget.scrollIntoView({
                  block: "nearest",
                  inline: "nearest",
                })
              }
            >
              {t} <span>{totals.types.get(t) ?? 0}</span>
            </button>
          ))}
        </div>
        <label className="incident-graph-search">
          <LineIcon name="search" size={14} />
          <input
            type="text"
            aria-label="노드 검색"
            placeholder="노드 검색"
            value={query}
            onChange={(e) => change(() => setQuery(e.target.value))}
          />
        </label>
        <div
          className="incident-graph-modes"
          role="group"
          aria-label="그래프 보기"
        >
          {(["ticket", "entity"] as const).map((v) => (
            <button
              key={v}
              type="button"
              aria-pressed={view === v}
              onClick={() => {
                if (view === v) return;
                remember();
                setSelected(null);
                setTypes(new Set());
                setVt(null);
                onView(v);
              }}
            >
              {v === "ticket" ? "Ticket 보기" : "Entity 보기"}
            </button>
          ))}
        </div>
        <button type="button" className="incident-graph-tool" onClick={reset}>
          <LineIcon name="rotate-ccw" size={14} />
          초기화
        </button>
        {canFullscreen && (
          <button
            type="button"
            className="incident-graph-tool"
            aria-label="전체화면"
            onClick={fullscreen}
          >
            <LineIcon name="maximize" size={14} />
          </button>
        )}
      </div>
      <div
        ref={viewport}
        className="incident-graph-viewport"
        role="region"
        aria-label="Incident 관계도"
        tabIndex={0}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={() => (drag.current = null)}
        onPointerCancel={() => (drag.current = null)}
        onKeyDown={(e) => {
          if (e.key === "Escape" && chosen) select(null);
        }}
      >
        <div
          className="incident-graph-world"
          style={{
            transform: `translate(${current.x}px, ${current.y}px) scale(${current.k})`,
          }}
        >
          <svg
            className={`incident-graph-lines${dense ? " dense" : ""}`}
            aria-hidden="true"
          >
            <defs>
              <marker
                id="incident-graph-arrowhead"
                viewBox="0 0 10 10"
                refX="9"
                refY="5"
                markerWidth="7"
                markerHeight="7"
                orient="auto"
              >
                <path d="M0 0 L10 5 L0 10 z" />
              </marker>
            </defs>
            {lines.map((e) => {
              const { d, mid } = curve(
                placed.get(e.from)!,
                placed.get(e.to)!,
                e.arrow,
              );
              const dim = !litKeys.has(e.from) || !litKeys.has(e.to);
              const touches = e.from === focus || e.to === focus;
              const fade = focus !== null && !touches;
              const cls =
                [dim ? "dim" : "", fade ? "faded" : "", touches ? "near" : ""]
                  .join(" ")
                  .trim() || undefined;
              return (
                <g key={e.key}>
                  <path
                    data-arrow={e.arrow}
                    data-direction-confirmed={e.directionConfirmed}
                    className={cls}
                    d={d}
                    markerEnd={
                      e.arrow ? "url(#incident-graph-arrowhead)" : undefined
                    }
                  />
                  {labelled && e.from === incidentKey && (
                    <text
                      className={["relation", cls].filter(Boolean).join(" ")}
                      x={mid.x}
                      y={mid.y}
                      textAnchor="middle"
                    >
                      Incident 소속
                    </text>
                  )}
                </g>
              );
            })}
          </svg>
          {shown.nodes.map((n) => {
            const at = placed.get(n.key)!;
            const alerts =
              n.kind === "ticket"
                ? (detail.tickets.find((t) => t.id === n.id)?.alert_ids
                    .length ?? 0)
                : 0;
            const open = expanded.has(n.id);
            return (
              <div
                key={n.key}
                data-node={n.key}
                data-side={n.side ?? undefined}
                className={[
                  "incident-graph-node",
                  n.kind,
                  n.key === chosen?.key ? "selected" : "",
                  lit(n) ? "" : "dim",
                  near && !near.has(n.key) ? "faded" : "",
                ]
                  .filter(Boolean)
                  .join(" ")}
                style={{ left: at.x - half(n), top: at.y - R }}
                role="group"
                tabIndex={0}
                aria-label={nodeText(n)}
                aria-current={n.key === chosen?.key ? "true" : undefined}
                onMouseEnter={() => setHovered(n.key)}
                onMouseLeave={() => setHovered(null)}
                onClick={() => {
                  if (suppressClick.current) suppressClick.current = false;
                  else select(n.key);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    select(n.key);
                  }
                }}
              >
                <Glyph node={n} />
                <strong title={n.label}>{n.label}</strong>
                <span title={n.kind === "incident" ? n.id : n.sub}>
                  {n.sub}
                </span>
                {n.side && (
                  <span className="attacker-side">{sideText(n.side)}</span>
                )}
                {alerts > 0 && (
                  <button
                    type="button"
                    aria-expanded={open}
                    aria-label={`Alert ${open ? "접기" : "펼치기"}: ${n.label}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      unfold(n.id);
                    }}
                  >
                    {open ? "−" : "+"}
                    {alerts}
                  </button>
                )}
              </div>
            );
          })}
        </div>
        <div className="incident-graph-status incident-graph-overlay">
          <p>
            노드를 끌어 옮기고 배경을 끌어 이동합니다 · Ctrl(⌘)+휠로 확대 ·
            Tab으로 고르고 Enter로 선택, Esc로 해제
          </p>
          {entityView && graph.hidden > 0 && (
            <p>
              연결 수 상위 {ENTITY_CAP}개만 표시합니다 (전체 {graph.total}개 중{" "}
              {graph.nodes.length}개). 나머지는 종류 필터와 검색으로 꺼낼 수
              있습니다.
            </p>
          )}
        </div>
        <div className="incident-graph-controls incident-graph-overlay">
          <div
            className="incident-graph-zoom"
            role="group"
            aria-label="확대·이동"
          >
            <button type="button" aria-label="확대" onClick={() => zoom(1.25)}>
              <LineIcon name="plus" size={15} />
            </button>
            <button
              type="button"
              aria-label="축소"
              onClick={() => zoom(1 / 1.25)}
            >
              <LineIcon name="minus" size={15} />
            </button>
            <button
              type="button"
              aria-label="화면에 맞추기"
              onClick={() => setVt(null)}
            >
              <LineIcon name="scan" size={15} />
            </button>
          </div>
          <ul className="incident-graph-legend" aria-label="범례">
            {legend.map((k) => (
              <li key={k}>
                <i
                  className={k === "incident" ? "swatch diamond" : "swatch"}
                  style={{ background: LOOK.get(k)!.color }}
                />
                <span>{legendName(k)}</span>
              </li>
            ))}
            <li className="line">
              {entityView
                ? "같은 Alert에 함께 나온 엔티티끼리 이어집니다"
                : "회색 선은 Incident 소속과 Ticket(펼치면 Alert)에 붙은 엔티티입니다"}
            </li>
            <li className="arrow">
              화살표는 연결 시작→받은 쪽입니다. 시작한 쪽이 곧 공격자는 아니며,
              나간 연결에서는 공격자 측이 화살표 머리일 수 있습니다. IP 외
              연결은 Alert의 역할 방향입니다.
            </li>
            <li className="direction-unconfirmed">
              방향 확인 안 됨: 소스에서 연결 방향을 확인하지 못한 Alert
            </li>
            <li>공격자 측 · 공격자 측·근거 약함 (서버 분류 기준)</li>
            {arrowsOnly && <li>나머지 연결은 노드를 선택하면 보입니다</li>}
          </ul>
        </div>
        {chosen && (
          <aside
            className="incident-graph-inspector incident-graph-overlay"
            aria-label="선택된 노드"
          >
            <div className="head">
              <span className="eyebrow">
                {`선택된 노드 · ${KIND[chosen.kind].toUpperCase()}${
                  chosen.kind === "entity"
                    ? ` · ${typeName(chosen.type!).toUpperCase()}`
                    : ""
                }`}
              </span>
              <button
                type="button"
                aria-label="선택 해제"
                onClick={() => select(null)}
              >
                <LineIcon name="x" size={15} />
              </button>
            </div>
            <h4>{chosen.label}</h4>
            {(roleChips.length > 0 || ticket?.decision) && (
              <div className="chips">
                {roleChips.map((r) => (
                  <span key={r} className="role">
                    {r}
                  </span>
                ))}
                {ticket?.decision ? (
                  <span className="badge decision">{ticket.decision}</span>
                ) : null}
              </div>
            )}
            <dl>
              {facts(detail, chosen).map(([name, value]) => (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
              {importance != null ? (
                <div>
                  <dt>자산 중요도</dt>
                  <dd>{criticalityLabel(importance)}</dd>
                </div>
              ) : null}
            </dl>
            {links && (links.from.length > 0 || links.to.length > 0) && (
              <>
                <h5>이 노드의 연결</h5>
                <ul
                  aria-label="이 노드의 연결"
                  className="incident-graph-links"
                >
                  {[
                    ...links.from
                      .slice(0, LINKS_SHOWN)
                      .map((n) => ["from", n, `${n.sub} → 이 노드`] as const),
                    ...links.to
                      .slice(0, LINKS_SHOWN)
                      .map((n) => ["to", n, `이 노드 → ${n.sub}`] as const),
                  ].map(([way, n, meta]) => (
                    <li key={way + n.key}>
                      <Glyph node={n} small />
                      <span>
                        <strong>{n.value}</strong>
                        <small>{meta}</small>
                      </span>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </aside>
        )}
      </div>
    </section>
  );
}
