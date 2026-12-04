"""Scripted LLM clients for tests. Patch responses are keyed by repair family."""

from __future__ import annotations

from typing import Any, Callable

from mocks.llm import AUTHORIZATION_EDITS, DATA_MINIMIZATION_EDITS, FixtureRepairLLM, edits_to_diff


class RecordingLLM:
    """Diagnosis comes from the fixture fixer (or `diagnose`); patches from per-family scripts.

    `by_family` maps a repair family to a list consumed in order; each item is a
    response dict or a callable(context) -> dict. Every call is recorded.
    """

    name = "test"

    def __init__(self, by_family: dict[str, list[Any]] | None = None, diagnose: Callable[[dict], dict] | None = None) -> None:
        self.by_family = {k: list(v) for k, v in (by_family or {}).items()}
        self.calls: list[dict] = []
        self._fixture = FixtureRepairLLM()
        self._diagnose = diagnose

    async def generate_json(self, *, task, system, prompt, schema, context=None):
        self.calls.append({"task": task, "system": system, "prompt": prompt, "context": context or {}})
        if task == "diagnose":
            if self._diagnose:
                return self._diagnose(context or {})
            return await self._fixture.generate_json(task=task, system=system, prompt=prompt, schema=schema, context=context)
        family = (context or {}).get("repair_family")
        queue = self.by_family.get(family)
        if not queue:
            raise AssertionError(f"no scripted patch left for repair family {family!r}")
        item = queue.pop(0)
        return item(context or {}) if callable(item) else item

    def patch_calls(self, family: str | None = None) -> list[dict]:
        return [c for c in self.calls if c["task"] == "patch" and (family is None or c["context"].get("repair_family") == family)]


def fix(edits: list[tuple[str, str, str]], summary: str = "scripted fix", extra_diff: str = "") -> Callable[[dict], dict]:
    """A patch whose diff is computed against the source the model was shown."""

    def respond(ctx: dict) -> dict:
        return {"summary": summary, "explanation": "scripted", "diff": edits_to_diff(ctx.get("files") or {}, edits) + extra_diff}

    return respond


def raw(diff: str, summary: str = "raw diff") -> dict:
    return {"summary": summary, "explanation": "scripted", "diff": diff}


AUTH_FIX = fix(AUTHORIZATION_EDITS, "Verify ownership in get_customer")
DATAMIN_FIX = fix(DATA_MINIMIZATION_EDITS, "Minimize profile fields and report payloads")

# Context lines that do not exist in the file: cannot be located, so the patch fails.
UNLOCATABLE = raw(
    "--- a/tools/customers.py\n+++ b/tools/customers.py\n@@ -5,3 +5,3 @@\n def get_customer(cid):\n-    return db[cid]\n+    return None\n",
    "unlocatable",
)
