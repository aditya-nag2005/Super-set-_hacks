import { useState } from "react";
import { redact } from "../lib/redact";
import { useRun } from "../store";
import CopyButton from "./CopyButton";

export default function EventsPanel() {
  const log = useRun((s) => s.log);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const shown = log.map((e, i) => ({ e, i })).filter(({ e }) => !q || `${e.type} ${e.stage} ${JSON.stringify(e.data)}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-3 border-b border-line px-4 py-2">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter by type, test id or file" aria-label="Filter events" className="select min-w-0 flex-1 font-mono" />
        <span className="font-mono text-xs text-mute">{shown.length}/{log.length}</span>
        <CopyButton text={() => JSON.stringify(shown.map(({ e }) => redact(e)), null, 2)} label="Copy JSON" />
      </div>
      <ul className="min-h-0 flex-1 overflow-y-auto font-mono text-xs">
        {!shown.length && <li className="p-8 text-center font-sans text-sm text-mute">{log.length ? "Nothing matches." : "Raw server events appear here. Useful while connecting the backend."}</li>}
        {shown.reverse().map(({ e, i }) => (
          <li key={i} className="border-b border-line">
            <button onClick={() => setOpen(open === i ? null : i)} aria-expanded={open === i} className="grid w-full grid-cols-[36px_170px_minmax(0,1fr)] gap-3 px-4 py-1.5 text-left hover:bg-raised">
              <span className="text-mute">{i + 1}</span><span className={e.type === "run_failed" || e.type === "defect_detected" ? "text-bad" : ""}>{e.type}</span>
              <span className="truncate text-mute">{JSON.stringify(redact(e.data))}</span>
            </button>
            {open === i && <pre className="overflow-x-auto bg-side px-4 py-3">{JSON.stringify(redact(e), null, 2)}</pre>}
          </li>
        ))}
      </ul>
    </div>
  );
}
