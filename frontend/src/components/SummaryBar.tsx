import { useRun } from "../store";
import type { TestRun } from "../types";
import { useUi } from "../ui";

function Cells({ runs }: { runs: (TestRun | undefined)[] }) {
  return (
    <span className="flex gap-1" aria-hidden>
      {runs.map((r, i) => <i key={i} className={`h-3.5 w-1.5 ${r?.state === "passed" ? "bg-ok" : r?.state === "failed" ? "bg-bad" : r?.state === "running" ? "animate-pulse bg-wait" : "bg-line-strong"}`} />)}
    </span>
  );
}

export default function SummaryBar() {
  const { scenarios, tests, baseline, validation, phase } = useRun();
  const setHelp = useUi((u) => u.setHelp);
  const after = scenarios.map((s) => tests[s.id]?.current);
  return (
    <footer className="flex h-12 shrink-0 items-center gap-8 whitespace-nowrap border-t border-line px-4 text-[13px]">
      <div className="flex items-center gap-3">
        <span className="text-mute">Before</span>
        <b>{baseline ? `${baseline.passed}/${baseline.total} passed` : "not measured"}</b>
        {baseline?.critical !== undefined && <span className="text-bad">{baseline.critical} critical</span>}
        <Cells runs={scenarios.map((s) => tests[s.id]?.baseline)} />
      </div>
      <div className="flex items-center gap-3">
        <span className="text-mute">After fix</span>
        <b>{phase === "validation" ? `${after.filter((r) => r?.state === "passed").length}/${scenarios.length} passed` : "waiting"}</b>
        {validation?.critical_failures_after !== undefined && <span className={validation.critical_failures_after ? "text-bad" : "text-ok"}>{validation.critical_failures_after} critical</span>}
        {phase === "validation" && <Cells runs={after} />}
      </div>
      <button onClick={() => setHelp(true)} className="btn ml-auto text-mute hover:text-ink">Shortcuts <kbd>?</kbd></button>
    </footer>
  );
}
