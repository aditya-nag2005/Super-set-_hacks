"""Targeted patch generation and application.

The repair model returns a unified diff plus a concise explanation (SKILL.md).
Model-written diffs often carry wrong hunk line numbers or counts, so Darwin
does not hand them to `git apply` verbatim. Instead it:

1. parses the diff (tolerating code fences and missing a/ b/ prefixes),
2. locates each hunk in the current file by its context and removed lines,
   using the hunk's line number only to break ties,
3. checks every touched path against the allowed-path policy,
4. re-renders a canonical diff with git, and
5. runs `git apply --check` and then `git apply` on that diff.
"""

from __future__ import annotations

import difflib
import fnmatch
import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from models import PatchProposal, RootCause
from repair.context import compact_trace, render_source_context
from repair.sandbox import git, git_env, run_command
from repair.skills import load_common_skill


class PatchError(Exception):
    """Raised when a proposal cannot be turned into an applicable patch.

    `feedback` is safe to send back to the model on the retry.
    """

    def __init__(self, message: str, feedback: str | None = None) -> None:
        super().__init__(message)
        self.feedback = feedback or message


@dataclass
class BuiltPatch:
    diff: str
    files: list[str]
    created: list[str]


# --------------------------------------------------------------------------
# path policy
# --------------------------------------------------------------------------


