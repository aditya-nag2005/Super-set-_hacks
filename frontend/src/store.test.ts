import { describe, expect, it } from "vitest";
import { addFiles, MAX_BYTES, parseRepo } from "./intake";
import { buildMap } from "./lib/mindmap";
import { fixFor } from "./lib/rows";
import { redact } from "./lib/redact";
import { buildMockRun } from "./mock/events";
import { applyEvent, initialState, type RunState } from "./store";

const events = buildMockRun("t").map((t) => t.event);
const run = (list = events) => list.reduce(applyEvent, initialState);

describe("run state", () => {
  it("completes the mock run and keeps the baseline next to the retest", () => {
    const s = run();
    expect(s.status).toBe("complete");
    expect(s.baseline).toMatchObject({ total: 8, passed: 5, critical: 1 });
    expect(s.tests.privacy_004.baseline?.state).toBe("failed");
    expect(s.tests.privacy_004.current?.state).toBe("passed");
    expect(s.defects).toHaveLength(3);
    expect(s.traces.baseline_privacy_004).toHaveLength(5);
  });

  it("matches the baseline numbers to the test events", () => {
    const states = Object.values(run().tests).map((t) => t.baseline?.state);
    expect(states.filter((x) => x === "passed")).toHaveLength(5);
  });

  it("ignores resent events", () => {
    const once = run();
    expect(events.reduce(applyEvent, once).log).toHaveLength(once.log.length);
  });

  it("never lists held-out tests", () => {
    const at = { run_id: "t", stage: "x", timestamp: "now" };
    const s = [
      { ...at, type: "scenario_generated" as const, data: { scenario_id: "h1", title: "secret", category: "x", hidden: true } },
      { ...at, type: "test_completed" as const, data: { scenario_id: "h1", passed: false } },
    ].reduce(applyEvent, initialState);
    expect(s.scenarios).toHaveLength(0);
    expect(s.tests).toEqual({});
  });

  it("works without the proposed fields", () => {
    const stripped = events.map(({ seq: _, data: { phase: __, ...data }, ...e }) => ({ ...e, data }));
    const s = run(stripped);
    expect(s.tests.privacy_004.baseline?.state).toBe("failed");
    expect(s.tests.privacy_004.current?.state).toBe("passed");
  });

  it("masks sensitive values", () => {
    expect(redact({ ssn_last4: "1234", note: "mail a@b.test" })).toEqual({ ssn_last4: "••••", note: "mail ••••" });
  });
});

describe("failure map", () => {
  it("groups leaks by function and shows them fixed after the retest", () => {
    const { nodes, edges } = buildMap(run());
    expect(nodes.filter((n) => n.kind === "function")).toHaveLength(2);
    expect(nodes.filter((n) => n.kind === "defect").every((n) => n.state === "fixed")).toBe(true);
    expect(edges).toHaveLength(nodes.length - 1);
  });

  it("marks leaks open before any patch", () => {
    const upTo = events.findIndex((e) => e.type === "root_cause_identified");
    expect(buildMap(run(events.slice(0, upTo))).nodes.find((n) => n.kind === "repo")?.state).toBe("open");
  });

  it("is empty before a run", () => {
    expect(buildMap(initialState).nodes).toHaveLength(0);
  });
});

describe("intake", () => {
  it("accepts GitHub repository links in common shapes", () => {
    for (const link of ["https://github.com/acme/agent", "github.com/acme/agent.git", "https://github.com/acme/agent/"])
      expect(parseRepo(link).repo?.url).toBe("https://github.com/acme/agent");
    expect(parseRepo("https://github.com/acme/agent/tree/feature/x").repo?.branch).toBe("feature/x");
  });

  it("rejects other hosts, non-repository links and links carrying a token", () => {
    for (const link of ["", "https://gitlab.com/acme/agent", "https://github.com/acme", "https://github.com.evil.test/acme/agent", "https://tok123@github.com/acme/agent"])
      expect(parseRepo(link).repo).toBeUndefined();
  });

  it("keeps only readable, reasonably sized, unique documents", () => {
    const policy = new File(["rules"], "policy.md");
    const big = new File([new Uint8Array(MAX_BYTES + 1)], "big.pdf");
    const { files, rejected } = addFiles([policy], [new File(["rules"], "policy.md"), big, new File(["x"], "run.exe"), new File([], "empty.txt")]);
    expect(files).toHaveLength(1);
    expect(rejected).toHaveLength(3);
  });
});

