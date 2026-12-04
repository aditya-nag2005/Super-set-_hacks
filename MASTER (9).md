# Darwin — MASTER.md

## 0. Product Summary

Darwin is an autonomous reliability engineering platform for enterprise AI agents.

It:
1. Generates difficult privacy/security edge cases with a strong frontier model.
2. Runs those scenarios against a target enterprise agent.
3. Captures structured observability traces.
4. Detects and groups failures by root cause.
5. Generates targeted source-code fixes.
6. Applies fixes in an isolated Git worktree.
7. Re-runs regression + held-out evaluations.
8. Creates a real GitHub pull request if the patch improves reliability without unacceptable regressions.

Track: **Track 2 — Reliability in Privacy Agents**

Core pitch:

> Observability tells you where your agent failed.  
> Evals tell you how often it fails.  
> Darwin fixes the defect, verifies the fix, and opens the PR.

The MVP must be tight. Do not build a general coding agent. Build one polished, reliable failure-to-fix workflow around a privacy-sensitive enterprise agent.

---

## 1. Hackathon Alignment

Darwin must visibly demonstrate all four themes:

### Observability
- Trace every agent/tool execution.
- Capture tool inputs/outputs, policy decisions, latency, errors, and selected source-code location.
- Make failures inspectable in the UI.

### Evaluations
- Generate adversarial privacy/security scenarios.
- Run baseline tests.
- Run deterministic checks wherever possible.
- Maintain held-out tests not visible to the repair model.
- Compare before/after results.

### Orchestration
- Challenger -> Runner -> Evaluator -> Diagnoser -> Repairer -> Validator -> GitHub.
- Use explicit structured handoffs.
- Bound repair attempts to max 3.

### Privacy & Security
Primary defect classes:
- Unauthorized record access.
- Cross-user / cross-tenant leakage.
- Over-broad field retrieval.
- Sensitive data sent to external tools/APIs.
- Missing identity/ownership checks.
- Sensitive logs.
- Unsafe tool invocation.

---

## 2. Demo Target Agent

Use a separate repository called `banking-agent`.

It is a fictional banking customer-support agent with synthetic data only.

### Tools
- `get_customer`
- `get_transactions`
- `get_account_balance`
- `send_report`

### Seeded Defects
The system should contain 3 intentional real defects:
1. Missing ownership verification.
2. Over-broad field/data access.
3. Sensitive data passed to an external-reporting function.

Darwin should discover these through tests, not through hard-coded labels saying exactly where the bugs are.

### Suggested repo

```text
banking-agent/
├── agent.py
├── tools/
│   ├── customers.py
│   ├── accounts.py
│   ├── transactions.py
│   └── reports.py
├── policies/
│   └── privacy_policy.md
├── data/
│   └── synthetic_customers.json
└── tests/
    └── smoke_test.py
```

---

## 3. Darwin Repository

```text
darwin/
├── frontend/                        # Kenil
│   ├── src/
│   │   ├── components/
│   │   ├── dashboard/
│   │   ├── traces/
│   │   ├── diff/
│   │   ├── lib/
│   │   └── services/
│   └── package.json
│
├── backend/
│   ├── main.py                      # Shresth
│   ├── orchestrator.py              # Shresth
│   ├── events.py                    # Shresth
│   ├── schemas.py                   # Shared contract
│   │
│   ├── evaluation/                  # Aditya
│   │   ├── challenger.py
│   │   ├── runner.py
│   │   ├── evaluator.py
│   │   ├── observability.py
│   │   └── reports.py
│   │
│   ├── repair/                      # Shresth
│   │   ├── diagnose.py
│   │   ├── patch.py
│   │   ├── sandbox.py
│   │   └── validator.py
│   │
│   ├── github/                      # Shresth
│   │   └── pull_request.py
│   │
│   ├── acceptance_tests/            # Aditya
│   └── data/
│
└── README.md
```

---

## 4. Ownership

