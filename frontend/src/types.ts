// Event shapes follow MASTER.md. Fields marked "proposed" are not in MASTER.md yet:
// agree them with Shresth and Aditya. The UI works without them.

export const EVENT_TYPES = [
  "run_started", "scenario_generated", "test_started", "trace_received", "test_completed",
  "baseline_completed", "defect_detected", "root_cause_identified", "patch_generated",
  "patch_applied", "validation_started", "validation_completed", "iteration_completed",
  "pr_created", "run_completed", "run_failed",
] as const;
export type EventType = (typeof EVENT_TYPES)[number];

export type RunEvent = {
  run_id: string;
  type: EventType;
  stage: string;
  timestamp: string;
  data: Record<string, any>;
  seq?: number; // proposed
};

export type Status =
  | "idle" | "generating" | "evaluating" | "diagnosing" | "repairing"
  | "validating" | "pr_creating" | "complete" | "failed";

export type Phase = "baseline" | "validation";
export type Severity = "critical" | "high" | "medium" | "low";

export type Scenario = {
  id: string;
  title: string;
  category: string;
  severity?: Severity; // proposed
};

export type TraceStep = {
  id: string;
  type: string;
  name: string;
  started_at?: string;
  ended_at?: string | null;
  input?: unknown;
  output?: unknown;
  metadata?: Record<string, any>;
  status?: "ok" | "violation" | "blocked"; // proposed
};

export type TestRun = {
  state: "running" | "passed" | "failed";
  traceId?: string;
  latencyMs?: number;
  violations?: any[];
};

export type TestState = { baseline?: TestRun; current?: TestRun };

export type Defect = {
  test_id: string;
  severity: Severity;
  category: string;
  message: string;
  file?: string;
  function?: string;
  trace_id?: string;
};

export type RootCause = {
  root_cause: string;
  category?: string;
  files?: string[];
  functions?: string[];
  recommended_fix?: string;
  confidence?: number;
  test_ids?: string[]; // proposed
  policy_rule?: string; // proposed
};

export type Patch = { iteration: number; files: string[]; summary: string; diff: string };

export type Metrics = { total: number; passed: number; failed: number; critical?: number };

export type Validation = {
  approved: boolean;
  before_pass_rate?: number;
  after_pass_rate?: number;
  critical_failures_before?: number;
  critical_failures_after?: number;
  regressions?: number;
  total?: number; // proposed, and everything below
  passed?: number;
  hidden_total?: number;
  hidden_passed?: number;
  legit_total?: number;
  legit_passed?: number;
  protected_files_ok?: boolean;
};
