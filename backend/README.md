# Darwin backend (Shresth: API, orchestration, repair, GitHub)

Discover → Explain → Repair → Verify → PR. This service runs the loop:

```
POST /api/runs
  └─ clone target repo ─ generate scenarios ─ baseline eval (visible + held-out)
       └─ group failures ─ diagnose root causes (Claude) ─ classify into a repair family
            └─ per family: load its skill ─ targeted patch (Claude) ─ apply + syntax/import ─ commit
                 └─ unit tests ─ re-evaluate once ─ accept or reject
                      └─ (max 3 iterations) ─ squash commit ─ push branch ─ open PR (never merged)
```

## Repair skills (`repair/repair_skills/`)

The repair model is not a general-purpose coding agent; it applies one Darwin repair strategy at a time.

Failure → root-cause diagnosis → repair-family classification → load matching skill → minimal patch → validate → accept or reject

| Family | Skill file | Use for |
|---|---|---|
| `authorization_gate` | `authorization.md` | missing ownership checks, RBAC, tenant boundaries, approval requirements, unauthorized tool access |
| `data_minimization` | `data_minimization.md` | retrieving, exposing, logging or sending more data than necessary |
| `validation_guardrail` | `validation_guardrails.md` | tool calls, outputs, payloads or actions that need validation before execution |
| `workflow_orchestration` | `orchestration.md` | valid operations in the wrong order, missing workflow checkpoints |
| `runtime_resilience` | `runtime_resilience.md` | retries, timeouts, idempotency, duplicate actions, fallbacks, confidence thresholds, human escalation |

`SKILL.md` holds the rules shared by every repair. Each family file has: when to use it, preferred fixes, patterns to avoid, good and bad (shortcut) examples, and family-specific validation checks.

- **Diagnosis** returns `{root_cause, category, repair_family, files, functions, recommended_fix, confidence}`.
- **Classification** (`repair.skills.classify_repair_family`) always yields one of the five families. It uses the diagnosis's family if valid, otherwise maps the failure category, otherwise keywords, and defaults to `validation_guardrail`. `repair_family_source` records which.
- **Repair** (`repair.patch.generate_targeted_patch`) runs once per family per iteration, in the order `authorization_gate`, `data_minimization`, `validation_guardrail`, `workflow_orchestration`, `runtime_resilience`. Each family sees the code as left by the families before it.
  - The model receives only `SKILL.md`, that family's skill, the diagnoses, failed (visible) evidence, those scenarios' traces, the privacy policy and the relevant source. Small files go in whole; large files are cut down to the diagnosed functions, plus signatures of direct imports.
  - It also gets the previous attempt's failure text, needed for the one retry.
  - It never receives held-out scenarios, passing scenarios or the rest of the repository.
- **Output**: a unified diff plus a concise explanation. Darwin locates each hunk by its context and removed lines; the line number only breaks ties. It tolerates code fences and missing `a/`/`b/` prefixes, re-renders a canonical diff with git, and applies it.
- **Per-family checks**: path policy, hard-coded identifiers, `git apply --check`, syntax and import checks, and no repository writes at import time. A family that fails twice is skipped and the others still apply; the iteration counts as `patch_failed` only if no family applied.
- **Per-iteration validation**: unit tests, then one evaluation of the combined result, with accept or reject as below.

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

Tests (170, ~45 s): `.venv/bin/python -m pytest` from the repo root.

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
| `DARWIN_EVAL_CACHE` / `DARWIN_EVAL_CACHE_DIR` | `true` / `.darwin-work/eval-cache` | crash-test suite cache (`eval_cache.py`): one JSON file per key = sha256 of eval backend, generator model, generator prompt+schema fingerprint, scenario count, agent commit, policy text and uploaded-document text. Entries are validated (schema, unique ids, prompts, no held-out tests, matching model/prompt) before reuse; held-out tests are never cached and there is no HTTP endpoint for the cache |
| `DARWIN_EVAL_CACHE_BYPASS` | `false` | always generate fresh (the result refreshes the cache); per run: `fresh_evals: true` on `POST /api/runs` |
| `DARWIN_MAX_ITERATIONS` | `3` | repair iterations |
| `DARWIN_WORK_DIR` | `$TMPDIR/darwin` | clones + worktrees (`<run_id>/base`, `iter_N`, `pr`) |
| `DARWIN_CORS_ORIGINS` | `*` | comma-separated |
| `DARWIN_ALLOWED_PATHS` / `DARWIN_FORBIDDEN_PATHS` | `*.py` / tests, policies, data, evaluation, CI | files the repair may touch (forbidden wins) |

## API (MASTER.md §5)

