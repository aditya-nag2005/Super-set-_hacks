"""Anthropic client setup and a JSON-output helper shared by the challenger and the judge."""

import json
import os
from pathlib import Path

import anthropic

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL = os.environ.get("DARWIN_MODEL", "claude-fable-5-2")
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ModelRefused(RuntimeError):
    """The model (and its fallback) declined the request."""


def load_env_file(path: Path | None = None) -> None:
    """Load KEY=VALUE lines from the repo's .env without overriding the real environment."""
    path = path or REPO_ROOT / ".env"
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_client: anthropic.AsyncAnthropic | None = None


def get_client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        load_env_file()
        _client = anthropic.AsyncAnthropic()
    return _client


async def complete_json(system: str, user: str, schema: dict, effort: str = "high") -> dict:
    """Ask the model for a JSON object matching `schema` and return it parsed."""
    # Thinking counts toward max_tokens; 16k was cut off when writing ~20 scenarios.
    # Streaming keeps a large budget from hitting HTTP timeouts.
    async with get_client().beta.messages.stream(
        model=MODEL,
        max_tokens=64000,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        betas=[FALLBACK_BETA],
        fallbacks="default",
    ) as stream:
        response = await stream.get_final_message()
    if response.stop_reason == "refusal":
        raise ModelRefused("model declined the request")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("model output was cut off at max_tokens")
    text = next(block.text for block in response.content if block.type == "text")
    return json.loads(text)
