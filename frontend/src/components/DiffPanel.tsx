import { useState } from "react";
import { applyChanges, finishRun } from "../services/source";
import { patchKey, useRun } from "../store";
import { FAMILY_NAMES, type Patch } from "../types";
import CopyButton from "./CopyButton";
import Icon from "./Icon";
import PatchDiff from "./PatchDiff";

const STEP: Record<string, string> = {
  queued: "queued", writing: "writing the fix", checking: "checking it in a safe copy", ready: "ready", failed: "no usable fix this round", applying: "applying",
};

/** Live view of what Darwin is diagnosing or fixing right now. */
function FixingNow() {
  const { fixing, activity, status } = useRun();
  if (status !== "diagnosing" && status !== "repairing") return null;
  const list = Object.values(fixing);
  return (
    <section aria-label="Fixing now" className="enter mb-4 rounded-box border border-wait/40 bg-wait-bg p-3">
      <div className="flex items-center gap-2 text-[13px]">
        <span className="size-2 shrink-0 animate-pulse rounded-full bg-wait" />
        <span className="font-semibold">{status === "diagnosing" ? "Diagnosing" : "Fixing now"}</span>
        <span className="min-w-0 truncate text-mute" title={activity?.message}>{activity?.message ?? "Starting…"}</span>
      </div>
      {list.length > 0 && (
        <ul className="mt-2 space-y-1.5" aria-label="Repair strategies">
          {list.map((p) => {
            const live = p.state === "running" || p.state === "retrying";
            const tone = p.state === "ready" ? "text-ok" : p.state === "failed" ? "text-bad" : live ? "text-wait" : "text-faint";
            return (
              <li key={p.repair_family} className="flex items-center gap-3 text-[13px]">
                <Icon name={p.state === "ready" ? "pass" : p.state === "failed" ? "fail" : live ? "run" : "wait"} className={`${tone} ${live ? "animate-pulse" : ""}`} />
                <span className="w-44 shrink-0 font-medium">{FAMILY_NAMES[p.repair_family ?? ""] ?? p.repair_family}</span>
                <span className={`min-w-0 truncate ${tone}`} title={p.message}>
                  {STEP[p.step ?? ""] ?? p.state}{p.attempt && p.attempt > 1 ? ` · attempt ${p.attempt}` : ""}{p.state === "retrying" ? " · retrying" : ""}
                </span>
                <span className="ml-auto shrink-0 font-mono text-xs text-mute">{p.scenario_ids?.length ?? 0} tests</span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

const STATE: Record<NonNullable<Patch["state"]>, [string, string]> = {
  proposed: ["text-wait", "proposed"],
  applied: ["text-ok", "applied in a safe copy"],
  skipped: ["text-mute", "skipped"],
};

export default function DiffPanel() {
  const { patches: livePatches, patch, pending: livePending, selection, decision, decisionError, status: liveStatus, iteration, toggle, viewVersion, patchesByIteration } = useRun();
  const [viewKey, setViewKey] = useState<string | null>(null);
  // viewing an older version: its fixes, read-only
  const pinned = viewVersion != null;
  if (viewVersion === 0) return <div className="flex h-full items-center justify-center px-8 text-center text-mute">v0 is the agent as Darwin found it: no fixes applied yet. Pick a later version to see its fixes.</div>;
  const patches = pinned ? patchesByIteration[viewVersion] ?? [] : livePatches;
  const pending = pinned ? null : livePending;
  const status = pinned ? "complete" : liveStatus;
  const list = patches.length ? patches : !pinned && patch ? [patch] : [];
  if (!list.length) {
    if (status === "diagnosing" || status === "repairing") return <div className="h-full overflow-y-auto p-4"><FixingNow /></div>;
    return <div className="flex h-full items-center justify-center px-8 text-center text-mute">No fix yet. Proposed fixes appear here as soon as the repair step produces them.</div>;
  }

  const shown = list.find((p) => patchKey(p) === viewKey) ?? list[0];
  const awaiting = status === "awaiting_approval" && !!pending;
  const chosen = list.filter((p) => selection[patchKey(p)]).length;
  const busy = decision === "sending" || decision === "sent";

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        <FixingNow />
        <div className="mb-3 flex items-baseline gap-2">
          <h3 className="title mr-auto">{awaiting ? "Proposed fixes" : "Fixes"} · iteration {list[0].iteration ?? iteration}</h3>
          <span className="text-xs text-mute">{list.length} repair{list.length === 1 ? "" : "s"}, one per repair strategy</span>
        </div>
        <ul className="mb-4 space-y-2" aria-label="Fixes">
          {list.map((p) => {
            const key = patchKey(p);
            const [color, word] = STATE[awaiting ? "proposed" : p.state ?? "proposed"];
            const name = FAMILY_NAMES[p.repair_family ?? ""] ?? "Fix";
            return (
              <li key={key} className={`enter rounded-box border ${shown === p ? "border-line-strong bg-raised" : "border-line"}`}>
                <div className="flex items-start gap-3 px-3 py-2.5">
                  {awaiting && (
                    <input type="checkbox" checked={!!selection[key]} onChange={() => toggle(key)} disabled={busy}
                      aria-label={`Apply ${name}: ${p.summary}`} className="mt-1 size-4 shrink-0 accent-[#43bd88]" />
                  )}
                  <button onClick={() => setViewKey(key)} aria-pressed={shown === p} className="min-w-0 flex-1 text-left">
                    <span className="flex items-center gap-2 text-xs">
                      <span className="tag text-ink">{name}</span>
                      <span className={color}>{awaiting ? (selection[key] ? "will be applied" : "will be skipped") : word}</span>
                    </span>
                    <span className="mt-1 block font-medium">{p.summary}</span>
                    <span className="block truncate font-mono text-xs text-mute" title={p.files.join("\n")}>{p.files.join(", ")}</span>
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
        {awaiting && pending?.failed?.length ? (
          <p className="mb-4 text-xs text-bad">No usable fix this round for {pending.failed.map((f) => FAMILY_NAMES[f.repair_family] ?? f.repair_family).join(", ")}. It is tried again next iteration.</p>
        ) : null}
        <div className="mb-3 flex items-start gap-3">
          <div className="mr-auto min-w-0">
            <h4 className="title">{shown.summary}</h4>
            {shown.explanation && <p className="m-0 mt-1 text-[13px] text-mute">{shown.explanation}</p>}
          </div>
          <CopyButton text={shown.diff} label="Copy patch" />
        </div>
        <PatchDiff diff={shown.diff} />
      </div>
      {awaiting && (
        <div role="region" aria-label="Apply changes" className="flex shrink-0 items-center gap-3 border-t border-line bg-side px-4 py-3">
          <p className="m-0 mr-auto text-[13px]">
            {decision === "error" ? <span className="text-bad">{decisionError}</span>
              : busy ? "Sending your choice…"
              : `${chosen} of ${list.length} fixes selected. Applied fixes are retested; anything still failing comes back next iteration.`}
          </p>
          <button onClick={() => void finishRun()} disabled={busy} className="btn border border-line-strong">Finish without applying</button>
          <button onClick={() => void applyChanges()} disabled={!chosen || busy} className="btn-primary">
            Apply {chosen} change{chosen === 1 ? "" : "s"}
          </button>
        </div>
      )}
    </div>
  );
}