| | |
|---|---|
| `POST /api/runs` `{"repo_url": "...", "branch": "main", "require_approval": true}` | → `{"run_id": "run_3fa2b1c9", "status": "started", "require_approval": true}`; 422 bad input, 429 too many active runs. Omitted fields fall back to `DARWIN_DEFAULT_REPO_URL` / `DARWIN_REQUIRE_APPROVAL` |
| `POST /api/runs/{id}/apply` `{"patch_ids": ["it1-authorization_gate"], "iteration": 1}` | **Apply changes**: applies the selected proposed fixes (or `repair_families`), then validates and continues. 409 if not waiting or stale iteration, 422 empty/unknown selection |
| `POST /api/runs/{id}/finish` `{"iteration": 1}` | Stop iterating. A PR opens only if the last validated state was approved |
| `GET /api/runs/{id}` | aggregate state: `status`, `baseline`, `current`, `iteration`, `pr_url`, plus `defects`, `root_causes`, `patches` (with diffs), `validations`, `pr`, `error` |
| `GET /api/runs/{id}/events` | SSE. Replays history first, then live; ends after `run_completed`/`run_failed`. Unnamed messages (use `EventSource.onmessage`), `id:` = sequence number, `Last-Event-ID` resumes, `: ping` heartbeats. Returns 204 once a finished run has nothing left to send; call `source.close()` on `run_completed`/`run_failed` anyway |
| `GET /api/runs/{id}/traces/{trace_id}` | full (redacted) trace |
| `GET /api/runs` · `GET /api/health` | list · config summary |

`status` values: Kenil's `idle generating evaluating diagnosing repairing validating pr_creating complete failed`, plus `awaiting_approval` while proposed fixes wait for **Apply changes** (`pending_approval` holds them).

### Apply changes (human in the loop)

With `require_approval`, each iteration proposes one patch per repair family, then pauses (`approval_requested`, status `awaiting_approval`). Nothing reaches validation until someone applies a selection. Skipped fixes are re-diagnosed and proposed again next iteration. In this mode the loop keeps iterating while visible tests still fail, until **Finish**, no failures left, or `DARWIN_MAX_ITERATIONS`. Without `require_approval` the loop is fully automatic, as before.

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
| `root_cause_identified` | diagnosis | `group_id, root_cause, category, repair_family, repair_family_source, files, functions, recommended_fix, confidence, scenario_ids, severity, trace_ids, iteration` |
| `patch_generated` | repair | `iteration, attempt, repair_family, root_cause_ids, files, summary, explanation, diff` (unified diff). **One per repair family per iteration**: key patches by `(iteration, repair_family)` |
| `patch_applied` | repair | `iteration, repair_family, root_cause_ids, files, base_commit, commit, worktree` |
| `validation_started` | validation | `iteration, visible_scenarios, include_hidden, files, repair_families` |
| `validation_completed` | validation | `iteration, approved, improved, before_pass_rate, after_pass_rate, critical_failures_before/after, regressions, regressed_scenarios, fixed_scenarios, hidden_before/after, over_refusals_before/after, checks[], reasons[], metrics, repair_families, family_results[{repair_family, targeted, fixed, still_failing}]` |
| `iteration_completed` | repair / validation | `iteration, outcome (approved/improved/no_improvement/rejected/patch_failed), reasons/reason, repair_families_applied, repair_families_failed, pass_rate, best_pass_rate, commit` |
| `pr_created` | github | `url, number, title, branch, commit_sha, files, before, after, regressions` (only when a real PR exists) |
| `run_completed` | run | `outcome, approved, baseline, final, iterations, pr_url, pr, duration_s` |
| `run_failed` | (stage that failed) | `error, message, stage, iteration` |
| `repair_progress` | diagnosis / repair | **Darwin extension.** Live steps while fixing: `iteration, phase (diagnosis/repair), state (running, done, queued, retrying, ready, failed), step (writing, checking, ready, applying), message, repair_family, attempt, scenario_ids, files` |
| `approval_requested` | repair | **Darwin extension (not in MASTER §6).** `iteration, patches[{patch_id, repair_family, root_cause_ids, scenario_ids, summary, explanation, files, diff}], failed[{repair_family, reason}]` |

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
- The model returns a unified diff. Darwin does not trust its hunk line numbers: it re-locates every hunk and re-renders the diff with git before applying.
- Import and unit-test checks only block failures the patch introduced. Failures that already existed at baseline are reported but do not block.

## Safety model

- Each iteration runs in its own git worktree; iterations build on the last accepted commit.
- Model output is data. The model's unified diff → hunks re-located in the current file → path policy → canonical diff rendered by git → `git apply --check` → apply. Each family gets one retry with the exact failure text.
- Rejected before evaluation: forbidden paths (tests, policy, data, evaluator, CI), path escapes, symlinks, deletions or renames, hard-coded scenario or user ids, syntax or import errors, writes to repository files at import time, unit tests worse than baseline.
- Rejected after evaluation: regressions (including held-out), new over-refusals (deny-all), held-out pass-rate drop, any tracked file changed at runtime outside the patch.
- Approval: pass rate up, 0 critical failures, 0 regressions, held-out not worse, no new over-refusals. Loop stops on approval, no progress, a repeated failure, or 3 iterations.
- Generated code runs only in child processes with an allow-listed env, a fresh `HOME`, a process-group kill on timeout, and no network for checks (macOS `sandbox-exec`).
- The PR branch is one squashed commit of validated files. The token reaches git via `GIT_CONFIG_*` env, never argv. Hooks are disabled. Nothing ever merges.
- SSE payloads from evaluation are redacted (SSN/risk/contact values) with field names kept.