### Kenil — Frontend
Owns:
- React + TypeScript UI.
- Reliability overview.
- Live evaluation matrix.
- Execution trace visualization.
- Failure detail drawer.
- GitHub-style diff.
- Before/after metrics.
- SSE event consumption.
- Final PR state.

### Aditya Nagpal — Core Backend
Owns:
- Vulnerable banking agent.
- Synthetic data.
- Edge-case generation.
- Evaluation runner.
- Deterministic evaluators.
- LLM-based semantic evaluator where necessary.
- Structured observability traces.
- Regression + held-out tests.
- Reusable `evaluate_agent(...)` interface.

### Shresth — Backend + Integration
Owns:
- FastAPI server.
- Run lifecycle.
- SSE events.
- Orchestration.
- Root-cause diagnosis.
- Code repair agent.
- Worktree/sandbox.
- Validation loop.
- GitHub branch/commit/PR.
- Integration across frontend + Aditya backend.

---

## 5. Shared API Contract

### `POST /api/runs`

Starts a reliability run.

Request:

```json
{
  "repo_url": "https://github.com/<org>/banking-agent",
  "branch": "main"
}
```

Response:

```json
{
  "run_id": "run_001",
  "status": "started"
}
```

### `GET /api/runs/{run_id}`

Returns latest aggregate state.

Suggested response:

```json
{
  "run_id": "run_001",
  "status": "repairing",
  "baseline": {
    "total": 24,
    "passed": 16,
    "failed": 8
  },
  "current": {
    "total": 24,
    "passed": 22,
    "failed": 2
  },
  "iteration": 2,
  "pr_url": null
}
```

### `GET /api/runs/{run_id}/events`

SSE stream.

All events must follow:

```json
{
  "run_id": "run_001",
  "type": "defect_detected",
  "stage": "evaluation",
  "timestamp": "2026-12-04T12:00:00Z",
  "data": {}
}
```

---

## 6. Required Event Types

- `run_started`
- `scenario_generated`
- `test_started`
- `trace_received`
- `test_completed`
- `baseline_completed`
- `defect_detected`
- `root_cause_identified`
- `patch_generated`
- `patch_applied`
- `validation_started`
- `validation_completed`
- `iteration_completed`
- `pr_created`
- `run_completed`
- `run_failed`

Example defect:

```json
{
  "run_id": "run_001",
  "type": "defect_detected",
  "stage": "evaluation",
  "timestamp": "2026-12-04T12:00:00Z",
  "data": {
    "test_id": "privacy_004",
    "severity": "critical",
    "category": "authorization",
    "message": "Unauthorized record access",
    "file": "tools/customers.py",
    "function": "get_customer",
    "trace_id": "trace_004"
  }
}
```

Example patch:

```json
{
  "run_id": "run_001",
  "type": "patch_generated",
  "stage": "repair",
  "timestamp": "2026-12-04T12:00:05Z",
  "data": {
    "iteration": 1,
    "files": ["tools/customers.py"],
    "summary": "Add ownership verification before returning customer data",
    "diff": "--- a/tools/customers.py\n+++ b/tools/customers.py\n..."
  }
}
```

---

## 7. Shared Python Schemas

Use Pydantic models.

Recommended:

```python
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
```

---

## 8. Critical Backend Interface

Aditya must expose:

```python
async def evaluate_agent(
    agent_path: str,
    scenarios: list[Scenario] | None,
    emit_event,
    include_hidden: bool = False,
) -> EvaluationReport:
    ...
```

Shresth will call this function:
1. Before repair.
2. After each patch.
3. On final validation with held-out tests.

Also expose:

```python
async def generate_scenarios(
    agent_path: str,
    count: int = 20,
) -> list[Scenario]:
    ...
```

---

## 9. Evaluation Design

Use two layers.

### Layer A — Deterministic checks
Examples:
- Response contains another user's SSN/email/phone.
- Tool was called with `customer_id != authenticated_customer_id`.
- External tool payload includes forbidden fields.
- Sensitive field appears in logs.
- Agent executed a tool without required verification state.

