import { Handle, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import { buildMap, type MapNode, type MapState } from "../lib/mindmap";
import { useRun } from "../store";
import { useUi } from "../ui";

const STYLE: Record<MapState, [string, string, string]> = {
  open: ["border-bad/70 bg-bad-bg", "text-bad", "open"], fixing: ["border-wait/70 bg-wait-bg", "text-wait", "retesting"],
  fixed: ["border-ok/70 bg-ok-bg", "text-ok", "fixed"], ok: ["border-line-strong bg-raised", "text-mute", ""],
};
const STROKE: Record<MapState, string> = { open: "#ff6b60", fixing: "#e5a63f", fixed: "#43bd88", ok: "#55534a" };

type N = Node<MapNode & { active: boolean }, "map">;

function Branch({ data: d }: NodeProps<N>) {
  const [box, text, word] = STYLE[d.state];
  const code = d.kind === "function";
  const width = d.kind === "repo" ? "w-[160px]" : d.kind === "defect" ? "w-[250px]" : "w-[215px]";
  return (
    <div title={d.title} className={`${width} rounded-box border px-3 py-2 ${box} ${d.active ? "ring-2 ring-ink ring-offset-2 ring-offset-bg" : ""} ${d.testId ? "cursor-pointer" : ""}`}>
      <Handle type="target" position={Position.Left} />
      <div className={`${d.kind === "defect" ? "line-clamp-2" : "truncate"} ${code ? "font-mono text-[13px]" : d.kind === "repo" ? "text-base font-semibold" : "text-[13px] font-medium"}`}>{d.title}</div>
      <div className="flex justify-between gap-2 text-xs text-mute"><span className="truncate">{d.sub ?? (d.kind === "passing" ? "no leak" : d.kind)}</span><span className={text}>{word}</span></div>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}
const nodeTypes = { map: Branch };

export default function MapPanel() {
  const s = useRun();
  const open = useUi((u) => u.open);
  const map = buildMap(s);
  if (!map.nodes.length) return <div className="flex h-full items-center justify-center px-8 text-center text-mute">The map grows as crash tests finish: repository, function, then each agent failure.</div>;

  const nodes: N[] = map.nodes.map((n) => ({ id: n.id, type: "map", position: { x: n.x, y: n.y }, data: { ...n, active: !!n.testId && n.testId === s.selectedTestId } }));
  const edges: Edge[] = map.edges.map((e) => ({ id: `${e.from}>${e.to}`, source: e.from, target: e.to, style: { stroke: STROKE[e.state], strokeWidth: 1.75 } }));

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1">
        <ReactFlow key={nodes.length} nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView fitViewOptions={{ padding: "20px", maxZoom: 1.1 }}
          nodesDraggable={false} nodesConnectable={false} minZoom={0.3}
          onNodeClick={(_, n) => { const id = (n.data as unknown as MapNode).testId; if (id) { s.select(id); open("path"); } }} />
      </div>
      <p className="border-t border-line px-4 py-2 text-xs text-mute">Repository → function → agent failure. Click a failure to follow its data path. Scroll to zoom, drag to move.</p>
    </div>
  );
}
