# Darwin

Autonomous reliability engineering for privacy-sensitive AI agents: Darwin generates privacy/security edge cases, runs them against an agent, traces the failures to source code, patches them in an isolated worktree, re-validates against regression and held-out tests, and opens a GitHub PR for human review.

See `MASTER (9).md` for the product spec.

| Path | Owner | Status |
|---|---|---|
| `backend/` (API, SSE, orchestrator, repair, sandbox, GitHub) | Shresth | built + tested, see [`backend/README.md`](backend/README.md) |
| `backend/evaluation/` (scenarios, runner, evaluators, traces) | Aditya | not yet here; `backend/mocks/evaluation.py` implements the same interface meanwhile |
| `frontend/` | Kenil | not yet here; event contract in [`backend/README.md`](backend/README.md#events-mastermd-6-envelope-run_id-type-stage-timestamp-data) |

Quick start: [`backend/README.md`](backend/README.md#run-it).
