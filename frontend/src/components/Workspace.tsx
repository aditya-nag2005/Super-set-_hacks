import { useEffect } from "react";
import { useRun } from "../store";
import { useUi, VIEWS } from "../ui";
import DiffPanel from "./DiffPanel";
import EventsPanel from "./EventsPanel";
import MapPanel from "./MapPanel";
import TracePanel from "./TracePanel";
import VersionsPanel from "./VersionsPanel";

export default function Workspace() {
  const { view, open, auto } = useUi();
  const defects = useRun((s) => s.defects.length);
  const files = useRun((s) => s.patches.length || (s.patch ? 1 : 0));
  const status = useRun((s) => s.status);
  useEffect(() => {
    if (status === "repairing" || status === "awaiting_approval") auto("diff");
    if (status === "validating") auto("path");
  }, [status, files, auto]);
  const versionList = useRun((s) => s.versions);
  const viewVersion = useRun((s) => s.viewVersion);
  const viewAt = useRun((s) => s.viewAt);
  const versions = versionList.length;
  const count: Record<string, number> = { map: defects, diff: files, versions };

  return (
    <section className="flex min-h-0 min-w-0 flex-col">
      <div className="panel-head">
        <div role="tablist" aria-label="Views" className="segment">
          {VIEWS.map(([id, name], i) => (
            <button key={id} role="tab" aria-selected={view === id} onClick={() => open(id)} title={`${name} (${i + 1})`}>
              {name}{count[id] ? <span className="ml-1.5 font-mono text-xs text-mute">{count[id]}</span> : null}
            </button>
          ))}
        </div>
        {versions > 1 && (
          <div role="group" aria-label="Agent version" className="segment ml-auto">
            <button aria-pressed={viewVersion === null} onClick={() => viewAt(null)} title="Follow the live run">Live</button>
            {versionList.map((v) => (
              <button key={v.version} aria-pressed={viewVersion === v.version} onClick={() => viewAt(v.version)} className="font-mono"
                title={`${v.label} · ${v.commit.slice(0, 7)}${v.metrics ? ` · ${v.metrics.passed}/${v.metrics.total} passed` : ""}`}>
                {v.label}
              </button>
            ))}
          </div>
        )}
      </div>
      <div role="tabpanel" className="min-h-0 flex-1">
        {view === "path" ? <TracePanel /> : view === "map" ? <MapPanel /> : view === "diff" ? <DiffPanel /> : view === "versions" ? <VersionsPanel /> : <EventsPanel />}
      </div>
    </section>
  );
}
