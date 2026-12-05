"""Crash-test suite cache: generated eval sets keyed by exactly what the generator saw.

Writing ~20 edge cases with Claude Fable takes 1.5-2 minutes. The output depends on
the agent's code (commit), its privacy policy, uploaded policy documents, the scenario
count, the generator model and the generator's prompt/schema. When all of those match
an earlier generation, the cached suite is loaded instead and the run says so
("Loaded crash-test suite"; eval_set.cache.cache_hit = true). Everything downstream
(execution, evaluation, diagnosis, repair, validation, GitHub) stays live.

Only visible scenarios are cached; held-out tests never enter the cache, and there is
no HTTP endpoint for it.

    python eval_cache.py prewarm [--repo URL_OR_PATH] [--branch main] [--document FILE ...] [--force]
    python eval_cache.py seed <work_dir>/<run_id>
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FORMAT = 2


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def generator_model() -> str:
    return os.environ.get("DARWIN_MODEL", "claude-fable-5-2")


def prompt_version(backend: str) -> str:
    """Fingerprint of the generator's instructions and output schema."""
    if backend == "aditya":
        root = str(Path(__file__).resolve().parent.parent)  # backend.evaluation lives under the repo root
        if root not in sys.path:
            sys.path.append(root)
        try:
            challenger = importlib.import_module("backend.evaluation.challenger")
            text = getattr(challenger, "_GENERATION_SYSTEM", "") + json.dumps(getattr(challenger, "_GENERATION_SCHEMA", {}), sort_keys=True)
            return "aditya-" + _sha(text)[:12]
        except Exception:
            return "aditya-unknown"
    return f"{backend}-1"


def fingerprints(*, policy_text: str, documents_text: str) -> dict[str, str]:
    return {"policy": _sha(policy_text)[:16], "documents": _sha(documents_text)[:16]}


def cache_key(*, backend: str, model: str, prompt: str, count: int, repo_commit: str, policy_text: str, documents_text: str) -> str:
    payload = {
        "format": FORMAT,
        "backend": backend,
        "model": model,
        "prompt_version": prompt,
        "count": count,
        "repo_commit": repo_commit,
        "policy": _sha(policy_text),
        "documents": _sha(documents_text),
    }
    return _sha(json.dumps(payload, sort_keys=True))[:24]


def validate_scenarios(items: Any) -> list[dict] | None:
    """All entries are complete, visible, uniquely identified scenarios."""
    if not isinstance(items, list) or not items:
        return None
    from schemas import Scenario

    ids: set[str] = set()
    out = []
    for item in items:
        try:
            sc = Scenario.model_validate(item)
        except Exception:
            return None
        if sc.hidden or sc.id in ids or not sc.prompt.strip():
            return None
        ids.add(sc.id)
        out.append(sc.model_dump())
    return out


def load(cache_dir: Path, key: str, *, model: str | None = None, prompt: str | None = None) -> dict[str, Any] | None:
    """The cached record, or None if missing, corrupted, or made by a different generator."""
    path = Path(cache_dir) / f"{key}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("key") != key:
        return None
    if model is not None and data.get("model") != model:
        return None
    if prompt is not None and data.get("prompt_version") != prompt:
        return None
    scenarios = validate_scenarios(data.get("scenarios"))
    if scenarios is None:
        return None
    return {**data, "scenarios": scenarios}


def save(cache_dir: Path, key: str, scenarios: list[dict[str, Any]], **meta: Any) -> Path:
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{key}.json"
    record = {
        "format": FORMAT,
        "key": key,
        "generated_at": meta.pop("generated_at", None) or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        **meta,
        "scenarios": [s for s in scenarios if not s.get("hidden")],  # held-out tests never cached
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=1), encoding="utf-8")
    tmp.replace(path)
    return path


def describe(record: dict[str, Any]) -> dict[str, Any]:
    return {k: record.get(k) for k in ("key", "generated_at", "model", "prompt_version", "count", "repo_commit", "fingerprints", "documents")}


# --------------------------------------------------------------------------- CLI


def _settings_and_tools():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from config import get_settings

    return get_settings()


