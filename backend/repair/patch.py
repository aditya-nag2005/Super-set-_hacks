"""Patch generation + application.

The coding model returns targeted search/replace edits (structured output).
Darwin turns them into a real unified diff with git itself, checks the diff
against the allowed-path policy, runs `git apply --check`, then applies it.
Generating the diff locally avoids the most common failure of model-written
diffs (wrong hunk headers / context) while still producing a reviewable patch.
"""

from __future__ import annotations

import difflib
import fnmatch
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from models import FileEdit, PatchProposal
from repair.sandbox import git, run_command, git_env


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
    if any(p in ("..",) for p in parts):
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


# --------------------------------------------------------------------------
# building the diff
# --------------------------------------------------------------------------


def _closest_lines_hint(content: str, search: str) -> str:
    first = next((l for l in search.splitlines() if l.strip()), "")
    if not first:
        return ""
    candidates = difflib.get_close_matches(first, content.splitlines(), n=3, cutoff=0.5)
    if not candidates:
        return ""
    return " Closest existing lines: " + " | ".join(repr(c) for c in candidates)


def _resolve_inside(worktree: Path, rel: str) -> Path:
    target = (worktree / rel).resolve()
    root = worktree.resolve()
    if target != root and root not in target.parents:
        raise PatchError(f"Path {rel!r} resolves outside the repository")
    return target


def apply_edits_in_memory(worktree: Path, edits: list[FileEdit], allowed: list[str], forbidden: list[str]) -> tuple[dict[str, str | None], dict[str, str]]:
    """Apply edits to in-memory copies. Returns (originals, updated); original None = new file."""
    if not edits:
        raise PatchError("The proposal contains no edits", "Return at least one edit.")
    originals: dict[str, str | None] = {}
    updated: dict[str, str] = {}
    problems: list[str] = []
    for i, edit in enumerate(edits, 1):
        try:
            rel = normalize_repo_path(edit.file)
        except PatchError as exc:
            problems.append(f"edit {i}: {exc}")
            continue
        ok, why = path_allowed(rel, allowed, forbidden)
        if not ok:
            problems.append(f"edit {i}: {why}")
            continue
        path = _resolve_inside(worktree, rel)
        if path.is_symlink():
            problems.append(f"edit {i}: {rel} is a symlink")
            continue
        if rel not in updated:
            if path.exists():
                if not path.is_file():
                    problems.append(f"edit {i}: {rel} is not a regular file")
                    continue
                text = path.read_text(encoding="utf-8")
                originals[rel] = text
                updated[rel] = text
            else:
                originals[rel] = None
                updated[rel] = ""
        content = updated[rel]
        if edit.search == "":
            if originals[rel] is not None or content:
                problems.append(f"edit {i}: empty `search` is only allowed when creating a new file, but {rel} exists")
                continue
            updated[rel] = edit.replace
            continue
        count = content.count(edit.search)
        if count == 0:
            problems.append(
                f"edit {i}: `search` text was not found in {rel}. It must match the current file exactly, including indentation."
                + _closest_lines_hint(content, edit.search)
            )
            continue
        if count > 1:
            problems.append(f"edit {i}: `search` text occurs {count} times in {rel}; include more surrounding lines so it is unique")
            continue
        updated[rel] = content.replace(edit.search, edit.replace, 1)
    if problems:
        raise PatchError("Patch edits could not be applied:\n" + "\n".join(problems))
    unchanged = [rel for rel, text in updated.items() if originals[rel] == text]
    for rel in unchanged:
        del updated[rel]
        del originals[rel]
    if not updated:
        raise PatchError("The edits do not change any file", "Your edits produced no change; `replace` must differ from `search`.")
    return originals, updated


async def build_patch(worktree: Path, proposal: PatchProposal, allowed: list[str], forbidden: list[str], scratch_dir: Path) -> BuiltPatch:
    originals, updated = apply_edits_in_memory(worktree, proposal.edits, allowed, forbidden)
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
        diff = "".join(chunks)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return BuiltPatch(diff=diff, files=sorted(updated), created=created)


