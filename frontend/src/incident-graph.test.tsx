import { useState } from "react";
import { expect, test, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import seed from "../../tests/fixtures/api/ui_seed.json";
import sample from "../../tests/fixtures/frontend/incident_graph.json";
import direction from "../../tests/fixtures/frontend/incident_attacker_side.json";
import type { IncidentDetail } from "./api/generated/IncidentDetail";
import { IncidentGraph } from "./incident-graph";
import { ClassificationBasis } from "./incident/basis";
import { useGraphMemory, type GraphMemory } from "./incident/graph-memory";
import { graphDetail, rolesDetail } from "./incident/graph-sample";
import type { GraphView } from "./incident/graph-model";

function Harness({
  detail = graphDetail(),
  initial = "ticket",
  start,
}: {
  detail?: IncidentDetail;
  initial?: GraphView;
  start?: string;
}) {
  const [view, setView] = useState<GraphView>(initial);
  const [memory, setMemory] = useGraphMemory(detail.incident.id);
  const [shown, setShown] = useState(true);
  return (
    <>
      <button type="button" onClick={() => setShown((s) => !s)}>
        탭 전환
      </button>
      {shown && (
        <IncidentGraph
          detail={detail}
          view={view}
          onView={setView}
          memory={memory}
          onMemory={setMemory}
          start={start}
        />
      )}
    </>
  );
}

const nodes = (c: HTMLElement, kind: string) =>
  c.querySelectorAll(`.incident-graph-node.${kind}`);
const node = (name: string) => screen.getByRole("group", { name });
const inspector = () =>
  screen.getByRole("complementary", { name: "선택된 노드" });
const scale = (c: HTMLElement) =>
  Number(
    /scale\(([\d.]+)\)/.exec(
      c.querySelector<HTMLElement>(".incident-graph-world")!.style.transform,
    )![1],
  );

test("opens in the ticket view and switches to the entity view", () => {
  const { container } = render(<Harness />);
  const diagram = screen.getByRole("region", { name: "Incident 관계도" });
  expect(diagram).toHaveAttribute("tabindex", "0");
  const ticket = screen.getByRole("button", { name: "Ticket 보기" });
  const entity = screen.getByRole("button", { name: "Entity 보기" });
  expect(ticket).toHaveAttribute("aria-pressed", "true");
  expect(entity).toBeEnabled();
  expect(nodes(container, "ticket")).toHaveLength(14);
  fireEvent.click(entity);
  expect(entity).toHaveAttribute("aria-pressed", "true");
  expect(nodes(container, "ticket")).toHaveLength(0);
  expect(nodes(container, "entity")).toHaveLength(60);
});

test("alerts are folded into their ticket until it is unfolded", () => {
  const { container } = render(<Harness />);
  expect(nodes(container, "alert")).toHaveLength(0);
  fireEvent.click(
    screen.getByRole("button", { name: "Alert 펼치기: 샘플 Ticket 묶음" }),
  );
  expect(nodes(container, "alert")).toHaveLength(2);
  fireEvent.click(
    screen.getByRole("button", { name: "Alert 접기: 샘플 Ticket 묶음" }),
  );
  expect(nodes(container, "alert")).toHaveLength(0);
  // a ticket with no alert has nothing to unfold
  expect(
    screen.queryByRole("button", { name: /Alert 펼치기: 가설/ }),
  ).toBeNull();
});

test("the entity view says it is cut to 60 and explains the arrows", () => {
  render(<Harness initial="entity" />);
  expect(
    screen.getByText(/연결 수 상위 60개만 표시합니다 \(전체 104개 중 60개\)/),
  ).toBeInTheDocument();
  expect(
    screen.getByText(
      "화살표는 연결 시작→받은 쪽입니다. 시작한 쪽이 곧 공격자는 아니며, 나간 연결에서는 공격자 측이 화살표 머리일 수 있습니다. IP 외 연결은 Alert의 역할 방향입니다.",
    ),
  ).toBeInTheDocument();
  expect(screen.queryByText(/위험 경로|공격 경로/)).toBeNull();
});

test("lines are curves, only src to dst lines have an arrowhead, and the entity view has no line labels", () => {
  const { container } = render(<Harness initial="entity" />);
  const arrows = container.querySelectorAll("path[data-arrow='true']");
  const plain = container.querySelectorAll("path[data-arrow='false']");
  for (const line of [...arrows, ...plain])
    expect(line.getAttribute("d")).toMatch(/^M\S+ \S+ Q/);
  expect(arrows.length).toBeGreaterThan(0);
  expect(plain.length).toBeGreaterThan(0);
  for (const line of arrows) expect(line).toHaveAttribute("marker-end");
  for (const line of plain) expect(line).not.toHaveAttribute("marker-end");
  expect(container.querySelectorAll(".incident-graph-lines text")).toHaveLength(
    0,
  );
  expect(container.querySelector(".incident-graph-lines")).toHaveAttribute(
    "aria-hidden",
    "true",
  );
});

test("the type filter shows that type only and can be switched off again", () => {
  const { container } = render(<Harness initial="entity" />);
  const chips = screen.getByRole("group", { name: "종류 필터" });
  const ip = within(chips).getByRole("button", { name: "ip 18" });
  fireEvent.click(ip);
  expect(ip).toHaveAttribute("aria-pressed", "true");
  expect(nodes(container, "entity")).toHaveLength(18);
  fireEvent.click(ip);
  expect(nodes(container, "entity")).toHaveLength(60);
});

test("a search brings in a match below the cut and dims what does not match", () => {
  const { container } = render(<Harness initial="entity" />);
  expect(
    screen.queryByRole("group", { name: "process: proc-14.exe" }),
  ).toBeNull();
  fireEvent.change(screen.getByRole("textbox", { name: "노드 검색" }), {
    target: { value: "proc-14" },
  });
  const hit = node("process: proc-14.exe");
  expect(hit).not.toHaveClass("dim");
  expect(container.querySelectorAll(".incident-graph-node.dim").length).toBe(
    60,
  );
});

const faded = (c: HTMLElement) =>
  c.querySelectorAll(".incident-graph-node.faded");
const fadedLines = (c: HTMLElement) =>
  c.querySelectorAll(".incident-graph-lines path.faded");

test("choosing a node fades everything but its direct neighbours and removes nothing", () => {
  const { container } = render(<Harness initial="entity" />);
  const lines = container.querySelectorAll(".incident-graph-lines path").length;
  fireEvent.click(node("ip: 203.0.113.10"));
  const side = inspector();
  expect(within(side).getByText("203.0.113.10")).toBeInTheDocument();
  expect(within(side).getByText("연결 Ticket").nextSibling).toHaveTextContent(
    "4",
  );
  expect(nodes(container, "entity")).toHaveLength(60);
  expect(container.querySelectorAll(".incident-graph-lines path")).toHaveLength(
    lines,
  );
  const fadedNow = faded(container).length;
  expect(fadedNow).toBeGreaterThan(0);
  expect(fadedNow).toBeLessThan(59);
  expect(node("ip: 203.0.113.10")).not.toHaveClass("faded");
  expect(fadedLines(container).length).toBeGreaterThan(0);
  fireEvent.click(screen.getByRole("button", { name: "선택 해제" }));
  expect(faded(container)).toHaveLength(0);
  expect(fadedLines(container)).toHaveLength(0);
});

test("hovering fades the same way in both views, overrides the choice and goes back when the pointer leaves", () => {
  const { container } = render(<Harness />);
  fireEvent.mouseEnter(node("Ticket 샘플 Ticket 1"));
  expect(faded(container).length).toBeGreaterThan(0);
  expect(node("Ticket 샘플 Ticket 1")).not.toHaveClass("faded");
  fireEvent.mouseLeave(node("Ticket 샘플 Ticket 1"));
  expect(faded(container)).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Entity 보기" }));
  fireEvent.click(node("ip: 203.0.113.10"));
  const chosenFaded = faded(container).length;
  fireEvent.mouseEnter(node("ip: 198.51.100.2"));
  expect(node("ip: 198.51.100.2")).not.toHaveClass("faded");
  expect(node("ip: 203.0.113.10")).toHaveClass("faded");
  fireEvent.mouseLeave(node("ip: 198.51.100.2"));
  expect(faded(container)).toHaveLength(chosenFaded);
  expect(node("ip: 203.0.113.10")).not.toHaveClass("faded");
});

test("a hovered node outside the shown graph still hides nothing and a search dim and a fade are not stacked", () => {
  const { container } = render(<Harness initial="entity" />);
  fireEvent.change(screen.getByRole("textbox", { name: "노드 검색" }), {
    target: { value: "203.0.113.10" },
  });
  fireEvent.mouseEnter(node("ip: 203.0.113.10"));
  expect(nodes(container, "entity")).toHaveLength(60);
  // a dimmed node that is also faded gets one class each and CSS applies the lower opacity only once
  const both = container.querySelectorAll(".incident-graph-node.dim.faded");
  expect(both.length).toBeGreaterThan(0);
});

test("the inspector lists the src and dst entities of the chosen entity as text", () => {
  render(<Harness initial="entity" />);
  fireEvent.click(node("ip: 203.0.113.10"));
  const list = within(inspector()).getByRole("list", {
    name: "이 노드의 연결",
  });
  expect(within(list).getAllByRole("listitem").length).toBeGreaterThan(0);
  expect(within(inspector()).queryByText(/위험 경로|단계/)).toBeNull();
});

test("a node given from the address opens chosen, even one below the top 60", () => {
  render(
    <Harness
      initial="entity"
      start={JSON.stringify(["process", "proc-14.exe"])}
    />,
  );
  expect(node("process: proc-14.exe")).toHaveAttribute("aria-current", "true");
  expect(within(inspector()).getByText("proc-14.exe")).toBeInTheDocument();
});

test("nodes can be chosen with the keyboard", () => {
  render(<Harness />);
  const first = node("Ticket 샘플 Ticket 1");
  expect(first).toHaveAttribute("tabindex", "0");
  fireEvent.keyDown(first, { key: "Enter" });
  expect(within(inspector()).getByText("샘플 Ticket 1")).toBeInTheDocument();
  // Esc clears the choice
  fireEvent.keyDown(node("Ticket 샘플 Ticket 1"), { key: "Escape" });
  expect(screen.queryByRole("button", { name: "선택 해제" })).toBeNull();
  fireEvent.keyDown(node("Ticket 샘플 Ticket 2"), { key: " " });
  expect(within(inspector()).getByText("샘플 Ticket 2")).toBeInTheDocument();
});

test("zoom buttons and Ctrl+wheel zoom, a plain wheel leaves the page scrolling", () => {
  const { container } = render(<Harness />);
  const view = screen.getByRole("region", { name: "Incident 관계도" });
  const start = scale(container);
  fireEvent.click(screen.getByRole("button", { name: "확대" }));
  expect(scale(container)).toBeGreaterThan(start);
  fireEvent.click(screen.getByRole("button", { name: "축소" }));
  expect(scale(container)).toBeCloseTo(start, 5);
  // fireEvent returns false when the page's default was prevented
  expect(fireEvent.wheel(view, { deltaY: -100 })).toBe(true);
  expect(scale(container)).toBeCloseTo(start, 5);
  expect(fireEvent.wheel(view, { deltaY: -100, ctrlKey: true })).toBe(false);
  expect(scale(container)).toBeGreaterThan(start);
  fireEvent.click(screen.getByRole("button", { name: "화면에 맞추기" }));
  expect(scale(container)).toBeCloseTo(start, 5);
});

test("dragging the background pans the view", () => {
  const { container } = render(<Harness />);
  const view = screen.getByRole("region", { name: "Incident 관계도" });
  const world = container.querySelector<HTMLElement>(".incident-graph-world")!;
  const before = world.style.transform;
  fireEvent.pointerDown(view, { clientX: 10, clientY: 10, button: 0 });
  fireEvent.pointerMove(view, { clientX: 70, clientY: 40 });
  fireEvent.pointerUp(view, { clientX: 70, clientY: 40 });
  expect(world.style.transform).not.toBe(before);
});

test("a dragged node stays where it was dropped, without being chosen, and is remembered after leaving the tab", () => {
  render(<Harness />);
  const name = "Ticket 샘플 Ticket 1";
  const left = () => parseFloat(node(name).style.left);
  const start = left();
  fireEvent.pointerDown(node(name), { clientX: 100, clientY: 100, button: 0 });
  fireEvent.pointerMove(node(name), { clientX: 180, clientY: 100 });
  fireEvent.pointerUp(node(name), { clientX: 180, clientY: 100 });
  fireEvent.click(node(name));
  const dropped = left();
  expect(dropped).toBeGreaterThan(start);
  expect(screen.queryByRole("button", { name: "선택 해제" })).toBeNull();
  const tab = screen.getByRole("button", { name: "탭 전환" });
  fireEvent.click(tab);
  fireEvent.click(tab);
  expect(left()).toBeCloseTo(dropped, 5);
});

test("entity values stay literal text, even ones that look like markup or object keys", () => {
  const detail = graphDetail();
  const hostile = {
    type: "url",
    value: '<img src=x onerror="alert(1)">',
    role: "dst",
  };
  detail.alerts[0].entities.push(hostile as never);
  const { container } = render(<Harness detail={detail} initial="entity" />);
  fireEvent.change(screen.getByRole("textbox", { name: "노드 검색" }), {
    target: { value: "onerror" },
  });
  expect(node('url: <img src=x onerror="alert(1)">').textContent).toContain(
    '<img src=x onerror="alert(1)">',
  );
  expect(container.querySelector("img")).toBeNull();
  expect(container.querySelectorAll("a")).toHaveLength(0);
  fireEvent.change(screen.getByRole("textbox", { name: "노드 검색" }), {
    target: { value: "__proto__" },
  });
  fireEvent.click(node("user: __proto__"));
  expect(within(inspector()).getByText("__proto__")).toBeInTheDocument();
});

test("shows the asset importance only for an entity that has one", () => {
  render(<Harness initial="entity" />);
  fireEvent.click(node("ip: 198.51.100.2"));
  expect(within(inspector()).getByText("자산 중요도")).toBeInTheDocument();
  expect(within(inspector()).getByText("높음")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "선택 해제" }));
  fireEvent.click(node("ip: 203.0.113.10"));
  expect(within(inspector()).queryByText("자산 중요도")).toBeNull();
});

