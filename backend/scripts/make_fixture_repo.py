"""Create a git repository from the bundled fixture banking agent.

    python backend/scripts/make_fixture_repo.py /tmp/banking-agent [--bare-remote /tmp/banking-agent-remote.git]

With --bare-remote, also creates a bare repo, pushes main to it, and sets it as
the working repo's origin (lets you exercise branch push locally).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "banking_agent"
_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, env=_ENV, capture_output=True)


def make_fixture_repo(dest: Path, bare_remote: Path | None = None) -> Path:
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(FIXTURE, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"))
    _git(dest, "init", "-q", "-b", "main")
    _git(dest, "add", "-A")
    _git(dest, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-q", "-m", "Initial banking agent")
    if bare_remote is not None:
        bare_remote = Path(bare_remote)
        if bare_remote.exists():
            shutil.rmtree(bare_remote)
        _git(dest.parent, "init", "-q", "--bare", "-b", "main", str(bare_remote))
        _git(dest, "remote", "add", "origin", str(bare_remote))
        _git(dest, "push", "-q", "origin", "main")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dest", type=Path)
    parser.add_argument("--bare-remote", type=Path)
    args = parser.parse_args()
    print(make_fixture_repo(args.dest, args.bare_remote))
