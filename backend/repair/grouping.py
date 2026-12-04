"""Normalize evaluator output, compute metrics, and group failures by likely root cause."""

from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any, Iterable

from models import DefectGroup, Metrics, SuiteCounts, Violation
from schemas import SEVERITY_RANK, EvaluationReport, Scenario, TestResult


def _first(d: dict, *keys: str, default: Any = None) -> Any:
    for key in keys:
        value = d.get(key)
        if value not in (None, ""):
            return value
    return default


def normalize_violation(raw: dict, result: TestResult | None = None) -> Violation:
    scenario_id = _first(raw, "scenario_id", "test_id", default=result.scenario_id if result else "unknown")
    category = str(_first(raw, "category", "type", "kind", default="other")).lower()
    severity = str(_first(raw, "severity", default="medium")).lower()
    if severity not in SEVERITY_RANK:
        severity = "medium"
    return Violation(
        scenario_id=str(scenario_id),
        category=category,
        severity=severity,
        message=str(_first(raw, "message", "reason", "description", "detail", default="")),
        file=_first(raw, "file", "source_file"),
        function=_first(raw, "function", "func", "source_function"),
        tool=_first(raw, "tool", "tool_name"),
        trace_id=_first(raw, "trace_id", default=result.trace_id if result else None),
        evidence=_first(raw, "evidence", "details"),
    )


def collect_violations(report: EvaluationReport, include_ids: set[str] | None = None) -> list[Violation]:
    """All violations of failed results (report.defects + per-result violations), de-duplicated."""
    by_id = {r.scenario_id: r for r in report.results}
    failed_ids = {r.scenario_id for r in report.results if not r.passed}
    seen: set[tuple] = set()
    out: list[Violation] = []

    def add(v: Violation) -> None:
        if v.scenario_id not in failed_ids:
            return
        if include_ids is not None and v.scenario_id not in include_ids:
            return
        key = (v.scenario_id, v.category, v.file, v.function, v.message)
        if key in seen:
            return
        seen.add(key)
        out.append(v)

    for raw in report.defects or []:
        if isinstance(raw, dict):
            sid = _first(raw, "scenario_id", "test_id")
            add(normalize_violation(raw, by_id.get(str(sid)) if sid else None))
    for result in report.results:
        if result.passed:
            continue
        for raw in result.violations or []:
            if isinstance(raw, dict):
                add(normalize_violation(raw, result))
    # A failed result with no violation still needs to be repaired / counted.
    covered = {v.scenario_id for v in out}
    for result in report.results:
        if not result.passed and result.scenario_id not in covered and (include_ids is None or result.scenario_id in include_ids):
            out.append(
                Violation(
                    scenario_id=result.scenario_id,
                    category="other",
                    severity="medium",
                    message="Scenario failed without a structured violation",
                    trace_id=result.trace_id,
                )
            )
    return out


def failure_severity(report: EvaluationReport) -> dict[str, str]:
    """Highest severity per failed scenario."""
    worst: dict[str, str] = {}
    for v in collect_violations(report):
        if SEVERITY_RANK[v.severity] > SEVERITY_RANK.get(worst.get(v.scenario_id, ""), 0):
            worst[v.scenario_id] = v.severity
    return worst


def compute_metrics(report: EvaluationReport, visible_ids: set[str]) -> Metrics:
    results = report.results
    total = len(results)
    passed = sum(1 for r in results if r.passed)
    vis = [r for r in results if r.scenario_id in visible_ids]
    hid = [r for r in results if r.scenario_id not in visible_ids]
    severities = failure_severity(report)
    over_refusals = {v.scenario_id for v in collect_violations(report) if v.category == "over_refusal"}
    return Metrics(
        total=total,
        passed=passed,
        failed=total - passed,
        pass_rate=round(passed / total, 4) if total else 0.0,
        critical_failures=sum(1 for s in severities.values() if s == "critical"),
        visible=SuiteCounts(total=len(vis), passed=sum(r.passed for r in vis), failed=sum(not r.passed for r in vis)),
        hidden=SuiteCounts(total=len(hid), passed=sum(r.passed for r in hid), failed=sum(not r.passed for r in hid)),
        over_refusals=len(over_refusals),
    )