test("a ticket shows its stored decision as a chip and none before a verdict", () => {
  const { container } = render(<Harness />);
  fireEvent.click(node("Ticket 샘플 Ticket 1"));
  expect(within(inspector()).getByText("malicious")).toHaveClass(
    "badge",
    "decision",
  );
  fireEvent.click(screen.getByRole("button", { name: "선택 해제" }));
  fireEvent.click(node("Ticket 샘플 Ticket 3"));
  expect(
    container.querySelector(".incident-graph-inspector .decision"),
  ).toBeNull();
});

const incident = {
  ...seed.incidents[1],
  ticket_ids: sample.ticket_ids,
} as unknown as IncidentDetail["incident"];
const graphs = sample.ticket_graphs as IncidentDetail["ticket_graphs"];

test("the classification basis is folded and lists the saved paths and states", () => {
  render(<ClassificationBasis incident={incident} ticketGraphs={graphs} />);
  const basis = screen.getByText("분류 근거(고급)").closest("details")!;
  expect(basis).not.toHaveAttribute("open");
  expect(screen.getByText(/분류 당시 후보 없음/)).toBeInTheDocument();
  expect(screen.getByText(/후보 한도로 미완료/)).toBeInTheDocument();
  expect(screen.getByText(/과거 경로 기록 없음/)).toBeInTheDocument();
  expect(screen.getByText(/확인 불가/)).toBeInTheDocument();
  expect(screen.getByText(/공용 IP만 일치해 제외/)).toBeInTheDocument();
  const routes = screen.getByRole("list", { name: "저장된 연결 경로" });
  expect(within(routes).getAllByRole("listitem")).toHaveLength(2);
  expect(routes.textContent).toContain(sample.ticket_ids[1]);
  expect(routes.textContent).toContain("Hunt");
  expect(routes.textContent).toContain("host: lab-7");
});

