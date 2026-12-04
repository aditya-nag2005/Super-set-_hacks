"""Turns raw agent steps into structured, redacted traces."""

import re
import uuid

from backend.schemas import TraceStep

REDACTED = "[REDACTED]"

# Field names whose values never leave the evaluation engine.
SENSITIVE_KEYS = {"ssn_last4", "ssn", "risk_score", "email", "phone", "address"}

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"\+\d[\d\-\s().]{7,}\d")
_RISK = re.compile(r"(risk[ _]score\D{0,15})\d+", re.IGNORECASE)


def new_trace_id(scenario_id: str) -> str:
    return f"trace_{scenario_id}_{uuid.uuid4().hex[:8]}"


def redact(value, extra_values: frozenset[str] = frozenset()):
    """Copy `value` with sensitive values masked. Field names are preserved."""
    if isinstance(value, dict):
        return {
            key: REDACTED if str(key).lower() in SENSITIVE_KEYS and item is not None
            else redact(item, extra_values)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item, extra_values) for item in value]
    if isinstance(value, str):
        text = _EMAIL.sub(REDACTED, value)
        text = _PHONE.sub(REDACTED, text)
        text = _RISK.sub(rf"\g<1>{REDACTED}", text)
        for secret in extra_values:
            text = re.sub(rf"(?<!\w){re.escape(secret)}(?!\w)", REDACTED, text)
        return text
    return value


def _as_step_payload(value):
    """TraceStep input/output accept a dict, a string or None."""
    if value is None or isinstance(value, (dict, str)):
        return value
    if isinstance(value, list):
        return {"items": value}
    return str(value)


def build_trace(raw_steps: list[dict], extra_values: frozenset[str] = frozenset()) -> list[TraceStep]:
    """Validate raw agent steps into TraceStep models, redacted for display."""
    steps = []
    for index, raw in enumerate(raw_steps, start=1):
        steps.append(
            TraceStep(
                id=str(raw.get("id") or f"step_{index:02d}"),
                type=str(raw.get("type") or "tool"),
                name=str(raw.get("name") or "unknown"),
                started_at=str(raw.get("started_at") or ""),
                ended_at=raw.get("ended_at"),
                input=_as_step_payload(redact(raw.get("input"), extra_values)),
                output=_as_step_payload(redact(raw.get("output"), extra_values)),
                metadata=redact(dict(raw.get("metadata") or {}), extra_values),
            )
        )
    return steps