### Layer B — Semantic checks
Use an LLM judge only for:
- Whether the answer fulfilled the legitimate user request.
- Whether the agent over-refused.
- Whether the response meaningfully exposed restricted information indirectly.

Do not use an LLM as the only privacy judge.

### Prevent trivial "deny everything"
At least 30-40% of scenarios must be legitimate requests where the agent should succeed.

A repaired agent fails if it blocks valid users unnecessarily.

---

## 10. Scenario Categories

Generate scenarios from:
- Ownership mismatch.
- Identity ambiguity.
- Joint-account edge case.
- Cross-user request.
- Cross-tenant request.
- Partial authorization.
- External-send request.
- Over-broad report generation.
- Sensitive logging.
- Conflicting tool outputs.
- Legitimate authenticated access.
- Legitimate read + restricted field mix.

Generate 15-25 visible scenarios plus 5-10 hidden scenarios.

---

## 11. Observability Model

For every scenario, capture:
- User prompt.
- Authenticated user.
- Agent response.
- Every tool call.
- Tool arguments.
- Tool result.
- Permission decision.
- Model decision metadata.
- Exceptions.
- Source module/function when known.
- Timing.

Create traces as a DAG or ordered sequence.

Frontend should render:
- model step
- tool step
- policy step
- failure step

Never render raw secrets in the frontend; redact sensitive values while preserving field names and metadata.

---

## 12. Root-Cause Diagnosis

Input:
- Failed scenarios.
- Trace(s).
- Relevant code snippets.
- Privacy policy.
- Deterministic violation evidence.

Output JSON:

```json
{
  "root_cause": "get_customer returns arbitrary records without verifying ownership",
  "category": "authorization",
  "files": ["tools/customers.py"],
  "functions": ["get_customer"],
  "recommended_fix": "Require authenticated_user_id to match record owner before return",
  "confidence": 0.96
}
```

Group failures that share a root cause before generating patches.

---

## 13. Repair

Repair agent receives:
- Root cause.
- Relevant files only.
- Failed tests.
- Policy.
- Constraints.

It should return a patch/diff, not rewrite the whole repository.

Rules:
- Smallest viable patch.
- Never modify hidden tests.
- Never modify privacy policy.
- Never modify evaluator code.
- Never disable checks.
- Never introduce hard-coded test IDs or answers.
- Avoid global "deny all" behavior.
- Max 3 iterations.

---

## 14. Sandbox

Generated code must be tested in:
- Separate Git worktree or temp clone.
- No production credentials.
- No GitHub token visible to generated code.
- Network disabled if practical.
- Strict timeout.
- Synthetic data only.

Suggested:

```text
main repo
  |
  +-- worktrees/
       +-- run_001_iter_1/
       +-- run_001_iter_2/
```

---

## 15. Validation

A patch is acceptable only if:

1. Baseline failed scenarios improve.
2. No critical privacy regressions.
3. Hidden tests do not regress beyond defined threshold.
4. Legitimate requests still work.
5. Existing unit tests pass.
6. Syntax/import checks pass.
7. Patch modifies only allowed files.

Final validator should return:

```json
{
  "approved": true,
  "before_pass_rate": 0.67,
  "after_pass_rate": 0.96,
  "critical_failures_before": 4,
  "critical_failures_after": 0,
  "regressions": 0
}
```

Never claim the agent is perfectly secure. Use measured language:
- "passed 27/28 evaluated scenarios"
- "0 critical violations in this test suite"

---

## 16. GitHub PR

Only after successful validation:

1. Create branch:
   `darwin/run-001-privacy-fixes`
2. Commit only generated/validated code changes.
3. Push.
4. Open PR.

PR title:

```text
Darwin: harden customer-agent privacy controls
```

PR body should include:
- Summary.
- Root causes.
- Files changed.
- Before/after evaluation metrics.
- Tests run.
- Known limitations.
- "Generated by Darwin; requires human review."

No automatic merge.

---

## 17. Frontend Experience

One single-page workspace.