test("the basis marks the attacker-side evidence strength of each saved path", () => {
  const source = graphs!.find((graph) => graph.paths.length > 0)!;
  const weak = {
    ...source,
    paths: source.paths.map((path) => ({
      ...path,
      incident_id: incident.id,
      strength: "weak" as const,
    })),
  };
  render(<ClassificationBasis incident={incident} ticketGraphs={[weak]} />);
  const routes = screen.getByRole("list", { name: "저장된 연결 경로" });
  expect(routes.textContent).toContain("(약한 근거)");
  expect(routes.textContent).not.toContain("(근거 확인)");
});

test("the basis shows a vector-only membership without inventing a path", () => {
  const candidate = {
    ...graphs![0],
    paths: [],
    vector_only: true,
    vector_score: 0.81234,
    representative_ticket_id: sample.ticket_ids[1],
  };
  render(
    <ClassificationBasis incident={incident} ticketGraphs={[candidate]} />,
  );
  expect(
    screen.getByText(
      /유사 Ticket 후보로 연결 \(유사도 0\.812, 그래프 경로 없음\)/,
    ),
  ).toBeInTheDocument();
});

test("the basis shows rejected vector candidates and missing search data", () => {
  const { rerender } = render(
    <ClassificationBasis
      incident={incident}
      ticketGraphs={[
        { ...graphs![0], paths: [], reason: "no_path", candidate_count: 2 },
      ]}
    />,
  );
  expect(
    screen.getByText(/유사 Ticket 후보 검토 완료 \(그래프 경로 없음\)/),
  ).toBeInTheDocument();
  rerender(
    <ClassificationBasis incident={incident} ticketGraphs={undefined} />,
  );
  expect(screen.getByText(/탐색 기록을 받지 못했습니다/)).toBeInTheDocument();
  expect(
    screen.getByText(/현재 Incident로 이어지는 저장 경로가 없습니다/),
  ).toBeInTheDocument();
});

