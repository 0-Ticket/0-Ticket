import { expect, test } from "vitest";
import sample from "../../../tests/fixtures/frontend/incident_attacker_side.json";
import { graphDetail } from "./graph-sample";
import { buildGraph, arrowLinks } from "./graph-model";
import {
  attackerStrength,
  entityRows,
  normalizeEntityValue,
  sortEntities,
} from "./model";
import type { IncidentDetail } from "../api/generated/IncidentDetail";
const detail = () => {
  const d = graphDetail({
    alerts: sample.alerts as IncidentDetail["alerts"],
    attacker_entities:
      sample.attacker_entities as IncidentDetail["attacker_entities"],
  });
  d.incident.entities = sample.alerts[0]
    .entities as IncidentDetail["incident"]["entities"];
  d.tickets = [
    {
      ...d.tickets[0],
      entities: d.incident.entities,
      alert_ids: [d.alerts[0].id],
    },
  ];
  return d;
};
const key = (value: string, type = "ip") =>
  JSON.stringify(["entity", type, value]);
const opts = {
  expanded: new Set<string>(),
  types: new Set<string>(),
  query: "",
  limit: 1000,
};
test("attacker identity uses the server normalization rules and retains URL/process case", () => {
  for (const e of sample.normalization)
    expect(normalizeEntityValue(e.type, e.value)).toBe(e.expected);
  expect(attackerStrength(detail(), sample.alerts[0].entities[2])).toBe("weak");
});
test("only IP pairs follow flow; other pairs retain packet roles and inspector links agree", () => {
  const d = detail();
  const arrows = buildGraph(d, "entity", opts).edges.filter((e) => e.arrow);
  expect(
    arrows.some(
      (e) => e.from === key("203.0.113.50") && e.to === key("192.0.2.10"),
    ),
  ).toBe(true);
  expect(
    arrows.some(
      (e) => e.from === key("192.0.2.10") && e.to === key("203.0.113.50"),
    ),
  ).toBe(false);
  expect(
    arrows.some(
      (e) =>
        e.from === key("192.0.2.10") && e.to === key(" EXAMPLE.COM ", "domain"),
    ),
  ).toBe(true);
  expect(arrowLinks(d, key("203.0.113.50")).to.map((n) => n.value)).toEqual([
    "192.0.2.10",
  ]);
  expect(buildGraph(d, "ticket", opts).edges.filter((e) => e.arrow)).toEqual(
    arrows,
  );
});
test("legacy arrows keep roles and their unconfirmed direction", () => {
  const d = detail();
  d.alerts[0].flow = null;
  d.alerts[0].direction_confirmed = false;
  expect(
    buildGraph(d, "entity", opts).edges.find(
      (e) => e.from === key("192.0.2.10") && e.to === key("203.0.113.50"),
    ),
  ).toMatchObject({ arrow: true, directionConfirmed: false });
});
test("table rows use incident-specific attacker sides, ordered before other rows then by connections", () => {
  const d = detail();
  const rows = entityRows(d);
  expect(rows.map((r) => r.side)).toEqual([null, "trusted", "weak"]);
  expect(sortEntities(rows, "side", "asc").map((r) => r.value)).toEqual([
    "203.0.113.50",
    " EXAMPLE.COM ",
    "192.0.2.10",
  ]);
  d.attacker_entities = [];
  expect(entityRows(d).every((r) => r.side === null)).toBe(true);
});

test("outbound flow can point at the attacker; normalized IPv6 endpoints match raw entity values", () => {
  const d = detail();
  const alert = d.alerts[0];
  alert.flow = { started: "192.0.2.10", received: "203.0.113.50" };
  alert.direction = "outbound";
  let graph = buildGraph(d, "entity", opts);
  const arrow = graph.edges.find(
    (e) => e.from === key("192.0.2.10") && e.to === key("203.0.113.50"),
  );
  expect(arrow).toBeDefined();
  expect(graph.nodes.find((n) => n.key === arrow!.to)?.side).toBe("trusted");
  const ipv6 = sample.normalization[0];
  alert.entities[0].value = ipv6.value;
  alert.flow.started = ipv6.expected;
  d.attacker_entities = [
    { type: "ip", value: ipv6.expected, strength: "weak" },
  ];
  graph = buildGraph(d, "entity", opts);
  expect(
    graph.edges.some(
      (e) => e.from === key(ipv6.value) && e.to === key("203.0.113.50"),
    ),
  ).toBe(true);
  expect(graph.nodes.find((n) => n.key === key(ipv6.value))?.side).toBe("weak");
});

test("coalesced arrows retain any unconfirmed observation regardless of Alert order", () => {
  const d = detail();
  d.alerts[0].flow = null;
  d.alerts.push({
    ...d.alerts[0],
    id: "alt_direction_legacy",
    direction_confirmed: false,
  });
  for (const alerts of [d.alerts, [...d.alerts].reverse()]) {
    const graph = buildGraph({ ...d, alerts }, "entity", opts);
    expect(
      graph.edges
        .filter((e) => e.arrow)
        .every((e) => e.directionConfirmed === false),
    ).toBe(true);
  }
});

test("Python-normalized mapped IPv6 matches trusted attacker keys and both flow endpoints", () => {
  const { started, received } = sample.mapped_flow;
  const entities = [
    { type: "ip" as const, value: started.value, role: "dst" as const },
    { type: "ip" as const, value: received.value, role: "src" as const },
  ];
  const d = graphDetail({
    alerts: [
      {
        ...structuredClone(sample.alerts[0]),
        entities,
        flow: { started: started.expected, received: received.expected },
        direction_confirmed: true,
        direction: "inbound",
      },
    ],
    attacker_entities: [
      { type: "ip", value: started.expected, strength: "trusted" },
    ],
  });
  d.tickets = [{ ...d.tickets[0], entities, alert_ids: [d.alerts[0].id] }];
  d.incident.entities = entities;
  expect(attackerStrength(d, entities[0])).toBe("trusted");
  expect(entityRows(d).find((e) => e.value === started.value)?.side).toBe(
    "trusted",
  );
  for (const view of ["ticket", "entity"] as const) {
    const graph = buildGraph(d, view, opts);
    expect(graph.edges.filter((e) => e.arrow)).toEqual([
      expect.objectContaining({
        from: key(started.value),
        to: key(received.value),
        directionConfirmed: true,
      }),
    ]);
    expect(graph.nodes.find((n) => n.key === key(started.value))?.side).toBe(
      "trusted",
    );
  }
  expect(arrowLinks(d, key(started.value)).to.map((n) => n.value)).toEqual([
    received.value,
  ]);
  expect(arrowLinks(d, key(received.value)).from.map((n) => n.value)).toEqual([
    started.value,
  ]);
});
