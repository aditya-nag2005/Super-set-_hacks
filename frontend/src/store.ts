import { create } from "zustand";
import type {
  Defect, EvalSet, Metrics, Patch, PendingApproval, Phase, RepairProgress, RootCause, RunEvent, Scenario, Status, TestState, TraceStep, Validation, Version,
} from "./types";

export type RunState = {
  runId: string | null;
  status: Status;
  failedStage?: Status;
  error?: string;
  scenarios: Scenario[];
  tests: Record<string, TestState>;
  traces: Record<string, TraceStep[]>;
  defects: Defect[];
  rootCauses: RootCause[];
  selectedTestId: string | null;
  userSelected: boolean;
  patch: Patch | null;
  patchState: "none" | "generated" | "applied";
  /** Patches of the current iteration, one per repair family. */
  patches: Patch[];
  /** Set while the server waits for "Apply changes". */
  pending: PendingApproval | null;
  selection: Record<string, boolean>;
  decision: "idle" | "sending" | "sent" | "error";
  decisionError?: string;
  /** Latest diagnose / fix step, shown while Darwin works. */
  activity: RepairProgress | null;
  /** Current iteration's repair strategies and where each one is. */
  fixing: Record<string, RepairProgress>;
  /** Failing tests being traced to code (diagnosis). */
  tracing: string[];
  /** v0 baseline, then one per validated iteration. */
  versions: Version[];
  evalSet?: EvalSet;
  /** Held-out results: never listed, only used to colour their defects. */
  heldOut: Record<string, TestState>;
  /** Version the dashboard is showing; null follows the live run. */
  viewVersion: number | null;
  patchesByIteration: Record<number, Patch[]>;
  validations: Record<number, Validation>;
  baseline?: Metrics;
  validation?: Validation;
  phase: Phase;
  iteration: number;
  prUrl?: string;
  prTitle?: string;
  /** Why no pull request was opened (GitHub off, not approved, no access…). */
  prReason?: string;
  log: RunEvent[];
  seen: Record<string, true>;
};

export const initialState: RunState = {
  runId: null, status: "idle", scenarios: [], tests: {}, traces: {}, defects: [], rootCauses: [],
  selectedTestId: null, userSelected: false, patch: null, patchState: "none", patches: [], pending: null,
  selection: {}, decision: "idle", activity: null, fixing: {}, tracing: [], versions: [], heldOut: {}, viewVersion: null,
  patchesByIteration: {}, validations: {}, phase: "baseline", iteration: 0, log: [], seen: {},
};

const patchKey = (p: Patch) => p.patch_id ?? `${p.iteration}:${p.repair_family ?? "patch"}`;

const eventKey = (e: RunEvent) =>
  e.seq !== undefined ? `${e.run_id}:${e.seq}` : `${e.run_id}:${e.type}:${e.timestamp}:${JSON.stringify(e.data)}`;

export { patchKey };