test("the basis keeps external entity text literal", () => {
  const hostile = structuredClone(sample.ticket_graphs);
  hostile[1].paths[0].nodes[2].value = '<img src=x onerror="alert(1)">';
  const { container } = render(
    <ClassificationBasis
      incident={incident}
      ticketGraphs={hostile as IncidentDetail["ticket_graphs"]}
    />,
  );
  expect(container.querySelector("img")).toBeNull();
  expect(container.textContent).toContain('<img src=x onerror="alert(1)">');
});

// Where every node sits, and the view, as the page shows them right now.
function picture(c: HTMLElement) {
  return {
    view: c.querySelector<HTMLElement>(".incident-graph-world")!.style
      .transform,
    nodes: new Map(
      [...c.querySelectorAll<HTMLElement>(".incident-graph-node")].map((n) => [
        n.getAttribute("aria-label")!,
        `${n.style.left} ${n.style.top}`,
      ]),
    ),
  };
}
function withNewTickets(count: number) {
  const next = graphDetail();
  const more = Array.from({ length: count }, (_, i) => ({
    ...structuredClone(next.tickets[0]),
    id: `tkt_01a19f93-1266-7000-8000-00000000f0${i}`,
    title: `새 Ticket ${i}`,
    alert_ids: [],
  }));
  next.tickets.push(...more);
  next.incident.ticket_ids.push(...more.map((t) => t.id));
  return next;
}