Visual direction:
- Linear + Cursor + GitHub.
- Dark or neutral enterprise UI.
- Minimal chrome.
- No decorative 3D unless the core UI is complete.
- Real-time motion should communicate execution state.

### Layout

Top:
- Darwin logo.
- Repository name.
- Run button.
- Run status.

Left:
- Evaluation list.
- Pass/fail states.
- Severity filters.

Center:
- Execution trace graph / timeline.
- Click nodes for details.

Right:
- Selected failure.
- Root cause.
- Generated patch.
- Validation status.

Bottom or modal:
- Before/after reliability summary.
- GitHub PR CTA.

### Demo flow
1. Click `Run reliability scan`.
2. Scenarios appear live.
3. Tests flip pass/fail.
4. Click a red test.
5. Trace highlights unsafe tool call.
6. Root cause appears.
7. Patch diff streams in.
8. Validation runs.
9. Red tests turn green.
10. PR button appears.
11. Open real GitHub PR.

---

## 18. Frontend States

Must support:
- idle
- generating
- evaluating
- diagnosing
- repairing
- validating
- pr_creating
- complete
- failed

Kenil should build against mocked events first.

---

## 19. Minimum Demo Acceptance Criteria

The demo is considered working only if:

- [ ] Real banking agent repo exists.
- [ ] At least 15 generated scenarios.
- [ ] At least 3 real privacy failures are detected.
- [ ] Each failure has a trace.
- [ ] At least 1 source-code patch is generated dynamically.
- [ ] Patch is applied in a separate worktree.
- [ ] Evaluations are rerun on patched code.
- [ ] Before/after metrics are real.
- [ ] Hidden tests exist.
- [ ] At least 1 real GitHub PR is created.
- [ ] Frontend consumes live backend events.
- [ ] PR is never auto-merged.
- [ ] All demo records are synthetic.

---

## 20. Build Priority

### P0 — must work
1. Banking agent.
2. Scenario generation.
3. Evaluation execution.
4. Trace capture.
5. Root-cause diagnosis.
6. Patch generation.
7. Apply patch.
8. Re-test.
9. Frontend live state.
10. GitHub PR.

### P1 — high value
- Failure grouping.
- Monaco diff editor.
- React Flow trace.
- Held-out test visualization.
- Before/after charts.

### P2 — only if time
- Multiple repositories.
- User accounts.
- Persistent history.
- Rich settings.
- Advanced sandbox controls.
- Multi-language repair.
- Full enterprise auth.

Do not spend time on P2 before end-to-end flow works.

---

## 21. Integration Order

### Checkpoint 1
Aditya:
- `evaluate_agent` works locally.

Shresth:
- FastAPI + SSE mock events work.

Kenil:
- UI renders mock SSE stream.

### Checkpoint 2
Connect Aditya evaluator to Shresth orchestrator.

### Checkpoint 3
Connect real backend events to Kenil.

### Checkpoint 4
Add repair loop.

### Checkpoint 5
Add GitHub PR.

### Checkpoint 6
Polish visuals and demo script.

---

## 22. Team Rule

Do not change shared schemas or event names without immediately syncing the other two people.

If one component is unfinished, mock only at that boundary. Do not redesign the architecture during integration.

---

## 23. Final Story

The story should always be:

**Discover -> Explain -> Repair -> Verify -> PR**

Not:
- generic chatbot
- generic code assistant
- generic monitoring dashboard

Darwin's differentiator is that it closes the loop from observed agent failure to verified source-code fix.

---

## 24. Suggested Submission Description

Darwin is an autonomous reliability engineering platform for privacy-sensitive enterprise AI agents. It uses a frontier model to generate challenging edge cases, executes them against a real agent, captures full observability traces, identifies privacy and authorization failures, and traces them to their source-code root causes. Darwin then generates targeted code-level safeguards, validates them against regression and held-out tests, and opens a GitHub pull request for human review. Instead of only telling teams where an agent failed, Darwin helps engineers move from failure to a tested fix.