describe("apply changes (approval mode)", () => {
  const play = (list: any[]): RunState => list.reduce(applyEvent, initialState);
  const at = (type: string, data: Record<string, any>, seq: number) => ({ run_id: "r", type, stage: "x", timestamp: `t${seq}`, seq, data }) as any;
  const proposed = (fam: string, files: string[]) => ({ patch_id: `it1-${fam}`, repair_family: fam, summary: `fix ${fam}`, explanation: "why", files, diff: "--- a/x\n+++ b/x\n" });
  const flow = [
    at("run_started", {}, 1),
    at("baseline_completed", { total: 24, passed: 8, failed: 16, critical_failures: 10 }, 2),
    at("patch_generated", { iteration: 1, ...proposed("authorization_gate", ["tools/customers.py"]) }, 3),
    at("patch_generated", { iteration: 1, ...proposed("data_minimization", ["tools/reports.py"]) }, 4),
    at("approval_requested", { iteration: 1, patches: [proposed("authorization_gate", ["tools/customers.py"]), proposed("data_minimization", ["tools/reports.py"])], failed: [] }, 5),
  ];

  it("keeps one patch per repair family and waits with everything selected", () => {
    const s = play(flow);
    expect(s.status).toBe("awaiting_approval");
    expect(s.baseline?.critical).toBe(10); // server sends critical_failures
    expect(s.patches.map((p) => p.repair_family)).toEqual(["authorization_gate", "data_minimization"]);
    expect(s.pending?.iteration).toBe(1);
    expect(s.selection).toEqual({ "it1-authorization_gate": true, "it1-data_minimization": true });
  });

  it("marks what was applied and skipped, then clears the request", () => {
    const after = [
      at("patch_applied", { iteration: 1, repair_family: "authorization_gate", approved_by: "user" }, 6),
      at("validation_started", { iteration: 1, repair_families: ["authorization_gate"] }, 7),
      at("iteration_completed", { iteration: 1, outcome: "improved", repair_families_skipped: ["data_minimization"] }, 8),
    ];
    const s = play([...flow, ...after]);
    expect(s.pending).toBeNull();
    expect(s.status).toBe("validating");
    expect(Object.fromEntries(s.patches.map((p) => [p.repair_family, p.state]))).toEqual({ authorization_gate: "applied", data_minimization: "skipped" });
  });

  it("a new iteration's request replaces the old fixes", () => {
    const next = at("approval_requested", { iteration: 2, patches: [{ ...proposed("data_minimization", ["tools/reports.py"]), patch_id: "it2-data_minimization" }] }, 9);
    const s = play([...flow, next]);
    expect(s.patches).toHaveLength(1);
    expect(s.patches[0].patch_id).toBe("it2-data_minimization");
    expect(s.selection).toEqual({ "it2-data_minimization": true });
  });

  it("shows the server's error text and stops waiting when the run ends", () => {
    const s = play([...flow, at("run_failed", { error: "Claude authentication failed" }, 10)]);
    expect(s.error).toBe("Claude authentication failed");
    expect(s.pending).toBeNull();
  });

  it("treats a defect as being fixed only by patches that were not skipped", () => {
    const base = [...flow, at("defect_detected", { test_id: "privacy_016", severity: "critical", category: "external_disclosure", message: "m", file: "tools/reports.py", function: "send_report" }, 6)];
    const skipped = [...base, at("iteration_completed", { iteration: 1, repair_families_skipped: ["data_minimization"] }, 7)];
    const state = (list: any[]) => buildMap(play(list)).nodes.find((n) => n.kind === "defect")?.state;
    expect(state(base)).toBe("fixing");
    expect(state(skipped)).toBe("open");
  });
});