test("when a refresh brings new nodes, the graph keeps every old node, the zoom and the position, and only adds", () => {
  const { container, rerender } = render(<Harness />);
  const before = picture(container);
  rerender(<Harness detail={withNewTickets(3)} />);
  const after = picture(container);
  expect(after.view).toBe(before.view);
  for (const [name, at] of before.nodes) expect(after.nodes.get(name)).toBe(at);
  expect(after.nodes.size).toBe(before.nodes.size + 3);
});

test("a zoom and a position the user chose stay when new nodes arrive", () => {
  const { container, rerender } = render(<Harness />);
  fireEvent.click(screen.getByRole("button", { name: "확대" }));
  const before = picture(container);
  rerender(<Harness detail={withNewTickets(2)} />);
  expect(picture(container).view).toBe(before.view);
  fireEvent.click(screen.getByRole("button", { name: "화면에 맞추기" }));
  expect(picture(container).view).not.toBe(before.view);
});

test("the ticket view labels the incident-to-ticket lines with 'Incident 소속', and only while there are 7 tickets or fewer", () => {
  const { container, unmount } = render(<Harness detail={rolesDetail()} />);
  const labels = () => [
    ...container.querySelectorAll(".incident-graph-lines text"),
  ];
  expect(labels()).toHaveLength(2);
  expect(new Set(labels().map((l) => l.textContent))).toEqual(
    new Set(["Incident 소속"]),
  );
  expect(
    container.querySelectorAll("path[data-arrow='true']").length,
  ).toBeGreaterThan(0);
  expect(screen.queryByText(/위험 경로|HTTP 요청|SQLi|POST 200/)).toBeNull();
  unmount();
  // the 104-entity sample has 14 tickets: the labels would pile up
  const big = render(<Harness />);
  expect(
    big.container.querySelectorAll(".incident-graph-lines text"),
  ).toHaveLength(0);
});

