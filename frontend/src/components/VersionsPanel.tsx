import { useRun } from "../store";
import { FAMILY_NAMES, type TestRun, type Version } from "../types";
import { useUi } from "../ui";
import Icon from "./Icon";

const STATUS: Record<Version["status"], [string, string]> = {
  baseline: ["text-mute", "as found"],
  approved: ["text-ok", "approved"],
  improved: ["text-ok", "improved"],
  rejected: ["text-bad", "rejected"],
  no_improvement: ["text-bad", "no improvement"],
};

function Cell({ run, before }: { run?: TestRun; before?: TestRun }) {
  if (!run) return <span className="text-faint">–</span>;
  if (run.state === "running") return <Icon name="run" className="animate-pulse text-wait" label="running" />;
  const flipped = before?.state === "failed" && run.state === "passed";
  return (
    <span className={`inline-flex size-6 items-center justify-center rounded-ctl ${flipped ? "bg-ok-bg" : ""}`} title={flipped ? "fixed in this version" : run.state}>
      <Icon name={run.state === "passed" ? "pass" : "fail"} className={run.state === "passed" ? "text-ok" : "text-bad"} label={run.state} />
    </span>
  );
}

export default function VersionsPanel() {
  const { versions, scenarios, tests, evalSet, status, iteration, select, viewVersion, viewAt } = useRun();
  const { setDetail } = useUi();
  if (!versions.length) {
    return (
      <div className="flex h-full items-center justify-center px-8 text-center text-mute">
        Versions appear once the baseline is measured. v0 is the agent as Darwin found it; every applied set of fixes makes a new version.
      </div>
    );
  }
  const seen = new Set(versions.map((v) => v.version));
  // a version still being retested has results but no record yet
  const pending = status === "validating" && !seen.has(iteration) ? iteration : undefined;
  const columns = [...versions.map((v) => v.version), ...(pending !== undefined ? [pending] : [])];
  const label = (n: number) => versions.find((v) => v.version === n)?.label ?? `v${n}`;

  return (
    <div className="h-full overflow-y-auto p-4">
      <div className="mb-3 flex items-baseline gap-2">
        <h3 className="title mr-auto">Agent versions</h3>
        {evalSet && (
          <span className="text-xs text-mute">
            {evalSet.visible} edge cases {evalSet.source === "generated" ? "generated this run" : evalSet.source === "cached" ? "from the loaded crash-test suite" : "from the saved set"}{evalSet.documents?.length ? ` from the repo policy + ${evalSet.documents.join(", ")}` : ""} · {evalSet.hidden} held out{evalSet.note ? ` · ${evalSet.note}` : ""}
          </span>
        )}
      </div>

      <ol className="m-0 mb-5 flex gap-3 overflow-x-auto p-0" aria-label="Agent versions">
        {versions.map((v) => {
          const [tone, word] = STATUS[v.status] ?? ["text-mute", v.status];
          const m = v.metrics;
          return (
            <li key={v.version} className="enter min-w-[210px] list-none">
              <button onClick={() => viewAt(viewVersion === v.version ? null : v.version)} aria-pressed={viewVersion === v.version}
                title={viewVersion === v.version ? "Back to live" : `Show the dashboard as of ${v.label}`}
                className={`w-full rounded-box border bg-raised p-3 text-left hover:border-line-strong ${viewVersion === v.version ? "border-ink ring-1 ring-ink" : "border-line"}`}>
              <div className="flex items-center gap-2">
                <span className="text-lg font-semibold">{v.label}</span>
                <span className={`tag ${tone}`}>{word}</span>
                <code className="ml-auto font-mono text-xs text-mute" title={v.commit}>{v.commit.slice(0, 7)}</code>
              </div>
              <p className="m-0 mt-2 text-[13px]">
                {m ? <><b>{m.passed}/{m.total}</b> passed · <span className={m.critical_failures ? "text-bad" : "text-ok"}>{m.critical_failures} critical</span></> : <span className="text-mute">not evaluated (failed checks)</span>}
              </p>
              {m?.hidden && <p className="m-0 text-xs text-mute">held-out {m.hidden.passed}/{m.hidden.total}</p>}
              <p className="m-0 mt-2 text-xs text-mute" title={v.summaries?.join("\n")}>
                {v.kind === "baseline" ? "The agent as Darwin found it" : `+ ${v.repair_families.map((f) => FAMILY_NAMES[f] ?? f).join(", ")}`}
              </p>
              </button>
            </li>
          );
        })}
        {pending !== undefined && (
          <li className="min-w-[210px] list-none rounded-box border border-dashed border-wait/50 p-3 text-[13px] text-wait">
            <span className="text-lg font-semibold">v{pending}</span>
            <p className="m-0 mt-2 flex items-center gap-1.5"><Icon name="run" className="animate-pulse" />retesting…</p>
          </li>
        )}
      </ol>

      <h3 className="title mb-2">Crash tests across versions</h3>
      <table className="w-full border-collapse text-[13px]">
        <thead>
          <tr className="border-b border-line text-left text-xs text-mute">
            <th className="py-1.5 pr-3 font-normal">Scenario</th>
            {columns.map((n) => (
              <th key={n} className="w-12 py-1.5 text-center font-normal">
                <button onClick={() => viewAt(viewVersion === n ? null : n)} aria-pressed={viewVersion === n}
                  className={`rounded-ctl px-1.5 font-mono hover:text-ink ${viewVersion === n ? "bg-line-strong text-ink" : ""}`}>{label(n)}</button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {scenarios.map((sc) => {
            const h = tests[sc.id]?.history ?? {};
            return (
              <tr key={sc.id} className="border-b border-line hover:bg-raised">
                <td className="max-w-0 py-1 pr-3">
                  <button onClick={() => { select(sc.id); setDetail("eval"); }} className="block w-full truncate text-left" title={sc.title}>
                    <span className="mr-2 font-mono text-xs text-mute">{sc.id}</span>{sc.title}
                  </button>
                </td>
                {columns.map((n, i) => <td key={n} className="py-1 text-center"><Cell run={h[n]} before={i ? h[columns[i - 1]] : undefined} /></td>)}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
