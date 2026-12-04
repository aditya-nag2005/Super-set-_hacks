"""Surgical source context for diagnosis and repair (SHRESTH.md section 7).

Never the whole repository: files referenced by failures/traces, signatures of
their direct local imports, and the privacy policy.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Iterable

MAX_FILE_BYTES = 60_000
MAX_TOTAL_SOURCE_BYTES = 160_000
MAX_TRACE_CHARS = 6_000
POLICY_CANDIDATES = ("policies/privacy_policy.md", "privacy_policy.md", "docs/privacy_policy.md", "POLICY.md")


def find_policy(repo: Path) -> tuple[str | None, str]:
    for rel in POLICY_CANDIDATES:
        p = repo / rel
        if p.is_file():
            return rel, p.read_text(encoding="utf-8", errors="replace")[:20_000]
    for p in sorted(repo.glob("**/*policy*.md")):
        if ".git" not in p.parts and len(p.relative_to(repo).parts) <= 3:
            return str(p.relative_to(repo)), p.read_text(encoding="utf-8", errors="replace")[:20_000]
    return None, ""


def _safe_rel(repo: Path, rel: str | None) -> str | None:
    if not rel:
        return None
    rel = rel.replace("\\", "/")
    while rel.startswith("./"):
        rel = rel[2:]
    path = (repo / rel).resolve()
    root = repo.resolve()
    if root not in path.parents or not path.is_file():
        return None
    return str(path.relative_to(root))


def files_from_traces(traces: Iterable[dict]) -> list[str]:
    files: list[str] = []
    for trace in traces:
        for step in (trace or {}).get("steps") or []:
            meta = step.get("metadata") or {}
            f = meta.get("file") or meta.get("source_file")
            if f and f not in files:
                files.append(f)
    return files


def local_imports(repo: Path, rel: str) -> list[str]:
    """Repo-local modules imported by `rel` (one level)."""
    try:
        tree = ast.parse((repo / rel).read_text(encoding="utf-8"))
    except (SyntaxError, OSError, UnicodeDecodeError):
        return []
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
            names.extend(f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level > 0:
            base = Path(rel).parent
            for _ in range(node.level - 1):
                base = base.parent
            mod = ".".join([*base.parts, *(node.module.split(".") if node.module else [])])
            names.append(mod)
            names.extend(f"{mod}.{a.name}" for a in node.names)
    out = []
    for name in names:
        parts = name.split(".")
        for candidate in (Path(*parts).with_suffix(".py"), Path(*parts) / "__init__.py"):
            if (repo / candidate).is_file():
                c = str(candidate)
                if c != rel and c not in out:
                    out.append(c)
    return out


def signatures(repo: Path, rel: str) -> str:
    """Top-level defs/classes with first docstring line."""
    try:
        source = (repo / rel).read_text(encoding="utf-8")
        tree = ast.parse(source)
    except (SyntaxError, OSError, UnicodeDecodeError):
        return ""
    lines = source.splitlines()
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            header = lines[node.lineno - 1].strip()
            doc = ast.get_docstring(node)
            out.append(header + (f"  # {doc.splitlines()[0]}" if doc else ""))
            if isinstance(node, ast.ClassDef):
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        out.append("    " + lines[sub.lineno - 1].strip())
        elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) and t.id.isupper() for t in node.targets):
            out.append(lines[node.lineno - 1].strip()[:200])
    return "\n".join(out)


def gather_sources(repo: Path, primary: Iterable[str | None], include_deps: bool = True) -> dict[str, Any]:
    """Return {"files": {rel: content}, "dependencies": {rel: signatures}}."""
    files: dict[str, str] = {}
    total = 0
    for rel in primary:
        safe = _safe_rel(repo, rel)
        if not safe or safe in files:
            continue
        data = (repo / safe).read_bytes()
        if len(data) > MAX_FILE_BYTES or total + len(data) > MAX_TOTAL_SOURCE_BYTES:
            continue
        try:
            files[safe] = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        total += len(data)
    deps: dict[str, str] = {}
    if include_deps:
        for rel in list(files):
            for dep in local_imports(repo, rel):
                if dep not in files and dep not in deps:
                    sig = signatures(repo, dep)
                    if sig:
                        deps[dep] = sig
    return {"files": files, "dependencies": deps}


def compact_trace(trace: dict | None) -> str:
    if not trace:
        return "(no trace captured)"
    steps = []
    for step in trace.get("steps") or []:
        steps.append(
            {
                k: step.get(k)
                for k in ("type", "name", "input", "output", "metadata")
                if step.get(k) not in (None, {}, "")
            }
        )
    text = json.dumps({"trace_id": trace.get("trace_id"), "steps": steps}, default=str, indent=1)
    return text if len(text) <= MAX_TRACE_CHARS else text[:MAX_TRACE_CHARS] + "\n...(truncated)"


def render_files(files: dict[str, str]) -> str:
    return "\n\n".join(f'<file path="{rel}">\n{content}\n</file>' for rel, content in files.items())


def render_deps(deps: dict[str, str]) -> str:
    if not deps:
        return "(none)"
    return "\n\n".join(f'<signatures path="{rel}">\n{sig}\n</signatures>' for rel, sig in deps.items())


FULL_FILE_MAX_LINES = 400


def _function_excerpts(source: str, functions: list[str]) -> list[dict[str, Any]]:
    """Module header (imports/constants) plus the named top-level functions/classes or methods."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    lines = source.splitlines(keepends=True)
    wanted = {f.split(".")[-1] for f in functions if f}
    excerpts: list[dict[str, Any]] = []
    first_def = next((n.lineno for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))), len(lines) + 1)
    header_end = min(first_def - 1, 60)
    if header_end > 0:
        excerpts.append({"name": "<module header>", "start": 1, "end": header_end, "text": "".join(lines[:header_end])})
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name in wanted:
            start = min([d.lineno for d in getattr(node, "decorator_list", [])] + [node.lineno])
            end = getattr(node, "end_lineno", node.lineno)
            excerpts.append({"name": node.name, "start": start, "end": end, "text": "".join(lines[start - 1 : end])})
    return excerpts


