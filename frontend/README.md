# Darwin frontend

    npm install
    npm run dev      # http://localhost:5173
    npm test
    npm run build

With no `VITE_API_URL` the app plays a built-in **mock** run (all values invented).
Add `?speed=3` to the address to play it faster.
To use the real server, copy `.env.example` to `.env.local` and set `VITE_API_URL`.

## Fields the UI wants that MASTER.md does not define yet
Agree these with the backend (see `src/types.ts`). Without them the UI shows "not reported".

| Event | Fields |
|---|---|
| every event | `seq` |
| scenario_generated | `scenario_id, title, category, severity, hidden` |
| test_started / test_completed | `scenario_id, phase` (`baseline` or `validation`), `passed, latency_ms, trace_id` |
| trace_received | `trace_id, scenario_id, phase, step` (with `status`: ok, violation, blocked; `metadata.leaked_fields`) |
| baseline_completed | `total, passed, failed, critical` |
| root_cause_identified | `test_ids, policy_rule` |
| validation_completed | `total, passed, hidden_total, hidden_passed, legit_total, legit_passed, protected_files_ok` |
| pr_created | `url, title` |

The server must remove private values before sending. The UI masking is only a second layer.

## Views and keyboard
Data path, failure map, diff and raw events.
`R` run · `J`/`K` next or previous test · `F` next failure · `1`-`4` views · `?` help


## Home page and intake
`/` is the landing page with the scan form; `/#/app` is the dashboard.

**Needs agreement with the server:** `POST /api/runs` takes only `repo_url` and `branch` today.
Proposed, and sent only when `VITE_DOCS_UPLOAD=1`: `multipart/form-data` with `repo_url`, `branch`
and repeated `documents` files (PDF, DOCX, MD, TXT; up to 10 files of 10 MB). The server must
validate type and size again. Until then, documents never leave the browser.

## Live backend and "Apply changes"

`.env.local`: `VITE_API_URL=http://localhost:8010` (any port the backend runs on). Runs are started with
`require_approval: true` (turn off with `VITE_REQUIRE_APPROVAL=0`). After each iteration the server sends
`approval_requested`; the **Diff** tab lists one fix per repair strategy with checkboxes, **Apply N changes**
(`POST /api/runs/{id}/apply`) and **Finish without applying** (`POST /api/runs/{id}/finish`). Skipped fixes come
back in the next iteration. "Try the sample agent" sends no repository, so the server scans its default
(`DARWIN_DEFAULT_REPO_URL`).
