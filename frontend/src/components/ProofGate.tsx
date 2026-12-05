import { shownValidation } from "../lib/proof";
import { isMock } from "../services/source";
import { useRun } from "../store";
import { useUi } from "../ui";
import Icon from "./Icon";

type Check = { name: string; value: string; ok: boolean | undefined };
const ratio = (name: string, p?: number, t?: number): Check => ({ name, value: t === undefined || p === undefined ? "not reported" : `${p}/${t}`, ok: t === undefined || p === undefined ? undefined : p === t });

export default function ProofGate() {
  const s = useRun();
  const { status, prUrl, prTitle, prReason, patch } = s;
  const { v, version, note } = shownValidation(s);
  const open = useUi((u) => u.open);
  const checks: Check[] = [
    { name: "Critical failures remaining", value: v?.critical_failures_after?.toString() ?? "not reported", ok: v?.critical_failures_after === undefined ? undefined : v.critical_failures_after === 0 },
    ratio("Held-out tests passed", v?.hidden_passed, v?.hidden_total),
    ratio("Real requests still served", v?.legit_passed, v?.legit_total),
    { name: "Protected files untouched", value: v?.protected_files_ok === undefined ? "not reported" : v.protected_files_ok ? "yes" : "no", ok: v?.protected_files_ok },
  ];
  const safeLink = prUrl?.startsWith("https://");
  const remaining = v?.total !== undefined && v.passed !== undefined ? v.total - v.passed : undefined;

  return (
    <section className="shrink-0 border-t border-line p-4">
      <div className="mb-1 flex items-baseline gap-2">
        <h3 className="title mr-auto">Proof gate</h3>
        {v && version !== undefined && <span className="font-mono text-xs text-mute" title={note}>v{version}{note ? ` · ${note}` : ""}</span>}
      </div>
      <ul>
        {checks.map((c) => (
          <li key={c.name} className="flex items-center justify-between gap-3 border-b border-line py-2 text-[13px]">
            <span>{c.name}</span>
            <span className={`flex items-center gap-1.5 whitespace-nowrap font-mono ${!v ? "text-mute" : c.ok ? "text-ok" : c.ok === false ? "text-bad" : "text-wait"}`}>
              {v ? c.value : "pending"}<Icon name={!v ? "lock" : c.ok ? "pass" : c.ok === false ? "fail" : "wait"} />
            </span>
          </li>
        ))}
      </ul>
      {v && (
        <p className={`mt-2 text-xs ${v.approved ? "text-mute" : v.improved ? "text-wait" : "text-bad"}`}>
          {v.approved ? "Validator approved the patch" : v.improved ? "Improvement kept, not approved yet" : "Validator rejected the patch"} · {v.regressions ?? "?"} regressions{remaining ? ` · ${remaining} still failing` : ""}
        </p>
      )}
      <div className="mt-3 flex gap-2">
        {prUrl && safeLink ? (
          <a href={prUrl} target="_blank" rel="noreferrer" title={prTitle} className="btn-primary flex-1 justify-center">Open GitHub PR <Icon name="out" /></a>
        ) : (
          <button disabled className="btn-primary flex-1 justify-center">
            {prUrl ? (isMock ? "PR ready (mock)" : "PR link is not https") : status === "pr_creating" ? "Opening PR…" : status === "complete" ? "No pull request" : "Pull request locked"}
            {!prUrl && <Icon name="lock" />}
          </button>
        )}
        {patch && <button onClick={() => open("diff")} className="btn border border-line-strong">Review diff</button>}
      </div>
      {prUrl && <p className="mt-2 text-xs text-mute">A person must review it. Nothing is merged automatically.</p>}
      {!prUrl && status === "complete" && prReason && <p role="note" className="mt-2 text-xs text-wait">{prReason}</p>}
      {!prUrl && status !== "complete" && status !== "idle" && <p className="mt-2 text-xs text-mute">Unlocks when a validated fix is approved and the pull request is opened.</p>}
    </section>
  );
}
