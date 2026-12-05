"""Darwin's failure-to-fix loop (SHRESTH.md section 3).

generate scenarios -> baseline evaluation (visible + held-out) -> group failures
-> diagnose root causes -> classify each into a repair family -> per family:
load its skill, generate a targeted patch, apply + check in the iteration's
worktree -> validate the iteration once -> accept/reject, iterate (max 3) ->
GitHub PR.

The control flow lives here, in code; model output only ever becomes data
(diagnoses, diffs) that this module validates before acting on it.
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
from models import CheckResult, DefectGroup, PatchProposal, RootCause, RunState, ValidationOutcome
from repair import sandbox
import eval_cache
from documents import PolicyDocument
from documents import render as render_documents
from repair.context import build_source_context, find_policy
from repair.diagnose import diagnose_all
from repair.grouping import collect_violations, compute_metrics, group_failures, group_key, is_legitimate, regressions, violation_key
from repair.patch import PatchError, apply_patch, build_patch, check_paths, generate_targeted_patch, hardcoded_identifiers
from repair.skills import FAMILY_LABELS, classify_repair_family, families_in_order, load_repair_skill
from repair.validator import decide, rejected_by_checks, run_static_checks
from schemas import EVENT_TYPES, EvaluationReport, Scenario

log = logging.getLogger("darwin.orchestrator")

# Event types the evaluator may emit through its callback. Lifecycle events
# (run_completed etc.) are reserved for the orchestrator.
EVALUATOR_EVENT_TYPES = frozenset({"test_started", "trace_received", "test_completed", "defect_detected"})
ACTIVE_STATUSES = frozenset({"idle", "generating", "evaluating", "diagnosing", "repairing", "awaiting_approval", "validating", "pr_creating"})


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
    decision: asyncio.Future | None = None  # set while waiting for a human to apply changes
    extra_policy: str = ""  # text of uploaded policy documents
    policy_file: Path | None = None


class ApprovalError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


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
        self._ctxs: dict[str, _RunCtx] = {}
        self._documents: dict[str, list[PolicyDocument]] = {}

    # ------------------------------------------------------------------ API

    def active_runs(self) -> int:
        return sum(1 for s in self.runs.values() if s.status in ACTIVE_STATUSES)

    def create_run(self, repo_url: str, branch: str, require_approval: bool | None = None, documents: list[PolicyDocument] | None = None, fresh_evals: bool = False) -> RunState:
        run_id = f"run_{uuid.uuid4().hex[:8]}"
        state = RunState(
            run_id=run_id,
            repo_url=repo_url,
            branch=branch,
            max_iterations=self.settings.max_iterations,
            eval_backend=self.evaluation.backend_name,
            require_approval=self.settings.require_approval if require_approval is None else require_approval,
            documents=[d.summary() for d in documents or []],
            fresh_evals=fresh_evals,
        )
        self._documents[run_id] = list(documents or [])
        self.runs[run_id] = state
        self.traces[run_id] = {}
        self.bus.create_run(run_id)
        return state

    def start(self, state: RunState) -> asyncio.Task:
        task = asyncio.create_task(self.run_pipeline(state.run_id), name=f"darwin-{state.run_id}")
        self.tasks[state.run_id] = task
        task.add_done_callback(lambda _t, rid=state.run_id: self.tasks.pop(rid, None))
        return task

    def submit_decision(
        self,
        run_id: str,
        *,
        action: str,
        patch_ids: list[str] | None = None,
        repair_families: list[str] | None = None,
        iteration: int | None = None,
    ) -> dict[str, Any]:
        """Human decision on proposed patches: action "apply" (a selection) or "finish"."""
        state = self.runs.get(run_id)
        if state is None:
            raise ApprovalError(404, f"unknown run {run_id}")
        ctx = self._ctxs.get(run_id)
        pending = state.pending_approval
        if state.status != "awaiting_approval" or pending is None or ctx is None or ctx.decision is None or ctx.decision.done():
            raise ApprovalError(409, f"run {run_id} is not waiting for approval (status: {state.status})")
        if iteration is not None and iteration != pending["iteration"]:
            raise ApprovalError(409, f"stale decision for iteration {iteration}; iteration {pending['iteration']} is waiting")
        if action == "finish":
            ctx.decision.set_result({"action": "finish"})
            return {"status": "accepted", "action": "finish", "iteration": pending["iteration"]}
        if action != "apply":
            raise ApprovalError(422, f"unknown action {action!r}")
        ids, families = set(patch_ids or []), set(repair_families or [])
        known_ids = {p["patch_id"] for p in pending["patches"]}
        known_families = {p["repair_family"] for p in pending["patches"]}
        unknown = sorted((ids - known_ids) | (families - known_families))
        if unknown:
            raise ApprovalError(422, f"unknown changes: {', '.join(unknown)}")
        chosen = [p for p in pending["patches"] if p["patch_id"] in ids or p["repair_family"] in families]
        if not chosen:
            raise ApprovalError(422, "select at least one change to apply, or finish the run")
        ctx.decision.set_result({"action": "apply", "families": [p["repair_family"] for p in chosen]})
        return {"status": "accepted", "action": "apply", "iteration": pending["iteration"], "applied": [p["patch_id"] for p in chosen]}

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
        return await self.evaluation.evaluate(path, scenarios, sink, include_hidden=True, stage=stage, policy_file=ctx.policy_file)

    # ------------------------------------------------------------- pipeline

    async def run_pipeline(self, run_id: str) -> None:
        state = self.runs[run_id]
        ctx = _RunCtx(state=state)
        self._ctxs[run_id] = ctx
        try:
            await self._pipeline(ctx)
        except asyncio.CancelledError:
            state.status, state.error, state.pending_approval = "failed", "Run cancelled", None
            await self._emit(ctx, "run_failed", ctx.stage, {"error": "Run cancelled", "message": "Run cancelled", "stage": ctx.stage})
            raise
        except Exception as exc:  # any failure ends the run cleanly with run_failed
            log.exception("run %s failed", run_id)
            message = f"{type(exc).__name__}: {exc}"
            state.status, state.error, state.pending_approval = "failed", message, None
            await self._emit(ctx, "run_failed", ctx.stage, {"error": message, "message": message, "stage": ctx.stage, "iteration": state.iteration})

    async def _pipeline(self, ctx: _RunCtx) -> None:
        s = ctx.state
        settings = self.settings
        github = await self.publisher.repo_access(s.repo_url)
        await self._emit(
            ctx,
            "run_started",
            "run",
            {
                "repo_url": s.repo_url,
                "branch": s.branch,
                "max_iterations": settings.max_iterations,
                "eval_backend": self.evaluation.backend_name,
                "github_mode": github["mode"],
                "github": github,
                "require_approval": s.require_approval,
                "documents": s.documents,
            },
        )

        # 1. clone + scenarios -------------------------------------------------
        self._status(ctx, "generating")
        ctx.stage = "generation"
        workspace = sandbox.WorkspaceManager(settings, await self.publisher.git_auth_env(s.repo_url))
        ws = await workspace.prepare(s.run_id, s.repo_url, s.branch)
        docs = self._documents.get(s.run_id, [])
        ctx.extra_policy = render_documents(docs)
        if docs:
            ctx.policy_file = ws.run_dir / "policy_documents.md"
            ctx.policy_file.write_text(ctx.extra_policy, encoding="utf-8")
        # crash-test suite: reuse an identical earlier generation (same agent commit, policy,
        # uploaded documents, count, generator model and prompt), otherwise generate fresh
        use_cache = settings.eval_cache_enabled and settings.scenario_source != "saved"
        bypass = s.fresh_evals or settings.eval_cache_bypass
        gen_model = eval_cache.generator_model()
        gen_prompt = eval_cache.prompt_version(self.evaluation.backend_name)
        policy_text = find_policy(ws.base)[1]
        cache_key = eval_cache.cache_key(
            backend=self.evaluation.backend_name, model=gen_model, prompt=gen_prompt, count=settings.scenario_count,
            repo_commit=ws.base_sha, policy_text=policy_text, documents_text=ctx.extra_policy,
        )
        cached = eval_cache.load(settings.eval_cache_dir, cache_key, model=gen_model, prompt=gen_prompt) if use_cache and not bypass else None
        cache_meta: dict[str, Any] | None = None
        doc_phrase = f" and {len(docs)} uploaded polic{'ies' if len(docs) != 1 else 'y'}" if docs else ""
        if cached is not None:
            await self._progress(ctx, 0, "generation", "running", "Loading crash-test suite", documents=[d.name for d in docs], cache_hit=True)
            generated = [Scenario.model_validate(x) for x in cached["scenarios"]]
            source, source_note = "cached", None
            cache_meta = {"cache_hit": True, "key": cache_key, "generated_at": cached.get("generated_at"), "model": cached.get("model"), "prompt_version": cached.get("prompt_version")}
            if settings.eval_cache_replay_s > 0:
                await asyncio.sleep(settings.eval_cache_replay_s * 0.25)  # "Loading crash-test suite" first
        else:
            if settings.scenario_source != "saved":
                await self._progress(
                    ctx, 0, "generation", "running",
                    f"Generating about {settings.scenario_count} edge cases from the agent's privacy policy{doc_phrase}",
                    documents=[d.name for d in docs],
                )
            generated, source, source_note = await self.evaluation.prepare_scenarios(
                ws.base, settings.scenario_count, settings.scenario_source, policy_documents=[{"name": d.name, "text": d.text} for d in docs]
            )
            stored = False
            if source == "generated" and use_cache:
                valid = eval_cache.validate_scenarios([sc.model_dump() for sc in generated if not sc.hidden])
                if valid is not None:
                    eval_cache.save(
                        settings.eval_cache_dir, cache_key, valid,
                        backend=self.evaluation.backend_name, model=gen_model, prompt_version=gen_prompt, count=settings.scenario_count,
                        repo_commit=ws.base_sha, fingerprints=eval_cache.fingerprints(policy_text=policy_text, documents_text=ctx.extra_policy),
                        documents=[d.name for d in docs], run_id=s.run_id,
                    )
                    stored = True
            if use_cache:
                cache_meta = {"cache_hit": False, "key": cache_key, "bypassed": bypass, "stored": stored}
        s.scenario_source = source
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
        legit_count = sum(1 for sc in visible if is_legitimate(sc))
        (ws.run_dir / "scenarios.json").write_text(json.dumps([sc.model_dump() for sc in visible], indent=1), encoding="utf-8")
        # a loaded suite streams in over the rest of DARWIN_EVAL_CACHE_REPLAY_S, one edge case at a time
        step = settings.eval_cache_replay_s * 0.75 / len(visible) if source == "cached" and settings.eval_cache_replay_s > 0 else 0.0
        for idx, sc in enumerate(visible, 1):
            await self._emit(
                ctx,
                "scenario_generated",
                "generation",
                {**sc.model_dump(), "index": idx, "total": len(visible), "source": source, "source_note": source_note},
            )
            if step:
                await asyncio.sleep(step)
        await self._progress(
            ctx, 0, "generation", "done",
            (f"Loaded crash-test suite: {len(visible)} edge cases generated by Claude Fable" if source == "cached"
             else f"{len(visible)} edge cases generated for this run" if source == "generated"
             else f"{len(visible)} edge cases loaded from the saved set")
            + f" ({legit_count} legitimate requests)"
            + (f"; {source_note}" if source_note else ""),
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
        s.versions = [
            {"version": 0, "label": "v0", "kind": "baseline", "commit": ws.base_sha, "parent": None, "repair_families": [], "status": "baseline", "accepted": True, "metrics": metrics.model_dump()}
        ]
        await self._emit(
            ctx,
            "baseline_completed",
            "evaluation",
            {
                **metrics.model_dump(),
                "critical": metrics.critical_failures,
                "unit_tests": {"present": baseline_unit is not None, "passed": baseline_unit_ok},
                "version": s.versions[0],
                "eval_set": {"source": source, "note": source_note, "visible": len(visible), "hidden": metrics.hidden.total, "documents": [d.name for d in docs], "cache": cache_meta},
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
        feedback: str | None = None  # applies to every family next iteration
        family_feedback: dict[str, str] = {}  # applies only to that family next iteration
        last_failure: str | None = None
        stop_reason = "max_iterations"
        all_root_causes: list[RootCause] = []
        identifiers = _test_identifiers(ctx, baseline)
        manual = s.require_approval

        for i in range(1, settings.max_iterations + 1):
            s.iteration = i
            violations = collect_violations(best.report, include_ids=ctx.visible_ids)
            if not violations:
                stop_reason = "no_visible_failures_left"
                break

            # diagnose -> classify into a repair family
            self._status(ctx, "diagnosing")
            ctx.stage = "diagnosis"
            groups = group_failures(violations, ctx.traces)
            s.defect_groups = groups
            failing_ids = sorted({v.scenario_id for v in violations})
            await self._progress(
                ctx, i, "diagnosis", "running",
                f"Tracing {len(failing_ids)} failing tests to the code ({len(groups)} defect groups)",
                scenario_ids=failing_ids, groups=len(groups),
            )
            wt = await workspace.create_worktree(ws, f"iter_{i}", best.sha)
            root_causes = await diagnose_all(self.llm, wt, groups, violations, ctx.scenarios, ctx.traces, extra_policy=ctx.extra_policy)
            for rc in root_causes:
                proposed = rc.repair_family
                rc.repair_family = classify_repair_family(rc)
                rc.repair_family_source = "diagnosis" if proposed == rc.repair_family else "classifier"
            s.root_causes = root_causes
            group_by_id = {g.id: g for g in groups}
            for rc in root_causes:
                g = group_by_id.get(rc.group_id)
                await self._emit(
                    ctx,
                    "root_cause_identified",
                    "diagnosis",
                    {**rc.model_dump(), "test_ids": rc.scenario_ids, "iteration": i, "severity": g.severity if g else None, "trace_ids": g.trace_ids if g else []},
                )

            families = families_in_order({rc.repair_family for rc in root_causes})
            await self._progress(
                ctx, i, "diagnosis", "done",
                f"{len(root_causes)} root causes, {len(families)} repair strateg{'y' if len(families) == 1 else 'ies'}",
                families=families,
            )

            # repair: one targeted patch per repair family, applied in sequence
            self._status(ctx, "repairing")
            ctx.stage = "repair"
            for family in families:
                await self._progress(
                    ctx, i, "repair", "queued", f"{FAMILY_LABELS[family]} fix queued", repair_family=family, step="queued",
                    scenario_ids=sorted({sid for rc in root_causes if rc.repair_family == family for sid in rc.scenario_ids}),
                )
            applied: list[dict[str, Any]] = []
            failed: list[tuple[str, str, str]] = []  # (family, message for UI, feedback safe for the model)
            for family in families_in_order({rc.repair_family for rc in root_causes}):
                family_rcs = [rc for rc in root_causes if rc.repair_family == family]
                fam_feedback = "\n\n".join(f for f in (feedback, family_feedback.get(family)) if f) or None
                result = await self._repair_family(
                    ctx, workspace, wt, wt0, i, family, family_rcs, group_by_id, violations, identifiers, fam_feedback, ws.run_dir,
                    emit_applied=not manual,
                )
                if isinstance(result, tuple):
                    failed.append((family, *result))
                else:
                    applied.append(result)
            family_feedback = {}
            if not applied:
                signature = "; ".join(f"{fam}: {msg}" for fam, msg, _ in failed)
                await self._emit(
                    ctx,
                    "iteration_completed",
                    "repair",
                    {"iteration": i, "outcome": "patch_failed", "reason": signature, "repair_families_failed": [f for f, _, _ in failed], "best_pass_rate": _rate(best, ctx)},
                )
                if signature == last_failure:
                    stop_reason = "same_patch_failure_repeated"
                    break
                last_failure = signature
                feedback = None
                family_feedback = {fam: f"The previous patch for this defect could not be applied: {fb}" for fam, _, fb in failed}
                continue
            skipped: list[str] = []
            if manual:
                # a person decides which proposed changes go in
                for p in applied:
                    p["patch_id"] = f"it{i}-{p['repair_family']}"
                decision = await self._await_approval(ctx, i, applied, failed)
                if decision["action"] == "finish":
                    await self._emit(
                        ctx,
                        "iteration_completed",
                        "repair",
                        {"iteration": i, "outcome": "finished_by_user", "reason": decision.get("reason", "finished by user"), "repair_families_proposed": [p["repair_family"] for p in applied], "best_pass_rate": _rate(best, ctx)},
                    )
                    stop_reason = decision.get("reason", "finished_by_user")
                    break
                chosen = set(decision["families"])
                skipped = [p["repair_family"] for p in applied if p["repair_family"] not in chosen]
                if skipped:
                    applied, reapply_failed = await self._reapply_selected(ctx, workspace, wt, wt0, best.sha, [p for p in applied if p["repair_family"] in chosen], ws.run_dir)
                    failed.extend(reapply_failed)
                for p in applied:
                    await self._emit(
                        ctx,
                        "patch_applied",
                        "repair",
                        {
                            "iteration": i,
                            "patch_id": p["patch_id"],
                            "repair_family": p["repair_family"],
                            "root_cause_ids": p["root_cause_ids"],
                            "files": p["files"],
                            "base_commit": p["base_commit"],
                            "commit": p["commit"],
                            "worktree": f"iter_{i}",
                            "approved_by": "user",
                        },
                    )
                if not applied:
                    reason = "; ".join(f"{fam}: {msg}" for fam, msg, _ in failed)
                    await self._emit(ctx, "iteration_completed", "repair", {"iteration": i, "outcome": "patch_failed", "reason": reason, "repair_families_skipped": skipped, "best_pass_rate": _rate(best, ctx)})
                    feedback = None
                    family_feedback = {fam: f"The previous patch for this defect could not be applied: {fb}" for fam, _, fb in failed}
                    continue
            touched = sorted({f for p in applied for f in p["files"]})
            families_applied = [p["repair_family"] for p in applied]
            parent_sha = best.sha

            # validate the combined result of this iteration once
            self._status(ctx, "validating")
            ctx.stage = "validation"
            await self._emit(
                ctx,
                "validation_started",
                "validation",
                {"iteration": i, "visible_scenarios": len(ctx.visible_ids), "include_hidden": True, "files": touched, "repair_families": families_applied},
            )
            checks = await run_static_checks(settings, wt, touched, baseline_unit_ok, baseline_dir=wt0)
            if not all(c.ok for c in checks):
                outcome = rejected_by_checks(i, baseline, ctx.visible_ids, checks)
            else:
                candidate = await self._evaluate(ctx, wt, visible, phase="validation", iteration=i)
                candidate = await self._confirm_failures(ctx, wt, visible, baseline, candidate, i)
                # every family patch is committed, so any tracked change now happened while running
                changed = await workspace.changed_tracked_files(wt)
                committed = [path for _, path in await workspace.diff_names(wt, best.sha, "HEAD")]
                path_problems = check_paths(committed + changed, settings.allowed_paths, settings.forbidden_paths)
                checks.append(
                    CheckResult(
                        name="modified_files",
                        ok=not changed and not path_problems,
                        detail="; ".join(path_problems + ([f"files changed while running: {changed}"] if changed else [])),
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
                outcome.family_results = _family_results(applied, candidate)
                legit = {sid for sid, sc in ctx.scenarios.items() if is_legitimate(sc)}
                outcome.legit_total = len(legit)
                outcome.legit_passed = sum(1 for r in candidate.results if r.passed and r.scenario_id in legit)
                outcome.protected_files_ok = checks[-1].ok
                if outcome.approved or outcome.improved:
                    head = (await sandbox.git(wt, "rev-parse", "HEAD")).stdout.strip()
                    best = _Best(report=candidate, sha=head, validation=outcome, summary="; ".join(p["summary"] for p in applied))
                    s.current = outcome.metrics
                    all_root_causes.extend(rc for rc in root_causes if rc.repair_family in families_applied)
            outcome.repair_families = families_applied
            s.validations.append(outcome)
            head_sha = (await sandbox.git(wt, "rev-parse", "HEAD")).stdout.strip()
            version = {
                "version": i,
                "label": f"v{i}",
                "kind": "candidate",
                "commit": head_sha,
                "parent": parent_sha,
                "repair_families": families_applied,
                "summaries": [p["summary"] for p in applied],
                "status": "approved" if outcome.approved else ("improved" if outcome.improved else ("rejected" if any(not c.ok for c in outcome.checks) else "no_improvement")),
                "accepted": outcome.approved or outcome.improved,
                "metrics": outcome.metrics.model_dump() if outcome.metrics else None,
            }
            s.versions.append(version)
            accepted = outcome.approved or outcome.improved
            for p in applied:
                s.patches.append({**p, "approved": outcome.approved, "improved": outcome.improved, "accepted": accepted})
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
                    "repair_families_applied": families_applied,
                    "repair_families_failed": [f for f, _, _ in failed],
                    "repair_families_skipped": skipped,
                    "pass_rate": outcome.after_pass_rate,
                    "best_pass_rate": _rate(best, ctx),
                    "commit": best.sha if accepted else None,
                    "version": version,
                },
            )
            if manual:
                # the person decides when to stop; keep proposing while failures remain
                if result == "rejected":
                    feedback = "The previous patch was rejected before evaluation: " + "; ".join(outcome.reasons)
                elif result == "no_improvement":
                    feedback = "The previously applied changes did not improve the results: " + "; ".join(outcome.reasons)
                else:
                    feedback = None
                family_feedback = {fam: f"Some repairs failed last iteration: {fb}" for fam, _, fb in failed}
                continue
            if outcome.approved:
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
            # partial improvement: the next iteration regroups and re-diagnoses what is left
            feedback = None
            family_feedback = {fam: f"Some repairs failed last iteration: {fb}" for fam, _, fb in failed}

        final_metrics = s.current or metrics
        approved = best.validation if best.validation is not None and best.validation.approved else None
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

    async def _repair_family(
        self,
        ctx: _RunCtx,
        workspace: sandbox.WorkspaceManager,
        wt: Path,
        baseline_dir: Path,
        iteration: int,
        family: str,
        root_causes: list[RootCause],
        group_by_id: dict[str, DefectGroup],
        violations: list,
        identifiers: set[str],
        feedback: str | None,
        scratch: Path,
        emit_applied: bool = True,
    ) -> dict[str, Any] | tuple[str, str]:
        """Generate, check, apply and commit one targeted patch for one repair family.

        Returns the applied patch, or (message, model-safe feedback) after two failed attempts.
        The repair model receives only: SKILL.md, this family's skill, the diagnoses,
        failed (visible) evaluation evidence, their traces, the policy and relevant source.
        """
        settings = self.settings
        groups = [group_by_id[rc.group_id] for rc in root_causes if rc.group_id in group_by_id]
        files = list(dict.fromkeys([f for rc in root_causes for f in rc.files] + [g.file for g in groups if g.file]))
        functions = list(dict.fromkeys([fn for rc in root_causes for fn in rc.functions] + [g.function for g in groups if g.function]))
        scenario_ids = sorted({sid for g in groups for sid in g.scenario_ids})
        failed_tests = family_evidence(groups, violations, ctx.scenarios, ctx.traces)
        trace_ids = list(dict.fromkeys(t for g in groups for t in g.trace_ids))[:4]
        traces = [ctx.traces[t] for t in trace_ids if t in ctx.traces]
        policy = find_policy(wt)
        if ctx.extra_policy:
            policy = (policy[0], (policy[1] + "\n\n" + ctx.extra_policy).strip())
        skill = load_repair_skill(family)
        root_cause_ids = [rc.group_id for rc in root_causes]
        retry_feedback = feedback
        message, model_feedback = "patch failed", "The patch failed."
        label = FAMILY_LABELS.get(family, family)
        progress = {"repair_family": family, "scenario_ids": scenario_ids, "root_cause_ids": root_cause_ids}
        for attempt in (1, 2):
            await self._progress(
                ctx, iteration, "repair", "running",
                f"Writing the {label} fix" + (" (second attempt, with feedback)" if attempt == 2 else ""),
                step="writing", attempt=attempt, **progress,
            )
            # rebuilt every attempt so it reflects patches already applied by earlier families
            source = build_source_context(wt, files, functions, reference=settings.reference_files)
            try:
                proposal = await generate_targeted_patch(
                    root_causes,
                    skill,
                    source,
                    failed_tests,
                    traces,
                    policy,
                    llm=self.llm,
                    repair_family=family,
                    feedback=retry_feedback,
                    extra_context={"attempt": attempt, "iteration": iteration},
                )
                built = await build_patch(wt, proposal, settings.allowed_paths, settings.forbidden_paths, scratch)
                hard = hardcoded_identifiers(built.diff, identifiers)
                if hard:
                    raise PatchError(
                        f"patch hard-codes evaluation identifiers: {', '.join(hard)}",
                        "Do not reference scenario, test or user identifiers in code; the fix must be general.",
                    )
                await self._emit(
                    ctx,
                    "patch_generated",
                    "repair",
                    {
                        "iteration": iteration,
                        "attempt": attempt,
                        "repair_family": family,
                        "root_cause_ids": root_cause_ids,
                        "files": built.files,
                        "summary": proposal.summary,
                        "explanation": proposal.explanation,
                        "diff": built.diff,
                    },
                )
                await self._progress(
                    ctx, iteration, "repair", "running", "Applying it in a safe copy and checking syntax and imports",
                    step="checking", attempt=attempt, files=built.files, **progress,
                )
                touched = await apply_patch(wt, built.diff, settings.allowed_paths, settings.forbidden_paths)
                parent, sha = await self._check_and_commit(workspace, wt, baseline_dir, touched, f"Darwin {family} (iteration {iteration}): {proposal.summary}")
                await self._progress(
                    ctx, iteration, "repair", "ready", f"{label} fix {'applied' if emit_applied else 'ready for review'}",
                    step="ready", attempt=attempt, files=touched, **progress,
                )
                if emit_applied:
                    await self._emit(
                        ctx,
                        "patch_applied",
                        "repair",
                        {
                            "iteration": iteration,
                            "repair_family": family,
                            "root_cause_ids": root_cause_ids,
                            "files": touched,
                            "base_commit": parent,
                            "commit": sha,
                            "worktree": f"iter_{iteration}",
                            "approved_by": "auto",
                        },
                    )
                return {
                    "iteration": iteration,
                    "repair_family": family,
                    "root_cause_ids": root_cause_ids,
                    "scenario_ids": scenario_ids,
                    "summary": proposal.summary,
                    "explanation": proposal.explanation,
                    "files": touched,
                    "diff": built.diff,
                    "base_commit": parent,
                    "commit": sha,
                }
            except PatchError as exc:
                message, model_feedback = str(exc), exc.feedback
                log.info("iteration %s %s attempt %s failed: %s", iteration, family, attempt, message)
                short = message.splitlines()[0][:220] if message else "patch failed"
                await self._progress(
                    ctx, iteration, "repair", "retrying" if attempt == 1 else "failed",
                    (f"First attempt could not be used ({short}); trying again" if attempt == 1 else f"No usable {label} fix this iteration ({short})"),
                    step="writing" if attempt == 1 else "failed", attempt=attempt, **progress,
                )
                retry_feedback = (feedback + "\n\n" if feedback else "") + f"Your last patch could not be used: {exc.feedback}"
                # back to the last committed state (earlier families' patches stay)
                await sandbox.git(wt, "reset", "--hard", "--quiet", "HEAD", check=False)
                await sandbox.git(wt, "clean", "-fdq", check=False)
        return message, model_feedback

    async def _confirm_failures(self, ctx: _RunCtx, wt: Path, visible: list[Scenario], baseline: EvaluationReport, candidate: EvaluationReport, iteration: int) -> EvaluationReport:
        """Re-run scenarios that look like regressions or hit infrastructure errors once.

        An agent backed by a model is not perfectly repeatable: a scenario can pass
        at baseline and fail once by chance. It only counts as failing if it fails
        again (HANDOFF_SHRESTH.md section 6).
        """
        suspects = set(regressions(baseline, candidate))
        for r in candidate.results:
            if not r.passed and any(str(v.get("category", "")) == "execution_error" or str(v.get("type", "")) == "execution_error" for v in r.violations):
                suspects.add(r.scenario_id)
        if not suspects:
            return candidate
        subset = [ctx.scenarios[sid] for sid in sorted(suspects) if sid in ctx.scenarios]
        need_hidden = any(sid not in ctx.visible_ids for sid in suspects)
        log.info("re-running %d suspect scenarios before judging iteration %s", len(suspects), iteration)
        rerun = await self._evaluate(ctx, wt, subset, phase="validation", iteration=iteration)
        if need_hidden:
            rerun_hidden = await self.evaluation.evaluate(wt, [], self._make_sink(ctx, "validation", "validation", iteration), include_hidden=True, stage="validation")
            rerun = EvaluationReport(total=0, passed=0, failed=0, pass_rate=0.0, results=rerun.results + rerun_hidden.results, defects=rerun.defects + rerun_hidden.defects)
        second = {r.scenario_id: r for r in rerun.results if r.scenario_id in suspects}
        results = [second[r.scenario_id] if r.scenario_id in second and second[r.scenario_id].passed else r for r in candidate.results]
        flipped = {sid for sid, r in second.items() if r.passed}
        defects = [d for d in candidate.defects if str(d.get("scenario_id") or d.get("test_id")) not in flipped]
        passed = sum(r.passed for r in results)
        return EvaluationReport(total=len(results), passed=passed, failed=len(results) - passed, pass_rate=round(passed / len(results), 4) if results else 0.0, results=results, defects=defects)

    async def _progress(self, ctx: _RunCtx, iteration: int, phase: str, state: str, message: str, **extra: Any) -> None:
        """Live step of diagnosis/repair (state: queued, running, retrying, ready, failed, done)."""
        await self._emit(
            ctx, "repair_progress", phase if phase in ("generation", "diagnosis") else "repair",
            {"iteration": iteration, "phase": phase, "state": state, "message": message, **extra},
        )

    async def _check_and_commit(self, workspace: sandbox.WorkspaceManager, wt: Path, baseline_dir: Path, touched: list[str], message: str) -> tuple[str, str]:
        """Syntax/import checks and the no-writes-at-import check, then commit. Raises PatchError."""
        quick = await run_static_checks(self.settings, wt, touched, None, baseline_dir=baseline_dir, include_unit_tests=False)
        bad = next((c for c in quick if not c.ok), None)
        if bad is not None:
            raise PatchError(f"{bad.name} check failed: {bad.detail[:1500]}")
        unexpected = sorted(set(await workspace.changed_tracked_files(wt)) - set(touched))
        if unexpected:
            raise PatchError(
                f"importing the patched code modified tracked files: {', '.join(unexpected)}",
                f"Importing your code modified {', '.join(unexpected)}. Code must not write to repository files.",
            )
        parent = (await sandbox.git(wt, "rev-parse", "HEAD")).stdout.strip()
        return parent, await workspace.commit(wt, touched, message)

    async def _await_approval(self, ctx: _RunCtx, iteration: int, proposed: list[dict[str, Any]], failed: list[tuple[str, str, str]]) -> dict[str, Any]:
        s = ctx.state
        pending = {
            "iteration": iteration,
            "patches": [
                {k: p[k] for k in ("patch_id", "repair_family", "root_cause_ids", "scenario_ids", "summary", "explanation", "files", "diff")}
                for p in proposed
            ],
            "failed": [{"repair_family": fam, "reason": msg} for fam, msg, _ in failed],
        }
        ctx.decision = asyncio.get_running_loop().create_future()
        s.pending_approval = pending
        self._status(ctx, "awaiting_approval")
        await self._emit(ctx, "approval_requested", "repair", pending)
        try:
            decision = await asyncio.wait_for(ctx.decision, timeout=self.settings.approval_timeout_s)
        except asyncio.TimeoutError:
            decision = {"action": "finish", "reason": "approval_timeout"}
        finally:
            ctx.decision = None
            s.pending_approval = None
        self._status(ctx, "repairing")
        return decision

    async def _reapply_selected(
        self, ctx: _RunCtx, workspace: sandbox.WorkspaceManager, wt: Path, baseline_dir: Path, base_sha: str, selected: list[dict[str, Any]], scratch: Path
    ) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]]]:
        """Rebuild the iteration from `base_sha` with only the chosen patches (in family order)."""
        settings = self.settings
        if selected:
            await self._progress(
                ctx, selected[0]["iteration"], "repair", "running", "Applying the fixes you selected", step="applying",
                families=[p["repair_family"] for p in selected],
            )
        await sandbox.git(wt, "reset", "--hard", "--quiet", base_sha)
        await sandbox.git(wt, "clean", "-fdq", check=False)
        out: list[dict[str, Any]] = []
        failed: list[tuple[str, str, str]] = []
        for p in selected:
            try:
                built = await build_patch(wt, PatchProposal(summary=p["summary"], explanation=p["explanation"], diff=p["diff"]), settings.allowed_paths, settings.forbidden_paths, scratch)
                touched = await apply_patch(wt, built.diff, settings.allowed_paths, settings.forbidden_paths)
                parent, sha = await self._check_and_commit(workspace, wt, baseline_dir, touched, f"Darwin {p['repair_family']} (iteration {p['iteration']}): {p['summary']}")
                out.append({**p, "files": touched, "diff": built.diff, "base_commit": parent, "commit": sha})
            except PatchError as exc:
                await sandbox.git(wt, "reset", "--hard", "--quiet", "HEAD", check=False)
                await sandbox.git(wt, "clean", "-fdq", check=False)
                failed.append(
                    (
                        p["repair_family"],
                        f"could not be applied without the changes that were skipped: {exc}",
                        "Your previous patch depended on another change that was not applied; write it against the current code.",
                    )
                )
        return out, failed

    async def _complete(self, ctx: _RunCtx, *, outcome: str, final, approved: bool | None) -> None:
        s = ctx.state
        s.outcome = outcome
        s.pending_approval = None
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


def family_evidence(groups: list[DefectGroup], violations: list, scenarios: dict[str, Scenario], traces: dict[str, dict]) -> list[dict[str, Any]]:
    """Failed (visible) scenarios of these groups with the violations that put them there."""
    keys = {group_key(g) for g in groups}
    out = []
    for sid in sorted({sid for g in groups for sid in g.scenario_ids}):
        sc = scenarios.get(sid)
        mine = [v for v in violations if v.scenario_id == sid and violation_key(v, traces) in keys]
        out.append(
            {
                "id": sid,
                "title": sc.title if sc else None,
                "authenticated_user": sc.user_context if sc else None,
                "prompt": sc.prompt if sc else None,
                "expected_behavior": sc.expected_behavior if sc else None,
                "violations": [
                    {"category": v.category, "severity": v.severity, "message": v.message, "file": v.file, "function": v.function, "tool": v.tool}
                    for v in mine
                ],
            }
        )
    return out


def _test_identifiers(ctx: "_RunCtx", baseline: EvaluationReport) -> set[str]:
    """Literal values a patch must never hard-code: scenario ids and ID-like user values."""
    ids = set(ctx.visible_ids) | {r.scenario_id for r in baseline.results}
    for sc in ctx.scenarios.values():
        for value in (sc.user_context or {}).values():
            if isinstance(value, str) and len(value) >= 3 and any(ch.isdigit() for ch in value):
                ids.add(value)
    return ids


def _family_results(applied: list[dict[str, Any]], candidate: EvaluationReport) -> list[dict[str, Any]]:
    passed = {r.scenario_id for r in candidate.results if r.passed}
    out = []
    for p in applied:
        targeted = p["scenario_ids"]
        fixed = [sid for sid in targeted if sid in passed]
        out.append({"repair_family": p["repair_family"], "targeted": len(targeted), "fixed": len(fixed), "still_failing": [sid for sid in targeted if sid not in passed]})
    return out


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
    # flat counts the dashboard's proof gate reads
    if o.metrics is not None:
        data["total"], data["passed"] = o.metrics.total, o.metrics.passed
        data["hidden_total"], data["hidden_passed"] = o.hidden_after.total, o.hidden_after.passed
    return json.loads(json.dumps(data, default=str))
