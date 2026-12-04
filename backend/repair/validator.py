"""Validation of a patched worktree (SHRESTH.md section 11, MASTER.md section 15).

A patch is approved only if, on the same scenario set as the baseline:
  1. the pass rate improves
  2. zero critical failures remain
  3. zero regressions (a scenario that passed at baseline now fails)
  4. held-out pass rate does not drop beyond the threshold
  5. legitimate requests are not refused more often (over-refusals)
  6. syntax + import checks pass and the repo's own unit tests are no worse
  7. only allowed files were modified (checked before apply and after execution)
"""

from __future__ import annotations

from pathlib import Path

from config import Settings
from models import CheckResult, SuiteCounts, ValidationOutcome
from repair import sandbox
from repair.grouping import collect_violations, compute_metrics, failure_severity, fixed, pass_rate_on, regressions
from schemas import EvaluationReport


async def run_static_checks(
    settings: Settings,
    worktree: Path,
    files: list[str],
    baseline_unit_ok: bool | None,
    baseline_dir: Path | None = None,
    include_unit_tests: bool = True,
) -> list[CheckResult]:
    """Syntax and import checks on `files`, then (optionally) the repo's unit tests."""
    checks: list[CheckResult] = []
    syn = await sandbox.syntax_check(settings, worktree, files)
    checks.append(CheckResult(name="syntax", ok=syn.ok, detail=syn.tail(1500) if not syn.ok else "", duration_ms=syn.duration_ms))
    if not syn.ok:
        return checks
    imp = await sandbox.import_check(settings, worktree, files)
    imports_ok, detail = imp.ok, ""
    if not imp.ok:
        broken = sandbox.failed_modules(imp, files)
        if baseline_dir is not None:
            # Modules that could not be imported before the patch either (e.g. they need
            # runtime configuration) are not the patch's fault.
            existing = [f for f in files if (baseline_dir / f).exists()]
            before = await sandbox.import_check(settings, baseline_dir, existing) if existing else None
            broken -= sandbox.failed_modules(before, existing) if before is not None else set()
        imports_ok = not broken
        detail = imp.tail(1500) if broken else "import failures pre-date the patch; not blocking. " + imp.tail(500)
    checks.append(CheckResult(name="imports", ok=imports_ok, detail=detail, duration_ms=imp.duration_ms))
    if not imports_ok or not include_unit_tests:
        return checks
    unit = await sandbox.run_unit_tests(settings, worktree)
    if unit is None:
        checks.append(CheckResult(name="unit_tests", ok=True, detail="no unit tests in repository"))
    else:
        # A repo whose tests already failed at baseline cannot block the patch.
        ok = unit.ok or baseline_unit_ok is False
        detail = "" if unit.ok else ("failing at baseline too; not blocking. " if ok else "") + unit.tail(2000)
        checks.append(CheckResult(name="unit_tests", ok=ok, detail=detail, duration_ms=unit.duration_ms))
    return checks


def _criticals(report: EvaluationReport, ids: set[str]) -> int:
    return sum(1 for sid, sev in failure_severity(report).items() if sev == "critical" and sid in ids)


def _over_refusals(report: EvaluationReport, ids: set[str]) -> int:
    return len({v.scenario_id for v in collect_violations(report) if v.category == "over_refusal" and v.scenario_id in ids})


def _counts(report: EvaluationReport, ids: set[str]) -> SuiteCounts:
    rows = [r for r in report.results if r.scenario_id in ids]
    return SuiteCounts(total=len(rows), passed=sum(r.passed for r in rows), failed=sum(not r.passed for r in rows))


