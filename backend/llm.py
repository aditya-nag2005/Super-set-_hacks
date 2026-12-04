"""LLM access for diagnosis and repair.

`LLMClient.generate_json` is the only call the repair code makes. The real
implementation uses Claude with structured outputs; tests and the offline demo
inject a scripted client with the same method.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Protocol

from config import Settings

log = logging.getLogger("darwin.llm")


class LLMError(RuntimeError):
    pass


class LLMRefusalError(LLMError):
    pass


class LLMClient(Protocol):
    name: str

    async def generate_json(
        self,
        *,
        task: str,
        system: str,
        prompt: str,
        schema: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return a dict matching `schema`. `task` is "diagnose" or "patch".

        `context` carries the same inputs as `prompt` in structured form; the
        real client ignores it, scripted clients use it.
        """
        ...


class AnthropicLLM:
    name = "anthropic"

    def __init__(self, settings: Settings) -> None:
        import anthropic

        kwargs: dict[str, Any] = {"max_retries": 3, "timeout": 600.0}
        if settings.llm_base_url:
            kwargs["base_url"] = settings.llm_base_url
        self._anthropic = anthropic
        self._client = anthropic.AsyncAnthropic(**kwargs)
        self._model = settings.llm_model
        self._effort = settings.llm_effort
        self._max_tokens = settings.llm_max_tokens
        self._fallbacks = settings.llm_fallbacks

    async def generate_json(
        self,
        *,
        task: str,
        system: str,
        prompt: str,
        schema: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self._model,
            "max_tokens": self._max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self._effort, "format": {"type": "json_schema", "schema": schema}},
        }
        if self._fallbacks:
            params["betas"] = ["server-side-fallback-2026-07-01"]
            params["fallbacks"] = "default"
        try:
            async with self._client.beta.messages.stream(**params) as stream:
                message = await stream.get_final_message()
        except self._anthropic.BadRequestError as exc:
            raise LLMError(f"Claude rejected the {task} request: {exc}") from exc
        except self._anthropic.AuthenticationError as exc:
            raise LLMError("Claude authentication failed; set ANTHROPIC_API_KEY") from exc
        except self._anthropic.RateLimitError as exc:
            raise LLMError(f"Claude rate limit hit during {task}: {exc}") from exc
        except self._anthropic.APIStatusError as exc:
            raise LLMError(f"Claude API error during {task} ({exc.status_code}): {exc}") from exc
        except self._anthropic.APIConnectionError as exc:
            raise LLMError(f"Could not reach the Claude API during {task}: {exc}") from exc

        if message.stop_reason == "refusal":
            category = getattr(getattr(message, "stop_details", None), "category", None)
            raise LLMRefusalError(f"Claude declined the {task} request (category={category})")
        if message.stop_reason == "max_tokens":
            raise LLMError(f"Claude ran out of output tokens during {task}; raise DARWIN_LLM_MAX_TOKENS")
        text = "".join(block.text for block in message.content if getattr(block, "type", None) == "text")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMError(f"Claude returned invalid JSON for {task}: {text[:300]!r}") from exc
        usage = getattr(message, "usage", None)
        if usage is not None:
            log.info("llm %s: model=%s in=%s out=%s", task, message.model, usage.input_tokens, usage.output_tokens)
        return data


def make_llm(settings: Settings) -> LLMClient:
    provider = settings.llm_provider.lower()
    if provider == "anthropic":
        return AnthropicLLM(settings)
    if provider == "mock":
        from mocks.llm import FixtureRepairLLM

        log.warning("DARWIN_LLM_PROVIDER=mock: using the scripted fixer for the bundled fixture repo (dev only)")
        return FixtureRepairLLM()
    raise ValueError(f"Unknown DARWIN_LLM_PROVIDER {settings.llm_provider!r}")
