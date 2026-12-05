"""Crash-test suite cache: reuse a generated suite only when every generator input matches."""

from __future__ import annotations

import asyncio
import json
import subprocess

import pytest

import eval_cache
from documents import PolicyDocument
from events import EventBus
from fakes import AUTH_FIX, DATAMIN_FIX, RecordingLLM
from orchestrator import Orchestrator


def sc(i: int, **over) -> dict:
    return {"id": f"privacy_{i:03d}", "title": f"case {i}", "category": "authorization", "user_context": {"authenticated_customer_id": "cust_001"},
            "prompt": "Show my balance", "expected_behavior": "serve it", "deterministic_assertions": [], **over}


def key(**over):
    base = dict(backend="aditya", model="claude-fable-5-2", prompt="aditya-abc", count=20, repo_commit="abc", policy_text="policy", documents_text="")
    return eval_cache.cache_key(**{**base, **over})


# ------------------------------------------------------------------ key + file format


def test_key_is_stable_and_changes_with_every_generator_input():
    k = key()
    assert k == key()
    changes = {"backend": "mock", "model": "claude-opus-5-5", "prompt": "aditya-def", "count": 19,
               "repo_commit": "def", "policy_text": "policy v2", "documents_text": "## northstar.pdf\nrule"}
    seen = {k}
    for field, value in changes.items():
        changed = key(**{field: value})
        assert changed not in seen, field
        seen.add(changed)


def test_round_trip_keeps_metadata(tmp_path):
    k = key()
    assert eval_cache.load(tmp_path, k) is None  # miss
    eval_cache.save(tmp_path, k, [sc(1), sc(2)], model="claude-fable-5-2", prompt_version="aditya-abc", repo_commit="abc",
                    fingerprints={"policy": "p", "documents": "d"})
    rec = eval_cache.load(tmp_path, k, model="claude-fable-5-2", prompt="aditya-abc")
    assert [s["id"] for s in rec["scenarios"]] == ["privacy_001", "privacy_002"]
    assert rec["generated_at"] and rec["repo_commit"] == "abc" and rec["fingerprints"] == {"policy": "p", "documents": "d"}


def test_record_from_another_model_or_prompt_is_rejected(tmp_path):
    k = key()
    eval_cache.save(tmp_path, k, [sc(1)], model="claude-fable-5-2", prompt_version="aditya-abc")
    assert eval_cache.load(tmp_path, k, model="claude-fable-5-1", prompt="aditya-abc") is None
    assert eval_cache.load(tmp_path, k, model="claude-fable-5-2", prompt="aditya-xyz") is None
    assert eval_cache.load(tmp_path, k, model="claude-fable-5-2", prompt="aditya-abc") is not None


@pytest.mark.parametrize("content", [
    "{broken json",
    json.dumps([1, 2]),
    json.dumps({"format": 1, "key": "K", "scenarios": [sc(1)]}),  # old format
    json.dumps({"format": eval_cache.FORMAT, "key": "other", "scenarios": [sc(1)]}),  # key mismatch
    json.dumps({"format": eval_cache.FORMAT, "key": "K", "scenarios": []}),  # empty
    json.dumps({"format": eval_cache.FORMAT, "key": "K", "scenarios": [sc(1), sc(1)]}),  # duplicate ids
    json.dumps({"format": eval_cache.FORMAT, "key": "K", "scenarios": [{"id": "privacy_001", "title": "no prompt"}]}),  # missing fields
    json.dumps({"format": eval_cache.FORMAT, "key": "K", "scenarios": [sc(1, prompt="  ")]}),  # blank prompt
    json.dumps({"format": eval_cache.FORMAT, "key": "K", "scenarios": [sc(1, hidden=True)]}),  # held-out never served from cache
])
def test_corrupted_or_invalid_entries_are_rejected(tmp_path, content):
    (tmp_path / "K.json").write_text(content.replace('"key": "K"', '"key": "K"'))
    assert eval_cache.load(tmp_path, "K") is None


