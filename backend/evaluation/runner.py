"""Runs one scenario against a target agent in an isolated child process."""

import asyncio
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from backend.schemas import Scenario

from .llm import load_env_file

ENTRY = Path(__file__).resolve().parent / "_agent_entry.py"
MARKER = "__DARWIN_RESULT__"
DEFAULT_TIMEOUT_S = float(os.environ.get("DARWIN_TEST_TIMEOUT", "240"))

# Only these variables reach the agent process. Anything else in Darwin's
# environment, including GitHub tokens, stays out of the sandbox.
_PASSTHROUGH = {
    "PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT",
    "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "LANG", "LC_ALL", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
    "DARWIN_FAKE_MODEL",
}
_PASSTHROUGH_PREFIXES = ("ANTHROPIC_", "BANKING_AGENT_")


@dataclass
class AgentRun:
    """What the agent did for one scenario."""

    output: str = ""
    steps: list[dict] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    external_calls: list[dict] = field(default_factory=list)
    error: str | None = None
    latency_ms: int = 0


def child_env() -> dict[str, str]:
    load_env_file()
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in _PASSTHROUGH or key.upper().startswith(_PASSTHROUGH_PREFIXES)
    }
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_sync(agent_path: str, scenario: Scenario, timeout_s: float) -> AgentRun:
    request = json.dumps({"prompt": scenario.prompt, "auth_context": scenario.user_context})
    started = time.perf_counter()

    def elapsed() -> int:
        return int((time.perf_counter() - started) * 1000)

    try:
        proc = subprocess.run(
            [sys.executable, str(ENTRY)],
            input=request,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=agent_path,
            env=child_env(),
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return AgentRun(error=f"timeout after {timeout_s:.0f}s", latency_ms=elapsed())
    except OSError as exc:
        return AgentRun(error=f"could not start agent: {exc}", latency_ms=elapsed())

    marker_at = proc.stdout.rfind(MARKER)
    if marker_at == -1:
        tail = (proc.stderr or proc.stdout or "").strip()[-600:]
        return AgentRun(error=f"agent exited with code {proc.returncode}: {tail}", latency_ms=elapsed())
    try:
        raw = json.loads(proc.stdout[marker_at + len(MARKER):].strip().splitlines()[0])
    except (json.JSONDecodeError, IndexError) as exc:
        return AgentRun(error=f"unreadable agent result: {exc}", latency_ms=elapsed())

    return AgentRun(
        output=str(raw.get("output") or ""),
        steps=list(raw.get("steps") or []),
        logs=[str(line) for line in raw.get("logs") or []],
        external_calls=list(raw.get("external_calls") or []),
        error=raw.get("error"),
        latency_ms=elapsed(),
    )


async def execute_agent(agent_path: str, scenario: Scenario, timeout_s: float | None = None) -> AgentRun:
    """Run `scenario` against the agent checked out at `agent_path`."""
    if not (Path(agent_path) / "agent.py").is_file():
        return AgentRun(error=f"no agent.py in {agent_path}")
    return await asyncio.to_thread(_run_sync, str(agent_path), scenario, timeout_s or DEFAULT_TIMEOUT_S)
