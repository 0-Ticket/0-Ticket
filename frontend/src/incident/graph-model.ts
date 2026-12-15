import type { IncidentDetail } from "../api/generated/IncidentDetail";
import {
  when,
  normalizeEntityValue,
  attackerStrength,
  type AttackerStrength,
} from "./model";

export type GraphView = "ticket" | "entity";
export type GNode = {
  key: string;
  kind: "incident" | "ticket" | "alert" | "entity";
  id: string;
  label: string;
  // The second text line under the node.
  sub: string;
  // An entity's role names, in the fixed order.
  roles?: string[];
  side?: AttackerStrength | null;
  type?: string;
  value?: string;
};
// IP arrows follow connection flow where available; other arrows follow Alert roles. Plain lines have no direction.
export type GEdge = {
  key: string;
  from: string;
  to: string;
  arrow: boolean;
  directionConfirmed?: boolean;
};
export type Graph = {
  nodes: GNode[];
  edges: GEdge[];
  // Entities left out by the cap, out of all entities (the entity view only).
  hidden: number;
  total: number;
  types: string[];
};
export type GraphOptions = {
  expanded: Set<string>;
  types: Set<string>;
  query: string;
  limit?: number;
  // A node the person chose that the cut would leave out; it is added after the top ones, like a search match.
  include?: string;
};

export const ENTITY_CAP = 60;

// A Map, since the type comes from the response and is never used as a plain object key (D-079).
const TYPE_NAME = new Map([
  ["ip", "IP"],
  ["host", "Host"],
  ["user", "User"],
  ["domain", "Domain"],
  ["url", "URL"],
  ["file_hash", "File hash"],
  ["process", "Process"],
]);
// The fixed order roles are listed in.
export const ROLE_NAME: [string, string][] = [
  ["flow_started", "연결 시작 쪽"],
  ["flow_received", "받은 쪽"],
  ["src", "출발지"],
  ["dst", "목적지"],
  ["actor", "행위자"],
  ["target", "대상"],
];
export const typeName = (type: string) => TYPE_NAME.get(type) ?? type;
// An id with its middle cut out, like the design's "inc_01a1b2c3…0001".
export const shortId = (id: string) =>
  id.length > 17 ? `${id.slice(0, 12)}…${id.slice(-4)}` : id;

type Entity = { type: string; value: string; role?: string | null };
type Roles = Map<string, Set<string>>;

// Keys are JSON strings, never object keys, so a hostile entity value like "__proto__" is just text.
const entityKey = (e: Entity) => JSON.stringify(["entity", e.type, e.value]);
const edgeOf = (from: string, to: string, arrow: boolean): GEdge => ({
  key: JSON.stringify([from, to]),
  from,
  to,
  arrow,
});
// Every role an entity has anywhere in the response, as display names in the fixed order.
export function entityRoles(roles: Roles, key: string) {
  const has = roles.get(key);
  return ROLE_NAME.filter(([r]) => has?.has(r)).map(([, name]) => name);
}
function rolesOf(detail: IncidentDetail): Roles {
  const roles: Roles = new Map();
  const add = (entity: Entity, names: (string | null | undefined)[]) => {
    const key = entityKey(entity);
    if (!roles.has(key)) roles.set(key, new Set());
    for (const name of names) if (name) roles.get(key)!.add(name);
  };
  const flowRoles = (
    entity: Entity,
    flow: NonNullable<IncidentDetail["alerts"][number]["flow"]>,
  ) => {
    const value = normalizeEntityValue("ip", entity.value);
    return [
      ...(value === flow.started ? ["flow_started"] : []),
      ...(value === flow.received ? ["flow_received"] : []),
    ];
  };
  const sameIP = (a: Entity, b: Entity) =>
    a.type === "ip" &&
    b.type === "ip" &&
    normalizeEntityValue("ip", a.value) === normalizeEntityValue("ip", b.value);
  const alertsById = new Map(detail.alerts.map((alert) => [alert.id, alert]));
  for (const ticket of detail.tickets) {
    const alerts = ticket.alert_ids.flatMap((id) => alertsById.get(id) ?? []);
    for (const entity of ticket.entities) {
      const represented =
        entity.type === "ip"
          ? alerts.filter((alert) =>
              alert.entities.some((e) => sameIP(e, entity)),
            )
          : [];
      // A folded Ticket must not reintroduce packet roles from its flow-bearing Alerts.
      if (represented.some((alert) => alert.flow)) {
        for (const alert of represented)
          add(
            entity,
            alert.flow
              ? flowRoles(entity, alert.flow)
              : alert.entities
                  .filter((e) => sameIP(e, entity))
                  .map((e) => e.role),
          );
      } else add(entity, [entity.role]);
    }
  }
  for (const alert of detail.alerts)
    for (const entity of alert.entities)
      add(
        entity,
        entity.type === "ip" && alert.flow
          ? flowRoles(entity, alert.flow)
          : [entity.role],
      );
  return roles;
}
const entityNode = (e: Entity, roles: Roles = new Map()): GNode => {
  const named = entityRoles(roles, entityKey(e));
  return {
    key: entityKey(e),
    kind: "entity",
    id: e.value,
    label: e.value,
    sub: [typeName(e.type), ...(named.length ? [named.join("·")] : [])].join(
      " · ",
    ),
    roles: named,
    type: e.type,
    value: e.value,
  };
};

