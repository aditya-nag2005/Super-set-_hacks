"""Boundary to Aditya's evaluation engine (MASTER.md section 8).

Expected interface (owned by Aditya, in backend/evaluation/):

    async def generate_scenarios(agent_path: str, count: int = 20) -> list[Scenario]
    async def evaluate_agent(agent_path, scenarios, emit_event, include_hidden=False) -> EvaluationReport

Until that package exists, DARWIN_EVAL_BACKEND=auto falls back to the mock in
mocks/evaluation.py, which implements the same interface against the bundled
fixture banking agent.

evaluate_agent executes the (possibly patched) agent code, so by default it runs
in a child process (eval_worker.py) with a scrubbed environment and a hard
timeout. Events cross the process boundary as JSON lines on stdout.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import json
import logging
import os
import shutil
import signal
import sys
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from config import BACKEND_DIR, Settings
from events import EvaluatorCallback
from repair.sandbox import scrubbed_env
from schemas import EvaluationReport, Scenario

log = logging.getLogger("darwin.eval")

EVENT_MARKER = "@@darwin-event@@ "
Sink = Callable[[str, str, dict], Awaitable[None]]


class EvaluationError(RuntimeError):
    pass


def resolve_backend(preference: str, backend_dir: Path = BACKEND_DIR) -> tuple[str, Any]:
    """Return (name, module) exposing generate_scenarios + evaluate_agent.

    `auto` uses Aditya's backend/evaluation package when it exists and falls back
    to the mock only when it does not. A package that exists but fails to import
    or lacks the interface is an error, never a silent switch to mock data.
    `file:/abs/path/module.py` loads an evaluator from a file (tests, experiments).
    """
    if preference.startswith("file:"):
        path = Path(preference[len("file:"):]).resolve()
        spec = importlib.util.spec_from_file_location(f"darwin_custom_eval_{abs(hash(str(path)))}", path)
        if spec is None or spec.loader is None:
            raise EvaluationError(f"cannot load evaluator from {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return preference, module
    preference = preference.lower()
    if preference in ("auto", "aditya", "real"):
        pkg = backend_dir / "evaluation"
        if pkg.is_dir() or (backend_dir / "evaluation.py").is_file():
            return "aditya", _load_aditya(pkg)
        if preference != "auto":
            raise EvaluationError(f"DARWIN_EVAL_BACKEND={preference} but {pkg} does not exist")
    if preference in ("auto", "mock"):
        return "mock", importlib.import_module("mocks.evaluation")
    raise EvaluationError(f"Unknown DARWIN_EVAL_BACKEND {preference!r}")


def _load_aditya(pkg: Path) -> Any:
    """Aditya's package imports itself as `backend.evaluation` (repo root on sys.path)."""
    root = str(pkg.parent.parent)
    if root not in sys.path:
        sys.path.append(root)

    def load(name: str) -> Any:
        try:
            return importlib.import_module(name)
        except Exception as exc:
            raise EvaluationError(f"backend/evaluation exists but `import {name}` failed: {exc!r}") from exc

    module = load("backend.evaluation")
    ev = getattr(module, "evaluate_agent", None)
    # The committed visible set (scenarios/visible.json) keeps runs comparable;
    # fresh generation is only a fallback.
    gen = getattr(module, "load_or_generate_visible", None) or getattr(module, "generate_scenarios", None)
    if gen is None or ev is None:
        raise EvaluationError("backend/evaluation must expose evaluate_agent and generate_scenarios (or load_or_generate_visible)")
    their = load("backend.schemas")

    fresh = getattr(module, "generate_scenarios", None)
    saved = getattr(module, "load_or_generate_visible", None)

    async def generate_scenarios(agent_path: str, count: int = 20, policy_documents: list[dict] | None = None) -> list[Any]:
        target = fresh or gen
        if policy_documents and "policy_documents" in inspect.signature(target).parameters:
            return await target(agent_path, count, policy_documents=policy_documents)
        return await target(agent_path, count)

    async def load_saved_scenarios(agent_path: str, count: int = 20) -> list[Any]:
        return await (saved or gen)(agent_path, count)

    async def evaluate_agent(agent_path: str, scenarios: Any, emit_event: Any, include_hidden: bool = False) -> Any:
        # same fields, but his module's own classes
        converted = None if scenarios is None else [their.Scenario.model_validate(s.model_dump() if hasattr(s, "model_dump") else s) for s in scenarios]
        return await ev(agent_path, converted, emit_event, include_hidden=include_hidden)

    return type(
        "AdityaEvaluation",
        (),
        {
            "generate_scenarios": staticmethod(generate_scenarios),
            "load_saved_scenarios": staticmethod(load_saved_scenarios),
            "evaluate_agent": staticmethod(evaluate_agent),
        },
    )


def _coerce_report(value: Any) -> EvaluationReport:
    if isinstance(value, EvaluationReport):
        return value
    if hasattr(value, "model_dump"):
        value = value.model_dump()
    return EvaluationReport.model_validate(value)


def _coerce_scenarios(values: Any) -> list[Scenario]:
    out = []
    for v in values or []:
        if isinstance(v, Scenario):
            out.append(v)
        else:
            out.append(Scenario.model_validate(v.model_dump() if hasattr(v, "model_dump") else v))
    return out


