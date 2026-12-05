import { useEffect, useRef } from "react";
import { useShownRows } from "../lib/rows";
import { startRun } from "../services/source";
import { useRun } from "../store";
import { useUi, VIEWS } from "../ui";

const LIST = [["R", "Start a crash test"], ["J / K", "Next or previous test"], ["F", "Next failure"], ["1 to 5", "Switch view"], ["?", "Show this list"], ["Esc", "Close"]];

export default function Shortcuts() {
  const { help, setHelp, open } = useUi();
  const rows = useShownRows();
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { if (help) ref.current?.showModal(); else ref.current?.close(); }, [help]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || (e.target as HTMLElement).closest?.("input, select, textarea, dialog")) return;
      const s = useRun.getState();
      const at = rows.findIndex((r) => r.sc.id === s.selectedTestId);
      const k = e.key.toLowerCase();
      const view = VIEWS[Number(k) - 1];
      if (view) open(view[0]);
      else if (k === "?") setHelp(true);
      else if (k === "r" && ["idle", "complete", "failed"].includes(s.status)) startRun();
      else if ((k === "j" || k === "k") && rows.length) s.select(rows[at < 0 ? 0 : (at + (k === "j" ? 1 : -1) + rows.length) % rows.length].sc.id);
      else if (k === "f" && s.defects.length) {
        const failed = s.defects.map((d) => d.test_id);
        s.select(failed[(failed.indexOf(s.selectedTestId ?? "") + 1) % failed.length]);
      } else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [rows, open, setHelp]);

  return (
    <dialog ref={ref} onClose={() => setHelp(false)} className="m-auto w-80 rounded-box border border-line-strong bg-raised p-5 text-ink backdrop:bg-black/60">
      <h2 className="title mb-3">Keyboard shortcuts</h2>
      <dl className="grid grid-cols-[80px_1fr] gap-y-2">{LIST.map(([k, d]) => <div key={k} className="contents"><dt><kbd>{k}</kbd></dt><dd className="m-0">{d}</dd></div>)}</dl>
      <form method="dialog" className="mt-4 text-right"><button className="btn border border-line-strong">Close</button></form>
    </dialog>
  );
}