test("nodes are round icons with two text lines, the incident a diamond, coloured like the legend", () => {
  const { container } = render(<Harness detail={rolesDetail()} />);
  const incident = container.querySelector(".incident-graph-node.incident")!;
  expect(incident.querySelector(".glyph.diamond")).not.toBeNull();
  const ip = node("ip: 203.0.113.50");
  expect(ip.querySelector(".glyph svg")).not.toBeNull();
  expect(within(ip).getByText("203.0.113.50")).toBeInTheDocument();
  expect(within(ip).getByText("IP · 출발지·목적지")).toBeInTheDocument();
  expect(within(node("host: web-1")).getByText("Host")).toBeInTheDocument();
  const legend = screen.getByRole("list", { name: "범례" });
  const swatch = (name: string) =>
    within(legend).getByText(name).previousElementSibling as HTMLElement;
  const glyph = (el: Element) => el.querySelector<HTMLElement>(".glyph")!;
  expect(swatch("IP").style.background).toBe(glyph(ip).style.background);
  expect(swatch("Ticket").style.background).toBe(
    glyph(node("Ticket 역할 Ticket 1")).style.background,
  );
  expect(swatch("IP").style.background).not.toBe(
    swatch("Ticket").style.background,
  );
  // only the kinds on screen are in the legend
  expect(within(legend).queryByText("Process")).toBeNull();
});

test("the toolbar counts come from the response, are not buttons, and hide in the entity view", () => {
  render(<Harness detail={rolesDetail()} />);
  const counts = screen.getByRole("group", { name: "개수" });
  expect(counts).toHaveTextContent("Ticket 2");
  expect(counts).toHaveTextContent("Alert 3");
  expect(within(counts).queryAllByRole("button")).toHaveLength(0);
  const chips = screen.getByRole("group", { name: "종류 필터" });
  expect(
    within(chips).getByRole("button", { name: "ip 3" }),
  ).toBeInTheDocument();
  expect(
    within(chips).getByRole("button", { name: "domain 1" }),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Entity 보기" }));
  expect(screen.queryByRole("group", { name: "개수" })).toBeNull();
});

test("the inspector is shown only while a node is chosen and its close button lets go", () => {
  render(<Harness detail={rolesDetail()} />);
  expect(
    screen.queryByRole("complementary", { name: "선택된 노드" }),
  ).toBeNull();
  fireEvent.click(node("ip: 203.0.113.50"));
  const side = inspector();
  expect(
    within(side).getByText(/선택된 노드 · ENTITY · IP/),
  ).toBeInTheDocument();
  expect(within(side).getByText("출발지")).toHaveClass("role");
  expect(within(side).getByText("목적지")).toHaveClass("role");
  expect(within(side).getByText("관련 Alert")).toBeInTheDocument();
  fireEvent.click(within(side).getByRole("button", { name: "선택 해제" }));
  expect(
    screen.queryByRole("complementary", { name: "선택된 노드" }),
  ).toBeNull();
});

test("reset puts dragged nodes back and fits the view again", () => {
  const { container } = render(<Harness />);
  const name = "Ticket 샘플 Ticket 1";
  const left = () => parseFloat(node(name).style.left);
  const start = left();
  const view = picture(container).view;
  fireEvent.pointerDown(node(name), { clientX: 100, clientY: 100, button: 0 });
  fireEvent.pointerMove(node(name), { clientX: 200, clientY: 100 });
  fireEvent.pointerUp(node(name), { clientX: 200, clientY: 100 });
  fireEvent.click(screen.getByRole("button", { name: "확대" }));
  expect(left()).not.toBeCloseTo(start, 5);
  fireEvent.click(screen.getByRole("button", { name: "초기화" }));
  expect(left()).toBeCloseTo(start, 5);
  expect(picture(container).view).toBe(view);
});

test("the fullscreen button shows only where the browser allows it and asks for the graph to fill the screen", () => {
  const { unmount } = render(<Harness />);
  expect(screen.queryByRole("button", { name: "전체화면" })).toBeNull();
  unmount();
  const request = vi.fn(() => Promise.resolve());
  Object.defineProperty(document, "fullscreenEnabled", {
    value: true,
    configurable: true,
  });
  HTMLElement.prototype.requestFullscreen = request;
  try {
    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "전체화면" }));
    expect(request).toHaveBeenCalledTimes(1);
  } finally {
    delete (document as { fullscreenEnabled?: boolean }).fullscreenEnabled;
    delete (HTMLElement.prototype as { requestFullscreen?: unknown })
      .requestFullscreen;
  }
});