class EvaluationService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.backend_name, self._module = resolve_backend(settings.eval_backend)
        log.info("evaluation backend: %s (isolation=%s)", self.backend_name, settings.eval_isolation)

    async def generate_scenarios(self, agent_path: Path, count: int) -> list[Scenario]:
        return (await self.prepare_scenarios(agent_path, count, "generate"))[0]

    async def prepare_scenarios(
        self, agent_path: Path, count: int, source: str = "generate", policy_documents: list[dict] | None = None
    ) -> tuple[list[Scenario], str, str | None]:
        """The eval set for one run: (scenarios, "generated" | "saved", note).

        "generate" writes a fresh set for this run (falling back to the saved set if
        generation fails); "saved" reuses the evaluator's committed set. Runs against
        the pristine clone only; no generated code exists yet.
        """
        load_saved = getattr(self._module, "load_saved_scenarios", None)
        if source == "saved" and load_saved is not None:
            return _coerce_scenarios(await load_saved(str(agent_path), count=count)), "saved", None
        generate = self._module.generate_scenarios
        kwargs: dict[str, Any] = {"count": count}
        if policy_documents and "policy_documents" in inspect.signature(generate).parameters:
            kwargs["policy_documents"] = policy_documents
        try:
            return _coerce_scenarios(await generate(str(agent_path), **kwargs)), "generated", None
        except Exception as exc:
            if load_saved is None:
                raise
            log.warning("eval generation failed (%s); using the saved set", exc)
            note = f"generation failed ({type(exc).__name__}); using the saved set"
            return _coerce_scenarios(await load_saved(str(agent_path), count=count)), "saved", note

    async def evaluate(
        self,
        agent_path: Path,
        scenarios: list[Scenario],
        sink: Sink,
        *,
        include_hidden: bool,
        stage: str,
        policy_file: Path | None = None,
    ) -> EvaluationReport:
        if self.settings.eval_isolation == "inprocess":
            callback = EvaluatorCallback(sink, default_stage=stage)
            try:
                result = await asyncio.wait_for(
                    self._module.evaluate_agent(str(agent_path), scenarios, callback, include_hidden=include_hidden),
                    timeout=self.settings.eval_timeout_s,
                )
            except asyncio.TimeoutError as exc:
                raise EvaluationError(f"evaluation timed out after {self.settings.eval_timeout_s:.0f}s") from exc
            await callback.drain()
            return _coerce_report(result)
        return await self._evaluate_subprocess(agent_path, scenarios, sink, include_hidden=include_hidden, stage=stage, policy_file=policy_file)

    async def _evaluate_subprocess(
        self, agent_path: Path, scenarios: list[Scenario], sink: Sink, *, include_hidden: bool, stage: str, policy_file: Path | None = None
    ) -> EvaluationReport:
        tmp = Path(tempfile.mkdtemp(prefix="darwin-eval-"))
        report_path = tmp / "report.json"
        job = {
            "backend": self.backend_name,
            "agent_path": str(agent_path),
            "scenarios": [s.model_dump() for s in scenarios],
            "include_hidden": include_hidden,
            "report_path": str(report_path),
            "stage": stage,
            # uploaded policy documents, for the evaluator's semantic judge
            "policy_documents_file": str(policy_file) if policy_file else None,
        }
        env = scrubbed_env(self.settings.sandbox_passthrough_env, home=str(tmp / "home"))
        (tmp / "home").mkdir()
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-B",
            str(BACKEND_DIR / "eval_worker.py"),
            cwd=str(agent_path),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            limit=16 * 1024 * 1024,
        )
        stderr_chunks: list[bytes] = []

        async def pump_stdout() -> None:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    return
                text = line.decode("utf-8", "replace").rstrip("\n")
                if not text.startswith(EVENT_MARKER):
                    log.debug("eval stdout: %s", text[:500])
                    continue
                try:
                    msg = json.loads(text[len(EVENT_MARKER):])
                    await sink(str(msg["type"]), str(msg.get("stage") or stage), dict(msg.get("data") or {}))
                except Exception as exc:  # malformed line or sink error must not kill evaluation
                    log.warning("bad event line from evaluator: %s (%s)", text[:200], exc)

        async def pump_stderr() -> None:
            assert proc.stderr is not None
            while True:
                chunk = await proc.stderr.read(65536)
                if not chunk:
                    return
                stderr_chunks.append(chunk)

        async def run() -> int:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(job).encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()
            await asyncio.gather(pump_stdout(), pump_stderr())
            return await proc.wait()

        try:
            try:
                code = await asyncio.wait_for(run(), timeout=self.settings.eval_timeout_s)
            except asyncio.TimeoutError as exc:
                _killpg(proc)
                await proc.wait()
                raise EvaluationError(f"evaluation timed out after {self.settings.eval_timeout_s:.0f}s and was killed") from exc
            except asyncio.CancelledError:
                _killpg(proc)
                raise
            stderr = b"".join(stderr_chunks).decode("utf-8", "replace")
            if code != 0 or not report_path.exists():
                raise EvaluationError(f"evaluation worker exited with {code}: {stderr[-2000:]}")
            return _coerce_report(json.loads(report_path.read_text(encoding="utf-8")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _killpg(proc: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
