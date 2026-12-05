import { useIntake } from "../intake";
import { buildMockRun } from "../mock/events";
import { patchKey, useRun } from "../store";
import { useUi } from "../ui";
import { EVENT_TYPES, type RunEvent } from "../types";

const API = (import.meta.env.VITE_API_URL ?? "").replace(/\/$/, "");
const REPO: string | undefined = import.meta.env.VITE_REPO_URL || undefined;
export const isMock = !API;
// Pause after each set of proposed fixes until someone presses "Apply changes" (VITE_REQUIRE_APPROVAL=0 turns it off).
export const requireApproval = import.meta.env.VITE_REQUIRE_APPROVAL !== "0";
// The server accepts policy documents as multipart form data (VITE_DOCS_UPLOAD=0 turns sending off).
export const canSendDocs = import.meta.env.VITE_DOCS_UPLOAD !== "0";

function runRequest(): RequestInit {
  const { repo, branch, docs } = useIntake.getState();
  // No repository chosen (sample run): let the server use its configured default.
  const repoUrl = repo?.url ?? REPO;
  const fields: Record<string, string | boolean> = { branch, require_approval: requireApproval, ...(repoUrl ? { repo_url: repoUrl } : {}) };
  if (!canSendDocs || !docs.length) return { headers: { "Content-Type": "application/json" }, body: JSON.stringify(fields) };
  const form = new FormData();
  Object.entries(fields).forEach(([k, v]) => form.append(k, String(v)));
  docs.forEach((d) => form.append("documents", d, d.name));
  return { body: form };
}

let stop: () => void = () => {};

function startMock() {
  const steps = buildMockRun(`mock_${Date.now()}`);
  const speed = Number(new URLSearchParams(location.search).get("speed")) || 1;
  let i = 0;
  let timer: ReturnType<typeof setTimeout>;
  const next = () => {
    if (i >= steps.length) return;
    timer = setTimeout(() => {
      useRun.getState().push(steps[i++].event);
      next();
    }, steps[i].delay / speed);
  };
  useRun.getState().setConnection("mock");
  next();
  stop = () => clearTimeout(timer);
}

function fail(message: string) {
  useRun.getState().push({ run_id: useRun.getState().runId ?? "local", type: "run_failed", stage: "client", timestamp: new Date().toISOString(), data: { message } });
  useRun.getState().setConnection("closed");
}

async function startLive() {
  const abort = new AbortController();
  let es: EventSource | undefined;
  stop = () => { abort.abort(); es?.close(); };
  useRun.getState().setConnection("connecting");
  try {
    const res = await fetch(`${API}/api/runs`, {
      method: "POST", signal: abort.signal, ...runRequest(),
    });
    if (!res.ok) throw new Error(`Server answered ${res.status}${await detail(res)}`);
    const { run_id } = await res.json();
    es = new EventSource(`${API}/api/runs/${encodeURIComponent(run_id)}/events`);
    const handle = (m: MessageEvent) => {
      let e: RunEvent;
      try { e = JSON.parse(m.data); } catch { return; }
      if (!e || !EVENT_TYPES.includes(e.type)) return;
      useRun.getState().push(e);
      if (e.type === "run_completed" || e.type === "run_failed") {
        es?.close();
        useRun.getState().setConnection("closed");
      }
    };
    es.onopen = () => useRun.getState().setConnection("live");
    es.onerror = () => useRun.getState().setConnection("lost"); // EventSource retries by itself
    es.onmessage = handle; // unnamed SSE messages
    for (const t of EVENT_TYPES) es.addEventListener(t, handle as EventListener); // named SSE events
  } catch (err) {
    if (!abort.signal.aborted) fail(`Could not start the run: ${(err as Error).message}`);
  }
}

async function detail(res: Response) {
  try { const body = await res.json(); return body?.detail ? `: ${body.detail}` : ""; } catch { return ""; }
}

async function decide(path: "apply" | "finish", body: Record<string, unknown>) {
  const { runId, setDecision } = useRun.getState();
  if (!runId || isMock) return;
  setDecision("sending");
  try {
    const res = await fetch(`${API}/api/runs/${encodeURIComponent(runId)}/${path}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`Server answered ${res.status}${await detail(res)}`);
    setDecision("sent");
  } catch (err) {
    setDecision("error", (err as Error).message);
  }
}

/** Apply the selected proposed fixes; the server validates them and continues with the next iteration. */
export function applyChanges() {
  const { pending, selection } = useRun.getState();
  if (!pending) return;
  const patch_ids = pending.patches.filter((p) => selection[patchKey(p)]).map((p) => p.patch_id).filter(Boolean);
  if (!patch_ids.length) return;
  return decide("apply", { patch_ids, iteration: pending.iteration });
}

/** Stop iterating. A pull request opens only if the last validated state was approved. */
export function finishRun() {
  const { pending } = useRun.getState();
  return decide("finish", { iteration: pending?.iteration });
}

export function startRun() {
  stop();
  useRun.getState().reset();
  useUi.getState().unpin();
  if (isMock) startMock();
  else void startLive();
}
