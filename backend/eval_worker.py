"""Child-process entry point that runs evaluate_agent(...) in isolation.

Started by evaluation_bridge.EvaluationService with `python -I eval_worker.py`,
cwd = the worktree under test, a scrubbed environment (no GitHub token), and a
job description on stdin. Events go to the parent as marker-prefixed JSON lines
on a private copy of stdout; anything the evaluated code prints is redirected to
stderr so it cannot be mistaken for an event. The final report is written to the
file named in the job.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
EVENT_MARKER = "@@darwin-event@@ "


def main() -> int:
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    job = json.loads(sys.stdin.read())
    if job.get("policy_documents_file"):
        os.environ["DARWIN_POLICY_DOCUMENTS_FILE"] = job["policy_documents_file"]

    # Private channel for events; fd 1 (inherited by any subprocess) -> stderr.
    event_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    event_out = os.fdopen(event_fd, "w", buffering=1, encoding="utf-8")
    lock = threading.Lock()

    from evaluation_bridge import resolve_backend, _coerce_report  # noqa: E402
    from events import normalize_callback_args  # noqa: E402
    from schemas import Scenario  # noqa: E402

    _, module = resolve_backend(job["backend"])
    stage = job.get("stage") or "evaluation"

    class Emit:
        """Callback handed to evaluate_agent; works awaited or not."""

        def __call__(self, type_or_event, *args, **kwargs):
            type_, stg, data = normalize_callback_args(stage, type_or_event, *args, **kwargs)
            line = EVENT_MARKER + json.dumps({"type": type_, "stage": stg, "data": data}, default=str)
            with lock:
                event_out.write(line + "\n")
                event_out.flush()
            fut = asyncio.get_running_loop().create_future()
            fut.set_result(None)
            return fut

    scenarios = [Scenario.model_validate(s) for s in job["scenarios"]]

    async def run():
        return await module.evaluate_agent(job["agent_path"], scenarios, Emit(), include_hidden=bool(job["include_hidden"]))

    report = _coerce_report(asyncio.run(run()))
    Path(job["report_path"]).write_text(report.model_dump_json(), encoding="utf-8")
    event_out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