async def prewarm(repo: str, branch: str, document_paths: list[Path], force: bool = False) -> dict[str, Any]:
    """Generate (or confirm) the cached suite for one repo + documents, exactly as a run would."""
    settings = _settings_and_tools()
    from documents import load_documents, render
    from evaluation_bridge import EvaluationService
    from repair.context import find_policy
    from repair.sandbox import WorkspaceManager

    docs = load_documents([(p.name, p.read_bytes()) for p in document_paths])
    documents_text = render(docs)
    ws = await WorkspaceManager(settings).prepare(f"prewarm_{datetime.now().strftime('%Y%m%d%H%M%S')}", repo, branch)
    service = EvaluationService(settings)
    model, prompt = generator_model(), prompt_version(service.backend_name)
    policy_text = find_policy(ws.base)[1]
    key = cache_key(backend=service.backend_name, model=model, prompt=prompt, count=settings.scenario_count,
                    repo_commit=ws.base_sha, policy_text=policy_text, documents_text=documents_text)
    existing = load(settings.eval_cache_dir, key, model=model, prompt=prompt)
    if existing and not force:
        return {"status": "already cached", "scenarios": len(existing["scenarios"]), **describe(existing)}
    started = datetime.now()
    scenarios, source, note = await service.prepare_scenarios(
        ws.base, settings.scenario_count, "generate", policy_documents=[{"name": d.name, "text": d.text} for d in docs]
    )
    if source != "generated":
        raise SystemExit(f"generation did not succeed ({note}); nothing cached")
    path = save(settings.eval_cache_dir, key, [s.model_dump() for s in scenarios], backend=service.backend_name, model=model,
                prompt_version=prompt, count=settings.scenario_count, repo_commit=ws.base_sha,
                fingerprints=fingerprints(policy_text=policy_text, documents_text=documents_text), documents=[d.name for d in docs])
    return {"status": "generated and cached", "path": str(path), "key": key, "scenarios": len(scenarios),
            "seconds": round((datetime.now() - started).total_seconds()), "documents": [d.name for d in docs]}


def seed_from_run(run_dir: Path, cache_dir: Path, *, count: int, backend: str = "aditya") -> tuple[str, Path]:
    """Cache the suite a finished run generated (same key the pipeline computes)."""
    import subprocess

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repair.context import find_policy
    from repair.sandbox import git_env

    run_dir = Path(run_dir)
    scenarios = json.loads((run_dir / "scenarios.json").read_text(encoding="utf-8"))
    base = run_dir / "base"
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=base, env=git_env(), capture_output=True, text=True, check=True).stdout.strip()
    docs_file = run_dir / "policy_documents.md"
    documents_text = docs_file.read_text(encoding="utf-8") if docs_file.is_file() else ""
    policy_text = find_policy(base)[1]
    model, prompt = generator_model(), prompt_version(backend)
    key = cache_key(backend=backend, model=model, prompt=prompt, count=count, repo_commit=commit, policy_text=policy_text, documents_text=documents_text)
    generated_at = datetime.fromtimestamp((run_dir / "scenarios.json").stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = save(cache_dir, key, scenarios, generated_at=generated_at, backend=backend, model=model, prompt_version=prompt, count=count,
                repo_commit=commit, fingerprints=fingerprints(policy_text=policy_text, documents_text=documents_text),
                documents=[l[3:].strip() for l in documents_text.splitlines() if l.startswith("## ")], seeded_from=run_dir.name)
    return key, path


if __name__ == "__main__":
    import argparse
    import asyncio

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    pw = sub.add_parser("prewarm", help="generate and cache the suite for a repo + policy documents")
    pw.add_argument("--repo", default=None, help="git URL or local path (default: DARWIN_DEFAULT_REPO_URL)")
    pw.add_argument("--branch", default=None)
    pw.add_argument("--document", action="append", default=[], type=Path)
    pw.add_argument("--force", action="store_true", help="regenerate even if cached")
    sd = sub.add_parser("seed", help="cache the suite a finished run generated")
    sd.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    settings = _settings_and_tools()
    if args.cmd == "prewarm":
        result = asyncio.run(prewarm(args.repo or settings.default_repo_url, args.branch or settings.default_branch, args.document, args.force))
        print(json.dumps(result, indent=1))
    else:
        key, path = seed_from_run(args.run_dir, settings.eval_cache_dir, count=settings.scenario_count)
        print(f"cached {path} (key {key})")
