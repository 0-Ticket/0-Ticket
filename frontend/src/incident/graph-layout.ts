import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from "d3-force";

export type Point = { x: number; y: number };
type Body = SimulationNodeDatum & { key: string };

// Places nodes with d3-force (D-079). Nodes already in `pinned` keep their place; only new ones move.
// shortcut: runs a fixed number of ticks on the render path, fine for the ~100 nodes an incident has, move it to a worker above a few hundred.
export function layout(
  nodes: { key: string }[],
  edges: { from: string; to: string }[],
  pinned: Map<string, Point>,
): Map<string, Point> {
  const out = new Map<string, Point>();
  if (nodes.every((n) => pinned.has(n.key))) {
    for (const n of nodes) out.set(n.key, pinned.get(n.key)!);
    return out;
  }
  const bodies: Body[] = nodes.map((n) => {
    const at = pinned.get(n.key);
    return at
      ? { key: n.key, x: at.x, y: at.y, fx: at.x, fy: at.y }
      : { key: n.key };
  });
  const links: SimulationLinkDatum<Body>[] = edges.map((e) => ({
    source: e.from,
    target: e.to,
  }));
  const sim = forceSimulation(bodies)
    .force(
      "link",
      forceLink<Body, SimulationLinkDatum<Body>>(links)
        .id((b) => b.key)
        .distance(150),
    )
    .force("charge", forceManyBody().strength(-420))
    .force("collide", forceCollide(96))
    .force("x", forceX(0).strength(0.04))
    .force("y", forceY(0).strength(0.04))
    .stop();
  sim.tick(300);
  for (const b of bodies) out.set(b.key, { x: b.x ?? 0, y: b.y ?? 0 });
  return out;
}

// The ticket view's tiers, top to bottom; every tier wraps at PER_ROW nodes a row.
const TIERS = ["incident", "ticket", "alert", "entity"];
export const PER_ROW = 7;
const GAP_X = 170; // a 160px label and a little air
const ROW_H = 110; // a 44px circle, two text lines and a little air
const TIER_GAP = 180; // room for the "Incident 소속" label between tiers

// Places the ticket view in tiers. Nodes already in `pinned` keep their place; a new node takes its slot in its
// tier, or the next free one to the right if a shown node already sits there (D-083: the graph only grows).
export function tiers(
  nodes: { key: string; kind: string }[],
  pinned: Map<string, Point>,
): Map<string, Point> {
  const out = new Map<string, Point>();
  const taken = nodes.flatMap((n) => pinned.get(n.key) ?? []);
  const free = (p: Point) =>
    taken.every(
      (t) =>
        Math.abs(t.x - p.x) >= GAP_X / 2 || Math.abs(t.y - p.y) >= ROW_H / 2,
    );
  let y = 0;
  for (const kind of TIERS) {
    const tier = nodes.filter((n) => n.kind === kind);
    tier.forEach((n, i) => {
      const at = pinned.get(n.key);
      if (at) return out.set(n.key, at);
      const row = Math.floor(i / PER_ROW);
      const inRow = Math.min(PER_ROW, tier.length - row * PER_ROW);
      const p = {
        x: ((i % PER_ROW) - (inRow - 1) / 2) * GAP_X,
        y: y + row * ROW_H,
      };
      while (!free(p)) p.x += GAP_X;
      taken.push(p);
      out.set(n.key, p);
    });
    if (tier.length)
      y += (Math.ceil(tier.length / PER_ROW) - 1) * ROW_H + TIER_GAP;
  }
  return out;
}

// The smallest scale "화면에 맞추기" goes to: below it the 10px labels are too small to read (#427).
export const MIN_FIT = 0.8;

// Where to put the view so that the placed nodes are on screen. A graph too big for the canvas at MIN_FIT is
// shown from its top, centred across; the rest is reached by panning.
export function fit(points: Point[], width: number, height: number) {
  if (!points.length) return { x: 0, y: 0, k: 1 };
  const xs = points.map((p) => p.x);
  const ys = points.map((p) => p.y);
  // margins: half a label across, the diamond above, the two text lines below
  const [x0, x1] = [Math.min(...xs) - 100, Math.max(...xs) + 100];
  const [y0, y1] = [Math.min(...ys) - 50, Math.max(...ys) + 70];
  const k = Math.max(
    MIN_FIT,
    Math.min(1, width / (x1 - x0), height / (y1 - y0)),
  );
  const y =
    (y1 - y0) * k > height ? -height / 2 - y0 * k : (-(y0 + y1) / 2) * k;
  return { x: (-(x0 + x1) / 2) * k, y, k };
}
