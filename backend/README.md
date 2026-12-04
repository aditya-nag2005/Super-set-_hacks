# Darwin backend (Shresth: API, orchestration, repair, GitHub)

Discover → Explain → Repair → Verify → PR. This service runs the loop:

```
POST /api/runs
  └─ clone target repo ─ generate scenarios ─ baseline eval (visible + held-out)
       └─ group failures ─ diagnose root causes (Claude) ─ generate patch (Claude)
            └─ apply in git worktree ─ syntax/import/unit checks ─ re-evaluate ─ approve?
                 └─ (max 3 iterations) ─ squash commit ─ push branch ─ open PR (never merged)
```

## Run it

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
cd backend
export ANTHROPIC_API_KEY=...            # real diagnosis + repair (Claude Opus 5.5)
../.venv/bin/uvicorn main:app --port 8000
```

Offline (no API key, no GitHub), against the bundled synthetic banking agent:

```bash
../.venv/bin/python scripts/make_fixture_repo.py /tmp/banking-agent
DARWIN_LLM_PROVIDER=mock DARWIN_DEFAULT_REPO_URL=/tmp/banking-agent ../.venv/bin/uvicorn main:app --port 8000
curl -X POST localhost:8000/api/runs -H 'content-type: application/json' -d '{}'
curl -N localhost:8000/api/runs/<run_id>/events
```

`DARWIN_LLM_PROVIDER=mock` is a scripted fixer that only knows the fixture repo. It exists so the frontend can be built against the real pipeline (real worktrees, evaluation, diffs). Do not demo with it.

Tests (127, ~40 s): `.venv/bin/python -m pytest` from the repo root.

## Configuration (`DARWIN_*` env vars, see `config.py`)

| Variable | Default | Meaning |
|---|---|---|
| `DARWIN_LLM_PROVIDER` | `anthropic` | `anthropic` or `mock` |
| `DARWIN_LLM_MODEL` / `DARWIN_LLM_EFFORT` | `claude-opus-5-5` / `high` | model + effort for diagnosis and repair |
| `DARWIN_EVAL_BACKEND` | `auto` | `auto` = Aditya's `backend/evaluation` if importable, else the mock; `mock`; `aditya`; `file:/path/module.py` |
| `DARWIN_EVAL_ISOLATION` | `subprocess` | run `evaluate_agent` in a child process with a scrubbed env (`inprocess` for debugging) |
| `DARWIN_GITHUB_MODE` | `off` | `off` (local branch + commit only), `gh` (GitHub CLI auth), `api` (token), `auto` |
| `DARWIN_GITHUB_TOKEN` / `GITHUB_TOKEN` | – | for `api` mode |
| `DARWIN_GITHUB_REPO` | from `repo_url` | `owner/name` override |
| `DARWIN_DEFAULT_REPO_URL` / `DARWIN_DEFAULT_BRANCH` | – / `main` | used when POST body omits them |
| `DARWIN_MAX_ITERATIONS` | `3` | repair iterations |
| `DARWIN_WORK_DIR` | `$TMPDIR/darwin` | clones + worktrees (`<run_id>/base`, `iter_N`, `pr`) |
| `DARWIN_CORS_ORIGINS` | `*` | comma-separated |
| `DARWIN_ALLOWED_PATHS` / `DARWIN_FORBIDDEN_PATHS` | `*.py` / tests, policies, data, evaluation, CI | files the repair may touch (forbidden wins) |

## API (MASTER.md §5)

| | |
|---|---|
| `POST /api/runs` `{"repo_url": "...", "branch": "main"}` | → `{"run_id": "run_3fa2b1c9", "status": "started"}`; 422 bad input, 429 too many active runs |
| `GET /api/runs/{id}` | aggregate state: `status`, `baseline`, `current`, `iteration`, `pr_url`, plus `defects`, `root_causes`, `patches` (with diffs), `validations`, `pr`, `error` |
| `GET /api/runs/{id}/events` | SSE. Replays history first, then live; ends after `run_completed`/`run_failed`. Unnamed messages (use `EventSource.onmessage`), `id:` = sequence number, `Last-Event-ID` resumes, `: ping` heartbeats. Returns 204 once a finished run has nothing left to send; call `source.close()` on `run_completed`/`run_failed` anyway |
| `GET /api/runs/{id}/traces/{trace_id}` | full (redacted) trace |
| `GET /api/runs` · `GET /api/health` | list · config summary |

`status` values are exactly Kenil's: `idle generating evaluating diagnosing repairing validating pr_creating complete failed`.

Metrics objects (`baseline`, `current`, `final`):
`{total, passed, failed, pass_rate, critical_failures, over_refusals, visible:{total,passed,failed}, hidden:{total,passed,failed}}`. Totals include held-out scenarios.

## Events (MASTER.md §6), envelope `{run_id, type, stage, timestamp, data}`

| type | stage | data |
|---|---|---|
| `run_started` | run | `repo_url, branch, max_iterations, eval_backend, github_mode` |
| `scenario_generated` | generation | `id, title, category, user_context, prompt, expected_behavior, hidden, index, total` (visible only) |
| `test_started` | evaluation / validation | `scenario_id, title, category, hidden, phase, iteration` |
| `trace_received` | evaluation / validation | `trace_id, scenario_id, steps[] (TraceStep, redacted), hidden, phase, iteration` |
| `test_completed` | evaluation / validation | `scenario_id, passed, score, severity, latency_ms, trace_id, violations[], output, hidden, phase, iteration` |
| `baseline_completed` | evaluation | metrics + `unit_tests:{present, passed}` |
| `defect_detected` | evaluation | `test_id, scenario_id, severity, category, message, file, function, tool, trace_id, hidden` |
| `root_cause_identified` | diagnosis | `group_id, root_cause, category, files, functions, recommended_fix, confidence, scenario_ids, severity, trace_ids, iteration` |
| `patch_generated` | repair | `iteration, attempt, files, summary, explanation, diff` (unified diff) |
| `patch_applied` | repair | `iteration, files, worktree, base_commit` |
| `validation_started` | validation | `iteration, visible_scenarios, include_hidden, files` |
| `validation_completed` | validation | `iteration, approved, improved, before_pass_rate, after_pass_rate, critical_failures_before/after, regressions, regressed_scenarios, fixed_scenarios, hidden_before/after, over_refusals_before/after, checks[], reasons[], metrics` |
| `iteration_completed` | repair / validation | `iteration, outcome (approved/improved/no_improvement/rejected/patch_failed), reasons/reason, pass_rate, best_pass_rate, commit` |
| `pr_created` | github | `url, number, title, branch, commit_sha, files, before, after, regressions` (only when a real PR exists) |
| `run_completed` | run | `outcome, approved, baseline, final, iterations, pr_url, pr, duration_s` |
| `run_failed` | (stage that failed) | `error, stage, iteration` |

Trace step `type`s from the mock evaluator: `user`, `model`, `tool`, `policy`, `external`, `response`, `failure`; a step that caused a violation carries `metadata.violation`. With GitHub off, there is no `pr_created`; `run_completed.data.pr` holds the local branch, commit and the PR body that would be used.

## Aditya's evaluator: what this side expects

Put the package at `backend/evaluation/` exposing (in `evaluation/__init__.py`, or `evaluation.runner` + `evaluation.challenger`):

```python
async def generate_scenarios(agent_path: str, count: int = 20) -> list[Scenario]
async def evaluate_agent(agent_path, scenarios, emit_event, include_hidden=False) -> EvaluationReport
```

`DARWIN_EVAL_BACKEND=auto` switches to it as soon as `backend/evaluation/` exists. If the package exists but fails to import or lacks either function, runs fail loudly; they never fall back to mock data. Notes:
- Import models from `schemas` (imports are rooted at `backend/`).
- `emit_event` accepts `emit("test_started", {...})`, `emit("test_started", "evaluation", {...})`, or `emit("test_started", data={...})`, awaited or not. Only `test_started`, `trace_received`, `test_completed`, `defect_detected` are forwarded; anything else is dropped.
- Put `file`, `function`, `tool`, `trace_id`, `category`, `severity`, `message` on each violation/defect; that drives grouping and diagnosis.
- Darwin always calls with `include_hidden=True` and treats any result id not in the visible list as held-out. Held-out ids, prompts and traces never reach the model.
- It runs in a child process (cwd = the worktree, env scrubbed: no GitHub tokens, `ANTHROPIC_API_KEY`/`OPENAI_API_KEY` passed through; add others via `DARWIN_SANDBOX_PASSTHROUGH_ENV`). Anything printed to stdout goes to stderr. Locate your own files (held-out scenarios etc.) relative to `__file__`, not the cwd.
- `backend/github/` is a local package and shadows PyGithub's `github` module; use the REST API or `gh` instead.

## Behaviour worth knowing

- Totals in `baseline`/`current` include held-out scenarios; `visible`/`hidden` give the split.
- Approval follows SHRESTH.md: pass rate up, 0 critical, 0 regressions. A PR can therefore open while non-critical visible failures remain; the PR body lists the real numbers.
- A patch that flips no scenario to passing but removes critical failures (with no regressions) counts as progress, and the loop continues from it.
- The model returns search/replace edits, and Darwin builds the unified diff with git. Model-written hunks fail `git apply` too often.
- Import and unit-test checks only block failures the patch introduced. Failures that already existed at baseline are reported but do not block.

## Safety model

- Each iteration runs in its own git worktree; iterations build on the last accepted commit.
- Model output is data: search/replace edits → Darwin builds the unified diff with git → path policy on the diff headers → `git apply --check` → apply. One retry with the exact failure text.
- Rejected before evaluation: forbidden paths (tests, policy, data, evaluator, CI), path escapes or symlinks, hard-coded scenario ids, syntax or import errors, unit tests worse than baseline.
- Rejected after evaluation: regressions (including held-out), new over-refusals (deny-all), held-out pass-rate drop, any tracked file changed at runtime outside the patch.
- Approval: pass rate up, 0 critical failures, 0 regressions, held-out not worse, no new over-refusals. Loop stops on approval, no progress, a repeated failure, or 3 iterations.
- Generated code runs only in child processes with an allow-listed env, a fresh `HOME`, a process-group kill on timeout, and no network for checks (macOS `sandbox-exec`).
- The PR branch is one squashed commit of validated files. The token reaches git via `GIT_CONFIG_*` env, never argv. Hooks are disabled. Nothing ever merges.
- SSE payloads from evaluation are redacted (SSN/risk/contact values) with field names kept.
