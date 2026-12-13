import { expect, test } from "vitest";
import sample from "../../../tests/fixtures/frontend/incident_attacker_side.json";
import type { IncidentDetail } from "../api/generated/IncidentDetail";
import { graphDetail } from "./graph-sample";
import { arrowLinks, buildGraph } from "./graph-model";

const options = {
  expanded: new Set<string>(),
  types: new Set<string>(),
  query: "",
};
const key = (value: string) => JSON.stringify(["entity", "ip", value]);
function detail() {
  const alerts = structuredClone(sample.alerts) as IncidentDetail["alerts"];
  const response = structuredClone(alerts[0]);
  response.id = "alt_flow_response";
  response.entities = response.entities.map((e) =>
    e.type === "ip" ? { ...e, role: e.role === "src" ? "dst" : "src" } : e,
  );
  alerts.push(response);
  const d = graphDetail({
    alerts,
    attacker_entities: structuredClone(
      sample.attacker_entities,
    ) as IncidentDetail["attacker_entities"],
  });
  d.tickets = [
    {
      ...d.tickets[0],
      entities: alerts[0].entities,
      alert_ids: alerts.map((a) => a.id),
    },
  ];
  return d;
}
test("flow IP subtitles describe connection ends despite reversed packet roles and folded tickets", () => {
  const d = detail();
  for (const view of ["ticket", "entity"] as const) {
    const graph = buildGraph(d, view, options);
    expect(graph.nodes.find((n) => n.value === "203.0.113.50")).toMatchObject({
      sub: "IP · 연결 시작 쪽",
      roles: ["연결 시작 쪽"],
      side: "trusted",
    });
    expect(graph.nodes.find((n) => n.value === "192.0.2.10")).toMatchObject({
      sub: "IP · 받은 쪽",
      roles: ["받은 쪽"],
      side: null,
    });
    expect(graph.nodes.find((n) => n.type === "domain")?.sub).toBe(
      "Domain · 목적지",
    );
  }
  expect(arrowLinks(d, key("203.0.113.50")).to[0].sub).toBe("IP · 받은 쪽");
});
test("an IP seen at both flow ends retains both full labels; attacker side is independent", () => {
  const d = detail();
  d.alerts[1].flow = { started: "192.0.2.10", received: "203.0.113.50" };
  d.alerts[1].direction = "outbound";
  const node = buildGraph(d, "entity", options).nodes.find(
    (n) => n.value === "203.0.113.50",
  );
  expect(node).toMatchObject({
    sub: "IP · 연결 시작 쪽·받은 쪽",
    roles: ["연결 시작 쪽", "받은 쪽"],
    side: "trusted",
  });
});
test("flowless observations and non-IP entities retain their recorded roles", () => {
  const d = detail();
  d.alerts[1].flow = null;
  const graph = buildGraph(d, "entity", options);
  expect(graph.nodes.find((n) => n.value === "203.0.113.50")?.sub).toBe(
    "IP · 연결 시작 쪽·출발지",
  );
  expect(graph.nodes.find((n) => n.type === "domain")?.sub).toBe(
    "Domain · 목적지",
  );
  d.alerts.forEach((a) => {
    a.flow = null;
  });
  expect(
    buildGraph(d, "entity", options).nodes.find(
      (n) => n.value === "203.0.113.50",
    )?.sub,
  ).toBe("IP · 출발지·목적지");
});
test("flow role matching uses the same normalization as server endpoint keys", () => {
  const d = detail();
  const mapped = sample.mapped_flow.started;
  for (const alert of d.alerts) {
    alert.entities.find((e) => e.value === "203.0.113.50")!.value =
      mapped.value;
    alert.flow!.started = mapped.expected;
  }
  // Ticket and Alert values can be distinct spellings of the same IP.
  d.tickets[0].entities = structuredClone(d.alerts[0].entities);
  d.tickets[0].entities.find((e) => e.value === mapped.value)!.value =
    mapped.expected;
  const graph = buildGraph(d, "ticket", options);
  expect(graph.nodes.find((n) => n.value === mapped.expected)?.sub).toBe(
    "IP · 연결 시작 쪽",
  );
  expect(arrowLinks(d, key(mapped.value)).to[0].sub).toBe("IP · 받은 쪽");
});
