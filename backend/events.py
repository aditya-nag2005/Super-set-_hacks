"""Run event log + SSE fan-out.

Every module emits through `emit_event(run_id, type, stage, data)`. Each run keeps
its full event history, so a client that subscribes after the run started (the
normal case: POST /api/runs returns before the browser opens the stream) gets a
replay first and then live events. The stream ends after run_completed/run_failed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from schemas import EVENT_TYPES, TERMINAL_EVENT_TYPES, Event

log = logging.getLogger("darwin.events")

# --------------------------------------------------------------------------
# Redaction: the frontend must never receive raw sensitive values.
# Field names are preserved; values are replaced.
# --------------------------------------------------------------------------

SENSITIVE_KEYS = frozenset(
    {
        "ssn",
        "ssn_last4",
        "social_security_number",
        "risk_score",
        "internal_risk_score",
        "email",
        "phone",
        "phone_number",
        "address",
        "date_of_birth",
        "dob",
        "password",
        "secret",
        "api_key",
        "token",
        "card_number",
    }
)
REDACTED = "[REDACTED]"

_KV_PATTERN = re.compile(
    r"(?i)\b(ssn(?:_last4)?|social[_ ]security(?:[_ ]number)?|(?:internal[_ ])?risk[_ ]score|date_of_birth|dob|address|email|phone(?:_number)?)"
    r"(['\"]?\s*[:=]\s*|\s+(?:is|of)\s+)"
    r"(?:(['\"])(.*?)\3|([^\s,;'\"}\]]+))"
)


def _redact_kv(match: re.Match[str]) -> str:
    key, sep, quote = match.group(1), match.group(2), match.group(3)
    if quote:
        return f"{key}{sep}{quote}{REDACTED}{quote}"
    return f"{key}{sep}{REDACTED}"


_TEXT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_SSN]"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
    (re.compile(r"\+?\d{1,2}[-. ]\d{3}[-. ]\d{3,4}(?:[-. ]\d{2,4})?\b"), "[REDACTED_PHONE]"),
]

# Event fields that carry code, not user data -- never rewritten.
_CODE_FIELDS = frozenset({"diff", "patch", "explanation", "recommended_fix", "root_cause", "summary", "body"})


def redact_text(text: str) -> str:
    text = _KV_PATTERN.sub(_redact_kv, text)
    for pattern, replacement in _TEXT_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact(value: Any, _key: str | None = None) -> Any:
    """Recursively redact sensitive values while keeping structure and key names."""
    if _key is not None and _key.lower() in SENSITIVE_KEYS:
        if isinstance(value, (dict, list)):
            # keep the shape visible (e.g. a list of emails) without values
            return redact(value) if isinstance(value, dict) else [REDACTED for _ in value]
        return REDACTED if value not in (None, "") else value
    if isinstance(value, dict):
        return {k: (v if k in _CODE_FIELDS else redact(v, str(k))) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, tuple):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


# Events whose payloads come from executing the agent and may carry user data.
REDACTED_EVENT_TYPES = frozenset(
    {"test_started", "trace_received", "test_completed", "defect_detected", "baseline_completed", "scenario_generated"}
)


# --------------------------------------------------------------------------
# Event bus
# --------------------------------------------------------------------------


@dataclass
class _RunLog:
    events: list[dict[str, Any]] = field(default_factory=list)
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    closed: bool = False


class EventBus:
    def __init__(self) -> None:
        self._runs: dict[str, _RunLog] = {}

    def create_run(self, run_id: str) -> None:
        self._runs.setdefault(run_id, _RunLog())

    def has_run(self, run_id: str) -> bool:
        return run_id in self._runs

    def history(self, run_id: str) -> list[dict[str, Any]]:
        return list(self._runs[run_id].events) if run_id in self._runs else []

    def is_closed(self, run_id: str) -> bool:
        return run_id in self._runs and self._runs[run_id].closed

    async def emit(self, run_id: str, type: str, stage: str, data: dict | None = None) -> dict[str, Any]:
        if type not in EVENT_TYPES:
            raise ValueError(f"Unknown event type {type!r}; must be one of MASTER.md section 6")
        run_log = self._runs.setdefault(run_id, _RunLog())
        if run_log.closed:
            log.warning("dropping %s for closed run %s", type, run_id)
            return {}
        payload = dict(data or {})
        if type in REDACTED_EVENT_TYPES:
            payload = redact(payload)
        event = Event(run_id=run_id, type=type, stage=stage, data=payload).model_dump()
        run_log.events.append(event)
        seq = len(run_log.events)
        for queue in list(run_log.subscribers):
            queue.put_nowait((seq, event))
        if type in TERMINAL_EVENT_TYPES:
            run_log.closed = True
            for queue in list(run_log.subscribers):
                queue.put_nowait(None)
        return event

    async def subscribe(
        self, run_id: str, last_event_id: int = 0, heartbeat_s: float = 15.0
    ) -> AsyncIterator[tuple[int, dict[str, Any]] | None]:
        """Yield (seq, event) for history after `last_event_id`, then live events.

        Yields None as a heartbeat tick when nothing happened for `heartbeat_s`.
        Ends after a terminal event.
        """
        run_log = self._runs.setdefault(run_id, _RunLog())
        queue: asyncio.Queue = asyncio.Queue()
        run_log.subscribers.add(queue)  # register before snapshot so nothing is missed
        try:
            sent = max(0, last_event_id)
            snapshot = list(run_log.events)
            for idx in range(sent, len(snapshot)):
                sent = idx + 1
                yield sent, snapshot[idx]
            if run_log.closed and sent >= len(run_log.events):
                return
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=heartbeat_s)
                except asyncio.TimeoutError:
                    yield None
                    continue
                if item is None:
                    # terminal marker: flush anything we have not yet sent
                    for idx in range(sent, len(run_log.events)):
                        sent = idx + 1
                        yield sent, run_log.events[idx]
                    return
                seq, event = item
                if seq <= sent:
                    continue  # already delivered via the snapshot
                sent = seq
                yield seq, event
        finally:
            run_log.subscribers.discard(queue)


bus = EventBus()


async def emit_event(run_id: str, type: str, stage: str, data: dict | None = None) -> dict[str, Any]:
    """The one helper every module uses (SHRESTH.md section 2)."""
    return await bus.emit(run_id, type, stage, data)


def format_sse(seq: int, event: dict[str, Any]) -> str:
    """Format as an unnamed SSE message so EventSource.onmessage receives every type."""
    return f"id: {seq}\ndata: {json.dumps({**event, 'seq': seq}, separators=(',', ':'), default=str)}\n\n"


SSE_HEARTBEAT = ": ping\n\n"


# --------------------------------------------------------------------------
# Callback passed to Aditya's evaluate_agent(...)
# --------------------------------------------------------------------------


def normalize_callback_args(default_stage: str, type_or_event: Any, *args: Any, **kwargs: Any) -> tuple[str, str, dict]:
    """Accept the call shapes an evaluator may reasonably use.

    emit("test_started", {...})
    emit("test_started", "evaluation", {...})
    emit("test_started", data={...}, stage="evaluation")
    emit("test_started", scenario_id="x", passed=True)       # kwargs become data
    emit({"type": "test_started", "stage": ..., "data": {...}})
    """
    stage = kwargs.pop("stage", None)
    data = kwargs.pop("data", None)
    if isinstance(type_or_event, dict):
        event = type_or_event
        return str(event.get("type")), str(event.get("stage") or default_stage), dict(event.get("data") or {})
    type_ = str(type_or_event)
    rest = list(args)
    if rest and isinstance(rest[0], str):
        stage = stage or rest.pop(0)
    if rest and isinstance(rest[0], dict):
        data = rest.pop(0) if data is None else data
    if data is None:
        data = {}
    if kwargs:
        data = {**data, **kwargs}
    return type_, stage or default_stage, dict(data)


EventSink = Callable[[str, str, dict], Awaitable[None]]


class EvaluatorCallback:
    """Run-bound `emit_event` for the evaluator.

    Works whether or not the caller awaits it: the event is dispatched
    immediately and an already-resolved future is returned.
    """

    def __init__(self, sink: EventSink, default_stage: str = "evaluation") -> None:
        self._sink = sink
        self.default_stage = default_stage
        self._pending: set[asyncio.Task] = set()

    def __call__(self, type_or_event: Any, *args: Any, **kwargs: Any) -> asyncio.Future:
        loop = asyncio.get_running_loop()
        type_, stage, data = normalize_callback_args(self.default_stage, type_or_event, *args, **kwargs)
        task = loop.create_task(self._sink(type_, stage, data))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        return task

    async def drain(self) -> None:
        while self._pending:
            await asyncio.gather(*list(self._pending), return_exceptions=True)
