import { useIntake } from "../intake";
import { canSendDocs, isMock, startRun } from "../services/source";
import { useRun } from "../store";
import { useUi } from "../ui";
import type { Status } from "../types";
import Icon from "./Icon";
import Mark from "./Mark";

const STAGES: [Status, string][] = [
  ["generating", "Generate"], ["evaluating", "Evaluate"], ["diagnosing", "Diagnose"],
  ["repairing", "Repair"], ["validating", "Validate"], ["pr_creating", "Pull request"],
];

export default function TopBar() {
  const { status, failedStage, error, connection, pending, activity, evalSet, runId, versions } = useRun();
  const openView = useUi((u) => u.open);
  const { repo, branch, docs, sample } = useIntake();
  const repoName = isMock || !repo ? "banking-agent" : repo.name;
  const files = `${docs.length} document${docs.length === 1 ? "" : "s"}`;
  // Never let sample or partial results pass as an analysis of what the user gave us.
  const notice = sample || !repo ? null
    : isMock ? `Demo mode: these results are from the sample banking agent. ${repo.owner}/${repo.name} and your ${files} were not analysed.`
    : !canSendDocs && docs.length ? `Your ${files} were not sent: the server cannot receive documents yet.` : null;
  const busy = !["idle", "complete", "failed"].includes(status);
  // Waiting for "Apply changes" is part of the repair stage.
  const stageOf = (s?: Status) => (s === "awaiting_approval" ? "repairing" : s);
  const at = status === "complete" ? STAGES.length : STAGES.findIndex(([s]) => s === stageOf(status === "failed" ? failedStage : status));
  const link = isMock ? ["Mock data", "text-wait border-wait/40"] : {
    idle: ["Not started", "text-mute border-line"], mock: ["Mock", "text-wait border-wait/40"], connecting: ["Connecting", "text-wait border-wait/40"],
    live: ["Live", "text-ok border-ok/40"], lost: ["Retrying connection", "text-bad border-bad/40"], closed: ["Stream closed", "text-mute border-line"],
  }[connection];

  return (
    <header className="border-b border-line">
      <div className="flex h-[68px] items-center gap-5 px-4">
        <a href="#/" title="Back to home" className="flex items-center gap-3 rounded-ctl">
          <Mark />
          <h1 className="m-0 text-[28px] font-bold leading-none tracking-[-0.035em]">Darwin</h1>
        </a>
        <span className="h-6 w-px bg-line" />
        <span className="hidden whitespace-nowrap font-mono text-[13px] text-mute lg:inline">{repoName} <span className="text-ink">@ {isMock ? "main" : branch}</span></span>
        {docs.length > 0 && <span className="hidden whitespace-nowrap text-xs text-mute 2xl:inline" title={docs.map((d) => d.name).join("\n")}>{files} attached</span>}
        {evalSet && (
          <span className="hidden whitespace-nowrap rounded-ctl border border-line px-2 py-0.5 text-xs text-mute xl:inline" title={`${runId ?? ""}${evalSet.note ? ` · ${evalSet.note}` : ""}`}>
            {evalSet.visible} edge cases · {evalSet.source === "generated" ? "generated this run" : evalSet.source === "cached" ? "crash-test suite loaded" : "saved set"}{evalSet.documents?.length ? ` · ${evalSet.documents.length} policy doc${evalSet.documents.length === 1 ? "" : "s"}` : ""} · {evalSet.hidden} held out{versions.length > 1 ? ` · ${versions[versions.length - 1].label}` : ""}
          </span>
        )}

        <ol className="ml-auto flex items-center" aria-label="Pipeline">
          {STAGES.map(([id, name], i) => {
            const state = status === "failed" && i === at ? "failed" : i < at ? "done" : i === at ? "active" : "next";
            const color = { done: "text-ok", active: "text-wait", failed: "text-bad", next: "text-faint" }[state];
            const icon = ({ done: "pass", active: "run", failed: "fail", next: "wait" } as const)[state];
            const current = state === "active" || state === "failed";
            return (
              <li key={id} aria-current={state === "active" ? "step" : undefined} title={name} className="flex items-center text-xs">
                {i > 0 && <span className={`mx-2 h-px w-3 ${i <= at ? "bg-ok/60" : "bg-line-strong"}`} />}
                <Icon name={icon} className={color} label={`${name}: ${state}`} />
                {/* Narrow screens keep only the current step's name. */}
                <span className={`ml-1.5 whitespace-nowrap ${current ? "font-semibold text-ink" : `hidden 2xl:inline ${state === "done" ? "text-ink" : "text-mute"}`}`}>{id === "repairing" && status === "awaiting_approval" ? "Review fixes" : name}</span>
              </li>
            );
          })}
        </ol>

        <span role="status" title={isMock ? "Every value on screen is invented" : undefined} className={`whitespace-nowrap rounded-ctl border px-2.5 py-1 text-xs ${link[1]}`}>{link[0]}</span>
        <button onClick={startRun} disabled={busy} className="btn-primary whitespace-nowrap">
          {busy ? "Crash-testing…" : status === "idle" ? "Start crash test" : "Run again"}
          {!busy && <kbd className="!border-bg/25 !text-bg/60">R</kbd>}
        </button>
      </div>
      {notice && <p role="note" className="m-0 border-t border-wait/30 bg-wait-bg px-4 py-2 text-[13px] text-wait">{notice}</p>}
      {(status === "generating" || status === "diagnosing" || status === "repairing") && activity && activity.state !== "done" && (
        <p role="status" className="m-0 flex items-center gap-2 border-t border-wait/30 bg-wait-bg px-4 py-1.5 text-[13px] text-wait">
          <span className="size-1.5 shrink-0 animate-pulse rounded-full bg-wait" />
          <span className="min-w-0 truncate">{activity.message}</span>
        </p>
      )}
      {status === "awaiting_approval" && pending && (
        <p role="status" className="m-0 flex items-center gap-3 border-t border-wait/30 bg-wait-bg px-4 py-2 text-[13px] text-wait">
          <span className="mr-auto">Darwin proposed {pending.patches.length} fix{pending.patches.length === 1 ? "" : "es"} (iteration {pending.iteration}). Nothing is applied until you choose.</span>
          <button onClick={() => openView("diff")} className="btn border border-wait/40 text-wait">Review and apply</button>
        </p>
      )}
      {error && <p role="alert" className="border-t border-bad/40 bg-bad/10 px-4 py-2 text-bad">{error}</p>}
    </header>
  );
}
