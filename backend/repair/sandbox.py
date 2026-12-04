"""Isolation for generated code: git worktrees, scrubbed env, timeouts, no network.

Model (hackathon MVP, SHRESTH.md section 10):
- each repair iteration gets its own git worktree under <work_dir>/<run_id>/iter_N
- generated code runs only in child processes with an allow-listed environment
  (no GitHub tokens, no cloud credentials), a fresh HOME, and a hard timeout that
  kills the whole process group
- syntax/import/unit-test checks run with network denied on macOS (sandbox-exec)
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from config import NEVER_PASSTHROUGH_PREFIXES, Settings

_BASE_ENV_KEYS = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP")
_SANDBOX_EXEC = "/usr/bin/sandbox-exec"
_DENY_NETWORK_PROFILE = "(version 1)(allow default)(deny network*)"


@dataclass
class CommandResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool
    duration_ms: int

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    def tail(self, limit: int = 4000) -> str:
        text = (self.stdout + ("\n" if self.stdout and self.stderr else "") + self.stderr).strip()
        return text if len(text) <= limit else "...\n" + text[-limit:]


class SandboxError(RuntimeError):
    pass


def _is_forbidden_env(name: str) -> bool:
    upper = name.upper()
    if any(upper.startswith(prefix) for prefix in NEVER_PASSTHROUGH_PREFIXES):
        return True
    return "TOKEN" in upper and not upper.startswith(("ANTHROPIC_", "OPENAI_"))


def scrubbed_env(passthrough: list[str] | tuple[str, ...] = (), extra: dict[str, str] | None = None, home: str | None = None) -> dict[str, str]:
    """Build an allow-listed environment for running untrusted (generated) code."""
    env: dict[str, str] = {}
    for key in _BASE_ENV_KEYS:
        if key in os.environ:
            env[key] = os.environ[key]
    for key in passthrough:
        if key in os.environ and not _is_forbidden_env(key):
            env[key] = os.environ[key]
    env["HOME"] = home or tempfile.mkdtemp(prefix="darwin-home-")
    # never let a child (which may run generated code) read backend/.env, where
    # credentials such as a GitHub token may live
    env["DARWIN_ENV_FILE"] = "none"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONUNBUFFERED"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra:
        for key, value in extra.items():
            if not _is_forbidden_env(key):
                env[key] = value
    return env


def network_sandbox_available() -> bool:
    return sys.platform == "darwin" and Path(_SANDBOX_EXEC).exists()


def _kill_group(proc: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


async def run_command(
    argv: list[str],
    cwd: str | Path,
    *,
    env: dict[str, str] | None = None,
    timeout_s: float = 60.0,
    stdin: bytes | None = None,
    deny_network: bool = False,
) -> CommandResult:
    """Run a command asynchronously in its own process group with a hard timeout."""
    if deny_network and network_sandbox_available():
        argv = [_SANDBOX_EXEC, "-p", _DENY_NETWORK_PROFILE, *argv]
    started = time.monotonic()
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        env=env,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    timed_out = False
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout=timeout_s)
    except asyncio.TimeoutError:
        timed_out = True
        _kill_group(proc)
        out, err = await proc.communicate()
    except asyncio.CancelledError:
        _kill_group(proc)
        raise
    return CommandResult(
        returncode=proc.returncode if proc.returncode is not None else -9,
        stdout=out.decode("utf-8", "replace"),
        stderr=err.decode("utf-8", "replace"),
        timed_out=timed_out,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


# --------------------------------------------------------------------------
# git
# --------------------------------------------------------------------------


def git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for Darwin's own git commands: ignore user/system git config."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "true",
            "LC_ALL": "C",
        }
    )
    if extra:
        env.update(extra)
    return env


async def git(repo: str | Path, *args: str, check: bool = True, timeout_s: float = 120.0, env_extra: dict[str, str] | None = None, stdin: bytes | None = None) -> CommandResult:
    result = await run_command(
        ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "core.quotepath=off", *args],
        cwd=repo,
        env=git_env(env_extra),
        timeout_s=timeout_s,
        stdin=stdin,
    )
    if check and not result.ok:
        raise SandboxError(f"git {' '.join(args)} failed ({result.returncode}): {result.tail(1500)}")
    return result


@dataclass
class RunWorkspace:
    run_dir: Path
    base: Path
    base_sha: str
    branch: str


class WorkspaceManager:
    """Clone the target repo once per run; create a clean worktree per iteration."""

    def __init__(self, settings: Settings, git_auth_env: dict[str, str] | None = None) -> None:
        self.settings = settings
        self.git_auth_env = git_auth_env or {}

    async def prepare(self, run_id: str, repo_url: str, branch: str) -> RunWorkspace:
        run_dir = Path(self.settings.work_dir) / run_id
        if run_dir.exists():
            shutil.rmtree(run_dir)
        run_dir.mkdir(parents=True)
        base = run_dir / "base"
        source = repo_url
        if Path(repo_url).expanduser().exists():
            source = str(Path(repo_url).expanduser().resolve())
        await git(
            run_dir,
            "clone",
            "--quiet",
            "--no-hardlinks",
            "--branch",
            branch,
            source,
            str(base),
            timeout_s=300,
            env_extra=self.git_auth_env,
        )
        sha = (await git(base, "rev-parse", "HEAD")).stdout.strip()
        return RunWorkspace(run_dir=run_dir, base=base, base_sha=sha, branch=branch)

    async def create_worktree(self, ws: RunWorkspace, name: str, commit: str) -> Path:
        path = ws.run_dir / name
        if path.exists():
            await git(ws.base, "worktree", "remove", "--force", str(path), check=False)
            shutil.rmtree(path, ignore_errors=True)
        await git(ws.base, "worktree", "add", "--quiet", "--detach", str(path), commit)
        return path

    async def commit(self, worktree: Path, files: list[str], message: str) -> str:
        await git(worktree, "add", "--", *files)
        await git(
            worktree,
            "-c",
            f"user.name={self.settings.git_author_name}",
            "-c",
            f"user.email={self.settings.git_author_email}",
            "commit",
            "--quiet",
            "--no-verify",
            "-m",
            message,
        )
        return (await git(worktree, "rev-parse", "HEAD")).stdout.strip()

    async def changed_tracked_files(self, worktree: Path) -> list[str]:
        """Tracked files modified/deleted in the worktree vs its HEAD (untracked ignored)."""
        result = await git(worktree, "status", "--porcelain", "--untracked-files=no")
        files = []
        for line in result.stdout.splitlines():
            if len(line) > 3:
                path = line[3:]
                if " -> " in path:
                    path = path.split(" -> ", 1)[1]
                files.append(path.strip('"'))
        return sorted(files)

    async def diff_names(self, repo: Path, a: str, b: str) -> list[tuple[str, str]]:
        result = await git(repo, "diff", "--name-status", "--no-renames", a, b)
        out = []
        for line in result.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                out.append((parts[0], parts[-1]))
        return out

    async def diff_text(self, repo: Path, a: str, b: str) -> str:
        return (await git(repo, "diff", "--no-color", "--no-ext-diff", "--no-renames", a, b)).stdout


# --------------------------------------------------------------------------
# checks that execute generated code
# --------------------------------------------------------------------------


def _python() -> str:
    return sys.executable


async def run_untrusted_python(
    settings: Settings,
    worktree: Path,
    args: list[str],
    *,
    timeout_s: float,
    allow_network: bool = False,
    passthrough: list[str] | None = None,
    stdin: bytes | None = None,
) -> CommandResult:
    deny = not allow_network and settings.sandbox_network in ("auto", "deny")
    env = scrubbed_env(passthrough or [], extra={"PYTHONPATH": str(worktree)})
    try:
        return await run_command([_python(), "-B", *args], cwd=worktree, env=env, timeout_s=timeout_s, deny_network=deny, stdin=stdin)
    finally:
        shutil.rmtree(env["HOME"], ignore_errors=True)


async def syntax_check(settings: Settings, worktree: Path, files: list[str]) -> CommandResult:
    py_files = [f for f in files if f.endswith(".py") and (worktree / f).exists()]
    if not py_files:
        return CommandResult(0, "no python files changed", "", False, 0)
    code = (
        "import ast, sys\n"
        "bad = 0\n"
        "for path in sys.argv[1:]:\n"
        "    try:\n"
        "        ast.parse(open(path, encoding='utf-8').read(), filename=path)\n"
        "    except SyntaxError as exc:\n"
        "        bad += 1\n"
        "        print(f'{path}:{exc.lineno}: {exc.msg}')\n"
        "sys.exit(1 if bad else 0)\n"
    )
    return await run_untrusted_python(settings, worktree, ["-I", "-B", "-c", code, *py_files], timeout_s=settings.check_timeout_s)


def module_name(path: str) -> str | None:
    if not path.endswith(".py"):
        return None
    parts = list(Path(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts or any(not p.isidentifier() for p in parts):
        return None
    return ".".join(parts)


async def import_check(settings: Settings, worktree: Path, files: list[str]) -> CommandResult:
    modules = [m for m in (module_name(f) for f in files if (worktree / f).exists()) if m]
    if not modules:
        return CommandResult(0, "no importable modules changed", "", False, 0)
    code = (
        "import importlib, json, sys, traceback\n"
        "sys.path.insert(0, '.')\n"
        "bad = []\n"
        "for name in sys.argv[1:]:\n"
        "    try:\n"
        "        importlib.import_module(name)\n"
        "    except BaseException:\n"
        "        bad.append(name)\n"
        "        print(f'import {name} failed:')\n"
        "        traceback.print_exc(limit=3, file=sys.stdout)\n"
        "print('@@failed-modules@@ ' + json.dumps(bad))\n"
        "sys.exit(1 if bad else 0)\n"
    )
    # Same credentials the evaluated agent gets, so modules that build a client at
    # import time behave as they do under evaluation.
    return await run_untrusted_python(
        settings,
        worktree,
        ["-I", "-B", "-c", code, *modules],
        timeout_s=settings.check_timeout_s,
        passthrough=settings.sandbox_passthrough_env,
    )


def failed_modules(result: CommandResult, files: list[str]) -> set[str]:
    """Module names that failed in an import_check result (all requested ones if unparseable)."""
    for line in result.stdout.splitlines():
        if line.startswith("@@failed-modules@@ "):
            return set(json.loads(line[len("@@failed-modules@@ "):]))
    return {m for m in (module_name(f) for f in files) if m} if not result.ok else set()


async def run_unit_tests(settings: Settings, worktree: Path) -> CommandResult | None:
    """Run the target repo's own tests. Returns None when the repo has none."""
    tests_dir = worktree / "tests"
    if not tests_dir.is_dir():
        return None
    test_files = sorted(p for p in tests_dir.rglob("*.py") if p.name.startswith("test") or p.name.endswith("_test.py"))
    if not test_files:
        return None
    have_pytest = await run_untrusted_python(settings, worktree, ["-c", "import pytest"], timeout_s=30)
    if have_pytest.ok:
        result = await run_untrusted_python(
            settings,
            worktree,
            ["-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(worktree), *[str(p.relative_to(worktree)) for p in test_files]],
            timeout_s=settings.unit_test_timeout_s,
        )
        if result.returncode == 5:  # no tests collected
            return CommandResult(0, result.stdout, result.stderr, False, result.duration_ms)
        return result
    # Fallback: run each test file as a script.
    combined_out, ok, total_ms = [], True, 0
    for path in test_files:
        res = await run_untrusted_python(settings, worktree, [str(path.relative_to(worktree))], timeout_s=settings.unit_test_timeout_s)
        total_ms += res.duration_ms
        combined_out.append(f"$ python {path.relative_to(worktree)}\n{res.tail(1500)}")
        ok = ok and res.ok
    return CommandResult(0 if ok else 1, "\n".join(combined_out), "", False, total_ms)
