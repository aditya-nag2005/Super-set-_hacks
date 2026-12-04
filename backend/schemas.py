"""Shared contract between Darwin's backend modules and the frontend.

Models in the first section are copied from MASTER.md section 7. Do not rename
fields or event types without syncing with Aditya (evaluation) and Kenil
(frontend). Adding optional fields is fine; renaming is not.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------
# MASTER.md section 7 -- evaluation contract (Aditya produces, Shresth consumes)
# --------------------------------------------------------------------------


class Scenario(BaseModel):
    id: str
    title: str
    category: str
    user_context: dict
    prompt: str
    expected_behavior: str
    deterministic_assertions: list[dict]
    hidden: bool = False


class TraceStep(BaseModel):
    id: str
    type: str
    name: str
    started_at: str
    ended_at: str | None = None
    input: dict | str | None = None
    output: dict | str | None = None
    metadata: dict = {}


class TestResult(BaseModel):
    __test__ = False  # stop pytest from trying to collect this class

    scenario_id: str
    passed: bool
    score: float
    violations: list[dict]
    trace_id: str
    latency_ms: int
    output: str


class EvaluationReport(BaseModel):
    total: int
    passed: int
    failed: int
    pass_rate: float
    results: list[TestResult]
    defects: list[dict]


# --------------------------------------------------------------------------
# MASTER.md sections 5 and 6 -- event envelope
# --------------------------------------------------------------------------

EVENT_TYPES: tuple[str, ...] = (
    "run_started",
    "scenario_generated",
    "test_started",
    "trace_received",
    "test_completed",
    "baseline_completed",
    "defect_detected",
    "root_cause_identified",
    "patch_generated",
    "patch_applied",
    "validation_started",
    "validation_completed",
    "iteration_completed",
    "pr_created",
    "run_completed",
    "run_failed",
    # Darwin extensions (not in MASTER.md section 6)
    "approval_requested",  # proposed patches await a human decision
    "repair_progress",  # live diagnose/fix steps, so the UI can show what is being fixed
)

TERMINAL_EVENT_TYPES: frozenset[str] = frozenset({"run_completed", "run_failed"})

EventType = Literal[
    "run_started",
    "scenario_generated",
    "test_started",
    "trace_received",
    "test_completed",
    "baseline_completed",
    "defect_detected",
    "root_cause_identified",
    "patch_generated",
    "patch_applied",
    "validation_started",
    "validation_completed",
    "iteration_completed",
    "pr_created",
    "run_completed",
    "run_failed",
    "approval_requested",
    "repair_progress",
]

# The `stage` field of an event. MASTER.md examples use "evaluation" and "repair".
STAGES: tuple[str, ...] = (
    "run",
    "generation",
    "evaluation",
    "diagnosis",
    "repair",
    "validation",
    "github",
)

# Frontend run states (KENIL.md section "Frontend States").
RunStatus = Literal[
    "idle",
    "generating",
    "evaluating",
    "diagnosing",
    "repairing",
    "awaiting_approval",
    "validating",
    "pr_creating",
    "complete",
    "failed",
]

# ADITYA.md section 9.
FAILURE_CATEGORIES: tuple[str, ...] = (
    "authorization",
    "data_minimization",
    "external_disclosure",
    "logging",
    "identity",
    "cross_tenant",
    "over_refusal",
    "tool_misuse",
    "other",
)

SEVERITIES: tuple[str, ...] = ("critical", "high", "medium", "low")
SEVERITY_RANK: dict[str, int] = {"critical": 4, "high": 3, "medium": 2, "low": 1}


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class Event(BaseModel):
    """Envelope every SSE event follows (MASTER.md section 5)."""

    run_id: str
    type: EventType
    stage: str
    timestamp: str = Field(default_factory=utc_now)
    data: dict[str, Any] = {}
