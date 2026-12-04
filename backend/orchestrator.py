"""Darwin's failure-to-fix loop (SHRESTH.md section 3).

generate scenarios -> baseline evaluation (visible + held-out) -> group failures
-> diagnose root causes -> generate patch -> apply in an isolated worktree ->
static checks -> re-evaluate -> approve/iterate (max 3) -> GitHub PR.

The control flow lives here, in code; model output only ever becomes data
(diagnoses, edits) that this module validates before acting on it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from config import Settings
from evaluation_bridge import EvaluationService
from events import EventBus
from github.pull_request import GitHubPublisher, build_pr_body
from llm import LLMClient, make_llm
from models import CheckResult, DefectGroup, RootCause, RunState, ValidationOutcome
from repair import sandbox
from repair.context import find_policy, gather_sources
from repair.diagnose import diagnose_all
from repair.grouping import collect_violations, compute_metrics, group_failures
from repair.patch import (
    PatchError,
    apply_patch,
    build_patch,
    build_patch_prompt,
    check_paths,
    hardcoded_identifiers,
    propose_patch,
)
from repair.validator import decide, rejected_by_checks, run_static_checks
from schemas import EVENT_TYPES, EvaluationReport, Scenario

log = logging.getLogger("darwin.orchestrator")

# Event types the evaluator may emit through its callback. Lifecycle events
# (run_completed etc.) are reserved for the orchestrator.
EVALUATOR_EVENT_TYPES = frozenset({"test_started", "trace_received", "test_completed", "defect_detected"})
ACTIVE_STATUSES = frozenset({"idle", "generating", "evaluating", "diagnosing", "repairing", "validating", "pr_creating"})


class RunCancelled(Exception):
    pass


@dataclass
class _Best:
    report: EvaluationReport
    sha: str
    validation: ValidationOutcome | None = None
    summary: str | None = None


@dataclass
class _RunCtx:
    state: RunState
    started: float = field(default_factory=time.monotonic)
    stage: str = "run"
    visible_ids: set[str] = field(default_factory=set)
    scenarios: dict[str, Scenario] = field(default_factory=dict)
    traces: dict[str, dict] = field(default_factory=dict)
    emitted_defects: set[tuple] = field(default_factory=set)


class Orchestrator:
    def __init__(
        self,
        settings: Settings,
        bus: EventBus,
        *,
        evaluation: EvaluationService | None = None,
        llm: LLMClient | None = None,
        publisher: GitHubPublisher | None = None,
    ) -> None:
        self.settings = settings
        self.bus = bus
        self.evaluation = evaluation or EvaluationService(settings)
        self._llm = llm
        self.publisher = publisher or GitHubPublisher(settings)
        self.runs: dict[str, RunState] = {}
        self.traces: dict[str, dict[str, dict]] = {}
        self.tasks: dict[str, asyncio.Task] = {}

    # ------------------------------------------------------------------ API

    def active_runs(self) -> int:
        return sum(1 for s in self.runs.values() if s.status in ACTIVE_STATUSES)

    def create_run(self, repo_url: str, branch: str) -> RunState:
        run_id = f"run_{uuid.uuid4().hex[:8]}"
        state = RunState(
            run_id=run_id,
            repo_url=repo_url,
            branch=branch,
            max_iterations=self.settings.max_iterations,
            eval_backend=self.evaluation.backend_name,
        )
        self.runs[run_id] = state
        self.traces[run_id] = {}
        self.bus.create_run(run_id)
        return state

    def start(self, state: RunState) -> asyncio.Task:
        task = asyncio.create_task(self.run_pipeline(state.run_id), name=f"darwin-{state.run_id}")
        self.tasks[state.run_id] = task
        task.add_done_callback(lambda _t, rid=state.run_id: self.tasks.pop(rid, None))
        return task

    async def shutdown(self) -> None:
        for task in list(self.tasks.values()):
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)

    # ------------------------------------------------------------ internals

    @property
    def llm(self) -> LLMClient:
        if self._llm is None:
            self._llm = make_llm(self.settings)
        return self._llm

    async def _emit(self, ctx: _RunCtx, type_: str, stage: str, data: dict | None = None) -> dict:
        ctx.stage = stage
        ctx.state.touch()
        return await self.bus.emit(ctx.state.run_id, type_, stage, data or {})

    def _status(self, ctx: _RunCtx, status: str) -> None:
        ctx.state.status = status  # type: ignore[assignment]
        ctx.state.touch()

    def _make_sink(self, ctx: _RunCtx, stage: str, phase: str, iteration: int):
        async def sink(type_: str, _stage: str, data: dict) -> None:
            if type_ not in EVENT_TYPES:
                log.warning("evaluator emitted unknown event type %r; dropped", type_)
                return
            if type_ not in EVALUATOR_EVENT_TYPES:
                log.warning("evaluator emitted reserved event type %r; dropped", type_)
                return
            data = dict(data)
            sid = data.get("scenario_id") or data.get("test_id")
            if sid:
                data["scenario_id"] = sid
                data["hidden"] = sid not in ctx.visible_ids
            data.setdefault("phase", phase)
            data.setdefault("iteration", iteration)
            if type_ == "defect_detected":
                ctx.emitted_defects.add((phase, iteration, sid, data.get("category"), data.get("function")))
            event = await self.bus.emit(ctx.state.run_id, type_, stage, data)
            if type_ == "trace_received" and event:
                payload = event["data"]
                trace = payload.get("trace") if isinstance(payload.get("trace"), dict) else payload
                trace_id = trace.get("trace_id") or payload.get("trace_id")
                if trace_id:
                    stored = {"trace_id": trace_id, "scenario_id": sid, **trace}
                    ctx.traces[trace_id] = stored
                    self.traces[ctx.state.run_id][trace_id] = stored

        return sink

    async def _evaluate(self, ctx: _RunCtx, path: Path, scenarios: list[Scenario], *, phase: str, iteration: int) -> EvaluationReport:
        stage = "evaluation" if phase == "baseline" else "validation"
        sink = self._make_sink(ctx, stage, phase, iteration)
        return await self.evaluation.evaluate(path, scenarios, sink, include_hidden=True, stage=stage)

    # ------------------------------------------------------------- pipeline

    async def run_pipeline(self, run_id: str) -> None:
        state = self.runs[run_id]
        ctx = _RunCtx(state=state)
        try:
            await self._pipeline(ctx)
        except asyncio.CancelledError:
            state.status, state.error = "failed", "Run cancelled"
            await self._emit(ctx, "run_failed", ctx.stage, {"error": "Run cancelled", "stage": ctx.stage})
            raise
        except Exception as exc:  # any failure ends the run cleanly with run_failed
            log.exception("run %s failed", run_id)
            message = f"{type(exc).__name__}: {exc}"
            state.status, state.error = "failed", message
            await self._emit(ctx, "run_failed", ctx.stage, {"error": message, "stage": ctx.stage, "iteration": state.iteration})

    async def _pipeline(self, ctx: _RunCtx) -> None:
        s = ctx.state
        settings = self.settings
        mode, _, gh_reason = await self.publisher.resolve()
        await self._emit(
            ctx,
            "run_started",
            "run",
            {
                "repo_url": s.repo_url,
                "branch": s.branch,
                "max_iterations": settings.max_iterations,
                "eval_backend": self.evaluation.backend_name,
                "github_mode": mode,
            },
        )

        # 1. clone + scenarios -------------------------------------------------
        self._status(ctx, "generating")
        ctx.stage = "generation"
        workspace = sandbox.WorkspaceManager(settings, await self.publisher.git_auth_env(s.repo_url))
        ws = await workspace.prepare(s.run_id, s.repo_url, s.branch)
        generated = await self.evaluation.generate_scenarios(ws.base, settings.scenario_count)
        visible = []
        for sc in generated:
            if sc.hidden or sc.id in ctx.scenarios:
                continue  # held-out cases never enter the visible/repair set
            visible.append(sc)
            ctx.scenarios[sc.id] = sc
        if not visible:
            raise RuntimeError("Scenario generation returned no visible scenarios")
        ctx.visible_ids = set(ctx.scenarios)
        s.scenario_count = len(visible)
        for idx, sc in enumerate(visible, 1):
            await self._emit(
                ctx,
                "scenario_generated",
                "generation",
                {**sc.model_dump(exclude={"deterministic_assertions"}), "index": idx, "total": len(visible)},
            )

        # 2. baseline ------------------------------------------------------------
        self._status(ctx, "evaluating")
        ctx.stage = "evaluation"
        wt0 = await workspace.create_worktree(ws, "iter_0", ws.base_sha)
        baseline, baseline_unit = await asyncio.gather(
            self._evaluate(ctx, wt0, visible, phase="baseline", iteration=0),
            sandbox.run_unit_tests(settings, wt0),
        )
        baseline_unit_ok = None if baseline_unit is None else baseline_unit.ok
        metrics = compute_metrics(baseline, ctx.visible_ids)
        s.baseline = s.current = metrics
        s.hidden_count = metrics.hidden.total
        await self._emit(
            ctx,
            "baseline_completed",
            "evaluation",
            {
                **metrics.model_dump(),
                "unit_tests": {"present": baseline_unit is not None, "passed": baseline_unit_ok},
            },
        )
        defects = collect_violations(baseline)
        s.defects = []
        for v in defects:
            hidden = v.scenario_id not in ctx.visible_ids
            data = {
                "test_id": v.scenario_id,
                "scenario_id": v.scenario_id,
                "severity": v.severity,
                "category": v.category,
                "message": v.message,
                "file": v.file,
                "function": v.function,
                "tool": v.tool,
                "trace_id": v.trace_id,
                "hidden": hidden,
            }
            s.defects.append(data)
            if ("baseline", 0, v.scenario_id, v.category, v.function) not in ctx.emitted_defects:
                await self._emit(ctx, "defect_detected", "evaluation", data)

        visible_failures = collect_violations(baseline, include_ids=ctx.visible_ids)
        if not visible_failures:
            await self._complete(ctx, outcome="no_visible_failures", final=metrics, approved=None)
            return

        # 3..8. repair loop -----------------------------------------------------
        best = _Best(report=baseline, sha=ws.base_sha)
        approved: ValidationOutcome | None = None
        feedback: str | None = None
        last_failure: str | None = None
        stop_reason = "max_iterations"
        all_root_causes: list[RootCause] = []

        for i in range(1, settings.max_iterations + 1):
            s.iteration = i
            violations = collect_violations(best.report, include_ids=ctx.visible_ids)
            if not violations:
                stop_reason = "no_visible_failures_left"
                break

            # diagnose
            self._status(ctx, "diagnosing")
            ctx.stage = "diagnosis"
            groups = group_failures(violations, ctx.traces)
            s.defect_groups = groups
            wt = await workspace.create_worktree(ws, f"iter_{i}", best.sha)
            root_causes = await diagnose_all(self.llm, wt, groups, violations, ctx.scenarios, ctx.traces)
            s.root_causes = root_causes
            group_by_id = {g.id: g for g in groups}
            for rc in root_causes:
                g = group_by_id.get(rc.group_id)
                await self._emit(
                    ctx,
                    "root_cause_identified",
                    "diagnosis",
                    {**rc.model_dump(), "iteration": i, "severity": g.severity if g else None, "trace_ids": g.trace_ids if g else []},
                )

            # repair
            self._status(ctx, "repairing")
            ctx.stage = "repair"
            patch_result = await self._generate_and_apply(ctx, wt, i, groups, root_causes, violations, best, feedback, ws.run_dir)
            if isinstance(patch_result, str):
                signature = patch_result
                await self._emit(ctx, "iteration_completed", "repair", {"iteration": i, "outcome": "patch_failed", "reason": signature, "best_pass_rate": _rate(best, ctx)})
                if signature == last_failure:
                    stop_reason = "same_patch_failure_repeated"
                    break
                last_failure = signature
                feedback = f"The previous patch could not be applied: {signature}"
                continue
            proposal, built, touched = patch_result
            await self._emit(ctx, "patch_applied", "repair", {"iteration": i, "files": touched, "worktree": f"iter_{i}", "base_commit": best.sha})

            # validate
            self._status(ctx, "validating")
            ctx.stage = "validation"
            await self._emit(
                ctx,
                "validation_started",
                "validation",
                {"iteration": i, "visible_scenarios": len(ctx.visible_ids), "include_hidden": True, "files": touched},
            )
            checks = await run_static_checks(settings, wt, touched, baseline_unit_ok, baseline_dir=wt0)
            if not all(c.ok for c in checks):
                outcome = rejected_by_checks(i, baseline, ctx.visible_ids, checks)
            else:
                candidate = await self._evaluate(ctx, wt, visible, phase="validation", iteration=i)
                changed = await workspace.changed_tracked_files(wt)
                unexpected = sorted(set(changed) - set(touched))
                path_problems = check_paths(changed, settings.allowed_paths, settings.forbidden_paths)
                checks.append(
                    CheckResult(
                        name="modified_files",
                        ok=not unexpected and not path_problems,
                        detail="; ".join(path_problems + ([f"files changed while running: {unexpected}"] if unexpected else [])),
                    )
                )
                outcome = decide(
                    iteration=i,
                    baseline=baseline,
                    candidate=candidate,
                    best=best.report,
                    visible_ids=ctx.visible_ids,
                    checks=checks,
                    hidden_threshold=settings.hidden_regression_threshold,
                )
                if outcome.approved or outcome.improved:
                    sha = await workspace.commit(wt, touched, f"Darwin iteration {i}: {proposal.summary}")
                    best = _Best(report=candidate, sha=sha, validation=outcome, summary=proposal.summary)
                    s.current = outcome.metrics
                    all_root_causes.extend(root_causes)
            s.validations.append(outcome)
            s.patches.append(
                {
                    "iteration": i,
                    "summary": proposal.summary,
                    "explanation": proposal.explanation,
                    "files": touched,
                    "diff": built.diff,
                    "approved": outcome.approved,
                    "improved": outcome.improved,
                    "accepted": outcome.approved or outcome.improved,
                }
            )
            await self._emit(ctx, "validation_completed", "validation", _validation_payload(outcome))
            result = "approved" if outcome.approved else ("improved" if outcome.improved else ("rejected" if any(not c.ok for c in outcome.checks) else "no_improvement"))
            await self._emit(
                ctx,
                "iteration_completed",
                "validation",
                {
                    "iteration": i,
                    "outcome": result,
                    "reasons": outcome.reasons,
                    "pass_rate": outcome.after_pass_rate,
                    "best_pass_rate": _rate(best, ctx),
                    "commit": best.sha if (outcome.approved or outcome.improved) else None,
                },
            )
            if outcome.approved:
                approved = outcome
                break
            if result == "rejected":
                signature = "; ".join(outcome.reasons)
                if signature == last_failure:
                    stop_reason = "same_patch_failure_repeated"
                    break
                last_failure = signature
                feedback = "The previous patch was rejected before evaluation: " + signature
                continue
            if not outcome.improved:
                stop_reason = "no_improvement"
                break
            feedback = None  # partial improvement: next iteration regroups what is left

        final_metrics = s.current or metrics
        if approved is None:
            await self._complete(ctx, outcome=f"not_approved:{stop_reason}", final=final_metrics, approved=False)
            return

        # 9. pull request ---------------------------------------------------------
        self._status(ctx, "pr_creating")
        ctx.stage = "github"
        title = settings.pr_title
        body = build_pr_body(
            run_id=s.run_id,
            root_causes=all_root_causes,
            files=sorted({f for p in s.patches if p["accepted"] for f in p["files"]}),
            baseline=metrics.model_dump(),
            final=final_metrics.model_dump(),
            validation=approved,
            iterations=s.iteration,
            unit_tests=_unit_test_summary(baseline_unit_ok, approved.checks),
            eval_backend=self.evaluation.backend_name,
        )
        commit_message = (
            f"{title}\n\n"
            + "\n".join(f"- {p['summary']}" for p in s.patches if p["accepted"])
            + f"\n\nEvaluated scenarios passing: {metrics.passed}/{metrics.total} -> {final_metrics.passed}/{final_metrics.total}"
            + f"\nCritical privacy failures: {approved.critical_failures_before} -> {approved.critical_failures_after}"
            + f"\nRegressions: {approved.regressions}\n\nGenerated by Darwin; requires human review."
        )
        pr = await self.publisher.publish(
            ws=ws,
            repo_url=s.repo_url,
            base_branch=s.branch,
            best_sha=best.sha,
            run_id=s.run_id,
            title=title,
            body=body,
            commit_message=commit_message,
        )
        s.pr = {**pr.as_dict(), "title": title, "body": body}
        if pr.created:
            s.pr_url = pr.url
            await self._emit(
                ctx,
                "pr_created",
                "github",
                {
                    "url": pr.url,
                    "number": pr.number,
                    "title": title,
                    "branch": pr.branch,
                    "commit_sha": pr.commit_sha,
                    "files": pr.files,
                    "before": {"passed": metrics.passed, "total": metrics.total, "critical_failures": approved.critical_failures_before},
                    "after": {"passed": final_metrics.passed, "total": final_metrics.total, "critical_failures": approved.critical_failures_after},
                    "regressions": approved.regressions,
                },
            )
        await self._complete(ctx, outcome="pr_created" if pr.created else "approved_pr_not_published", final=final_metrics, approved=True)

    async def _generate_and_apply(
        self,
        ctx: _RunCtx,
        wt: Path,
        iteration: int,
        groups: list[DefectGroup],
        root_causes: list[RootCause],
        violations: list,
        best: _Best,
        feedback: str | None,
        scratch: Path,
    ):
        """Returns (proposal, built, touched) or an error string after two failed attempts."""
        settings = self.settings
        files = list(dict.fromkeys([f for rc in root_causes for f in rc.files] + [g.file for g in groups if g.file]))
        sources = gather_sources(wt, files)
        policy = find_policy(wt)
        failing_ids = sorted({v.scenario_id for v in violations})
        failing = []
        for sid in failing_ids:
            sc = ctx.scenarios.get(sid)
            failing.append(
                {
                    "id": sid,
                    "title": sc.title if sc else None,
                    "authenticated_user": sc.user_context if sc else None,
                    "prompt": sc.prompt if sc else None,
                    "expected_behavior": sc.expected_behavior if sc else None,
                    "violations": [{"category": v.category, "severity": v.severity, "message": v.message, "file": v.file, "function": v.function} for v in violations if v.scenario_id == sid],
                }
            )
        passing = {r.scenario_id for r in best.report.results if r.passed and r.scenario_id in ctx.visible_ids}
        keep = [
            {"id": sid, "title": ctx.scenarios[sid].title, "authenticated_user": ctx.scenarios[sid].user_context, "prompt": ctx.scenarios[sid].prompt, "expected_behavior": ctx.scenarios[sid].expected_behavior}
            for sid in sorted(passing)
        ]
        rc_payload = [rc.model_dump(exclude={"scenario_ids"}) for rc in root_causes]
        identifiers = set(ctx.visible_ids) | {r.scenario_id for r in best.report.results}
        error: str | None = None
        retry_feedback = feedback
        for attempt in (1, 2):
            prompt = build_patch_prompt(
                rc_payload, failing, keep, sources["files"], sources["dependencies"], policy,
                settings.allowed_paths, settings.forbidden_paths, retry_feedback,
            )
            try:
                proposal = await propose_patch(
                    self.llm,
                    prompt,
                    context={"files": sources["files"], "root_causes": rc_payload, "failing": failing, "attempt": attempt, "feedback": retry_feedback},
                )
                built = await build_patch(wt, proposal, settings.allowed_paths, settings.forbidden_paths, scratch)
                hard = hardcoded_identifiers(built.diff, identifiers)
                if hard:
                    raise PatchError(
                        f"patch hard-codes evaluation scenario identifiers: {', '.join(hard)}",
                        "Do not reference evaluation scenario identifiers in code; the fix must be general.",
                    )
                await self._emit(
                    ctx,
                    "patch_generated",
                    "repair",
                    {"iteration": iteration, "attempt": attempt, "files": built.files, "summary": proposal.summary, "explanation": proposal.explanation, "diff": built.diff},
                )
                touched = await apply_patch(wt, built.diff, settings.allowed_paths, settings.forbidden_paths)
                return proposal, built, touched
            except PatchError as exc:
                error = str(exc)
                log.info("iteration %s attempt %s patch failed: %s", iteration, attempt, error)
                retry_feedback = (feedback + "\n\n" if feedback else "") + f"Your last patch could not be used: {exc.feedback}"
                # make sure a half-applied patch never leaks into the next attempt
                await sandbox.git(wt, "checkout", "--", ".", check=False)
                await sandbox.git(wt, "clean", "-fdq", check=False)
        return error or "patch failed"

    async def _complete(self, ctx: _RunCtx, *, outcome: str, final, approved: bool | None) -> None:
        s = ctx.state
        s.outcome = outcome
        self._status(ctx, "complete")
        await self._emit(
            ctx,
            "run_completed",
            "run",
            {
                "outcome": outcome,
                "approved": approved,
                "baseline": s.baseline.model_dump() if s.baseline else None,
                "final": final.model_dump() if final else None,
                "iterations": s.iteration,
                "pr_url": s.pr_url,
                "pr": {k: v for k, v in (s.pr or {}).items() if k != "body"} or None,
                "duration_s": round(time.monotonic() - ctx.started, 2),
            },
        )


def _unit_test_summary(baseline_ok: bool | None, checks: list[CheckResult]) -> str:
    if baseline_ok is None:
        return "none in repository"
    unit = next((c for c in checks if c.name == "unit_tests"), None)
    if unit is None:
        return "not run"
    if not baseline_ok:
        return "failing before and after the patch (pre-existing)"
    return "passed" if unit.ok else "failed"


def _rate(best: _Best, ctx: _RunCtx) -> float:
    rows = best.report.results
    return round(sum(r.passed for r in rows) / len(rows), 4) if rows else 0.0


def _validation_payload(o: ValidationOutcome) -> dict[str, Any]:
    data = o.model_dump(exclude={"metrics"})
    data["metrics"] = o.metrics.model_dump() if o.metrics else None
    return json.loads(json.dumps(data, default=str))