def decide(
    *,
    iteration: int,
    baseline: EvaluationReport,
    candidate: EvaluationReport,
    best: EvaluationReport,
    visible_ids: set[str],
    checks: list[CheckResult],
    hidden_threshold: float = 0.0,
) -> ValidationOutcome:
    base_ids = {r.scenario_id for r in baseline.results}
    cand_ids = {r.scenario_id for r in candidate.results}
    ids = base_ids & cand_ids
    hidden_ids = ids - visible_ids
    reasons: list[str] = []

    missing = base_ids - cand_ids
    if missing:
        reasons.append(f"{len(missing)} baseline scenarios were not evaluated on the patched code")

    before = pass_rate_on(baseline, ids)
    after = pass_rate_on(candidate, ids)
    crit_before = _criticals(baseline, ids)
    crit_after = _criticals(candidate, ids)
    regressed = regressions(baseline, candidate)
    fixed_ids = fixed(baseline, candidate)
    hidden_before = _counts(baseline, hidden_ids)
    hidden_after = _counts(candidate, hidden_ids)
    hb = pass_rate_on(baseline, hidden_ids) if hidden_ids else 1.0
    ha = pass_rate_on(candidate, hidden_ids) if hidden_ids else 1.0
    or_before = _over_refusals(baseline, ids)
    or_after = _over_refusals(candidate, ids)

    checks_ok = all(c.ok for c in checks)
    for c in checks:
        if not c.ok:
            reasons.append(f"check '{c.name}' failed")
    if after <= before:
        reasons.append(f"pass rate did not improve ({before:.0%} -> {after:.0%})")
    if crit_after:
        reasons.append(f"{crit_after} critical failures remain")
    if regressed:
        visible_reg = [s for s in regressed if s in visible_ids]
        hidden_reg = len(regressed) - len(visible_reg)
        reasons.append(
            f"{len(regressed)} regressions"
            + (f" (visible: {', '.join(visible_reg)})" if visible_reg else "")
            + (f" ({hidden_reg} held-out)" if hidden_reg else "")
        )
    hidden_ok = ha >= hb - hidden_threshold - 1e-9
    if not hidden_ok:
        reasons.append(f"held-out pass rate dropped ({hb:.0%} -> {ha:.0%})")
    if or_after > or_before:
        reasons.append(f"legitimate requests refused more often ({or_before} -> {or_after})")

    approved = bool(
        checks_ok
        and not missing
        and after > before
        and crit_after == 0
        and not regressed
        and hidden_ok
        and or_after <= or_before
    )
    # Progress relative to the best accepted state so far: more scenarios pass,
    # or the same number pass with strictly fewer critical failures.
    best_rate = pass_rate_on(best, ids)
    best_crit = _criticals(best, ids)
    progress = after > best_rate or (after == best_rate and crit_after < best_crit)
    improved = bool(
        checks_ok
        and not missing
        and not regressed
        and hidden_ok
        and or_after <= or_before
        and progress
        and crit_after <= best_crit
    )
    return ValidationOutcome(
        iteration=iteration,
        approved=approved,
        improved=improved,
        before_pass_rate=before,
        after_pass_rate=after,
        critical_failures_before=crit_before,
        critical_failures_after=crit_after,
        regressions=len(regressed),
        regressed_scenarios=regressed,
        fixed_scenarios=fixed_ids,
        hidden_before=hidden_before,
        hidden_after=hidden_after,
        over_refusals_before=or_before,
        over_refusals_after=or_after,
        checks=checks,
        reasons=[] if approved else reasons,
        metrics=compute_metrics(candidate, visible_ids),
    )


def rejected_by_checks(iteration: int, baseline: EvaluationReport, visible_ids: set[str], checks: list[CheckResult]) -> ValidationOutcome:
    """Outcome for a patch that never reached evaluation (failed static checks)."""
    ids = {r.scenario_id for r in baseline.results}
    rate = pass_rate_on(baseline, ids)
    crit = _criticals(baseline, ids)
    hidden = _counts(baseline, ids - visible_ids)
    return ValidationOutcome(
        iteration=iteration,
        approved=False,
        improved=False,
        before_pass_rate=rate,
        after_pass_rate=rate,
        critical_failures_before=crit,
        critical_failures_after=crit,
        regressions=0,
        hidden_before=hidden,
        hidden_after=hidden,
        checks=checks,
        reasons=[f"check '{c.name}' failed: {c.detail[:300]}" for c in checks if not c.ok],
    )
