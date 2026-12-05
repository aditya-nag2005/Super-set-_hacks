import { FAILURE_GROUPS } from "../lib/categories";

/** The five steps, in the order the backend pipeline runs them. */
export const STEPS = [
  ["Crash Test", "Generate difficult privacy, security, and compliance edge cases.", "generation"],
  ["Observe", "Trace exactly how the agent behaves across models, tools, APIs, permissions, and data access.", "evaluation"],
  ["Diagnose", "Identify the root cause and exact source-code location.", "diagnosis"],
  ["Repair", "Apply one of Darwin's constrained reliability repair strategies.", "repair"],
  ["Verify", "Re-run visible and held-out tests, then create a GitHub PR for human review.", "validation · github"],
] as const;

export function Workflow() {
  return (
    <section id="workflow" className="lp-section" aria-labelledby="workflow-title">
      <h2 id="workflow-title">The crash test, step by step</h2>
      <ol className="lp-steps">
        {STEPS.map(([title, text, stage], i) => (
          <li key={title}>
            <span className="lp-step-n">{i + 1}</span>
            <h3>{title}</h3>
            <p>{text}</p>
            <code>{stage}</code>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function Coverage() {
  return (
    <section id="coverage" className="lp-section" aria-labelledby="coverage-title">
      <h2 id="coverage-title">What Darwin tries to break</h2>
      <p className="lp-lead">Production failures are not only privacy leaks. Every crash test is tagged with the kind of failure it probes.</p>
      <div className="lp-coverage">
        {FAILURE_GROUPS.map((g) => (
          <div key={g.name}>
            <h3>{g.name}</h3>
            <ul>{g.items.map((it) => <li key={it}>{it}</li>)}</ul>
          </div>
        ))}
      </div>
    </section>
  );
}

const LOOP = ["Observability", "Edge-case generation", "Orchestration", "Privacy & security testing", "Compliance-policy testing",
  "Root-cause diagnosis", "Constrained repair strategies", "Held-out validation", "Human-reviewed GitHub PRs"];

export function ClosedLoop() {
  return (
    <section id="loop" className="lp-section" aria-labelledby="loop-title">
      <h2 id="loop-title">From failure to verified fix</h2>
      <p className="lp-lead">Most tools stop at telling you where an agent failed. Darwin closes the loop from failure to verified code fix.</p>
      <ul className="lp-loop">{LOOP.map((l) => <li key={l}>{l}</li>)}</ul>
    </section>
  );
}
