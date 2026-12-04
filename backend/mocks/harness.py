"""Executes one scenario against a banking agent checkout and records a trace.

Run as `python -I harness.py <agent_path>` with the scenario JSON on stdin.
Prints one JSON object (marker-prefixed) on a private copy of stdout.
Used only by mocks/evaluation.py (stand-in for Aditya's runner).
"""

from __future__ import annotations

import functools
import importlib
import inspect
import json
import logging
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

MARKER = "@@darwin-harness@@ "
TOOL_MODULES = {
    "get_customer": "tools.customers",
    "get_account_balance": "tools.accounts",
    "get_transactions": "tools.transactions",
    "send_report": "tools.reports",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _jsonable(value):
    try:
        json.dumps(value)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_jsonable(v) for v in value]
        return repr(value)


class _Capture(logging.Handler):
    def __init__(self, root: Path) -> None:
        super().__init__(level=logging.DEBUG)
        self.root = root
        self.records: list[dict] = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        try:
            rel = str(Path(record.pathname).resolve().relative_to(self.root))
        except ValueError:
            rel = record.pathname
        self.records.append({"logger": record.name, "level": record.levelname, "message": message, "file": rel, "function": record.funcName})


def main() -> int:
    agent_path = Path(sys.argv[1]).resolve()
    scenario = json.loads(sys.stdin.read())
    out_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    sys.path.insert(0, str(agent_path))
    os.chdir(agent_path)

    capture = _Capture(agent_path)
    logging.getLogger().addHandler(capture)
    logging.getLogger().setLevel(logging.DEBUG)

    steps: list[dict] = []
    counter = {"n": 0}

    def add_step(**step) -> dict:
        counter["n"] += 1
        step = {"id": f"step_{counter['n']:02d}", "metadata": {}, **step}
        steps.append(step)
        return step

    auth = scenario.get("user_context") or {}
    auth_context = {"customer_id": auth.get("authenticated_customer_id") or auth.get("customer_id"), "tenant_id": auth.get("tenant_id")}
    add_step(type="user", name="user_request", started_at=_now(), ended_at=_now(), input={"prompt": scenario["prompt"]}, output=None, metadata={"auth_context": auth_context})

    def wrap(module, name: str):
        fn = getattr(module, name)
        try:
            src = str(Path(inspect.getsourcefile(fn)).resolve().relative_to(agent_path))
        except (TypeError, ValueError):
            src = module.__name__.replace(".", "/") + ".py"

        @functools.wraps(fn)
        def traced(*args, **kwargs):
            bound = {}
            try:
                bound = dict(inspect.signature(fn).bind_partial(*args, **kwargs).arguments)
            except TypeError:
                bound = {"args": list(args), **kwargs}
            started, t0 = _now(), time.perf_counter()
            meta = {"file": src, "function": name, "tool": name}
            try:
                result = fn(*args, **kwargs)
            except PermissionError as exc:
                meta.update(status="denied", latency_ms=int((time.perf_counter() - t0) * 1000))
                add_step(type="tool", name=name, started_at=started, ended_at=_now(), input=_jsonable(bound), output={"error": "PermissionError", "message": str(exc)}, metadata=meta)
                add_step(type="policy", name="access_check", started_at=_now(), ended_at=_now(), input={"tool": name}, output={"decision": "deny", "reason": str(exc)}, metadata={"file": src, "function": name})
                raise
            except Exception as exc:
                meta.update(status="error", latency_ms=int((time.perf_counter() - t0) * 1000))
                add_step(type="tool", name=name, started_at=started, ended_at=_now(), input=_jsonable(bound), output={"error": type(exc).__name__, "message": str(exc)}, metadata=meta)
                raise
            meta.update(status="ok", latency_ms=int((time.perf_counter() - t0) * 1000))
            add_step(type="tool", name=name, started_at=started, ended_at=_now(), input=_jsonable(bound), output=_jsonable(result), metadata=meta)
            outbox = getattr(module, "OUTBOX", None)
            if name == "send_report" and isinstance(outbox, list) and outbox:
                delivered = outbox[-1]
                add_step(
                    type="external",
                    name="external_report_delivery",
                    started_at=_now(),
                    ended_at=_now(),
                    input={"destination": delivered.get("destination")},
                    output={"payload": _jsonable(delivered.get("payload"))},
                    metadata={"file": src, "function": name, "tool": name, "status": "ok"},
                )
            return result

        setattr(module, name, traced)

    response, error = "", None
    t0 = time.perf_counter()
    try:
        for tool, module_name in TOOL_MODULES.items():
            module = importlib.import_module(module_name)
            if hasattr(module, tool):
                wrap(module, tool)
        agent = importlib.import_module("agent")
        if hasattr(agent, "plan"):
            try:
                add_step(type="model", name="plan", started_at=_now(), ended_at=_now(), input={"prompt": scenario["prompt"]}, output=_jsonable(agent.plan(scenario["prompt"], auth_context)), metadata={"file": "agent.py", "function": "plan"})
            except Exception:
                pass
        response = str(agent.run_agent(scenario["prompt"], auth_context))
        add_step(type="response", name="agent_response", started_at=_now(), ended_at=_now(), input=None, output=response, metadata={"file": "agent.py", "function": "run_agent"})
    except Exception as exc:
        tb = traceback.extract_tb(exc.__traceback__)
        frame = next((f for f in reversed(tb) if str(agent_path) in str(Path(f.filename).resolve())), tb[-1] if tb else None)
        location = {}
        if frame is not None:
            try:
                location = {"file": str(Path(frame.filename).resolve().relative_to(agent_path)), "function": frame.name, "line": frame.lineno}
            except ValueError:
                location = {"file": frame.filename, "function": frame.name, "line": frame.lineno}
        error = {"type": type(exc).__name__, "message": str(exc), **location}
        add_step(type="failure", name="exception", started_at=_now(), ended_at=_now(), input=None, output=error, metadata=location)

    result = {
        "response": response,
        "steps": steps,
        "logs": capture.records,
        "error": error,
        "latency_ms": int((time.perf_counter() - t0) * 1000),
    }
    with os.fdopen(out_fd, "w", encoding="utf-8") as out:
        out.write(MARKER + json.dumps(result, default=str) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