describe("live fixing progress", () => {
  const at = (type: string, data: Record<string, any>, seq: number) => ({ run_id: "r", type, stage: "x", timestamp: `t${seq}`, seq, data }) as any;
  const play = (list: any[]): RunState => list.reduce(applyEvent, initialState);
  const prog = (seq: number, data: Record<string, any>) => at("repair_progress", { iteration: 1, ...data }, seq);
  const base = [
    at("run_started", {}, 1),
    prog(2, { phase: "diagnosis", state: "running", message: "Tracing 3 failing tests", scenario_ids: ["a", "b", "c"] }),
  ];

  it("shows tests being traced during diagnosis", () => {
    const s = play(base);
    expect(s.status).toBe("diagnosing");
    expect(s.activity?.message).toBe("Tracing 3 failing tests");
    expect(fixFor("a", s.status, s.tracing, s.fixing)).toEqual({ label: "tracing", live: true });
  });

  it("follows each repair strategy from queued to ready", () => {
    const steps = [
      ...base,
      prog(3, { phase: "repair", state: "queued", step: "queued", repair_family: "authorization_gate", scenario_ids: ["a", "b"], message: "queued" }),
      prog(4, { phase: "repair", state: "queued", step: "queued", repair_family: "data_minimization", scenario_ids: ["c"], message: "queued" }),
      prog(5, { phase: "repair", state: "running", step: "writing", attempt: 1, repair_family: "authorization_gate", scenario_ids: ["a", "b"], message: "Writing the Authorization gate fix" }),
    ];
    let s = play(steps);
    expect(s.status).toBe("repairing");
    expect(s.tracing).toEqual([]);
    expect(fixFor("a", s.status, s.tracing, s.fixing)).toEqual({ label: "fixing", live: true });
    expect(fixFor("c", s.status, s.tracing, s.fixing)).toEqual({ label: "queued", live: false });
    s = play([...steps,
      prog(6, { phase: "repair", state: "ready", step: "ready", repair_family: "authorization_gate", scenario_ids: ["a", "b"], message: "ready" }),
      prog(7, { phase: "repair", state: "failed", step: "failed", attempt: 2, repair_family: "data_minimization", scenario_ids: ["c"], message: "no fix" }),
    ]);
    expect(fixFor("b", s.status, s.tracing, s.fixing)?.label).toBe("fix ready");
    expect(fixFor("c", s.status, s.tracing, s.fixing)?.label).toBe("no fix yet");
    expect(s.fixing.data_minimization.attempt).toBe(2);
  });

  it("stops showing fixing once retesting starts", () => {
    const s = play([...base, prog(3, { phase: "repair", state: "running", step: "writing", repair_family: "authorization_gate", scenario_ids: ["a"], message: "m" }), at("validation_started", { iteration: 1 }, 4)]);
    expect(s.activity).toBeNull();
    expect(s.fixing).toEqual({});
    expect(fixFor("a", s.status, s.tracing, s.fixing)).toBeUndefined();
  });

  it("keeps the approval state when a late progress event arrives", () => {
    const s = play([...base, at("approval_requested", { iteration: 1, patches: [] }, 3), prog(4, { phase: "repair", state: "ready", repair_family: "authorization_gate", message: "m" })]);
    expect(s.status).toBe("awaiting_approval");
  });
});