test("unfolding a ticket after the first picture puts its alerts between the tickets and the entities", () => {
  const { container } = render(<Harness />);
  fireEvent.click(
    screen.getByRole("button", { name: "Alert 펼치기: 샘플 Ticket 묶음" }),
  );
  const tops = (kind: string) =>
    [...nodes(container, kind)].map((n) =>
      parseFloat((n as HTMLElement).style.top),
    );
  expect(tops("alert")).toHaveLength(2);
  expect(Math.max(...tops("ticket"))).toBeLessThan(Math.min(...tops("alert")));
  expect(Math.max(...tops("alert"))).toBeLessThan(Math.min(...tops("entity")));
});

test("a node the person dragged keeps its place when a ticket unfolds; the others are placed in tiers again", () => {
  render(<Harness />);
  const name = "Ticket 샘플 Ticket 1";
  fireEvent.pointerDown(node(name), { clientX: 100, clientY: 100, button: 0 });
  fireEvent.pointerMove(node(name), { clientX: 180, clientY: 160 });
  fireEvent.pointerUp(node(name), { clientX: 180, clientY: 160 });
  fireEvent.click(node(name));
  const dropped = [node(name).style.left, node(name).style.top];
  const entityTop = parseFloat(node("ip: 203.0.113.10").style.top);
  fireEvent.click(
    screen.getByRole("button", { name: "Alert 펼치기: 샘플 Ticket 묶음" }),
  );
  expect([node(name).style.left, node(name).style.top]).toEqual(dropped);
  // the entities moved down to make room for the alert tier
  expect(parseFloat(node("ip: 203.0.113.10").style.top)).toBeGreaterThan(
    entityTop,
  );
});