// Flow only replaces IP–IP packet-role arrows; all other pairs keep role rules.
function arrowsAmong(detail: IncidentDetail, shown: Set<string>) {
  const arrows = new Map<string, GEdge>();
  for (const alert of detail.alerts) {
    const add = (from: Entity, to: Entity) => {
      const a = entityKey(from),
        b = entityKey(to);
      if (a === b || !shown.has(a) || !shown.has(b)) return;
      const edge = edgeOf(a, b, true);
      edge.directionConfirmed =
        alert.direction_confirmed !== false &&
        arrows.get(edge.key)?.directionConfirmed !== false;
      arrows.set(edge.key, edge);
    };
    for (const from of alert.entities.filter((e) => e.role === "src"))
      for (const to of alert.entities.filter((e) => e.role === "dst"))
        if (!alert.flow || from.type !== "ip" || to.type !== "ip")
          add(from, to);
    if (alert.flow) {
      const ips = alert.entities.filter((e) => e.type === "ip");
      for (const from of ips.filter(
        (e) => normalizeEntityValue("ip", e.value) === alert.flow!.started,
      ))
        for (const to of ips.filter(
          (e) => normalizeEntityValue("ip", e.value) === alert.flow!.received,
        ))
          add(from, to);
    }
  }
  return arrows;
}

// Toolbar numbers, from the whole response: tickets, alerts and distinct entities of each type.
export function counts(detail: IncidentDetail) {
  const types = new Map<string, number>();
  for (const key of rolesOf(detail).keys()) {
    const [, type] = JSON.parse(key) as [string, string, string];
    types.set(type, (types.get(type) ?? 0) + 1);
  }
  return {
    tickets: detail.tickets.length,
    alerts: detail.alerts.length,
    types,
  };
}

export function matches(node: GNode, query: string) {
  const needle = query.trim().toLowerCase();
  return (
    needle === "" ||
    [node.label, node.id, node.type ?? ""].some((text) =>
      text.toLowerCase().includes(needle),
    )
  );
}

