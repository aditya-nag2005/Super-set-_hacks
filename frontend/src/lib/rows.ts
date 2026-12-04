import { useMemo } from "react";
import { create } from "zustand";
import { useRun } from "../store";

export const useFilters = create<{ status: string; severity: string; set: (p: { status?: string; severity?: string }) => void }>((set) => ({
  status: "all", severity: "all", set: (p) => set(p),
}));

export function useRows() {
  const scenarios = useRun((s) => s.scenarios);
  const tests = useRun((s) => s.tests);
  const phase = useRun((s) => s.phase);
  return useMemo(() => scenarios.map((sc) => {
    const t = tests[sc.id];
    const run = phase === "validation" ? t?.current : t?.baseline;
    return { sc, run, state: run?.state ?? ("queued" as const), fixed: phase === "validation" && t?.baseline?.state === "failed" && run?.state === "passed" };
  }), [scenarios, tests, phase]);
}

export function useShownRows() {
  const rows = useRows();
  const { status, severity } = useFilters();
  return useMemo(() => rows.filter((r) => (status === "all" || r.state === status) && (severity === "all" || r.sc.severity === severity)), [rows, status, severity]);
}
