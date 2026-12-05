import { fixFor } from "../lib/rows";
import { useRun } from "../store";
import { useUi } from "../ui";
import EvalDetail from "./EvalDetail";
import CopyButton from "./CopyButton";
import ProofGate from "./ProofGate";

const NOW: Record<string, string> = {
  idle: "Ready to crash-test", generating: "Preparing edge cases…", evaluating: "Running crash tests…",
  diagnosing: "Finding the root cause…", repairing: "Writing a code-level fix…", awaiting_approval: "Waiting for you to apply fixes", validating: "Re-running crash tests…",
  pr_creating: "Preparing PR…", complete: "Run complete", failed: "Run stopped",
};

export default function DetailPanel() {
  const s = useRun();
  const { detail, setDetail } = useUi();
  const defect = s.defects.find((d) => d.test_id === s.selectedTestId);
  const cause = s.rootCauses.find((c) => c.test_ids?.includes(s.selectedTestId ?? "")) ??
    s.rootCauses.find((c) => defect && c.files?.includes(defect.file ?? "") && c.category === defect.category);
  const after = s.selectedTestId ? s.tests[s.selectedTestId]?.current?.state : undefined;
  const fix = s.selectedTestId ? fixFor(s.selectedTestId, s.status, s.tracing, s.fixing) : undefined;
  const now = (s.status === "diagnosing" || s.status === "repairing") && s.activity ? s.activity.message : NOW[s.status];

  return (
    <aside className="flex min-h-0 flex-col border-l border-line bg-side">
      <div className="panel-head">
        <div role="tablist" aria-label="Details" className="segment mr-auto">
          <button role="tab" aria-selected={detail === "eval"} onClick={() => setDetail("eval")}>Eval</button>
          <button role="tab" aria-selected={detail === "finding"} onClick={() => setDetail("finding")}>Finding</button>
        </div>
        <span role="status" title={now} className="max-w-[45%] truncate text-xs text-mute">{now}</span>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {detail === "eval" ? <EvalDetail /> : defect ? (
          <div className="enter" key={defect.test_id}>
            <div className="mb-2 flex gap-2"><span className="tag text-bad">{defect.severity}</span>{after === "passed" && <span className="tag text-ok">Fixed on retest</span>}{fix && <span className={`tag ${fix.label === "no fix yet" ? "text-bad" : fix.label === "fix ready" ? "text-ok" : "text-wait"} ${fix.live ? "animate-pulse" : ""}`}>{fix.label}</span>}</div>
            <h3 className="text-xl font-semibold leading-tight tracking-tight">{defect.message}</h3>
            <div className="mt-2 flex items-center gap-1">
              <code className="min-w-0 break-words font-mono text-xs text-mute">{defect.file} :: {defect.function}</code>
              <CopyButton text={`${defect.file} :: ${defect.function}`} label="Copy" />
            </div>
            <h4 className="mt-3 text-xs text-mute">Root cause</h4>
            {cause ? <p className="m-0">{cause.root_cause}</p> : <p className="m-0 animate-pulse text-wait">Waiting for diagnosis…</p>}
            {cause?.recommended_fix && <><h4 className="mt-3 text-xs text-mute">Fix</h4><p className="m-0">{cause.recommended_fix}</p></>}
            {cause?.policy_rule && <><h4 className="mt-3 text-xs text-mute">Policy broken</h4><p className="m-0">{cause.policy_rule}</p></>}
          </div>
        ) : (
          <p className="text-mute">{s.selectedTestId ? "No defect recorded for this test." : s.status === "idle" ? "Findings appear here: how the agent failed, which function, and why." : "No defects found yet."}</p>
        )}
      </div>
      <ProofGate />
    </aside>
  );
}