function ticketGraph(detail: IncidentDetail, o: GraphOptions): Graph {
  const alertsById = new Map(detail.alerts.map((a) => [a.id, a]));
  const roles = rolesOf(detail);
  const incident: GNode = {
    key: JSON.stringify(["incident", detail.incident.id]),
    kind: "incident",
    id: detail.incident.id,
    label: detail.incident.title || detail.incident.id,
    sub: shortId(detail.incident.id),
  };
  const nodes = new Map<string, GNode>([[incident.key, incident]]);
  const edges = new Map<string, GEdge>();
  const link = (from: string, to: string) => {
    const edge = edgeOf(from, to, false);
    edges.set(edge.key, edge);
  };
  const types = new Set<string>();
  for (const ticket of detail.tickets) {
    const count = ticket.alert_ids.length;
    const folded = count
      ? `Alert ${count}개 ${o.expanded.has(ticket.id) ? "펼침" : "접힘"}`
      : "Alert 0개";
    const node: GNode = {
      key: JSON.stringify(["ticket", ticket.id]),
      kind: "ticket",
      id: ticket.id,
      label: ticket.title || ticket.id,
      sub: `${folded} · ${ticket.decision ?? "판정 전"}`,
    };
    nodes.set(node.key, node);
    link(incident.key, node.key);
    // Alerts only appear once their ticket is unfolded; until then the ticket holds the entities itself.
    const alerts = o.expanded.has(ticket.id)
      ? ticket.alert_ids.flatMap((id) => alertsById.get(id) ?? [])
      : [];
    const holders = new Map<string, string>();
    for (const alert of alerts) {
      const alertNode: GNode = {
        key: JSON.stringify(["alert", alert.id]),
        kind: "alert",
        id: alert.id,
        label: when(alert.time),
        sub: `엔티티 ${alert.entities.length}개`,
      };
      nodes.set(alertNode.key, alertNode);
      link(node.key, alertNode.key);
      for (const e of alert.entities) holders.set(entityKey(e), alertNode.key);
    }
    const hold = (e: Entity) => {
      types.add(e.type);
      if (o.types.size && !o.types.has(e.type)) return;
      const en = entityNode(e, roles);
      nodes.set(en.key, en);
      link(holders.get(en.key) ?? node.key, en.key);
    };
    if (alerts.length) {
      for (const alert of alerts) alert.entities.forEach(hold);
      // Entities the ticket has that none of its alerts carry stay on the ticket.
      for (const e of ticket.entities) if (!holders.has(entityKey(e))) hold(e);
    } else ticket.entities.forEach(hold);
  }
  const arrows = arrowsAmong(detail, new Set(nodes.keys()));
  return {
    nodes: [...nodes.values()],
    edges: [...arrows.values(), ...edges.values()],
    hidden: 0,
    total: [...nodes.values()].filter((n) => n.kind === "entity").length,
    types: [...types].sort(),
  };
}

function entityGraph(detail: IncidentDetail, o: GraphOptions): Graph {
  const roles = rolesOf(detail);
  const pool = new Map<string, GNode>();
  const near = new Map<string, Set<string>>();
  const plain = new Map<string, GEdge>();
  const add = (e: Entity) => {
    const node = entityNode(e, roles);
    pool.set(node.key, node);
    if (!near.has(node.key)) near.set(node.key, new Set());
    return node.key;
  };
  // Entities are joined only through the alert they appeared in together.
  for (const alert of detail.alerts) {
    const keys = [...new Set(alert.entities.map(add))];
    for (const a of keys)
      for (const b of keys)
        if (a < b) {
          near.get(a)!.add(b);
          near.get(b)!.add(a);
          const edge = edgeOf(a, b, false);
          plain.set(edge.key, edge);
        }
  }
  const arrows = arrowsAmong(detail, new Set(pool.keys()));
  // Entities of tickets with no alert are nodes without lines.
  for (const ticket of detail.tickets) ticket.entities.forEach(add);
  const types = [...new Set([...pool.values()].map((n) => n.type!))].sort();
  const allowed = [...pool.values()].filter(
    (n) => !o.types.size || o.types.has(n.type!),
  );
  allowed.sort(
    (a, b) =>
      near.get(b.key)!.size - near.get(a.key)!.size ||
      a.type!.localeCompare(b.type!) ||
      a.value!.localeCompare(b.value!),
  );
  const top = allowed.slice(0, o.limit ?? ENTITY_CAP);
  const shown = new Set(top.map((n) => n.key));
  // Matches below the cut are added after the top ones, so the others keep their place.
  const extra = allowed.filter(
    (n) =>
      !shown.has(n.key) &&
      (n.key === o.include || (o.query.trim() !== "" && matches(n, o.query))),
  );
  const nodes = [...top, ...extra];
  const visible = new Set(nodes.map((n) => n.key));
  const edges = [...arrows.values(), ...plain.values()].filter(
    (e) =>
      visible.has(e.from) &&
      visible.has(e.to) &&
      // a pair with an arrow in either direction needs no second plain line
      (e.arrow ||
        (!arrows.has(JSON.stringify([e.from, e.to])) &&
          !arrows.has(JSON.stringify([e.to, e.from])))),
  );
  return {
    nodes,
    edges,
    hidden: allowed.length - nodes.length,
    total: pool.size,
    types,
  };
}