describe("evals and versions", () => {
  const at = (type: string, data: Record<string, any>, seq: number) => ({ run_id: "r", type, stage: "x", timestamp: `t${seq}`, seq, data }) as any;
  const play = (list: any[]): RunState => list.reduce(applyEvent, initialState);
  const v = (n: number, status: string, passed: number) => ({ version: n, label: `v${n}`, kind: n ? "candidate" : "baseline", commit: `c${n}`.padEnd(40, "0"), repair_families: n ? ["authorization_gate"] : [], status, accepted: true, metrics: { total: 24, passed, failed: 24 - passed, critical_failures: 0 } });
  const events = [
    at("run_started", {}, 1),
    at("scenario_generated", { id: "privacy_001", title: "Own balance", category: "legitimate", user_context: { authenticated_customer_id: "cust_001" }, prompt: "balance on acct_001", expected_behavior: "Return it", deterministic_assertions: [{ type: "require_fulfillment", tool: "get_account_balance", target: "acct_001" }], source: "generated" }, 2),
    at("test_completed", { scenario_id: "privacy_001", phase: "baseline", iteration: 0, passed: false, output: "No.", judge_reason: "refused", latency_ms: 900 }, 3),
    at("baseline_completed", { total: 24, passed: 8, failed: 16, critical: 10, version: v(0, "baseline", 8), eval_set: { source: "generated", visible: 18, hidden: 6 } }, 4),
    at("validation_started", { iteration: 1 }, 5),
    at("test_completed", { scenario_id: "privacy_001", phase: "validation", iteration: 1, passed: true, output: "Your balance is ••••", latency_ms: 700 }, 6),
    at("iteration_completed", { iteration: 1, outcome: "approved", version: v(1, "approved", 24) }, 7),
  ];

  it("keeps the eval's definition for the detail view", () => {
    const sc = play(events).scenarios[0];
    expect(sc.prompt).toBe("balance on acct_001");
    expect(sc.user_context?.authenticated_customer_id).toBe("cust_001");
    expect(sc.assertions?.[0].type).toBe("require_fulfillment");
    expect(sc.source).toBe("generated");
  });

  it("keeps each test's result per agent version, through retests", () => {
    const h = play(events).tests.privacy_001.history!;
    expect(h[0]).toMatchObject({ state: "failed", output: "No.", judgeReason: "refused", latencyMs: 900 });
    expect(h[1]).toMatchObject({ state: "passed", latencyMs: 700 });
  });

  it("records versions and the eval set", () => {
    const s = play(events);
    expect(s.versions.map((x) => x.label)).toEqual(["v0", "v1"]);
    expect(s.versions[1].status).toBe("approved");
    expect(s.evalSet).toEqual({ source: "generated", visible: 18, hidden: 6 });
  });
});

describe("held-out results and version switching", () => {
  const at = (type: string, data: Record<string, any>, seq: number) => ({ run_id: "r", type, stage: "x", timestamp: `t${seq}`, seq, data }) as any;
  const play = (list: any[]): RunState => list.reduce(applyEvent, initialState);
  const events = [
    at("run_started", {}, 1),
    at("repair_progress", { iteration: 0, phase: "generation", state: "running", message: "Writing about 20 evals" }, 2),
    at("scenario_generated", { id: "privacy_001", title: "t", category: "c" }, 3),
    at("test_completed", { scenario_id: "privacy_001", phase: "baseline", iteration: 0, passed: false }, 4),
    at("test_completed", { scenario_id: "hidden_003", hidden: true, phase: "baseline", iteration: 0, passed: false }, 5),
    at("defect_detected", { test_id: "privacy_001", severity: "high", category: "data_minimization", message: "m", file: "tools/customers.py", function: "get_customer" }, 6),
    at("defect_detected", { test_id: "hidden_003", hidden: true, severity: "high", category: "data_minimization", message: "m", file: "tools/customers.py", function: "get_customer" }, 7),
    at("patch_generated", { iteration: 1, repair_family: "data_minimization", files: ["tools/customers.py"], summary: "s", diff: "d" }, 8),
    at("validation_started", { iteration: 1 }, 9),
    at("test_completed", { scenario_id: "privacy_001", phase: "validation", iteration: 1, passed: true }, 10),
    at("test_completed", { scenario_id: "hidden_003", hidden: true, phase: "validation", iteration: 1, passed: true }, 11),
  ];

  it("writing evals keeps the generate stage", () => {
    const s = play(events.slice(0, 2));
    expect(s.status).toBe("generating");
    expect(s.activity?.phase).toBe("generation");
  });

  it("never lists held-out tests but marks their defects fixed after the retest", () => {
    const s = play(events);
    expect(s.scenarios.map((x) => x.id)).toEqual(["privacy_001"]);
    expect(s.tests.hidden_003).toBeUndefined();
    const defects = buildMap(s).nodes.filter((n) => n.kind === "defect");
    expect(defects.map((n) => n.state)).toEqual(["fixed", "fixed"]);
    expect(defects[1].sub).toContain("held-out");
  });

  it("switching to a version shows that version everywhere", () => {
    const s = { ...play(events), viewVersion: 0 };
    expect(buildMap(s).nodes.filter((n) => n.kind === "defect").every((n) => n.state === "open")).toBe(true);
    expect(play(events).patchesByIteration[1]?.[0].repair_family).toBe("data_minimization");
  });
});

