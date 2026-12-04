import { useRun } from "../store";
import CopyButton from "./CopyButton";
import PatchDiff from "./PatchDiff";

export default function DiffPanel() {
  const { patch, patchState } = useRun();
  if (!patch) return <div className="flex h-full items-center justify-center px-8 text-center text-mute">No fix yet. The patch appears here as soon as the repair step produces one.</div>;
  return (
    <div className="h-full overflow-y-auto p-4">
      <div className="mb-3 flex items-start gap-3">
        <div className="mr-auto">
          <h3 className="title">{patch.summary}</h3>
          <p className="text-xs text-mute">Attempt {patch.iteration} of 3 · {patch.files.length} files · <span className={patchState === "applied" ? "text-ok" : "text-wait"}>{patchState === "applied" ? "applied in a safe copy" : "applying"}</span></p>
        </div>
        <CopyButton text={patch.diff} label="Copy patch" />
      </div>
      <PatchDiff diff={patch.diff} />
    </div>
  );
}