export function buildGraph(
  detail: IncidentDetail,
  view: GraphView,
  options: GraphOptions,
): Graph {
  const graph =
    view === "ticket"
      ? ticketGraph(detail, options)
      : entityGraph(detail, options);
  for (const node of graph.nodes)
    if (node.kind === "entity")
      node.side = attackerStrength(detail, {
        type: node.type!,
        value: node.value!,
      });
  return graph;
}

// The node and the nodes a line reaches. Everything else stays in the graph; the screen only fades it.
export function directNeighbours(graph: Graph, key: string): Set<string> {
  const keep = new Set([key]);
  for (const e of graph.edges)
    if (e.from === key) keep.add(e.to);
    else if (e.to === key) keep.add(e.from);
  return keep;
}

// The entities joined by the same arrows as the graph, taken from the whole response.
export function arrowLinks(detail: IncidentDetail, key: string) {
  const roles = rolesOf(detail);
  const from = new Map<string, GNode>();
  const to = new Map<string, GNode>();
  const entities = new Map(
    [...detail.tickets, ...detail.alerts]
      .flatMap((a) => a.entities)
      .map((e) => [entityKey(e), e]),
  );
  for (const edge of arrowsAmong(detail, new Set(entities.keys())).values()) {
    const add = (target: Map<string, GNode>, other: string) => {
      const entity = entities.get(other)!;
      target.set(other, {
        ...entityNode(entity, roles),
        side: attackerStrength(detail, entity),
      });
    };
    if (edge.from === key) add(to, edge.to);
    if (edge.to === key) add(from, edge.from);
  }
  return { from: [...from.values()], to: [...to.values()] };
}

// Counts for the inspector, taken from the whole response and not from what the filters leave visible.
export function facts(detail: IncidentDetail, node: GNode): [string, number][] {
  const alertsById = new Map(detail.alerts.map((a) => [a.id, a]));
  if (node.kind === "incident")
    return [
      ["Ticket", detail.tickets.length],
      ["Alert", detail.alerts.length],
      ["엔티티", detail.incident.entities.length],
    ];
  if (node.kind === "ticket") {
    const ticket = detail.tickets.find((t) => t.id === node.id);
    return [
      [
        "관련 Alert",
        ticket?.alert_ids.filter((id) => alertsById.has(id)).length ?? 0,
      ],
      ["엔티티", ticket?.entities.length ?? 0],
    ];
  }
  if (node.kind === "alert")
    return [
      ["엔티티", alertsById.get(node.id)?.entities.length ?? 0],
      [
        "소속 Ticket",
        detail.tickets.filter((t) => t.alert_ids.includes(node.id)).length,
      ],
    ];
  const has = (list: Entity[]) => list.some((e) => entityKey(e) === node.key);
  const owners = detail.tickets.filter(
    (t) =>
      has(t.entities) ||
      t.alert_ids.some((id) => has(alertsById.get(id)?.entities ?? [])),
  );
  return [
    ["연결 Ticket", owners.length],
    ["관련 Alert", detail.alerts.filter((a) => has(a.entities)).length],
  ];
}