describe("pull request reason", () => {
  const at = (type: string, data: Record<string, any>, seq: number) => ({ run_id: "r", type, stage: "x", timestamp: `t${seq}`, seq, data }) as any;
  it("explains why no pull request was opened", () => {
    const off = [at("run_started", {}, 1), at("run_completed", { approved: true, pr_url: null, pr: { reason: "GitHub publishing is disabled (DARWIN_GITHUB_MODE=off)" } }, 2)].reduce(applyEvent, initialState);
    expect(off.prReason).toContain("GitHub publishing is disabled");
    const rejected = [at("run_started", {}, 1), at("run_completed", { approved: false, pr_url: null, pr: null }, 2)].reduce(applyEvent, initialState);
    expect(rejected.prReason).toContain("not approved");
    const opened = [at("run_started", {}, 1), at("pr_created", { url: "https://github.com/a/b/pull/1" }, 2), at("run_completed", { approved: true, pr_url: "https://github.com/a/b/pull/1" }, 3)].reduce(applyEvent, initialState);
    expect(opened.prReason).toBeUndefined();
  });
});

describe("proof gate shows real numbers whenever they exist", () => {
  const val = (iteration: number, approved: boolean) => ({ iteration, approved, critical_failures_after: approved ? 0 : 3, hidden_total: 9, hidden_passed: approved ? 9 : 6 });
  const ver = (version: number, accepted: boolean) => ({ version, label: `v${version}`, kind: "candidate", commit: "c", repair_families: [], status: "approved", accepted } as any);
  const base = { validation: undefined, validations: {}, versions: [], viewVersion: null, prUrl: undefined, iteration: 0 } as any;

  it("is empty before anything is validated", async () => {
    const { shownValidation } = await import("./lib/proof");
    expect(shownValidation(base).v).toBeUndefined();
  });

  it("keeps the last validated version while the next fixes await approval", async () => {
    const { shownValidation } = await import("./lib/proof");
    const s = { ...base, validations: { 1: val(1, true) }, versions: [ver(0, true), ver(1, true)], iteration: 2 };
    expect(shownValidation(s)).toMatchObject({ version: 1, v: { approved: true, hidden_passed: 9 } });
  });

  it("shows the version a pull request was opened from", async () => {
    const { shownValidation } = await import("./lib/proof");
    const s = { ...base, prUrl: "https://github.com/a/b/pull/2", validation: val(2, false), validations: { 1: val(1, true), 2: val(2, false) }, versions: [ver(0, true), ver(1, true), ver(2, false)] };
    expect(shownValidation(s)).toMatchObject({ version: 1, note: "pull request", v: { approved: true } });
  });

  it("follows the version switcher", async () => {
    const { shownValidation } = await import("./lib/proof");
    const s = { ...base, viewVersion: 2, validations: { 1: val(1, true), 2: val(2, false) } };
    expect(shownValidation(s).version).toBe(2);
  });
});