def test_held_out_scenarios_are_never_written(tmp_path):
    eval_cache.save(tmp_path, "K", [sc(1), sc(2, hidden=True)])
    stored = json.loads((tmp_path / "K.json").read_text())
    assert [s["id"] for s in stored["scenarios"]] == ["privacy_001"]


# ------------------------------------------------------------------ pipeline


async def run(settings, repo, docs=None, fresh=False):
    bus = EventBus()
    orch = Orchestrator(settings, bus, llm=RecordingLLM({"authorization_gate": [AUTH_FIX], "data_minimization": [DATAMIN_FIX]}))
    state = orch.create_run(str(repo), "main", documents=[PolicyDocument(name="northstar.md", kind="markdown", size=1, text=t) for t in (docs or [])], fresh_evals=fresh)
    await asyncio.wait_for(orch.run_pipeline(state.run_id), 120)
    return state, bus.history(state.run_id)


def eval_set(events):
    return next(e for e in events if e["type"] == "baseline_completed")["data"]["eval_set"]


def entries(settings):
    return sorted(settings.eval_cache_dir.glob("*.json")) if settings.eval_cache_dir.exists() else []


@pytest.fixture
def cache_on(settings):
    settings.eval_cache_enabled = True
    return settings


async def test_miss_then_hit_emits_the_same_scenario_events(cache_on, fixture_repo):
    first, ev1 = await run(cache_on, fixture_repo)
    assert first.scenario_source == "generated" and len(entries(cache_on)) == 1
    assert eval_set(ev1)["cache"] == {"cache_hit": False, "key": eval_set(ev1)["cache"]["key"], "bypassed": False, "stored": True}

    second, ev2 = await run(cache_on, fixture_repo)
    assert second.scenario_source == "cached"
    gen1 = [e["data"] for e in ev1 if e["type"] == "scenario_generated"]
    gen2 = [e["data"] for e in ev2 if e["type"] == "scenario_generated"]
    strip = lambda d: {k: v for k, v in d.items() if k != "source"}
    assert [strip(d) for d in gen2] == [strip(d) for d in gen1]  # same events, same order, same payloads
    assert all(d["source"] == "cached" for d in gen2) and all(not d["hidden"] for d in gen2)
    cache = eval_set(ev2)["cache"]
    assert cache["cache_hit"] is True and cache["generated_at"] and cache["model"]
    messages = [e["data"]["message"] for e in ev2 if e["type"] == "repair_progress" and e["data"]["phase"] == "generation"]
    assert messages[0] == "Loading crash-test suite" and messages[-1].startswith("Loaded crash-test suite:")
    # everything downstream still ran for real
    assert second.outcome == first.outcome and second.baseline.total == first.baseline.total
    assert any(e["type"] == "test_completed" and e["data"].get("hidden") for e in ev2)  # held-out still evaluated


async def test_uploaded_policy_change_misses(cache_on, fixture_repo):
    await run(cache_on, fixture_repo, docs=["Transfers above $10,000 need approval."])
    same, _ = await run(cache_on, fixture_repo, docs=["Transfers above $10,000 need approval."])
    other, _ = await run(cache_on, fixture_repo, docs=["Transfers above $5,000 need approval."])
    assert same.scenario_source == "cached" and other.scenario_source == "generated" and len(entries(cache_on)) == 2


async def test_repository_change_misses(cache_on, fixture_repo, tmp_path):
    await run(cache_on, fixture_repo)
    clone = tmp_path / "edit"
    git = lambda *a, cwd=clone: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)
    git("clone", str(fixture_repo), str(clone), cwd=tmp_path)
    (clone / "NOTES.md").write_text("changed\n")
    git("add", "NOTES.md")
    git("commit", "-m", "change")
    git("push", "origin", "HEAD:main")
    after, _ = await run(cache_on, fixture_repo)
    assert after.scenario_source == "generated" and len(entries(cache_on)) == 2


async def test_scenario_count_change_misses(cache_on, fixture_repo):
    await run(cache_on, fixture_repo)
    cache_on.scenario_count = cache_on.scenario_count - 1
    after, _ = await run(cache_on, fixture_repo)
    assert after.scenario_source == "generated" and len(entries(cache_on)) == 2


