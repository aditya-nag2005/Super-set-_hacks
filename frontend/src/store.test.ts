import { describe, expect, it } from "vitest";
import { addFiles, MAX_BYTES, parseRepo } from "./intake";
import { buildMap } from "./lib/mindmap";
import { redact } from "./lib/redact";
import { buildMockRun } from "./mock/events";
import { applyEvent, initialState } from "./store";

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
