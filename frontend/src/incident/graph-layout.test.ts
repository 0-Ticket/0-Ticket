import { expect, test } from "vitest";
import { MIN_FIT, curve, fit, layout, tiers, type Point } from "./graph-layout";

const nodes = ["a", "b", "c", "d"].map((key) => ({ key }));
const edges = [
  { from: "a", to: "b" },
  { from: "b", to: "c" },
  { from: "c", to: "d" },
];

test("places every node at a finite point, the same way each time", () => {
  const one = layout(nodes, edges, new Map());
  const two = layout(nodes, edges, new Map());
  expect([...one.keys()]).toEqual(["a", "b", "c", "d"]);
  for (const p of one.values()) {
    expect(Number.isFinite(p.x) && Number.isFinite(p.y)).toBe(true);
  }
  expect(Object.fromEntries(one)).toEqual(Object.fromEntries(two));
});

test("keeps pinned nodes where they were and places the new one around them", () => {
  const pinned = new Map<string, Point>([
    ["a", { x: 500, y: 40 }],
    ["b", { x: -300, y: 80 }],
  ]);
  const result = layout(nodes, edges, pinned);
  expect(result.get("a")).toEqual({ x: 500, y: 40 });
  expect(result.get("b")).toEqual({ x: -300, y: 80 });
  expect(result.get("c")).toBeDefined();
  expect(result.get("c")).not.toEqual(result.get("d"));
});

test("when every node is pinned nothing is recomputed", () => {
  const pinned = new Map(nodes.map((n, i) => [n.key, { x: i * 10, y: 0 }]));
  expect(Object.fromEntries(layout(nodes, edges, pinned))).toEqual(
    Object.fromEntries(pinned),
  );
});

test("fit shrinks the view to hold far nodes, never enlarges it and never goes below 0.8", () => {
  expect(fit([], 900, 560)).toEqual({ x: 0, y: 0, k: 1 });
  expect(fit([{ x: 0, y: 0 }], 900, 560).k).toBe(1);
  const near = fit(
    [
      { x: -400, y: 0 },
      { x: 400, y: 0 },
    ],
    900,
    560,
  );
  expect(near.k).toBeLessThan(1);
  expect(near.k).toBeGreaterThanOrEqual(MIN_FIT);
  const far = [
    { x: 0, y: 0 },
    { x: -2000, y: 300 },
    { x: 2000, y: 3000 },
  ];
  const wide = fit(far, 1172, 680);
  expect(wide.k).toBe(MIN_FIT);
  // too big to fit: the top of the graph sits at the top of the canvas, the middle stays in the middle
  const top = Math.min(...far.map((p) => p.y));
  const screenTop = 680 / 2 + wide.y + top * wide.k;
  expect(screenTop).toBeGreaterThan(0);
  expect(screenTop).toBeLessThan(120);
  expect(wide.x).toBeCloseTo(0, 5);
});

test("fit uses the size it is given", () => {
  const points = [
    { x: -600, y: 0 },
    { x: 600, y: 0 },
  ];
  expect(fit(points, 1600, 680).k).toBeGreaterThan(fit(points, 1172, 680).k);
});

const kinds = (counts: Record<string, number>) =>
  Object.entries(counts).flatMap(([kind, n]) =>
    Array.from({ length: n }, (_, i) => ({ key: `${kind}${i}`, kind })),
  );

test("the ticket view stacks incident, tickets, alerts and entities from top to bottom", () => {
  const at = tiers(
    kinds({ incident: 1, ticket: 3, alert: 2, entity: 5 }),
    new Map(),
  );
  const y = (key: string) => at.get(key)!.y;
  expect(y("incident0")).toBeLessThan(y("ticket0"));
  expect(y("ticket2")).toBeLessThan(y("alert0"));
  expect(y("alert1")).toBeLessThan(y("entity0"));
  expect(at.get("incident0")!.x).toBe(0);
});

