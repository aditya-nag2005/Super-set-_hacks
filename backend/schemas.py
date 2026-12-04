"""Shared contract between evaluation, orchestration and the frontend.

Copied from MASTER.md section 7. Do not change a field or a name without
syncing the whole team.
"""

from pydantic import BaseModel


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
    __test__ = False  # not a pytest test class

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