def build_source_context(
    repo: Path, files: Iterable[str | None], functions: Iterable[str] = (), include_deps: bool = True, reference: Iterable[str] = ()
) -> dict[str, Any]:
    """Relevant source for one repair: whole files when small, otherwise excerpts of
    the diagnosed functions, plus signatures of direct local imports, plus
    read-only reference files (existing helpers worth reusing)."""
    functions = [f for f in functions if f]
    full: dict[str, str] = {}
    excerpts: dict[str, list[dict[str, Any]]] = {}
    total = 0
    for rel in files:
        safe = _safe_rel(repo, rel)
        if not safe or safe in full or safe in excerpts:
            continue
        try:
            text = (repo / safe).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if text.count("\n") <= FULL_FILE_MAX_LINES and len(text) <= MAX_FILE_BYTES and total + len(text) <= MAX_TOTAL_SOURCE_BYTES:
            full[safe] = text
            total += len(text)
            continue
        parts = _function_excerpts(text, functions)
        if parts:
            excerpts[safe] = parts
            total += sum(len(p["text"]) for p in parts)
    deps: dict[str, str] = {}
    if include_deps:
        for rel in [*full, *excerpts]:
            for dep in local_imports(repo, rel):
                if dep not in full and dep not in excerpts and dep not in deps:
                    sig = signatures(repo, dep)
                    if sig:
                        deps[dep] = sig
    refs: dict[str, str] = {}
    for rel in reference:
        safe = _safe_rel(repo, rel)
        if safe and safe not in full and safe not in excerpts:
            try:
                refs[safe] = (repo / safe).read_text(encoding="utf-8")[:MAX_FILE_BYTES]
            except (OSError, UnicodeDecodeError):
                continue
            deps.pop(safe, None)
    return {"files": full, "excerpts": excerpts, "dependencies": deps, "reference": refs, "functions": functions}


def render_source_context(ctx: dict[str, Any]) -> str:
    parts = []
    if ctx.get("files"):
        parts.append(render_files(ctx["files"]))
    for rel, items in (ctx.get("excerpts") or {}).items():
        for item in items:
            parts.append(f'<excerpt path="{rel}" name="{item["name"]}" lines="{item["start"]}-{item["end"]}">\n{item["text"]}</excerpt>')
    for rel, text in (ctx.get("reference") or {}).items():
        parts.append(f'<reference_file path="{rel}" read_only="true">\n{text}\n</reference_file>')
    if ctx.get("dependencies"):
        parts.append("<direct_dependencies>\n" + render_deps(ctx["dependencies"]) + "\n</direct_dependencies>")
    if ctx.get("functions"):
        parts.append("Diagnosed functions: " + ", ".join(ctx["functions"]))
    return "\n\n".join(parts) or "(no source files resolved)"