export function applyEvent(prev: RunState, e: RunEvent): RunState {
  const key = eventKey(e);
  if (prev.seen[key]) return prev; // a reconnect may resend events
  const base = e.type === "run_started" && e.run_id !== prev.runId ? initialState : prev;
  const s: RunState = { ...base, runId: e.run_id, log: [...base.log, e], seen: { ...base.seen, [key]: true } };
  const d = e.data ?? {};
  const phase: Phase = d.phase ?? s.phase;

  // which version of the agent a test event belongs to (0 = baseline)
  const version: number = d.iteration ?? (phase === "baseline" ? 0 : s.iteration);
  const setTest = (id: string, run: NonNullable<TestState["current"]>) => {
    const t = s.tests[id] ?? {};
    const slot = phase === "baseline" ? "baseline" : "current";
    const history = { ...t.history, [version]: { ...t.history?.[version], ...run } };
    s.tests = { ...s.tests, [id]: { ...t, [slot]: { ...t[slot], ...run }, history } };
  };

  switch (e.type) {
    case "run_started":
      s.status = "generating";
      break;
    case "scenario_generated": {
      const sc: Scenario = d.scenario ?? {
        id: d.scenario_id ?? d.id, title: d.title, category: d.category, severity: d.severity, hidden: d.hidden,
        user_context: d.user_context, prompt: d.prompt, expected_behavior: d.expected_behavior,
        assertions: d.deterministic_assertions, source: d.source,
      };
      const hidden = d.hidden ?? d.scenario?.hidden;
      // Held-out scenarios are never listed.
      if (!hidden && sc.id && !s.scenarios.some((x) => x.id === sc.id)) s.scenarios = [...s.scenarios, sc];
      break;
    }
    case "test_started":
    case "test_completed": {
      const id: string = d.scenario_id ?? d.test_id;
      if (!s.scenarios.some((x) => x.id === id)) {
        // held-out (or unknown): keep the result for colouring its defect, never list it
        if (id) {
          const t = s.heldOut[id] ?? {};
          const run = e.type === "test_started" ? { state: "running" as const } : { state: (d.passed ? "passed" : "failed") as "passed" | "failed" };
          const slot = phase === "baseline" ? "baseline" : "current";
          s.heldOut = { ...s.heldOut, [id]: { ...t, [slot]: run, history: { ...t.history, [version]: run } } };
        }
        break;
      }
      if (e.type === "test_started") {
        if (phase === "baseline") s.status = "evaluating";
        const t = s.tests[id] ?? {};
        const history = { ...t.history, [version]: { state: "running" as const } };
        s.tests = { ...s.tests, [id]: phase === "baseline" ? { ...t, baseline: { state: "running" }, history } : { ...t, current: { state: "running" }, history } };
      } else {
        setTest(id, {
          state: d.passed ? "passed" : "failed", traceId: d.trace_id,
          latencyMs: d.latency_ms, violations: d.violations,
          output: d.output, judgeReason: d.judge_reason, score: d.score,
        });
      }
      break;
    }
    case "trace_received": {
      const id: string = d.trace_id;
      const steps: TraceStep[] = d.steps ?? (d.step ? [d.step] : []);
      const merged = [...(s.traces[id] ?? [])];
      for (const step of steps) {
        const i = merged.findIndex((x) => x.id === step.id);
        if (i >= 0) merged[i] = step;
        else merged.push(step);
      }
      s.traces = { ...s.traces, [id]: merged };
      if (d.scenario_id && s.scenarios.some((x) => x.id === d.scenario_id)) {
        const t = s.tests[d.scenario_id];
        const run = phase === "baseline" ? t?.baseline : t?.current;
        setTest(d.scenario_id, { ...(run ?? { state: "running" }), traceId: id });
      }
      break;
    }
    case "baseline_completed":
      s.baseline = { total: d.total, passed: d.passed, failed: d.failed, critical: d.critical ?? d.critical_failures };
      if (d.version) s.versions = [d.version];
      if (d.eval_set) s.evalSet = d.eval_set;
      s.status = "diagnosing";
      break;
    case "defect_detected": {
      const def = d as Defect;
      s.defects = [...s.defects.filter((x) => x.test_id !== def.test_id), def];
      s.scenarios = s.scenarios.map((x) => (x.id === def.test_id ? { ...x, severity: def.severity } : x));
      if (!s.userSelected && !s.selectedTestId) s.selectedTestId = def.test_id;
      break;
    }
    case "root_cause_identified":
      s.status = "diagnosing";
      s.rootCauses = [...s.rootCauses, d as RootCause];
      break;
    case "patch_generated": {
      const p: Patch = { ...(d as Patch), state: "proposed" };
      s.status = "repairing";
      s.patch = p;
      s.patchState = "generated";
      s.iteration = d.iteration ?? s.iteration + 1;
      s.validation = undefined;
      // one patch per repair family per iteration; a retry replaces the earlier attempt
      const same = s.patches.filter((x) => x.iteration === p.iteration);
      s.patches = [...same.filter((x) => (x.repair_family ?? "") !== (p.repair_family ?? "")), p];
      break;
    }
    case "repair_progress": {
      const p = d as RepairProgress;
      s.activity = p;
      if (p.phase === "generation") break; // writing evals: status stays "generating"
      if (p.phase === "diagnosis") {
        if (p.state === "running") {
          s.status = "diagnosing";
          s.iteration = p.iteration ?? s.iteration;
          s.fixing = {};
          s.tracing = p.scenario_ids ?? [];
        }
      } else {
        if (s.status !== "validating" && s.status !== "awaiting_approval") s.status = "repairing";
        s.tracing = [];
        if (p.repair_family) s.fixing = { ...s.fixing, [p.repair_family]: { ...s.fixing[p.repair_family], ...p } };
      }
      break;
    }
    case "approval_requested": {
      const pending = d as PendingApproval;
      s.status = "awaiting_approval";
      s.iteration = pending.iteration ?? s.iteration;
      s.pending = pending;
      s.patches = pending.patches.map((p) => ({ ...p, iteration: pending.iteration, state: "proposed" }));
      s.patch = s.patches[0] ?? s.patch;
      s.selection = Object.fromEntries(s.patches.map((p) => [patchKey(p), true]));
      s.decision = "idle";
      s.decisionError = undefined;
      break;
    }
    case "patch_applied": {
      s.patchState = "applied";
      const fam = d.repair_family;
      s.patches = s.patches.map((p) => (p.iteration === (d.iteration ?? p.iteration) && (fam === undefined || p.repair_family === fam) ? { ...p, state: "applied" } : p));
      break;
    }
    case "validation_started":
      s.status = "validating";
      s.phase = "validation";
      s.validation = undefined;
      s.pending = null;
      s.activity = null;
      s.fixing = {};
      s.tracing = [];
      s.patches = s.patches.map((p) => (p.state === "proposed" && d.repair_families ? { ...p, state: d.repair_families.includes(p.repair_family) ? "applied" : "skipped" } : p));
      s.tests = Object.fromEntries(Object.entries(s.tests).map(([k, t]) => [k, { baseline: t.baseline, history: t.history }]));
      s.heldOut = Object.fromEntries(Object.entries(s.heldOut).map(([k, t]) => [k, { baseline: t.baseline, history: t.history }]));
      break;
    case "validation_completed":
      s.validation = d as Validation;
      if (d.iteration !== undefined) s.validations = { ...s.validations, [d.iteration]: d as Validation };
      s.status = d.approved ? "pr_creating" : "repairing";
      break;
    case "iteration_completed":
      if (s.pending && s.pending.iteration === d.iteration) s.pending = null;
      if (d.version) s.versions = [...s.versions.filter((v) => v.version !== d.version.version), d.version].sort((a, b) => a.version - b.version);
      if (d.repair_families_skipped?.length)
        s.patches = s.patches.map((p) => (d.repair_families_skipped.includes(p.repair_family) ? { ...p, state: "skipped" } : p));
      break;
    case "pr_created":
      s.prUrl = d.url ?? d.pr_url;
      s.prTitle = d.title;
      s.status = "pr_creating";
      break;
    case "run_completed":
      s.status = "complete";
      if (!d.pr_url) {
        s.prReason = d.pr?.reason
          ?? (d.approved === false ? "The fixes were not approved, so no pull request was opened." : d.approved === null ? "Nothing needed fixing." : undefined);
      }
      s.pending = null;
      s.activity = null;
      s.fixing = {};
      s.tracing = [];
      if (d.pr_url && !s.prUrl) s.prUrl = d.pr_url;
      break;
    case "run_failed":
      s.failedStage = s.status;
      s.status = "failed";
      s.error = d.message ?? d.error ?? "The run failed.";
      s.pending = null;
      s.activity = null;
      s.tracing = [];
      break;
  }
  if (s.patches !== prev.patches && s.patches.length) {
    const it = s.patches[0].iteration;
    s.patchesByIteration = { ...s.patchesByIteration, [it]: s.patches };
  }
  return s;
}