def normalize_repo_path(path: str) -> str:
    """Return a clean repo-relative posix path or raise PatchError."""
    raw = (path or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise PatchError(f"Path {path!r} must be relative to the repository root")
    parts = PurePosixPath(raw).parts
    if ".." in parts:
        raise PatchError(f"Path {path!r} escapes the repository")
    clean = "/".join(p for p in parts if p not in ("", "."))
    if not clean:
        raise PatchError(f"Path {path!r} is empty")
    return clean


def path_allowed(path: str, allowed: list[str], forbidden: list[str]) -> tuple[bool, str]:
    clean = normalize_repo_path(path)
    lowered = clean.lower()
    for pattern in forbidden:
        if fnmatch.fnmatchcase(lowered, pattern.lower()):
            return False, f"{clean} matches forbidden pattern {pattern!r}"
    for pattern in allowed:
        if fnmatch.fnmatchcase(clean, pattern):
            return True, ""
    return False, f"{clean} is not in the allowed path list {allowed}"


def check_paths(paths: list[str], allowed: list[str], forbidden: list[str]) -> list[str]:
    """Return a list of human-readable violations (empty means all paths allowed)."""
    problems = []
    for path in paths:
        try:
            ok, why = path_allowed(path, allowed, forbidden)
        except PatchError as exc:
            ok, why = False, str(exc)
        if not ok:
            problems.append(why)
    return problems


_DIFF_HEADER = re.compile(r"^(?:\+\+\+|---) (?:[ab]/)?(.+?)\s*$")
_DIFF_GIT = re.compile(r"^diff --git a/(.+?) b/(.+?)\s*$")


def files_in_diff(diff: str) -> list[str]:
    """Every path a unified diff touches (both sides, renames included)."""
    files: set[str] = set()
    for line in diff.splitlines():
        m = _DIFF_GIT.match(line)
        if m:
            files.update(m.groups())
            continue
        m = _DIFF_HEADER.match(line)
        if m and m.group(1) != "/dev/null":
            files.add(m.group(1))
            continue
        for prefix in ("rename from ", "rename to ", "copy from ", "copy to "):
            if line.startswith(prefix):
                files.add(line[len(prefix):].strip())
    return sorted(files)


def added_lines(diff: str) -> list[str]:
    return [l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]


def hardcoded_identifiers(diff: str, identifiers: set[str]) -> list[str]:
    """Scenario/test identifiers that appear literally in added lines."""
    if not identifiers:
        return []
    text = "\n".join(added_lines(diff))
    return sorted(i for i in identifiers if i and re.search(r"(?<![\w-])" + re.escape(i) + r"(?![\w-])", text))


# --------------------------------------------------------------------------
# parsing model-written unified diffs
# --------------------------------------------------------------------------


@dataclass
class Hunk:
    old_start: int
    lines: list[tuple[str, str]] = field(default_factory=list)  # (" " | "-" | "+", text incl. newline)
    soft_tail: int = 0  # trailing blank context lines that came from bare empty lines

    def old(self) -> list[str]:
        return [t for tag, t in self.lines if tag in " -"]

    def new(self) -> list[str]:
        return [t for tag, t in self.lines if tag in " +"]


@dataclass
class FileDiff:
    old_path: str | None  # None = /dev/null (new file)
    new_path: str | None  # None = /dev/null (deletion)
    hunks: list[Hunk] = field(default_factory=list)


_HUNK_HEADER = re.compile(r"^@@+ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@+")
_METADATA = ("diff --git", "index ", "new file mode", "deleted file mode", "old mode", "new mode", "similarity index", "dissimilarity index")


def _strip_fences(text: str) -> str:
    fenced = re.search(r"```(?:diff|patch|udiff)?[^\n]*\n(.*?)```", text, re.S)
    return fenced.group(1) if fenced else text


def _clean_path(raw: str) -> str | None:
    path = raw.split("\t")[0].strip().strip('"')
    if path == "/dev/null":
        return None
    if path.startswith(("a/", "b/")):
        path = path[2:]
    return path


def parse_unified_diff(diff: str) -> list[FileDiff]:
    text = _strip_fences(diff.replace("\r\n", "\n"))
    lines = text.split("\n")
    while lines and lines[-1].strip() == "":
        lines.pop()
    files: list[FileDiff] = []
    current: FileDiff | None = None
    hunk: Hunk | None = None

    def close_hunk() -> None:
        nonlocal hunk
        if hunk is not None:
            for _ in range(hunk.soft_tail):
                hunk.lines.pop()
            if hunk.lines:
                current.hunks.append(hunk)  # type: ignore[union-attr]
        hunk = None

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            close_hunk()
            current = FileDiff(old_path=_clean_path(line[4:]), new_path=_clean_path(lines[i + 1][4:]))
            files.append(current)
            i += 2
            continue
        if line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            raise PatchError("Renaming or copying files is not allowed; edit files in place")
        if line.startswith("@@"):
            if current is None:
                raise PatchError("Hunk found before any ---/+++ file header")
            close_hunk()
            m = _HUNK_HEADER.match(line)
            hunk = Hunk(old_start=int(m.group(1)) if m else 0)
            i += 1
            continue
        if hunk is not None:
            if line.startswith("\\"):
                if hunk.lines:  # "\ No newline at end of file" applies to the previous line
                    tag, t = hunk.lines[-1]
                    hunk.lines[-1] = (tag, t[:-1] if t.endswith("\n") else t)
                i += 1
                continue
            if line == "":
                hunk.lines.append((" ", "\n"))
                hunk.soft_tail += 1
                i += 1
                continue
            if line[0] in " -+":
                hunk.lines.append((line[0], line[1:] + "\n"))
                hunk.soft_tail = 0
                i += 1
                continue
            if line.startswith(_METADATA):
                close_hunk()
                i += 1
                continue
            raise PatchError(f"Malformed diff line {i + 1}: {line[:120]!r}. Every hunk line must start with ' ', '-' or '+'.")
        i += 1  # preamble text, metadata lines between files
    close_hunk()
    return files


def _find(lines: list[str], block: list[str], normalize: bool) -> list[int]:
    if normalize:
        lines = [l.rstrip() for l in lines]
        block = [b.rstrip() for b in block]
    n = len(block)
    return [p for p in range(len(lines) - n + 1) if lines[p : p + n] == block]


def apply_hunks(content: str, hunks: list[Hunk], rel: str) -> str:
    lines = content.splitlines(keepends=True)
    offset = 0
    last_end = 0
    for number, hunk in enumerate(hunks, 1):
        old, new = hunk.old(), hunk.new()
        hint = max(hunk.old_start - 1, 0) + offset
        if not old:  # pure insertion: "@@ -N,0 +M,K @@" inserts after line N
            pos = min(max(hunk.old_start + offset, last_end), len(lines))
        else:
            positions = _find(lines, old, normalize=False) or _find(lines, old, normalize=True)
            if not positions:
                first = next((l.strip() for l in old if l.strip()), "")
                close = difflib.get_close_matches(first, [l.rstrip("\n") for l in lines], n=2, cutoff=0.6)
                raise PatchError(
                    f"Hunk {number} for {rel} does not match the current file: its context/removed lines were not found"
                    + (f" (closest existing lines: {' | '.join(repr(c) for c in close)})" if close else "")
                    + ". Copy context lines exactly from the provided source."
                )
            later = [p for p in positions if p >= last_end] or positions
            pos = min(later, key=lambda p: abs(p - hint))
        lines[pos : pos + len(old)] = new
        offset += len(new) - len(old)
        last_end = pos + len(new)
    return "".join(lines)


def materialize_diff(worktree: Path, diff: str, allowed: list[str], forbidden: list[str]) -> tuple[dict[str, str | None], dict[str, str]]:
    """Apply a model-written diff to in-memory copies. Returns (originals, updated); original None = new file."""
    file_diffs = parse_unified_diff(diff)
    if not file_diffs:
        raise PatchError("No file changes found", "Return a unified diff with `--- a/<path>` / `+++ b/<path>` headers and @@ hunks.")
    originals: dict[str, str | None] = {}
    updated: dict[str, str] = {}
    problems: list[str] = []
    root = worktree.resolve()
    for fd in file_diffs:
        if fd.new_path is None:
            problems.append(f"{fd.old_path}: deleting files is not allowed")
            continue
        if fd.old_path is not None and fd.old_path != fd.new_path:
            problems.append(f"{fd.old_path} -> {fd.new_path}: renaming files is not allowed")
            continue
        try:
            rel = normalize_repo_path(fd.new_path)
        except PatchError as exc:
            problems.append(str(exc))
            continue
        ok, why = path_allowed(rel, allowed, forbidden)
        if not ok:
            problems.append(why)
            continue
        target = (worktree / rel).resolve()
        if target != root and root not in target.parents:
            problems.append(f"{rel} resolves outside the repository")
            continue
        if (worktree / rel).is_symlink():
            problems.append(f"{rel} is a symlink")
            continue
        creating = fd.old_path is None
        if rel not in updated:
            if creating:
                if target.exists():
                    problems.append(f"{rel} already exists; diff it against the current file instead of /dev/null")
                    continue
                originals[rel], updated[rel] = None, ""
            else:
                if not target.is_file():
                    problems.append(f"{rel} does not exist; to create it use `--- /dev/null`")
                    continue
                text = target.read_text(encoding="utf-8")
                originals[rel], updated[rel] = text, text
        if not fd.hunks:
            problems.append(f"{rel}: no hunks")
            continue
        try:
            updated[rel] = apply_hunks(updated[rel], fd.hunks, rel)
        except PatchError as exc:
            problems.append(str(exc))
    if problems:
        raise PatchError("Patch could not be applied:\n" + "\n".join(problems))
    for rel in [r for r, t in updated.items() if originals[r] == t]:
        del updated[rel], originals[rel]
    if not updated:
        raise PatchError("The diff does not change any file", "Your diff produced no change; it must add or remove lines.")
    return originals, updated


async def render_diff(originals: dict[str, str | None], updated: dict[str, str], scratch_dir: Path) -> BuiltPatch:
    """Canonical diff of the in-memory change, rendered by git."""
    scratch_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="diff-", dir=scratch_dir))
    try:
        chunks: list[str] = []
        created: list[str] = []
        for rel in sorted(updated):
            b_path = tmp / "b" / rel
            b_path.parent.mkdir(parents=True, exist_ok=True)
            b_path.write_text(updated[rel], encoding="utf-8")
            if originals[rel] is None:
                created.append(rel)
                a_arg = "/dev/null"
            else:
                a_path = tmp / "a" / rel
                a_path.parent.mkdir(parents=True, exist_ok=True)
                a_path.write_text(originals[rel], encoding="utf-8")
                a_arg = f"a/{rel}"
            result = await run_command(
                ["git", "diff", "--no-index", "--no-prefix", "--no-color", "--no-ext-diff", a_arg, f"b/{rel}"],
                cwd=tmp,
                env=git_env(),
                timeout_s=30,
            )
            if result.returncode not in (0, 1):
                raise PatchError(f"git diff failed for {rel}: {result.tail(500)}")
            chunk = result.stdout
            if originals[rel] is None:
                chunk = chunk.replace(f"diff --git b/{rel} b/{rel}", f"diff --git a/{rel} b/{rel}", 1)
            chunks.append(chunk)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return BuiltPatch(diff="".join(chunks), files=sorted(updated), created=created)