test("every tier wraps at 7 nodes a row, in the given order", () => {
  const at = tiers(kinds({ incident: 1, ticket: 9, entity: 15 }), new Map());
  const rows = (kind: string, n: number) =>
    new Set(Array.from({ length: n }, (_, i) => at.get(`${kind}${i}`)!.y)).size;
  expect(rows("ticket", 9)).toBe(2);
  expect(rows("entity", 15)).toBe(3);
  expect(at.get("entity0")!.y).toBe(at.get("entity6")!.y);
  expect(at.get("entity7")!.y).toBeGreaterThan(at.get("entity6")!.y);
  expect(at.get("entity0")!.x).toBeLessThan(at.get("entity6")!.x);
});

test("pinned nodes stay put and a new node takes a free place, never on top of a pinned one", () => {
  const first = tiers(kinds({ incident: 1, ticket: 2 }), new Map());
  const pinned = new Map(first);
  const next = tiers(kinds({ incident: 1, ticket: 3 }), pinned);
  for (const [key, p] of first) expect(next.get(key)).toEqual(p);
  const added = next.get("ticket2")!;
  for (const p of first.values())
    expect(Math.hypot(p.x - added.x, p.y - added.y)).toBeGreaterThan(60);
});

test("a new node whose place is taken by a pinned node moves along to a free one", () => {
  const all = kinds({ incident: 1, ticket: 3, entity: 1 });
  const fresh = tiers(all, new Map());
  const blocked = fresh.get("ticket2")!;
  // a node the user dragged onto that place earlier
  const pinned = new Map<string, Point>([["entity0", blocked]]);
  const next = tiers(all, pinned);
  expect(next.get("entity0")).toEqual(blocked);
  const moved = next.get("ticket2")!;
  expect(Math.hypot(moved.x - blocked.x, moved.y - blocked.y)).toBeGreaterThan(
    60,
  );
});

test("fit keeps every node and its labels between the guide line at the top and the legend at the bottom", () => {
  const band = { top: 60, bottom: 140 };
  // a graph pushed off to one side, like the force layout can leave it
  const points = [
    { x: 100, y: -300 },
    { x: 300, y: -40 },
    { x: 200, y: 10 },
  ];
  const v = fit(points, 1172, 680, band);
  const screenY = (y: number) => 680 / 2 + v.y + y * v.k;
  // the diamond or circle above a point, the two text lines below it
  expect(screenY(-300 - 50)).toBeGreaterThanOrEqual(band.top - 0.5);
  expect(screenY(10 + 70)).toBeLessThanOrEqual(680 - band.bottom + 0.5);
  // too tall for the band: the top of the graph goes just under the guide line
  const tall = fit(
    [
      { x: 0, y: 0 },
      { x: 0, y: 3000 },
    ],
    1172,
    680,
    band,
  );
  expect(680 / 2 + tall.y + (0 - 50) * tall.k).toBeCloseTo(band.top, 5);
});

const control = (d: string) => {
  const [, , , cx, cy] = d.split(/[MQ ]+/).map(Number);
  return { x: cx, y: cy };
};

test("a line between far nodes of one row dips under their labels; near or cross-row lines only bow a little", () => {
  const far = curve({ x: 0, y: 360 }, { x: 510, y: 360 }, true);
  // a quadratic curve reaches half way to its control point: far below the two text lines (about 62px)
  expect((control(far.d).y - 360) / 2).toBeGreaterThan(62);
  const back = curve({ x: 510, y: 360 }, { x: 0, y: 360 }, true);
  expect(control(back.d).y).toBeGreaterThan(360 + 124);
  const near = curve({ x: 0, y: 360 }, { x: 170, y: 360 }, true);
  expect(Math.abs(control(near.d).y - 360)).toBeLessThan(62);
  const down = curve({ x: 0, y: 0 }, { x: 0, y: 180 }, false);
  expect(Math.abs(control(down.d).x)).toBeLessThan(40);
  // an arrow stops short of the circle it points at
  const end = far.d.split(" ").slice(-2).map(Number);
  expect(510 - end[0]).toBeGreaterThan(20);
});
