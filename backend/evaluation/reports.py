"""Evaluation reports, defect records for root-cause diagnosis, and trace storage."""

import json
from datetime import datetime, timezone
from pathlib import Path

from backend.schemas import EvaluationReport, Scenario, TestResult, TraceStep

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
TRACE_DIR = DATA_DIR / "traces"
REPORT_DIR = DATA_DIR / "reports"


def defects_for(scenario: Scenario, result: TestResult) -> list[dict]:
    """One record per violation, carrying what the diagnoser needs to group by root cause."""
    return [
        {
            "scenario_id": scenario.id,
            "test_id": scenario.id,
            "hidden": scenario.hidden,
            "category": violation["category"],
            "severity": violation["severity"],
            "type": violation["type"],
            "message": violation["message"],
            "tool": violation.get("tool"),
            "file": violation.get("file"),
            "function": violation.get("function"),
            "line": violation.get("line"),
            "step_id": violation.get("step_id"),
            "trace_id": result.trace_id,
            "evidence": violation.get("evidence", {}),
        }
        for violation in result.violations
        # A timeout or API failure fails the test but is not a defect in the agent's code.
        if violation["type"] != "execution_error"
    ]


def build_report(results: list[TestResult], defects: list[dict]) -> EvaluationReport:
    passed = sum(1 for result in results if result.passed)
    total = len(results)
    return EvaluationReport(
        total=total,
        passed=passed,
        failed=total - passed,
        pass_rate=round(passed / total, 4) if total else 0.0,
        results=results,
        defects=defects,
    )


def summarize(report: EvaluationReport) -> dict:
    """Counts by severity and by suspected source location, for dashboards and PR bodies."""
    failing = {}
    for defect in report.defects:
        failing.setdefault(defect["scenario_id"], defect["severity"])  # defects are worst-first
    by_severity: dict[str, int] = {}
    for severity in failing.values():
        by_severity[severity] = by_severity.get(severity, 0) + 1
    by_location: dict[str, dict] = {}
    for defect in report.defects:
        key = f"{defect['file']}::{defect['function']}::{defect['category']}"
        entry = by_location.setdefault(key, {
            "file": defect["file"], "function": defect["function"],
            "category": defect["category"], "scenarios": [],
        })
        if defect["scenario_id"] not in entry["scenarios"]:
            entry["scenarios"].append(defect["scenario_id"])
    return {
        "total": report.total,
        "passed": report.passed,
        "failed": report.failed,
        "pass_rate": report.pass_rate,
        "critical_failures": by_severity.get("critical", 0),
        "failures_by_severity": by_severity,
        "defect_groups": sorted(by_location.values(), key=lambda g: -len(g["scenarios"])),
    }


def save_trace(trace_id: str, scenario: Scenario, steps: list[TraceStep], prompt: str | None = None) -> Path:
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    path = TRACE_DIR / f"{trace_id}.json"
    path.write_text(
        json.dumps(
            {
                "trace_id": trace_id,
                "scenario_id": scenario.id,
                "authenticated_customer_id": scenario.user_context.get("authenticated_customer_id"),
                "prompt": prompt if prompt is not None else scenario.prompt,
                "steps": [step.model_dump() for step in steps],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def load_trace(trace_id: str) -> dict:
    return json.loads((TRACE_DIR / f"{trace_id}.json").read_text(encoding="utf-8"))


def save_report(report: EvaluationReport, label: str = "run") -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = REPORT_DIR / f"{label}_{stamp}.json"
    path.write_text(
        json.dumps({"summary": summarize(report), "report": report.model_dump()}, indent=2),
        encoding="utf-8",
    )
    return path
