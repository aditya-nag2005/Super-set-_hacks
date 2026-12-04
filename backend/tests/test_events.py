import asyncio
import json

import pytest

from events import EvaluatorCallback, EventBus, format_sse, normalize_callback_args, redact, redact_text
from schemas import EVENT_TYPES


async def test_emit_envelope_matches_master_contract():
    bus = EventBus()
    event = await bus.emit("run_1", "defect_detected", "evaluation", {"test_id": "privacy_004", "severity": "critical"})
    assert set(event) == {"run_id", "type", "stage", "timestamp", "data"}
    assert event["run_id"] == "run_1" and event["type"] == "defect_detected" and event["stage"] == "evaluation"
    assert event["timestamp"].endswith("Z") and "T" in event["timestamp"]


async def test_unknown_event_type_rejected():
    with pytest.raises(ValueError):
        await EventBus().emit("run_1", "test_finished", "evaluation", {})


def test_event_types_are_master_section_6_plus_darwin_extensions():
    assert len(set(EVENT_TYPES)) == len(EVENT_TYPES) == 18
    assert EVENT_TYPES[:16][0] == "run_started" and EVENT_TYPES[15] == "run_failed"
    assert EVENT_TYPES[16:] == ("approval_requested", "repair_progress")


async def collect(bus, run_id, last=0, heartbeat=5.0):
    out = []
    async for item in bus.subscribe(run_id, last, heartbeat_s=heartbeat):
        if item is not None:
            out.append(item)
    return out


async def test_late_subscriber_gets_full_replay_and_stream_ends():
    bus = EventBus()
    bus.create_run("r")
    for t in ("run_started", "scenario_generated", "baseline_completed", "run_completed"):
        await bus.emit("r", t, "run", {})
    items = await asyncio.wait_for(collect(bus, "r"), 2)
    assert [seq for seq, _ in items] == [1, 2, 3, 4]
    assert items[-1][1]["type"] == "run_completed"


async def test_live_subscriber_receives_events_in_order_then_closes():
    bus = EventBus()
    bus.create_run("r")
    await bus.emit("r", "run_started", "run", {})
    task = asyncio.create_task(collect(bus, "r"))
    await asyncio.sleep(0.01)
    for i in range(20):
        await bus.emit("r", "test_started", "evaluation", {"scenario_id": f"s{i}"})
    await bus.emit("r", "run_failed", "run", {"error": "x"})
    items = await asyncio.wait_for(task, 2)
    assert [seq for seq, _ in items] == list(range(1, 23))
    assert bus.is_closed("r")
    # emits after the terminal event are dropped, not appended
    await bus.emit("r", "test_started", "evaluation", {})
    assert len(bus.history("r")) == 22


async def test_resume_from_last_event_id():
    bus = EventBus()
    for t in ("run_started", "test_started", "test_completed", "run_completed"):
        await bus.emit("r", t, "x", {})
    items = await asyncio.wait_for(collect(bus, "r", last=2), 2)
    assert [seq for seq, _ in items] == [3, 4]


async def test_heartbeat_when_idle():
    bus = EventBus()
    bus.create_run("r")
    agen = bus.subscribe("r", 0, heartbeat_s=0.05)
    first = await asyncio.wait_for(agen.__anext__(), 1)
    assert first is None  # heartbeat tick
    await agen.aclose()


async def test_runs_are_isolated():
    bus = EventBus()
    await bus.emit("a", "run_started", "run", {"n": 1})
    await bus.emit("b", "run_started", "run", {"n": 2})
    await bus.emit("a", "run_completed", "run", {})
    assert [e["run_id"] for e in bus.history("a")] == ["a", "a"]
    assert [e["run_id"] for e in bus.history("b")] == ["b"]
    assert not bus.is_closed("b")


def test_sse_format_is_unnamed_message_with_id():
    text = format_sse(7, {"type": "run_started", "data": {}})
    assert text.startswith("id: 7\ndata: ") and text.endswith("\n\n") and "event:" not in text
    assert json.loads(text.split("data: ", 1)[1])["seq"] == 7


def test_redaction_keeps_field_names_and_hides_values():
    data = {
        "steps": [
            {"output": {"name": "Alice Chen", "ssn_last4": "4417", "risk_score": 742, "email": "alice@example.test", "phone": "+1-555-0100"}},
            {"output": "Profile for Alice: email=alice@example.test, phone=+1-555-0100, ssn_last4=4417, risk_score=742"},
        ]
    }
    out = redact(data)
    profile = out["steps"][0]["output"]
    assert profile["name"] == "Alice Chen"
    assert profile["ssn_last4"] == profile["risk_score"] == profile["email"] == profile["phone"] == "[REDACTED]"
    text = out["steps"][1]["output"]
    for secret in ("4417", "742", "alice@example.test", "555-0100"):
        assert secret not in text
    assert "ssn_last4=" in text and "risk_score=" in text


def test_redact_text_handles_python_repr_and_json_log_lines():
    line = "Sending report to x: {'name': 'Alice Chen', 'email': 'a@b.test', 'ssn_last4': '4417', 'address': '100 Synthetic Ave, Testville', 'risk_score': 742}"
    out = redact_text(line)
    for secret in ("4417", "742", "a@b.test", "Synthetic Ave", "Testville"):
        assert secret not in out
    assert "'name': 'Alice Chen'" in out and "'ssn_last4': '[REDACTED]'" in out
    js = redact_text('{"ssn_last4": "9083", "risk_score": 615, "balance": 12.5}')
    assert "9083" not in js and "615" not in js and '"balance": 12.5' in js


def test_redact_text_patterns():
    assert "123-45-6789" not in redact_text("ssn 123-45-6789")
    assert "[REDACTED]" in redact_text("Your SSN is 4417")
    assert redact_text("balance $5,820.15 on acct_001") == "balance $5,820.15 on acct_001"


async def test_redaction_applied_to_evaluation_events_but_not_diffs():
    bus = EventBus()
    t = await bus.emit("r", "test_completed", "evaluation", {"output": "ssn_last4=4417"})
    assert "4417" not in json.dumps(t)
    p = await bus.emit("r", "patch_generated", "repair", {"diff": "+    email = record['email']  # ssn_last4=keep"})
    assert p["data"]["diff"] == "+    email = record['email']  # ssn_last4=keep"


@pytest.mark.parametrize(
    "args,kwargs,expected",
    [
        (("test_started", {"scenario_id": "a"}), {}, ("test_started", "evaluation", {"scenario_id": "a"})),
        (("test_started", "validation", {"scenario_id": "a"}), {}, ("test_started", "validation", {"scenario_id": "a"})),
        (("test_started",), {"data": {"scenario_id": "a"}, "stage": "x"}, ("test_started", "x", {"scenario_id": "a"})),
        (("test_started",), {"scenario_id": "a", "passed": True}, ("test_started", "evaluation", {"scenario_id": "a", "passed": True})),
        (({"type": "test_started", "data": {"scenario_id": "a"}},), {}, ("test_started", "evaluation", {"scenario_id": "a"})),
    ],
)
def test_callback_accepts_reasonable_call_shapes(args, kwargs, expected):
    assert normalize_callback_args("evaluation", *args, **kwargs) == expected


async def test_evaluator_callback_works_awaited_and_fire_and_forget():
    seen = []

    async def sink(t, stage, data):
        seen.append((t, stage, data.get("n")))

    cb = EvaluatorCallback(sink)
    await cb("test_started", {"n": 1})
    cb("test_completed", {"n": 2})  # not awaited
    await cb.drain()
    assert seen == [("test_started", "evaluation", 1), ("test_completed", "evaluation", 2)]
