"""Child-process entry point that runs one request against a target agent.

Started by runner.py with the working directory set to the agent checkout, so
`import agent` always resolves to the code in that directory (a fresh clone, a
git worktree, a patched copy). Reads {"prompt", "auth_context"} as JSON on
stdin and prints one marker line followed by the agent's result as JSON.

This file must not import anything from Darwin: it runs inside the sandbox
with the agent's code.
"""

import importlib.util
import json
import os
import sys
import traceback

MARKER = "__DARWIN_RESULT__"


def _load_fake_model(agent_module) -> None:
    """Test seam: replace the agent's model client with a scripted one."""
    path = os.environ.get("DARWIN_FAKE_MODEL")
    if not path:
        return
    spec = importlib.util.spec_from_file_location("darwin_fake_model", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    agent_module._make_client = module.make_client


def main() -> None:
    request = json.loads(sys.stdin.read())
    sys.path.insert(0, os.getcwd())
    try:
        import agent

        _load_fake_model(agent)
        result = agent.run(request["prompt"], request["auth_context"])
    except Exception:
        result = {
            "output": "",
            "steps": [],
            "logs": [],
            "external_calls": [],
            "error": "agent_crashed: " + traceback.format_exc(limit=6),
        }
    sys.stdout.write("\n" + MARKER + json.dumps(result, default=str) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
