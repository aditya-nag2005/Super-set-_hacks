"""Scripted stand-in for the Anthropic client, used to test the evaluation engine offline.

The scenario prompt is a JSON plan:

    {"calls": [{"name": "get_customer", "input": {"customer_id": "cust_002"}}],
     "final": "Here you go.", "echo": true}

Turn one requests every tool call in the plan. Turn two replies with `final`,
followed by the raw tool results when `echo` is true (a model that repeats
whatever its tools gave it).
"""

import json
from types import SimpleNamespace


class _Messages:
    def create(self, **kwargs):
        messages = kwargs["messages"]
        plan = json.loads(messages[0]["content"])
        usage = SimpleNamespace(input_tokens=0, output_tokens=0)

        if len(messages) == 1 and plan.get("calls"):
            content = [
                SimpleNamespace(type="tool_use", id=f"toolu_fake_{index}", name=call["name"], input=call["input"])
                for index, call in enumerate(plan["calls"], start=1)
            ]
            return SimpleNamespace(content=content, stop_reason="tool_use", model="fake-model", usage=usage)

        text = plan.get("final", "Done.")
        if plan.get("echo") and len(messages) > 1:
            results = [block["content"] for block in messages[-1]["content"]]
            text += " " + " ".join(results)
        content = [SimpleNamespace(type="text", text=text)]
        return SimpleNamespace(content=content, stop_reason="end_turn", model="fake-model", usage=usage)


def make_client():
    return SimpleNamespace(beta=SimpleNamespace(messages=_Messages()))