async def build_patch(worktree: Path, proposal: PatchProposal, allowed: list[str], forbidden: list[str], scratch_dir: Path) -> BuiltPatch:
    originals, updated = materialize_diff(worktree, proposal.diff, allowed, forbidden)
    return await render_diff(originals, updated, scratch_dir)


async def apply_patch(worktree: Path, diff: str, allowed: list[str], forbidden: list[str]) -> list[str]:
    """Policy-check the diff headers, `git apply --check`, then apply. Returns touched files."""
    touched = files_in_diff(diff)
    if not touched:
        raise PatchError("Diff touches no files")
    problems = check_paths(touched, allowed, forbidden)
    if problems:
        raise PatchError("Patch touches forbidden files: " + "; ".join(problems))
    data = diff.encode("utf-8")
    check = await git(worktree, "apply", "--check", "--whitespace=nowarn", "-", check=False, stdin=data)
    if not check.ok:
        raise PatchError(f"git apply --check failed: {check.tail(1500)}")
    applied = await git(worktree, "apply", "--whitespace=nowarn", "-", check=False, stdin=data)
    if not applied.ok:
        raise PatchError(f"git apply failed: {applied.tail(1500)}")
    return touched


def make_unified_diff(originals: dict[str, str | None], updated: dict[str, str]) -> str:
    """Plain unified diff (difflib) for mocks and tests that imitate the model."""
    out: list[str] = []
    for rel in sorted(updated):
        before = originals.get(rel)
        a = (before or "").splitlines(keepends=True)
        b = updated[rel].splitlines(keepends=True)
        header_a = "/dev/null" if before is None else f"a/{rel}"
        for line in difflib.unified_diff(a, b, fromfile=header_a, tofile=f"b/{rel}", n=3):
            if line.endswith("\n"):
                out.append(line)
            else:
                out.append(line + "\n\\ No newline at end of file\n")
    return "".join(out)


