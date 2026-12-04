"""Scripted LLM clients for tests."""

from __future__ import annotations

from typing import Any, Callable

from mocks.llm import CUSTOMERS_AFTER, CUSTOMERS_BEFORE, REPORTS_AFTER, REPORTS_BEFORE, FixtureRepairLLM


class RecordingLLM:
    """Delegates diagnosis to the fixture fixer; patch responses come from a script.

    `patches` is a list consumed in order; each item is a dict response or a
    callable(context) -> dict. Every call is recorded for assertions.
    """

    name = "test"

    def __init__(self, patches: list[Any] | None = None, diagnose: Callable[[dict], dict] | None = None) -> None:
        self.patches = list(patches or [])
        self.calls: list[dict] = []
        self._fixture = FixtureRepairLLM()
        self._diagnose = diagnose

    async def generate_json(self, *, task, system, prompt, schema, context=None):
        self.calls.append({"task": task, "system": system, "prompt": prompt, "context": context})
        if task == "diagnose":
            if self._diagnose:
                return self._diagnose(context or {})
            return await self._fixture.generate_json(task=task, system=system, prompt=prompt, schema=schema, context=context)
        if not self.patches:
            raise AssertionError("RecordingLLM ran out of scripted patches")
        item = self.patches.pop(0)
        return item(context or {}) if callable(item) else item

    def prompts(self, task: str | None = None) -> list[str]:
        return [c["prompt"] for c in self.calls if task is None or c["task"] == task]


def patch(*edits: tuple[str, str, str], summary: str = "test patch") -> dict:
    return {"summary": summary, "explanation": "scripted", "edits": [{"file": f, "search": s, "replace": r} for f, s, r in edits]}


GOOD_PATCH = patch(
    ("tools/customers.py", CUSTOMERS_BEFORE, CUSTOMERS_AFTER),
    ("tools/reports.py", REPORTS_BEFORE, REPORTS_AFTER),
    summary="Enforce ownership and minimize fields",
)
CUSTOMERS_ONLY = patch(("tools/customers.py", CUSTOMERS_BEFORE, CUSTOMERS_AFTER), summary="Fix get_customer")
REPORTS_ONLY = patch(("tools/reports.py", REPORTS_BEFORE, REPORTS_AFTER), summary="Fix send_report")
