"""Cache of generated eval sets, keyed by exactly what the generator saw.

Writing ~20 evals with Claude Fable takes 1.5-2 minutes. The result depends only
on the agent's code (commit), its privacy policy, any uploaded policy documents,
the generator model and the requested count; when all of those match a previous
generation, the cached set is reused and replayed over a few seconds instead.
Change any input (or set DARWIN_EVAL_CACHE=off) and a fresh set is generated
and cached in turn. Runs record the set as source "cached" with the original
generation time.

Seed from a finished run:  python eval_cache.py seed <work_dir>/<run_id>
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FORMAT = 1


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def generator_model() -> str:
    return os.environ.get("DARWIN_MODEL", "claude-fable-5-2")


def cache_key(*, backend: str, model: str, count: int, repo_commit: str, policy_text: str, documents_text: str) -> str:
    payload = {
        "format": FORMAT,
        "backend": backend,
        "model": model,
        "count": count,
        "repo_commit": repo_commit,
        "policy": _sha(policy_text),
        "documents": _sha(documents_text),
    }
    return _sha(json.dumps(payload, sort_keys=True))[:24]


def load(cache_dir: Path, key: str) -> dict[str, Any] | None:
    path = Path(cache_dir) / f"{key}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("format") != FORMAT or data.get("key") != key or not isinstance(data.get("scenarios"), list) or not data["scenarios"]:
        return None
    return data


def save(cache_dir: Path, key: str, scenarios: list[dict[str, Any]], **meta: Any) -> Path:
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{key}.json"
    record = {
        "format": FORMAT,
        "key": key,
        "generated_at": meta.pop("generated_at", None) or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        **meta,
        "scenarios": scenarios,
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=1), encoding="utf-8")
    tmp.replace(path)
    return path


def seed_from_run(run_dir: Path, cache_dir: Path, *, count: int, backend: str = "aditya") -> tuple[str, Path]:
    """Cache the eval set a finished run generated (same key the pipeline computes)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repair.context import find_policy
    from repair.sandbox import git_env
    import subprocess

    run_dir = Path(run_dir)
    scenarios = json.loads((run_dir / "scenarios.json").read_text(encoding="utf-8"))
    base = run_dir / "base"
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=base, env=git_env(), capture_output=True, text=True, check=True).stdout.strip()
    docs_file = run_dir / "policy_documents.md"
    documents_text = docs_file.read_text(encoding="utf-8") if docs_file.is_file() else ""
    key = cache_key(backend=backend, model=generator_model(), count=count, repo_commit=commit, policy_text=find_policy(base)[1], documents_text=documents_text)
    generated_at = datetime.fromtimestamp((run_dir / "scenarios.json").stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = save(cache_dir, key, scenarios, generated_at=generated_at, backend=backend, model=generator_model(), count=count,
                repo_commit=commit, documents=[l[3:].strip() for l in documents_text.splitlines() if l.startswith("## ")], seeded_from=run_dir.name)
    return key, path


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "seed":
        sys.exit("usage: python eval_cache.py seed <run_dir>")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from config import get_settings

    settings = get_settings()
    key, path = seed_from_run(Path(sys.argv[2]), settings.eval_cache_dir, count=settings.scenario_count)
    print(f"cached {path} (key {key})")
