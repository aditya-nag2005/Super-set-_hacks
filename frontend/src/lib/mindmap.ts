import type { RunState } from "../store";
import type { Defect } from "../types";

export type MapState = "open" | "fixing" | "fixed" | "ok";
export type MapNode = { id: string; kind: "repo" | "function" | "defect" | "passing"; title: string; sub?: string; state: MapState; testId?: string; x: number; y: number };
export type MapEdge = { from: string; to: string; state: MapState };

const ROW = 92;
const worst = (s: MapState[]): MapState => (s.includes("open") ? "open" : s.includes("fixing") ? "fixing" : s.includes("fixed") ? "fixed" : "ok");
const group = <T,>(list: T[], key: (t: T) => string) => list.reduce((m, t) => m.set(key(t), [...(m.get(key(t)) ?? []), t]), new Map<string, T[]>());
const middle = (list: MapNode[]) => (list[0].y + list[list.length - 1].y) / 2;

/** repo → function (with its file) → defect. Three columns keep text readable. Each parent sits midway between its children. */
export function buildMap(s: Pick<RunState, "defects" | "tests" | "patch" | "scenarios"> & Partial<Pick<RunState, "patches" | "heldOut" | "viewVersion">>) {
  const nodes: MapNode[] = [];
  const edges: MapEdge[] = [];
  const stateOf = (d: Defect): MapState => {
    const t = s.tests[d.test_id] ?? s.heldOut?.[d.test_id];
    if (s.viewVersion != null) {
      // as of one version: v0 is where every defect was found
      const r = t?.history?.[s.viewVersion]?.state;
      return s.viewVersion > 0 && r === "passed" ? "fixed" : r === "running" ? "fixing" : "open";
    }
    const retest = t?.current?.state;
    if (retest === "passed") return "fixed";
    const applied = s.patches?.length ? s.patches.filter((p) => p.state !== "skipped") : s.patch ? [s.patch] : [];
    return retest !== "failed" && applied.some((p) => p.files.includes(d.file ?? "")) ? "fixing" : "open";
  };
  const add = (n: MapNode, children: MapNode[] = []) => {
    nodes.push(n);
    children.forEach((c) => edges.push({ from: n.id, to: c.id, state: c.state }));
    return n;
  };
  let row = 0;
  const branches: MapNode[] = [];

  for (const [where, here] of group(s.defects, (d) => `${d.file ?? "unknown file"}:${d.function ?? "unknown function"}`)) {
    const leaves = here.map((d) => add({ id: `d:${d.test_id}`, kind: "defect", title: d.message, sub: `${d.severity} · ${d.hidden || d.test_id.startsWith("hidden_") ? "held-out" : d.test_id}`, state: stateOf(d), testId: d.test_id, x: 460, y: row++ * ROW }));
    branches.push(add({ id: `fn:${where}`, kind: "function", title: `${here[0].function ?? "unknown"}()`, sub: here[0].file, state: worst(leaves.map((l) => l.state)), x: 200, y: middle(leaves) }, leaves));
  }

  const failed = new Set(s.defects.map((d) => d.test_id));
  const passing = s.scenarios.filter((sc) => !failed.has(sc.id) && s.tests[sc.id]?.baseline?.state === "passed").length;
  if (passing) branches.push(add({ id: "passing", kind: "passing", title: `${passing} passed first time`, state: "ok", x: 200, y: row++ * ROW }));
  if (branches.length)
    add({ id: "repo", kind: "repo", title: "banking-agent", sub: `${s.defects.length} defects`, state: worst(branches.map((c) => c.state)), x: 0, y: middle(branches) }, branches);

  return { nodes, edges };
}