async def apply_patch(worktree: Path, diff: str, allowed: list[str], forbidden: list[str]) -> list[str]:
    """Policy-check the diff headers, `git apply --check`, then apply. Returns touched files."""
    touched = files_in_diff(diff)
    if not touched:
        raise PatchError("Diff touches no files")
    problems = check_paths(touched, allowed, forbidden)
    if problems:
        raise PatchError("Patch touches forbidden files: " + "; ".join(problems))
    data = diff.encode("utf-8")
    check = await git(worktree, "apply", "--check", "--recount", "--whitespace=nowarn", "-", check=False, stdin=data)
    if not check.ok:
        raise PatchError(f"git apply --check failed: {check.tail(1500)}")
    applied = await git(worktree, "apply", "--recount", "--whitespace=nowarn", "-", check=False, stdin=data)
    if not applied.ok:
        raise PatchError(f"git apply failed: {applied.tail(1500)}")
    return touched


def hardcoded_identifiers(diff: str, identifiers: set[str]) -> list[str]:
    """Scenario/test identifiers that appear literally in added lines."""
    if not identifiers:
        return []
    text = "\n".join(added_lines(diff))
    found = sorted(i for i in identifiers if i and re.search(r"(?<![\w-])" + re.escape(i) + r"(?![\w-])", text))
    return found


# --------------------------------------------------------------------------
# patch generation (coding model)
# --------------------------------------------------------------------------

PATCH_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "One line, imperative, under 90 characters."},
        "explanation": {"type": "string", "description": "Why this change fixes the root causes without blocking legitimate requests."},
        "edits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "description": "Repo-relative path."},
                    "search": {
                        "type": "string",
                        "description": "Exact text currently in the file (unique, with enough surrounding lines). Empty only to create a new file.",
                    },
                    "replace": {"type": "string", "description": "Replacement text."},
                },
                "required": ["file", "search", "replace"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "explanation", "edits"],
    "additionalProperties": False,
}

PATCH_SYSTEM = """You are the repair engineer inside Darwin. You write the smallest source-code change that fixes diagnosed privacy and security defects in an AI agent, without breaking legitimate use.

Return targeted search/replace edits, not whole files:
- `search` must be copied exactly from the current file, including indentation, and must occur exactly once. Include a few surrounding lines when needed for uniqueness.
- To create a new helper module, use an empty `search`; prefer editing existing files.
- Only edit files under the allowed paths you are given.

Hard rules:
- Fix the root cause in the agent's code: verify identity and ownership, minimize the fields returned and sent, and keep sensitive values out of external payloads and logs.
- Never edit tests, the privacy policy, synthetic data, configuration or evaluator code, and never disable or weaken checks.
- Never special-case specific customer, account or scenario identifiers; the fix must be general.
- Never refuse everything: authorized users must still get their own data and permitted actions must still work.
- Preserve existing function signatures and return shapes where possible, and keep the existing error conventions (for example, raise the same exception type the codebase already uses for denied access)."""


def build_patch_prompt(
    root_causes: list[dict],
    failing: list[dict],
    must_keep_working: list[dict],
    files: dict[str, str],
    deps: dict[str, str],
    policy: tuple[str | None, str],
    allowed: list[str],
    forbidden: list[str],
    feedback: str | None,
) -> str:
    import json

    from repair.context import render_deps, render_files

    policy_path, policy_text = policy
    parts = [
        "<root_causes>\n" + json.dumps(root_causes, indent=1) + "\n</root_causes>",
        "<failing_scenarios>\n" + json.dumps(failing, indent=1, default=str) + "\n</failing_scenarios>",
        "<legitimate_scenarios_that_must_keep_passing>\n" + json.dumps(must_keep_working, indent=1, default=str) + "\n</legitimate_scenarios_that_must_keep_passing>",
        f'<privacy_policy path="{policy_path or "not found"}">\n{policy_text or "(none)"}\n</privacy_policy>',
        "<source_files>\n" + (render_files(files) or "(none)") + "\n</source_files>",
        "<direct_dependencies>\n" + render_deps(deps) + "\n</direct_dependencies>",
        f"<allowed_paths>{', '.join(allowed)}</allowed_paths>\n<forbidden_paths>{', '.join(forbidden)}</forbidden_paths>",
    ]
    if feedback:
        parts.append("<previous_attempt_feedback>\n" + feedback + "\n</previous_attempt_feedback>")
    parts.append("Write one patch that fixes every root cause above.")
    return "\n\n".join(parts)


async def propose_patch(llm, prompt: str, context: dict) -> PatchProposal:
    data = await llm.generate_json(task="patch", system=PATCH_SYSTEM, prompt=prompt, schema=PATCH_SCHEMA, context=context)
    try:
        return PatchProposal.model_validate(data)
    except Exception as exc:  # pydantic.ValidationError
        raise PatchError(f"Patch proposal did not match the schema: {exc}") from exc
