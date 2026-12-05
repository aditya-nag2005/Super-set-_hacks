import { categoryLabel } from "../lib/categories";
import { useFilters, useRows, useShownRows } from "../lib/rows";
import { useRun } from "../store";
import { useUi } from "../ui";
import Icon from "./Icon";

const ICON = {
  passed: ["pass", "text-ok", "Passed"], failed: ["fail", "text-bad", "Failed"], running: ["run", "text-wait animate-pulse", "Running"],
  fixing: ["run", "text-wait animate-pulse", "Fixing"], queued: ["wait", "text-faint", "Waiting"],
} as const;

export default function TestList() {
  const { selectedTestId, select, phase, validation: live, viewVersion, validations } = useRun();
  const validation = viewVersion != null ? validations[viewVersion] : live;
  const setDetail = useUi((u) => u.setDetail);
  const { status, severity, set } = useFilters();
  const all = useRows();
  const shown = useShownRows();

  return (
    <aside className="flex min-h-0 flex-col border-r border-line bg-side">
      <div className="panel-head">
        <h2 className="title whitespace-nowrap">{viewVersion != null ? `Crash tests · v${viewVersion}` : phase === "validation" ? "Retesting" : "Crash tests"}</h2>
        <span className="mr-auto font-mono text-xs text-mute">{shown.length}/{all.length}</span>
        <select aria-label="Filter by status" className="select" value={status} onChange={(e) => set({ status: e.target.value })}>
          <option value="all">Any state</option><option value="failed">Failed</option><option value="passed">Passed</option><option value="running">Running</option><option value="fixing">Being fixed</option>
        </select>
        <select aria-label="Filter by severity" className="select" value={severity} onChange={(e) => set({ severity: e.target.value })}>
          <option value="all">Any risk</option><option value="critical">Critical</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option>
        </select>
      </div>
      <ul className="min-h-0 flex-1 space-y-0.5 overflow-y-auto p-2">
        {shown.map(({ sc, run, state, fixed, fix }) => {
          const [icon, color, word] = ICON[state];
          return (
            <li key={sc.id} className="enter">
              <button onClick={() => { select(sc.id); setDetail("eval"); }} aria-pressed={selectedTestId === sc.id}
                className={`flex w-full items-start gap-2.5 rounded-ctl px-2.5 py-2 text-left hover:bg-raised ${selectedTestId === sc.id ? "bg-raised ring-1 ring-inset ring-line-strong" : ""}`}>
                <Icon name={icon} label={word} className={`mt-[3px] ${color}`} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate" title={sc.title}>{sc.title}</span>
                  <span className="block truncate text-xs text-mute"><span className="font-mono">{sc.id}</span> · {categoryLabel(sc.category)}{run?.latencyMs ? ` · ${(run.latencyMs / 1000).toFixed(1)}s` : ""}</span>
                </span>
                {fixed ? <span className="tag text-ok">fixed</span>
                  : fix ? <span className={`tag ${fix.label === "no fix yet" ? "text-bad" : fix.label === "fix ready" ? "text-ok" : "text-wait"} ${fix.live ? "animate-pulse" : ""}`}>{fix.label}</span>
                  : state === "failed" && sc.severity && <span className="tag text-bad">{sc.severity}</span>}
              </button>
            </li>
          );
        })}
        {!shown.length && <li className="px-3 py-8 text-center text-mute">{all.length ? "No crash tests match these filters." : "No crash tests yet."}</li>}
      </ul>
      <p className="flex items-center gap-2 border-t border-line px-4 py-3 text-xs text-mute">
        <Icon name="lock" />
        <span>Held-out tests stay hidden{validation?.hidden_total !== undefined && <span className="text-ink">: {validation.hidden_passed}/{validation.hidden_total} passed</span>}</span>
      </p>
    </aside>
  );
}