type Store = RunState & {
  connection: "idle" | "mock" | "connecting" | "live" | "lost" | "closed";
  push: (e: RunEvent) => void;
  select: (id: string | null) => void;
  toggle: (patchKey: string) => void;
  /** Show the dashboard as of one agent version (null = live). */
  viewAt: (version: number | null) => void;
  setDecision: (decision: RunState["decision"], error?: string) => void;
  reset: () => void;
  setConnection: (c: Store["connection"]) => void;
};

export const useRun = create<Store>((set) => ({
  ...initialState,
  connection: "idle",
  push: (e) => set((s) => applyEvent(s, e) as Store),
  select: (id) => set({ selectedTestId: id, userSelected: id !== null }),
  toggle: (key) => set((s) => (s.pending && s.decision !== "sending" ? { selection: { ...s.selection, [key]: !s.selection[key] } } : s)),
  setDecision: (decision, decisionError) => set({ decision, decisionError }),
  viewAt: (viewVersion) => set({ viewVersion }),
  reset: () => set({ ...initialState, failedStage: undefined, error: undefined, baseline: undefined, validation: undefined, prUrl: undefined, prTitle: undefined, prReason: undefined, decisionError: undefined, evalSet: undefined }),
  setConnection: (connection) => set({ connection }),
}));
