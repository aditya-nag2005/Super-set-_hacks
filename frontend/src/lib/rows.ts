import { useMemo } from "react";
import { create } from "zustand";
import { useRun } from "../store";
import type { RepairProgress } from "../types";

export type FixTag = { label: "tracing" | "queued" | "fixing" | "fix ready" | "no fix yet"; live: boolean };

/** Where Darwin is with a failing test while it diagnoses and writes fixes. */
export function fixFor(id: string, status: string, tracing: string[], fixing: Record<string, RepairProgress>): FixTag | undefined {
  if (!["diagnosing", "repairing", "awaiting_approval"].includes(status)) return undefined;
  const fam = Object.values(fixing).find((p) => p.scenario_ids?.includes(id));
  if (fam) {
    if (fam.state === "ready") return { label: "fix ready", live: false };
    if (fam.state === "failed") return { label: "no fix yet", live: false };
    if (fam.state === "queued") return { label: "queued", live: false };
    return { label: "fixing", live: true };
  }
  return tracing.includes(id) ? { label: "tracing", live: true } : undefined;
}

export const useFilters = create<{ status: string; severity: string; set: (p: { status?: string; severity?: string }) => void }>((set) => ({
  status: "all", severity: "all", set: (p) => set(p),
}));

export function useRows() {
  const scenarios = useRun((s) => s.scenarios);
  const tests = useRun((s) => s.tests);
  const phase = useRun((s) => s.phase);
  const status = useRun((s) => s.status);
  const tracing = useRun((s) => s.tracing);
  const fixing = useRun((s) => s.fixing);
  const viewVersion = useRun((s) => s.viewVersion);
  return useMemo(() => scenarios.map((sc) => {
    const t = tests[sc.id];
    if (viewVersion != null) {
      const run = t?.history?.[viewVersion];
      const fixed = viewVersion > 0 && t?.history?.[0]?.state === "failed" && run?.state === "passed";
      return { sc, run, state: run?.state ?? ("queued" as const), fix: undefined, fixed };
    }
    const run = phase === "validation" ? t?.current : t?.baseline;
    const fix = run?.state === "failed" ? fixFor(sc.id, status, tracing, fixing) : undefined;
    const state = fix?.live ? ("fixing" as const) : run?.state ?? ("queued" as const);
    return { sc, run, state, fix, fixed: phase === "validation" && t?.baseline?.state === "failed" && run?.state === "passed" };
  }), [scenarios, tests, phase, status, tracing, fixing, viewVersion]);
}

export function useShownRows() {
  const rows = useRows();
  const { status, severity } = useFilters();
  const matches = (r: (typeof rows)[number]) => status === "all" || r.state === status || (status === "failed" && r.state === "fixing") || (status === "fixing" && !!r.fix);
  return useMemo(() => rows.filter((r) => matches(r) && (severity === "all" || r.sc.severity === severity)), [rows, status, severity]);
}
