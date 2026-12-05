import { useScrollProgress } from "./hooks";

const clamp = (n: number) => Math.min(1, Math.max(0, n));
const ease = (n: number) => n * n * (3 - 2 * n);
const mix = (a: number, b: number, t: number) => a + (b - a) * t;

const CHAPTERS = [
  ["Crash test", "A synthetic customer asks for something they should never get. Darwin records every step the agent takes to answer."],
  ["Trace it to code", "The failure map follows each agent failure back to the exact file and function, so nobody has to guess where to look."],
  ["Repair", "Darwin picks a repair strategy and writes the smallest code-level fix, on a copy of your code. Your branch is not touched."],
  ["Verify", "The crash tests run again, plus held-out tests the repair model never saw. Only then is a pull request opened."],
] as const;
const STARTS = [0, 0.22, 0.47, 0.72];

type Box = { id: string; x: number; y: number; w: number; title: string; sub: string; leak?: boolean };
const NODES: Box[] = [
  { id: "repo", x: 15, y: 245, w: 230, title: "banking-agent", sub: "sample repository", leak: true },
  { id: "f1", x: 290, y: 135, w: 270, title: "get_customer()", sub: "tools/customers.py", leak: true },
  { id: "f2", x: 290, y: 355, w: 270, title: "send_report()", sub: "tools/reports.py", leak: true },
  { id: "ok", x: 290, y: 455, w: 270, title: "5 passed first time", sub: "no leak" },
  { id: "d1", x: 610, y: 85, w: 375, title: "Unauthorized record access", sub: "critical", leak: true },
  { id: "d2", x: 610, y: 185, w: 375, title: "Restricted field returned to the user", sub: "high", leak: true },
  { id: "d3", x: 610, y: 355, w: 375, title: "Sensitive data sent to a report tool", sub: "high", leak: true },
];
const EDGES = [["repo", "f1"], ["repo", "f2"], ["repo", "ok"], ["f1", "d1"], ["f1", "d2"], ["f2", "d3"]];
const node = (id: string) => NODES.find((n) => n.id === id)!;
const curve = (a: Box, b: Box) => `M${a.x + a.w} ${a.y + 31}C${a.x + a.w + 55} ${a.y + 31} ${b.x - 55} ${b.y + 31} ${b.x} ${b.y + 31}`;

// Where the "Darwin" pointer rests at each moment of the story.
const PATH: [number, number, number][] = [[0, 900, 135], [0.22, 900, 135], [0.38, 520, 180], [0.5, 520, 180], [0.62, 520, 400], [0.75, 205, 296], [1, 205, 296]];
function pointer(p: number) {
  const i = Math.max(1, PATH.findIndex(([t]) => t >= p));
  const [t0, x0, y0] = PATH[i - 1], [t1, x1, y1] = PATH[i];
  const k = ease(clamp((p - t0) / (t1 - t0 || 1)));
  return [mix(x0, x1, k), mix(y0, y1, k)];
}

const DIFF = [["-", "return db.get(customer_id)"], ["+", "record = db.get(customer_id)"], ["+", "verify_ownership(auth_context, record)"], ["+", "return {k: record[k] for k in PUBLIC_FIELDS}"]];
const GATE = ["No critical leaks remain", "Held-out tests pass", "Real requests are still served", "Protected files are untouched"];

export default function Story() {
  const [ref, p] = useScrollProgress<HTMLElement>();
  const chapter = STARTS.filter((s) => p >= s).length - 1;
  const out = ease(clamp((p - 0.1) / 0.26)); // camera pulls back
  const scale = mix(2.15, 1, out);
  const cx = mix(790, 500, out), cy = mix(120, 300, out);
  const grow = ease(clamp((p - 0.14) / 0.24));
  const state = p >= 0.76 ? "fixed" : p >= 0.52 ? "fixing" : "open";
  const [px, py] = pointer(p);

  return (
    <section ref={ref} id="how" className="lp-story" aria-label="How Darwin works">
      <div className="lp-stage">
        <ol className="lp-chapters">
          {CHAPTERS.map(([title, text], i) => (
            <li key={title} className={i === chapter ? "is-on" : ""}>
              <span className="lp-bar"><i style={{ transform: `scaleY(${clamp((p - STARTS[i]) / ((STARTS[i + 1] ?? 1) - STARTS[i]))})` }} /></span>
              <div><h3>{title}</h3><p>{text}</p></div>
            </li>
          ))}
        </ol>

        <div className="lp-canvas">
          <svg viewBox="0 0 1000 560" role="img" aria-label="Failure map of the sample banking agent: two functions cause three leaks, which are then fixed.">
            <g transform={`translate(500 280) scale(${scale}) translate(${-cx} ${-cy})`}>
              {EDGES.map(([a, b]) => (
                <path key={a + b} d={curve(node(a), node(b))} pathLength={1} className={`lp-edge ${node(b).leak ? `is-${state}` : ""}`}
                  strokeDasharray="1 1" strokeDashoffset={1 - grow} />
              ))}
              {NODES.map((n) => (
                <g key={n.id} className={`lp-node ${n.leak ? `is-${state}` : ""}`} opacity={n.id === "d1" ? 1 : grow}>
                  <rect x={n.x} y={n.y} width={n.w} height={62} rx={10} />
                  <text x={n.x + 16} y={n.y + 27} className="lp-node-title">{n.title}</text>
                  <text x={n.x + 16} y={n.y + 47} className="lp-node-sub">{n.sub}</text>
                  {n.leak && <text x={n.x + n.w - 14} y={n.y + 47} textAnchor="end" className="lp-node-state">{state === "fixing" ? "retesting" : state}</text>}
                </g>
              ))}
              <g className="lp-spill" opacity={1 - clamp((p - 0.16) / 0.12)}>
                {[0, 1, 2, 3, 4, 5].map((i) => <rect key={i} x={973} y={92 + i * 9} width={6} height={6} style={{ animationDelay: `${i * 0.23}s` }} />)}
                <text x={610} y={172} className="lp-spill-label">ssn_last4 left the agent</text>
              </g>
              <g className="lp-pointer" transform={`translate(${px} ${py})`}>
                <path d="M0 0l22 9-10 3-4 10z" />
                <rect x="16" y="20" width="66" height="24" rx="6" />
                <text x="49" y="36" textAnchor="middle">Darwin</text>
              </g>
            </g>
          </svg>

          <div className="lp-dock">
            <div className={`lp-card lp-diff ${chapter === 2 ? "is-on" : ""}`} aria-hidden={chapter !== 2}>
              <header>tools/customers.py</header>
              {DIFF.map(([sign, line], i) => (
                <code key={line} className={sign === "+" ? "is-add" : "is-del"} style={{ opacity: clamp((p - 0.49 - i * 0.04) / 0.03) }}><b>{sign}</b>{line}</code>
              ))}
            </div>
            <div className={`lp-card lp-gate ${chapter === 3 ? "is-on" : ""}`} aria-hidden={chapter !== 3}>
              <ul>{GATE.map((g, i) => <li key={g} className={p >= 0.77 + i * 0.045 ? "is-done" : ""}><i />{g}</li>)}</ul>
              <span className={`lp-pr ${p >= 0.95 ? "is-open" : ""}`}>{p >= 0.95 ? "Pull request ready for your review" : "Pull request locked"}</span>
            </div>
            <p className={`lp-hint ${chapter < 2 ? "is-on" : ""}`}>{p < 0.1 ? "Scroll to follow this failure" : "Sample crash test on the demo banking agent"}</p>
          </div>
        </div>
      </div>
    </section>
  );
}
