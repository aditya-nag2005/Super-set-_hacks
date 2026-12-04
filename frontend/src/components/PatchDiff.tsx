import { Diff, Hunk, parseDiff } from "react-diff-view";
import CopyButton from "./CopyButton";

// parseDiff expects a "diff --git" header per file; MASTER.md's example omits it.
const withHeaders = (d: string) =>
  d.includes("diff --git") ? d : d.replace(/^--- a\/(.+)\n\+\+\+ b\/(.+)$/gm, "diff --git a/$1 b/$2\n--- a/$1\n+++ b/$2");

function parse(diff: string) {
  try { return parseDiff(withHeaders(diff)).filter((f) => f.hunks.length); } catch { return []; }
}

export default function PatchDiff({ diff }: { diff: string }) {
  const files = parse(diff);
  if (!files.length) return <pre className="overflow-x-auto rounded-box border border-line bg-side p-3 font-mono text-xs">{diff}</pre>;
  return (
    <div className="space-y-3">
      {files.map((f) => (
        <div key={f.newPath} className="enter overflow-x-auto rounded-box border border-line bg-side">
          <div className="flex items-center gap-2 border-b border-line py-1 pl-3 pr-1 font-mono text-xs">
            <span className="mr-auto">{f.newPath}</span><CopyButton text={f.newPath} label="Path" />
          </div>
          <Diff viewType="unified" diffType={f.type} hunks={f.hunks}>{(hunks) => hunks.map((h) => <Hunk key={h.content} hunk={h} />)}</Diff>
        </div>
      ))}
    </div>
  );
}
