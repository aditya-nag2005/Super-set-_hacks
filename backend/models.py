"""Shresth-owned internal models: run state, defect groups, diagnoses, patches, validation."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from schemas import RunStatus, utc_now


class SuiteCounts(BaseModel):
    total: int = 0
    passed: int = 0
    failed: int = 0


class Metrics(BaseModel):
    """Aggregate numbers shown as baseline/current (MASTER.md section 5)."""

    total: int
    passed: int
    failed: int
    pass_rate: float
    critical_failures: int
    visible: SuiteCounts
    hidden: SuiteCounts
    over_refusals: int = 0


class Violation(BaseModel):
    scenario_id: str
    category: str = "other"
    severity: str = "medium"
    message: str = ""
    file: str | None = None
    function: str | None = None
    tool: str | None = None
    trace_id: str | None = None
    evidence: Any = None


class DefectGroup(BaseModel):
    id: str
    category: str
    severity: str
    file: str | None = None
    function: str | None = None
    tool: str | None = None
    scenario_ids: list[str]
    trace_ids: list[str]
    messages: list[str]


class RootCause(BaseModel):
    group_id: str
    root_cause: str
    category: str
    files: list[str]
    functions: list[str]
    recommended_fix: str
    confidence: float
    # one of repair.skills.REPAIR_FAMILIES after classification; the raw model
    # proposal (possibly empty or invalid) before it
    repair_family: str = ""
    repair_family_source: str | None = None  # "diagnosis" or "classifier"
    policy_rule: str = ""  # the policy rule the defect violates
    scenario_ids: list[str] = []


class PatchProposal(BaseModel):
    """What the repair model returns: a unified diff plus a concise explanation."""

    summary: str
    explanation: str
    diff: str


class CheckResult(BaseModel):
    name: str
    ok: bool
    detail: str = ""
    duration_ms: int = 0


class ValidationOutcome(BaseModel):
    iteration: int
    approved: bool
    improved: bool
    before_pass_rate: float
    after_pass_rate: float
    critical_failures_before: int
    critical_failures_after: int
    regressions: int
    regressed_scenarios: list[str] = []
    fixed_scenarios: list[str] = []
    hidden_before: SuiteCounts
    hidden_after: SuiteCounts
    over_refusals_before: int = 0
    over_refusals_after: int = 0
    checks: list[CheckResult] = []
    reasons: list[str] = []
    metrics: Metrics | None = None
    repair_families: list[str] = []
    family_results: list[dict[str, Any]] = []
    legit_total: int | None = None  # visible legitimate requests (see grouping.is_legitimate)
    legit_passed: int | None = None
    protected_files_ok: bool | None = None


class RunState(BaseModel):
    run_id: str
    status: RunStatus = "idle"
    repo_url: str
    branch: str
    created_at: str = Field(default_factory=utc_now)
    updated_at: str = Field(default_factory=utc_now)
    eval_backend: str | None = None
    require_approval: bool = False
    pending_approval: dict[str, Any] | None = None
    scenario_source: str | None = None  # "generated" for this run, "cached" (loaded suite), or "saved"
    fresh_evals: bool = False  # bypass the crash-test suite cache for this run
    documents: list[dict[str, Any]] = []  # uploaded policy documents (name, kind, size, chars)
    # v0 = baseline, then one entry per validated iteration
    versions: list[dict[str, Any]] = []
    baseline: Metrics | None = None
    current: Metrics | None = None
    iteration: int = 0
    max_iterations: int = 3
    scenario_count: int = 0
    hidden_count: int = 0
    defects: list[dict[str, Any]] = []
    defect_groups: list[DefectGroup] = []
    root_causes: list[RootCause] = []
    patches: list[dict[str, Any]] = []
    validations: list[ValidationOutcome] = []
    outcome: str | None = None
    pr_url: str | None = None
    pr: dict[str, Any] | None = None
    error: str | None = None

    def touch(self) -> None:
        self.updated_at = utc_now()

    def public(self) -> dict[str, Any]:
        return self.model_dump(mode="json")
