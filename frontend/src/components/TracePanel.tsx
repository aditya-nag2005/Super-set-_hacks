import { Handle, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import { useEffect, useState } from "react";
import { redact } from "../lib/redact";
import { useRun } from "../store";
import type { Phase, TraceStep } from "../types";
import CopyButton from "./CopyButton";
import Icon from "./Icon";

const statusOf = (s: TraceStep) => s.status ?? (s.metadata?.status as TraceStep["status"]) ?? (s.type === "failure" ? "violation" : "ok");
const KIND: Record<string, string> = { user: "User", model: "Model", tool: "Tool", policy: "Policy check", external: "External API", failure: "Leak", response: "Response" };

type StepNode = Node<{ step: TraceStep; dim: boolean; active: boolean }, "step">;

function Step({ data: { step, dim, active } }: NodeProps<StepNode>) {
  const st = statusOf(step);
  const style = st === "violation" ? "border-bad/70 bg-bad-bg" : st === "blocked" ? "border-ok/70 bg-ok-bg" : "border-line-strong bg-raised";
  return (
    <div className={`w-[340px] rounded-box border px-3.5 py-2.5 ${style} ${dim ? "opacity-70" : ""} ${active ? "ring-2 ring-ink ring-offset-2 ring-offset-bg" : ""}`}>
      <Handle type="target" position={Position.Top} />
      <div className="flex items-center justify-between text-xs text-mute">
        <span>{KIND[step.type] ?? step.type}</span>
        {st !== "ok" && <span className={`flex items-center gap-1 ${st === "violation" ? "text-bad" : "text-ok"}`}><Icon name={st === "violation" ? "fail" : "pass"} />{st}</span>}
      </div>
      <div className="truncate font-medium">{step.name}</div>
      {step.metadata?.file && <div className="truncate font-mono text-xs text-mute">{step.metadata.file} · {step.metadata.function}</div>}
      <Handle type="source" position={Position.Bottom} />
    </div>
  );
}
const nodeTypes = { step: Step };

const show = (v: unknown) => (v === undefined || v === null ? undefined : typeof v === "string" ? v : JSON.stringify(v));

export default function TracePanel() {
  const { selectedTestId, tests, traces, phase, viewVersion } = useRun();
  const test = selectedTestId ? tests[selectedTestId] : undefined;
  const pinned = viewVersion != null ? test?.history?.[viewVersion] : undefined;
  const hasAfter = viewVersion == null && !!test?.current?.traceId;
  const [view, setView] = useState<Phase>("baseline");
  const [stepId, setStepId] = useState<string | null>(null);
  useEffect(() => { setView(hasAfter ? "validation" : "baseline"); setStepId(null); }, [selectedTestId, hasAfter]);

  const traceId = viewVersion != null ? pinned?.traceId : (view === "validation" ? test?.current : test?.baseline)?.traceId;
  const steps = (traceId && traces[traceId]) || [];
  const hasViolation = steps.some((s) => statusOf(s) === "violation");
  const picked = steps.find((s) => s.id === stepId) ?? steps.find((s) => statusOf(s) !== "ok");

  const nodes: StepNode[] = steps.map((step, i) => ({
    id: step.id, type: "step", position: { x: 0, y: i * 112 },
    data: { step, dim: hasViolation && statusOf(step) === "ok" && step.type !== "user", active: picked?.id === step.id },
  }));
  const fields: string[] | undefined = steps.map((s) => s.metadata?.leaked_fields).find(Boolean);
  const lastLeak = steps.map(statusOf).lastIndexOf("violation");
  const edges: Edge[] = steps.slice(1).map((step, i) => {
    const leak = statusOf(step) === "violation";
    const stopped = statusOf(steps[i]) === "blocked";
    return {
      id: `${steps[i].id}-${step.id}`, source: steps[i].id, target: step.id, animated: leak, className: leak ? "leak" : stopped ? "stopped" : "",
      label: leak && i + 1 === lastLeak && fields ? `leaks ${fields.join(", ")}` : stopped ? "restricted data stopped" : undefined,
    };
  });

  const rows = (picked ? [
    ["rule", picked.metadata?.rule], ["input", show(redact(picked.input))], ["output", show(redact(picked.output))],
    ["source", picked.metadata?.file ? `${picked.metadata.file} :: ${picked.metadata.function}` : undefined],
  ] : []).filter(([, v]) => v) as [string, string][];

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="relative min-h-0 flex-1">
        {viewVersion != null && selectedTestId && (
          <span className="absolute right-4 top-3 z-10 rounded-ctl border border-line-strong bg-side px-2.5 py-1 font-mono text-xs">v{viewVersion}</span>
        )}
        {hasAfter && (
          <div className="segment absolute right-4 top-3 z-10">
            {(["baseline", "validation"] as Phase[]).map((p) => (
              <button key={p} onClick={() => setView(p)} aria-pressed={view === p}>{p === "baseline" ? "Before" : "After fix"}</button>
            ))}
          </div>
        )}
        {steps.length ? (
          <ReactFlow key={`${traceId}-${steps.length}`} nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView fitViewOptions={{ padding: { top: hasAfter ? "64px" : "20px", bottom: "20px", x: 0.08 }, maxZoom: 1.15 }}
            nodesDraggable={false} nodesConnectable={false} minZoom={0.4} onNodeClick={(_, n) => setStepId(n.id)} />
        ) : (
          <div className="flex h-full items-center justify-center px-8 text-center text-mute">
            {selectedTestId ? (phase === "validation" && view === "validation" ? "Waiting for the retest trace…" : "No trace received for this test yet.") : (
              <div className="max-w-sm">
                <p className="mb-1 text-base text-ink">Follow private data through the agent</p>
                <p>Start a crash test, then pick a scenario. Each step it took appears here, with any leak marked in red.</p>
              </div>
            )}
          </div>
        )}
      </div>
      {picked && (
        <div className="max-h-48 shrink-0 overflow-y-auto border-t border-line bg-side px-4 py-3">
          <div className="mb-2 flex items-center gap-2">
            <h3 className="title mr-auto truncate">{picked.name}</h3>
            {picked.metadata?.file && <CopyButton text={picked.metadata.file} label="Path" />}
            <CopyButton text={() => JSON.stringify(redact(picked), null, 2)} label="Step JSON" />
          </div>
          <dl className="grid grid-cols-[64px_1fr] gap-x-3 gap-y-1 font-mono text-xs">
            {rows.map(([k, v]) => <div key={k} className="contents"><dt className="text-mute">{k}</dt><dd className="m-0 break-words">{v}</dd></div>)}
          </dl>
        </div>
      )}
    </div>
  );
}
