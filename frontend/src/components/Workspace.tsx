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
  const versions = useRun((s) => s.versions.length);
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
      </div>
      <div role="tabpanel" className="min-h-0 flex-1">
        {view === "path" ? <TracePanel /> : view === "map" ? <MapPanel /> : view === "diff" ? <DiffPanel /> : view === "versions" ? <VersionsPanel /> : <EventsPanel />}
      </div>
    </section>
  );
}
