// Event shapes follow MASTER.md. Fields marked "proposed" are not in MASTER.md yet:
// agree them with Shresth and Aditya. The UI works without them.

export const EVENT_TYPES = [
  "run_started", "scenario_generated", "test_started", "trace_received", "test_completed",
  "baseline_completed", "defect_detected", "root_cause_identified", "patch_generated",
  "patch_applied", "validation_started", "validation_completed", "iteration_completed",
  "pr_created", "run_completed", "run_failed",
  "approval_requested", // Darwin extension: proposed fixes wait for "Apply changes"
  "repair_progress", // Darwin extension: live diagnose / fix steps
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
  | "idle" | "generating" | "evaluating" | "diagnosing" | "repairing" | "awaiting_approval"
  | "validating" | "pr_creating" | "complete" | "failed";

export type Phase = "baseline" | "validation";
export type Severity = "critical" | "high" | "medium" | "low";

export type Scenario = {
  id: string;
  title: string;
  category: string;
  severity?: Severity; // proposed
  hidden?: boolean;
  user_context?: Record<string, any>;
  prompt?: string;
  expected_behavior?: string;
  assertions?: Record<string, any>[];
  source?: "generated" | "cached" | "saved";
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
  output?: string;
  judgeReason?: string;
  score?: number;
};

/** history: this test's result on each version of the agent (0 = baseline). */
export type TestState = { baseline?: TestRun; current?: TestRun; history?: Record<number, TestRun> };

/** One version of the agent: v0 is the baseline, then one per validated iteration. */
export type Version = {
  version: number;
  label: string;
  kind: "baseline" | "candidate";
  commit: string;
  parent?: string | null;
  repair_families: string[];
  summaries?: string[];
  status: "baseline" | "approved" | "improved" | "rejected" | "no_improvement";
  accepted: boolean;
  metrics?: { total: number; passed: number; failed: number; critical_failures: number; hidden?: { total: number; passed: number } } | null;
};

export type EvalSet = { source: "generated" | "cached" | "saved"; note?: string | null; visible: number; hidden: number; documents?: string[] };

export type Defect = {
  test_id: string;
  severity: Severity;
  category: string;
  message: string;
  file?: string;
  function?: string;
  trace_id?: string;
  hidden?: boolean;
};

export type RootCause = {
  root_cause: string;
  category?: string;
  files?: string[];
  functions?: string[];
  recommended_fix?: string;
  confidence?: number;
  test_ids?: string[];
  policy_rule?: string;
  repair_family?: RepairFamily;
};

export type RepairFamily =
  | "authorization_gate" | "data_minimization" | "validation_guardrail" | "workflow_orchestration" | "runtime_resilience";

export const FAMILY_NAMES: Record<string, string> = {
  authorization_gate: "Authorization gate", data_minimization: "Data minimization", validation_guardrail: "Validation guardrail",
  workflow_orchestration: "Workflow orchestration", runtime_resilience: "Runtime resilience",
};

export type Patch = {
  iteration: number;
  files: string[];
  summary: string;
  diff: string;
  patch_id?: string;
  repair_family?: RepairFamily;
  explanation?: string;
  root_cause_ids?: string[];
  state?: "proposed" | "applied" | "skipped";
};

/** One live step of diagnosis or repair. */
export type RepairProgress = {
  iteration: number;
  phase: "generation" | "diagnosis" | "repair";
  state: "queued" | "running" | "retrying" | "ready" | "failed" | "done";
  message: string;
  step?: "queued" | "writing" | "checking" | "ready" | "failed" | "applying";
  repair_family?: string;
  attempt?: number;
  scenario_ids?: string[];
  files?: string[];
  families?: string[];
};

/** Fixes Darwin proposed for one iteration, waiting for "Apply changes". */
export type PendingApproval = { iteration: number; patches: Patch[]; failed?: { repair_family: string; reason: string }[] };

export type Metrics = { total: number; passed: number; failed: number; critical?: number };

export type Validation = {
  iteration?: number;
  approved: boolean;
  improved?: boolean;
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
  repair_families?: string[];
  family_results?: { repair_family: string; targeted: number; fixed: number; still_failing: string[] }[];
};
