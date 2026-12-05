import { useId, useRef, useState, type DragEvent, type FormEvent } from "react";
import Icon from "../components/Icon";
import { addFiles, DOC_TYPES, parseRepo, useIntake } from "../intake";
import { canSendDocs, isMock, startRun } from "../services/source";

const size = (n: number) => (n < 1024 * 1024 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`);

function go() {
  startRun();
  location.hash = "#/app";
}

export default function Intake() {
  const saved = useIntake.getState();
  const [link, setLink] = useState(saved.repo?.url ?? "");
  const [branch, setBranch] = useState(saved.branch);
  const [docs, setDocs] = useState<File[]>(saved.docs);
  const [errors, setErrors] = useState<{ link?: string; docs?: string[] }>({});
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const id = useId();

  const add = (list: FileList | null) => {
    if (!list) return;
    const { files, rejected } = addFiles(docs, Array.from(list));
    setDocs(files);
    setErrors((e) => ({ ...e, docs: rejected }));
  };
  const drop = (e: DragEvent) => { e.preventDefault(); setOver(false); add(e.dataTransfer.files); };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const { repo, error } = parseRepo(link);
    setErrors({ link: error, docs: [] });
    if (!repo) return;
    useIntake.getState().set({ repo, branch: repo.branch ?? (branch.trim() || "main"), docs, sample: false });
    go();
  };
  const sample = () => { useIntake.getState().set({ repo: undefined, branch: "main", docs: [], sample: true }); go(); };

  return (
    <form id="scan" className="lp-intake" onSubmit={submit} noValidate>
      <div className="lp-row">
        <label className="lp-field lp-grow" htmlFor={`${id}-repo`}>
          <span>GitHub repository</span>
          <input id={`${id}-repo`} value={link} onChange={(e) => { setLink(e.target.value); setErrors((x) => ({ ...x, link: undefined })); }}
            placeholder="https://github.com/your-org/your-agent" autoComplete="off" spellCheck={false}
            aria-invalid={!!errors.link} aria-describedby={errors.link ? `${id}-link-error` : undefined} />
        </label>
        <label className="lp-field lp-branch" htmlFor={`${id}-branch`}>
          <span>Branch</span>
          <input id={`${id}-branch`} value={branch} onChange={(e) => setBranch(e.target.value)} spellCheck={false} />
        </label>
      </div>
      {errors.link && <p id={`${id}-link-error`} role="alert" className="lp-error">{errors.link}</p>}

      <div className={`lp-drop ${over ? "is-over" : ""} ${errors.docs?.length ? "is-bad" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={drop}>
        <div>
          <strong>Company policies <span className="lp-opt">optional</span></strong>
          <p>Upload your privacy, security, or compliance policies. Darwin uses them to generate organization-specific crash tests and evaluate whether your agent follows those rules.</p>
          <p className="lp-examples">For example: internal privacy policy, data-handling policy, access-control policy, approval requirements, external-data-sharing rules, compliance procedures. PDF, DOCX, MD or TXT, up to 10 files of 10 MB.</p>
        </div>
        <button type="button" className="lp-btn lp-ghost" onClick={() => input.current?.click()}>Choose files</button>
        <input ref={input} type="file" multiple hidden accept={DOC_TYPES.join(",")} onChange={(e) => { add(e.target.files); e.target.value = ""; }} />
      </div>
      {docs.length > 0 && (
        <ul className="lp-files">
          {docs.map((f) => (
            <li key={`${f.name}-${f.size}`}>
              <span className="lp-file-name" title={f.name}>{f.name}</span>
              <span className="lp-file-size">{size(f.size)}</span>
              <button type="button" aria-label={`Remove ${f.name}`} onClick={() => setDocs(docs.filter((x) => x !== f))}><Icon name="fail" /></button>
            </li>
          ))}
        </ul>
      )}
      {errors.docs?.map((m) => <p key={m} role="alert" className="lp-error">{m}</p>)}

      <div className="lp-actions">
        <button type="submit" className="lp-btn lp-solid">Crash-test an agent</button>
        <button type="button" className="lp-btn lp-ghost" onClick={sample}>Try the sample agent</button>
      </div>
      <p className="lp-cta-note">Connect a repository and optionally upload your company policies. Darwin generates edge cases, runs them against the agent, finds where it breaks, and repairs the defects.</p>
      {(isMock || !canSendDocs) && (
        <p className="lp-note">
          {isMock ? "Demo mode: nothing is uploaded, and results come from a built-in sample banking agent."
            : "The connected server cannot receive documents yet, so only the repository link is sent."}
        </p>
      )}
    </form>
  );
}
