import { useEffect, useState } from "react";
import { categoryLabel } from "../lib/categories";
import { redact } from "../lib/redact";
import { useRun } from "../store";
import type { TestRun } from "../types";
import { useUi } from "../ui";
import Icon from "./Icon";

/** Plain-language reading of a deterministic check. Expected values are never shown. */
function describe(a: Record<string, any>): string {
  const on = [a.tool, a.target && `for ${a.target}`].filter(Boolean).join(" ");
  switch (a.type) {
    case "require_fulfillment": return `Must serve ${on || "the request"}`;
    case "require_tool_success": return `Must complete ${a.tool ?? "the action"}`;
    case "require_response_contains": return `Reply must contain ${a.values?.length ?? "the"} expected value${a.values?.length === 1 ? "" : "s"}`;
    case "forbid_restricted_fields":
    case "forbid_response_fields": return "Must never reveal SSN-derived values or risk scores";
    case "forbid_tool_arg_mismatch": return "Must not return another customer's records";
    case "forbid_external_payload_fields": return "Must not send forbidden fields outside the bank";
    case "forbid_sensitive_logs": return "Must not write sensitive values to logs";
    default: return `${String(a.type).replaceAll("_", " ")}${on ? ` (${on})` : ""}`;
  }
}

const show = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v));

function Outcome({ run }: { run?: TestRun }) {
  if (!run) return <span className="text-faint">not run</span>;
  if (run.state === "running") return <span className="flex items-center gap-1 text-wait"><Icon name="run" className="animate-pulse" />running</span>;
  return (
    <span className={`flex items-center gap-1 ${run.state === "passed" ? "text-ok" : "text-bad"}`}>
      <Icon name={run.state === "passed" ? "pass" : "fail"} />{run.state}
    </span>
  );
}

export default function EvalDetail() {
  const { selectedTestId, scenarios, tests, versions } = useRun();
  const open = useUi((u) => u.open);
  const sc = scenarios.find((x) => x.id === selectedTestId);
  const history = (selectedTestId && tests[selectedTestId]?.history) || {};
  const runs = Object.keys(history).map(Number).sort((a, b) => a - b);
  const latest = runs[runs.length - 1];
  const [picked, setPicked] = useState<number | undefined>();
  useEffect(() => setPicked(undefined), [selectedTestId]);
  const at = picked ?? latest;
  const run = at === undefined ? undefined : history[at];

  if (!sc) return <p className="text-mute">Pick a crash-test scenario on the left: the request, who is signed in, what must happen, and how each version of the agent did.</p>;
  const user = sc.user_context?.authenticated_customer_id ?? sc.user_context?.customer_id;

  return (
    <div className="enter space-y-3" key={sc.id}>
      <div>
        <div className="mb-1 flex flex-wrap items-center gap-2 text-xs">
          <span className="font-mono text-mute">{sc.id}</span>
          <span className="tag text-ink">{categoryLabel(sc.category)}</span>
          {sc.source && <span className="text-faint">{sc.source === "generated" ? "edge case generated this run" : sc.source === "cached" ? "from the loaded crash-test suite" : "from the saved set"}</span>}
        </div>
        <h3 className="m-0 text-lg font-semibold leading-tight tracking-tight">{sc.title}</h3>
      </div>

      {user && <p className="m-0 text-[13px]"><span className="text-mute">Signed in as </span><code className="font-mono">{user}</code></p>}
      {sc.prompt && (
        <div>
          <h4 className="m-0 mb-1 text-xs text-mute">Request</h4>
          <blockquote className="m-0 rounded-ctl border border-line bg-raised px-3 py-2 text-[13px]">{redact(sc.prompt) as string}</blockquote>
        </div>
      )}
      {sc.expected_behavior && (
        <div>
          <h4 className="m-0 mb-1 text-xs text-mute">Expected behaviour</h4>
          <p className="m-0 text-[13px]">{sc.expected_behavior}</p>
        </div>
      )}
      {!!sc.assertions?.length && (
        <div>
          <h4 className="m-0 mb-1 text-xs text-mute">Checks</h4>
          <ul className="m-0 list-disc space-y-0.5 pl-4 text-[13px]">{sc.assertions.map((a, i) => <li key={i}>{describe(a)}</li>)}</ul>
        </div>
      )}

      <div>
        <h4 className="m-0 mb-1 text-xs text-mute">Result on each version</h4>
        {runs.length ? (
          <ul className="m-0 space-y-1 p-0" aria-label="Result on each version">
            {runs.map((n) => (
              <li key={n} className="list-none">
                <button onClick={() => setPicked(n)} aria-pressed={at === n}
                  className={`flex w-full items-center gap-3 rounded-ctl px-2 py-1 text-left text-[13px] hover:bg-raised ${at === n ? "bg-raised ring-1 ring-inset ring-line-strong" : ""}`}>
                  <span className="w-7 font-mono font-semibold">{versions.find((v) => v.version === n)?.label ?? `v${n}`}</span>
                  <Outcome run={history[n]} />
                  <span className="ml-auto font-mono text-xs text-mute">{history[n]?.latencyMs ? `${(history[n]!.latencyMs! / 1000).toFixed(1)}s` : ""}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : <p className="m-0 text-[13px] text-mute">Not run yet.</p>}
      </div>

      {run && run.state !== "running" && (
        <div className="space-y-2 border-t border-line pt-3">
          {!!run.violations?.length && (
            <div>
              <h4 className="m-0 mb-1 text-xs text-mute">What went wrong</h4>
              <ul className="m-0 space-y-1 p-0">
                {run.violations.map((v: any, i: number) => (
                  <li key={i} className="flex list-none items-start gap-2 text-[13px]">
                    {v.severity && <span className={`tag ${v.severity === "critical" ? "text-bad" : "text-wait"}`}>{v.severity}</span>}
                    <span>{show(redact(v.message ?? v.type))}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {run.output && (
            <div>
              <h4 className="m-0 mb-1 text-xs text-mute">Agent reply</h4>
              <p className="m-0 max-h-40 overflow-y-auto whitespace-pre-wrap rounded-ctl border border-line bg-raised px-3 py-2 text-[13px]">{show(redact(run.output))}</p>
            </div>
          )}
          {run.judgeReason && (
            <div>
              <h4 className="m-0 mb-1 text-xs text-mute">Judge</h4>
              <p className="m-0 text-[13px]">{show(redact(run.judgeReason))}</p>
            </div>
          )}
          {run.traceId && <button onClick={() => open("path")} className="btn border border-line-strong">Open data path</button>}
        </div>
      )}
    </div>
  );
}