test("the entity view is fitted to its own nodes even when the new view arrives a render after the click", () => {
  const detail = rolesDetail();
  const fresh = render(<Harness detail={detail} initial="entity" />);
  const want = picture(fresh.container).view;
  fresh.unmount();
  // the page keeps the view in the address, so the graph hears of it only on a later render
  const still: GraphMemory = {
    ticket: new Map(),
    entity: new Map(),
    dragged: { ticket: new Set(), entity: new Set() },
  };
  const props = { detail, onView: () => {}, memory: still, onMemory: () => {} };
  const { container, rerender } = render(
    <IncidentGraph {...props} view="ticket" />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Entity 보기" }));
  rerender(<IncidentGraph {...props} view="entity" />);
  expect(picture(container).view).toBe(want);
});

test("the incident label is wide and its id is cut in the middle, with the whole id kept as a tooltip", () => {
  const detail = graphDetail();
  render(<Harness detail={detail} />);
  const incident = node("Incident 샘플 Incident");
  expect(incident).toHaveClass("incident");
  const id = within(incident).getByText("inc_01a19f93…0001");
  expect(id).toHaveAttribute("title", detail.incident.id);
});

test("many lines are drawn quiet and the hovered or chosen node's own lines stand out, also over the D-081 fade", () => {
  const small = render(<Harness detail={rolesDetail()} />);
  expect(
    small.container.querySelector(".incident-graph-lines"),
  ).not.toHaveClass("dense");
  small.unmount();
  const { container } = render(<Harness />);
  const svg = container.querySelector(".incident-graph-lines")!;
  expect(svg).toHaveClass("dense");
  expect(svg.querySelectorAll("path.near")).toHaveLength(0);
  fireEvent.click(node("Ticket 샘플 Ticket 1"));
  const near = [...svg.querySelectorAll("path.near")];
  expect(near.length).toBeGreaterThan(0);
  for (const line of near) expect(line).not.toHaveClass("faded");
  expect(svg.querySelectorAll("path.faded").length).toBeGreaterThan(0);
  // hovering another node moves the strong lines to it
  fireEvent.mouseEnter(node("Ticket 샘플 Ticket 2"));
  const hovered = svg.querySelectorAll("path.near").length;
  expect(hovered).toBeGreaterThan(0);
  fireEvent.mouseLeave(node("Ticket 샘플 Ticket 2"));
  expect(svg.querySelectorAll("path.near")).toHaveLength(near.length);
});

test("a type chip reached with Tab scrolls itself into view inside the chip strip", () => {
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  try {
    render(<Harness />);
    const chips = screen.getByRole("group", { name: "종류 필터" });
    const last = within(chips).getAllByRole("button").at(-1)!;
    fireEvent.focus(last);
    expect(scroll).toHaveBeenCalledWith({
      block: "nearest",
      inline: "nearest",
    });
  } finally {
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  }
});

test("with few lines a choice still sets its own lines apart: they are strong and every other line and arrow is faded", () => {
  const { container } = render(<Harness detail={rolesDetail()} />);
  const svg = container.querySelector(".incident-graph-lines")!;
  expect(svg).not.toHaveClass("dense");
  expect(svg.querySelectorAll("path.near, path.faded")).toHaveLength(0);
  fireEvent.click(node("host: web-1"));
  const near = [...svg.querySelectorAll("path.near")];
  expect(near.length).toBeGreaterThan(0);
  // web-1 has no role, so no arrow touches it: every arrow fades, arrowhead included (it is part of the path)
  const arrows = [...svg.querySelectorAll("path[data-arrow='true']")];
  expect(arrows.length).toBeGreaterThan(0);
  for (const a of arrows) {
    expect(a).toHaveClass("faded");
    expect(a).toHaveAttribute("marker-end");
  }
  for (const line of near) expect(line).not.toHaveClass("faded");
});

test("attacker labels and unconfirmed arrows preserve the server meaning in both views", () => {
  const detail = graphDetail({
    alerts: direction.alerts as IncidentDetail["alerts"],
    attacker_entities:
      direction.attacker_entities as IncidentDetail["attacker_entities"],
  });
  detail.alerts[0].flow = null;
  detail.alerts[0].direction_confirmed = false;
  detail.tickets = [
    {
      ...detail.tickets[0],
      entities: detail.alerts[0].entities,
      alert_ids: [detail.alerts[0].id],
    },
  ];
  const { container } = render(<Harness detail={detail} />);
  for (const view of ["Ticket 보기", "Entity 보기"]) {
    fireEvent.click(screen.getByRole("button", { name: view }));
    const trusted = node("ip: 203.0.113.50");
    expect(trusted).toHaveAttribute("data-side", "trusted");
    expect(within(trusted).getByText("공격자 측")).toBeInTheDocument();
    const weak = container.querySelector('[data-side="weak"]')!;
    expect(weak).toHaveTextContent("공격자 측·근거 약함");
    expect(
      container.querySelectorAll(
        'path[data-arrow="true"][data-direction-confirmed="false"]',
      ),
    ).toHaveLength(2);
    expect(screen.getByText(/방향 확인 안 됨:/)).toBeInTheDocument();
  }
});