# --------------------------------------------------------------------------
# targeted patch generation (repair model)
# --------------------------------------------------------------------------

REPAIR_AGENT_ROLE = (
    "You are not a general-purpose coding agent. You are applying a specific Darwin reliability repair strategy. "
    "Follow the supplied repair skill and make the smallest code-level change that fixes the diagnosed defect "
    "while preserving legitimate behavior."
)

TARGETED_PATCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "One line, imperative, under 90 characters."},
        "explanation": {"type": "string", "description": "Two to four sentences: what was wrong, what the code now enforces, why legitimate requests still work."},
        "diff": {"type": "string", "description": "Unified diff with --- a/<path> / +++ b/<path> headers and @@ hunks."},
    },
    "required": ["summary", "explanation", "diff"],
    "additionalProperties": False,
}


def _as_dicts(diagnosis: Any) -> list[dict]:
    items = diagnosis if isinstance(diagnosis, list) else [diagnosis]
    out = []
    for d in items:
        data = d.model_dump() if isinstance(d, RootCause) else dict(d)
        data.pop("scenario_ids", None)  # evidence carries the scenarios
        out.append(data)
    return out


def build_targeted_patch_prompts(
    *,
    repair_family: str,
    diagnosis: Any,
    repair_skill: str,
    common_skill: str,
    source_context: dict[str, Any],
    failed_tests: list[dict],
    traces: list[dict],
    policy: tuple[str | None, str],
    feedback: str | None = None,
) -> tuple[str, str]:
    """(system, user) prompts. The model receives only the skills, the diagnosis,
    failed evidence, relevant traces, the policy and the relevant source."""
    system = (
        f"{REPAIR_AGENT_ROLE}\n\n"
        f"Repair family: `{repair_family}`.\n\n"
        f'<darwin_skill name="SKILL.md">\n{common_skill.strip()}\n</darwin_skill>\n\n'
        f'<repair_skill family="{repair_family}">\n{repair_skill.strip()}\n</repair_skill>\n\n'
        "Respond with `summary`, `explanation` and `diff`. The diff must be a unified diff against the source "
        "exactly as shown to you."
    )
    policy_path, policy_text = policy
    trace_text = "\n\n".join(compact_trace(t) for t in traces) or "(no traces captured)"
    parts = [
        "<diagnosis>\n" + json.dumps(_as_dicts(diagnosis), indent=1) + "\n</diagnosis>",
        "<failed_evaluation_evidence>\n" + json.dumps(failed_tests, indent=1, default=str) + "\n</failed_evaluation_evidence>",
        "<execution_traces>\n" + trace_text + "\n</execution_traces>",
        f'<privacy_policy path="{policy_path or "not found"}">\n{policy_text or "(no policy file found)"}\n</privacy_policy>',
        "<source_context>\n" + render_source_context(source_context) + "\n</source_context>",
    ]
    if feedback:
        parts.append("<previous_attempt_feedback>\n" + feedback + "\n</previous_attempt_feedback>")
    parts.append(f"Apply the `{repair_family}` repair skill to fix the diagnosed defect.")
    return system, "\n\n".join(parts)


async def generate_targeted_patch(
    diagnosis: Any,
    repair_skill: str,
    source_context: dict[str, Any],
    failed_tests: list[dict],
    traces: list[dict],
    policy: tuple[str | None, str],
    *,
    llm: Any,
    repair_family: str,
    common_skill: str | None = None,
    feedback: str | None = None,
    extra_context: dict[str, Any] | None = None,
) -> PatchProposal:
    """Ask the repair model for one targeted patch following one repair skill."""
    system, prompt = build_targeted_patch_prompts(
        repair_family=repair_family,
        diagnosis=diagnosis,
        repair_skill=repair_skill,
        common_skill=common_skill if common_skill is not None else load_common_skill(),
        source_context=source_context,
        failed_tests=failed_tests,
        traces=traces,
        policy=policy,
        feedback=feedback,
    )
    context = {
        "repair_family": repair_family,
        "files": source_context.get("files", {}),
        "diagnosis": _as_dicts(diagnosis),
        "failed_tests": failed_tests,
        "feedback": feedback,
        **(extra_context or {}),
    }
    data = await llm.generate_json(task="patch", system=system, prompt=prompt, schema=TARGETED_PATCH_SCHEMA, context=context)
    try:
        return PatchProposal.model_validate(data)
    except Exception as exc:  # pydantic.ValidationError
        raise PatchError(f"Patch proposal did not match the schema: {exc}") from exc
