import { create } from "zustand";

export type Repo = { owner: string; name: string; url: string; branch?: string };

export const DOC_TYPES = [".pdf", ".docx", ".md", ".txt"];
export const MAX_FILES = 10;
export const MAX_BYTES = 10 * 1024 * 1024;

export function parseRepo(input: string): { repo?: Repo; error?: string } {
  const text = input.trim();
  if (!text) return { error: "Paste the link to your agent's GitHub repository." };
  // A link like https://token@github.com/... would leak the token into logs and the run request.
  if (/^(https?:\/\/)?[^/]*@github\.com/i.test(text)) return { error: "Remove the username or token from the link." };
  const m = text.match(/^(?:https?:\/\/)?(?:www\.)?github\.com\/([\w.-]+)\/([\w.-]+?)(?:\.git)?(?:\/tree\/([^?#]+?))?\/?$/i);
  if (!m) return { error: "That is not a GitHub repository link. Use github.com/owner/repository." };
  const [, owner, name, branch] = m;
  return { repo: { owner, name, branch, url: `https://github.com/${owner}/${name}` } };
}

export function addFiles(current: File[], incoming: File[]) {
  const files = [...current];
  const rejected: string[] = [];
  for (const f of incoming) {
    if (!DOC_TYPES.some((t) => f.name.toLowerCase().endsWith(t))) rejected.push(`${f.name}: use PDF, DOCX, MD or TXT.`);
    else if (!f.size) rejected.push(`${f.name}: the file is empty.`);
    else if (f.size > MAX_BYTES) rejected.push(`${f.name}: larger than 10 MB.`);
    else if (files.some((x) => x.name === f.name && x.size === f.size)) continue;
    else if (files.length >= MAX_FILES) rejected.push(`${f.name}: only ${MAX_FILES} files per scan.`);
    else files.push(f);
  }
  return { files, rejected };
}

type Intake = { repo?: Repo; branch: string; docs: File[]; sample: boolean; set: (p: Partial<Omit<Intake, "set">>) => void };

/** What the user asked to have scanned. Files stay in memory only. */
export const useIntake = create<Intake>((set) => ({ branch: "main", docs: [], sample: true, set: (p) => set(p) }));