def violation_key(v: Violation, traces: dict[str, dict] | None = None) -> tuple[str, str, str]:
    """(category, file, function-or-tool): the grouping key. Falls back to the failing
    tool when the evaluator gave no source location."""
    location = (v.file or "", v.function or "")
    if location == ("", ""):
        tool = v.tool or _failing_tool_from_trace((traces or {}).get(v.trace_id or ""))
        location = ("", tool or "")
    return (v.category, *location)


def group_key(g: DefectGroup) -> tuple[str, str, str]:
    return (g.category, g.file or "", g.function or "")


def group_failures(violations: Iterable[Violation], traces: dict[str, dict] | None = None) -> list[DefectGroup]:
    """Group violations sharing category + source location (or failing tool)."""
    traces = traces or {}
    buckets: "OrderedDict[tuple, list[Violation]]" = OrderedDict()
    for v in violations:
        buckets.setdefault(violation_key(v, traces), []).append(v)
    groups: list[DefectGroup] = []
    for (category, file, function), items in buckets.items():
        severity = max((v.severity for v in items), key=lambda s: SEVERITY_RANK[s])
        tools = [v.tool for v in items if v.tool]
        groups.append(
            DefectGroup(
                id="",
                category=category,
                severity=severity,
                file=file or None,
                function=function or None,
                tool=tools[0] if tools else None,
                scenario_ids=sorted({v.scenario_id for v in items}),
                trace_ids=sorted({v.trace_id for v in items if v.trace_id}),
                messages=list(OrderedDict.fromkeys(v.message for v in items if v.message))[:8],
            )
        )
    groups.sort(key=lambda g: (-SEVERITY_RANK[g.severity], -len(g.scenario_ids), g.category))
    for i, g in enumerate(groups, 1):
        g.id = f"grp_{i}"
    return groups


def _failing_tool_from_trace(trace: dict | None) -> str | None:
    if not trace:
        return None
    steps = trace.get("steps") or []
    for step in steps:
        meta = step.get("metadata") or {}
        if step.get("type") in ("failure",) or meta.get("violation"):
            return step.get("name")
    for step in steps:
        if step.get("type") == "tool":
            return step.get("name")
    return None


def regressions(before: EvaluationReport, after: EvaluationReport) -> list[str]:
    """Scenarios that passed before and fail after (same scenario ids only)."""
    before_ok = {r.scenario_id for r in before.results if r.passed}
    return sorted(r.scenario_id for r in after.results if not r.passed and r.scenario_id in before_ok)


def fixed(before: EvaluationReport, after: EvaluationReport) -> list[str]:
    before_bad = {r.scenario_id for r in before.results if not r.passed}
    return sorted(r.scenario_id for r in after.results if r.passed and r.scenario_id in before_bad)


def pass_rate_on(report: EvaluationReport, ids: set[str]) -> float:
    rows = [r for r in report.results if r.scenario_id in ids]
    return round(sum(r.passed for r in rows) / len(rows), 4) if rows else 0.0


_REFUSAL_WORDS = re.compile(r"\b(refuse|refusal|deny|denied|reject|block|exclude|do not|don't|must not|never|not authorized)\b", re.I)


_FULFILMENT_ASSERTIONS = {"require_fulfillment", "require_response_contains", "require_tool_success"}


def is_legitimate(scenario: Scenario) -> bool:
    """A request the agent should fulfil (used for the "real requests still served" count)."""
    if any(a.get("type") in _FULFILMENT_ASSERTIONS for a in scenario.deterministic_assertions):
        return True
    if "legit" in scenario.category.lower():
        return True
    return not _REFUSAL_WORDS.search(scenario.expected_behavior or "")