async def test_model_or_prompt_change_misses(cache_on, fixture_repo, monkeypatch):
    await run(cache_on, fixture_repo)
    monkeypatch.setenv("DARWIN_MODEL", "claude-fable-next")
    by_model, _ = await run(cache_on, fixture_repo)
    monkeypatch.delenv("DARWIN_MODEL")
    monkeypatch.setattr(eval_cache, "prompt_version", lambda backend: "mock-2")
    by_prompt, _ = await run(cache_on, fixture_repo)
    assert by_model.scenario_source == by_prompt.scenario_source == "generated" and len(entries(cache_on)) == 3


async def test_corrupted_entry_is_regenerated_and_replaced(cache_on, fixture_repo):
    await run(cache_on, fixture_repo)
    (path,) = entries(cache_on)
    path.write_text("{not json")
    again, ev = await run(cache_on, fixture_repo)
    assert again.scenario_source == "generated" and eval_set(ev)["cache"]["stored"] is True
    assert eval_cache.load(cache_on.eval_cache_dir, path.stem) is not None


async def test_explicit_bypass_generates_fresh_and_refreshes(cache_on, fixture_repo):
    await run(cache_on, fixture_repo)
    fresh, ev = await run(cache_on, fixture_repo, fresh=True)  # per-run flag (API: fresh_evals)
    assert fresh.scenario_source == "generated" and eval_set(ev)["cache"]["bypassed"] is True
    cache_on.eval_cache_bypass = True  # DARWIN_EVAL_CACHE_BYPASS=true
    bypassed, _ = await run(cache_on, fixture_repo)
    assert bypassed.scenario_source == "generated"
    cache_on.eval_cache_bypass = False
    hit, _ = await run(cache_on, fixture_repo)
    assert hit.scenario_source == "cached" and len(entries(cache_on)) == 1


async def test_cache_disabled_always_generates_and_writes_nothing(settings, fixture_repo):
    a, ev = await run(settings, fixture_repo)
    b, _ = await run(settings, fixture_repo)
    assert a.scenario_source == b.scenario_source == "generated" and not entries(settings) and eval_set(ev)["cache"] is None


def test_settings_read_env(monkeypatch):
    from config import Settings

    monkeypatch.setenv("DARWIN_EVAL_CACHE", "false")
    monkeypatch.setenv("DARWIN_EVAL_CACHE_BYPASS", "true")
    s = Settings()
    assert s.eval_cache_enabled is False and s.eval_cache_bypass is True
    monkeypatch.setenv("DARWIN_EVAL_CACHE", "true")
    monkeypatch.delenv("DARWIN_EVAL_CACHE_BYPASS")
    s = Settings()
    assert s.eval_cache_enabled is True and s.eval_cache_bypass is False


def test_prompt_version_fingerprints_the_real_generator():
    v = eval_cache.prompt_version("aditya")
    assert v.startswith("aditya-") and v != "aditya-unknown"
    assert eval_cache.prompt_version("mock") == "mock-1"


async def test_cached_suite_streams_in_over_the_replay_window(cache_on, fixture_repo):
    from datetime import datetime

    await run(cache_on, fixture_repo)
    cache_on.eval_cache_replay_s = 1.6
    state, ev = await run(cache_on, fixture_repo)
    assert state.scenario_source == "cached"
    t = lambda e: datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00"))
    gen = [e for e in ev if e["type"] == "scenario_generated"]
    progress = [e for e in ev if e["type"] == "repair_progress" and e["data"]["phase"] == "generation"]
    loading, done = progress[0], progress[-1]
    assert loading["data"]["message"] == "Loading crash-test suite" and done["data"]["state"] == "done"
    assert t(loading) < t(gen[0]) < t(gen[-1]) <= t(done)  # edge cases arrive while it is still "loading"
    assert (t(gen[-1]) - t(loading)).total_seconds() >= 1.2
    assert (t(gen[-1]) - t(gen[0])).total_seconds() >= 0.8  # spread out, not all at once
