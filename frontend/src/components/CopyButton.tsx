import { useState } from "react";
import Icon from "./Icon";

export default function CopyButton({ text, label }: { text: string | (() => string); label: string }) {
  const [state, setState] = useState<"idle" | "done" | "failed">("idle");
  const copy = async () => {
    try { await navigator.clipboard.writeText(typeof text === "function" ? text() : text); setState("done"); }
    catch { setState("failed"); }
    setTimeout(() => setState("idle"), 1600);
  };
  return (
    <button onClick={copy} className="btn shrink-0 text-mute hover:text-ink">
      <Icon name={state === "done" ? "pass" : "copy"} className={state === "done" ? "text-ok" : ""} />
      <span aria-live="polite">{state === "done" ? "Copied" : state === "failed" ? "Copy blocked" : label}</span>
    </button>
  );
}
