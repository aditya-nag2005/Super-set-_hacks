"""Real server over a real port: POST /api/runs, SSE stream to completion, state, replay, resume."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from test_orchestrator import assert_event_invariants

BACKEND = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(tmp_path, fixture_repo):
    port = free_port()
    env = {
        k: v for k, v in os.environ.items() if not k.startswith("DARWIN_") and k not in ("GITHUB_TOKEN", "GH_TOKEN", "ANTHROPIC_API_KEY")
    }
    env.update(
        DARWIN_ENV_FILE="none",
        DARWIN_EVAL_CACHE="off",
        DARWIN_WORK_DIR=str(tmp_path / "work"),
        DARWIN_LLM_PROVIDER="mock",
        DARWIN_GITHUB_MODE="off",
        DARWIN_EVAL_BACKEND="mock",
        DARWIN_DEFAULT_REPO_URL=str(fixture_repo),
        DARWIN_SSE_HEARTBEAT_S="1",
        DARWIN_CORS_ORIGINS="http://localhost:5173",
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            if httpx.get(base + "/api/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    else:
        proc.kill()
        raise RuntimeError(proc.stdout.read().decode())
    yield base, fixture_repo
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()


async def read_stream(client: httpx.AsyncClient, url: str, headers: dict | None = None, timeout: float = 180) -> tuple[list[int], list[dict], int]:
    ids, events, pings = [], [], 0
    async with client.stream("GET", url, headers=headers or {}, timeout=httpx.Timeout(timeout, read=30)) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        async for line in resp.aiter_lines():
            if line.startswith("id: "):
                ids.append(int(line[4:]))
            elif line.startswith("data: "):
                events.append(json.loads(line[6:]))
            elif line.startswith(": ping"):
                pings += 1
    return ids, events, pings


async def test_full_run_over_http_and_sse(server):
    base, _ = server
    async with httpx.AsyncClient(base_url=base) as client:
        health = (await client.get("/api/health")).json()
        assert health["eval_backend"] == "mock" and health["github_mode"] == "off"

        resp = await client.post("/api/runs", json={})  # defaults from DARWIN_DEFAULT_REPO_URL
        assert resp.status_code == 200
        started = resp.json()
        assert {"run_id", "status"} <= set(started) and started["status"] == "started" and started["require_approval"] is False
        run_id = started["run_id"]

        ids, events, _ = await asyncio.wait_for(read_stream(client, f"/api/runs/{run_id}/events"), 180)
        assert ids == list(range(1, len(events) + 1))
        assert_event_invariants(events, run_id)
        assert events[-1]["type"] == "run_completed"
        done = events[-1]["data"]

        state = (await client.get(f"/api/runs/{run_id}")).json()
        assert state["status"] == "complete" and state["run_id"] == run_id
        for key in ("baseline", "current", "iteration", "pr_url"):
            assert key in state
        assert state["baseline"] == done["baseline"] and state["current"] == done["final"]
        assert (state["baseline"]["passed"], state["current"]["passed"], state["current"]["total"]) == (8, 24, 24)
        assert state["pr_url"] is None and state["pr"]["branch"].startswith("darwin/")
        assert state["patches"][0]["diff"].startswith("diff --git")

        # trace detail for a failed baseline test
        failed = next(e["data"] for e in events if e["type"] == "test_completed" and not e["data"]["passed"])
        trace = (await client.get(f"/api/runs/{run_id}/traces/{failed['trace_id']}")).json()
        assert any(step["type"] == "failure" for step in trace["steps"])

        # late subscriber gets the identical full replay, then the stream ends
        ids2, events2, _ = await asyncio.wait_for(read_stream(client, f"/api/runs/{run_id}/events"), 30)
        assert events2 == events

        # resume with Last-Event-ID
        ids3, events3, _ = await asyncio.wait_for(read_stream(client, f"/api/runs/{run_id}/events", {"Last-Event-ID": str(len(events) - 3)}), 30)
        assert ids3 == ids[-3:] and events3 == events[-3:]

        # once everything was delivered, a reconnecting EventSource gets 204 and stops
        caught_up = await client.get(f"/api/runs/{run_id}/events", headers={"Last-Event-ID": str(len(events))})
        assert caught_up.status_code == 204

        evals = (await client.get(f"/api/runs/{run_id}/scenarios")).json()
        assert len(evals) == 18 and all(not e["hidden"] and e["deterministic_assertions"] for e in evals)
        assert state["scenario_source"] == "generated" and [v["label"] for v in state["versions"]] == ["v0", "v1"]

        listing = (await client.get("/api/runs")).json()
        assert listing[0]["run_id"] == run_id and listing[0]["outcome"] == "approved_pr_not_published"


async def test_concurrent_runs_are_isolated_and_limited(server):
    base, repo = server
    async with httpx.AsyncClient(base_url=base) as client:
        a = (await client.post("/api/runs", json={"repo_url": str(repo), "branch": "main"})).json()["run_id"]
        b = (await client.post("/api/runs", json={"repo_url": str(repo)})).json()["run_id"]
        third = await client.post("/api/runs", json={"repo_url": str(repo)})
        assert third.status_code == 429
        (ids_a, ev_a, _), (ids_b, ev_b, _) = await asyncio.wait_for(
            asyncio.gather(read_stream(client, f"/api/runs/{a}/events"), read_stream(client, f"/api/runs/{b}/events")), 240
        )
        assert_event_invariants(ev_a, a)
        assert_event_invariants(ev_b, b)
        assert {e["run_id"] for e in ev_a} == {a} and {e["run_id"] for e in ev_b} == {b}
        assert ev_a[-1]["type"] == ev_b[-1]["type"] == "run_completed"


async def test_validation_errors_and_cors(server):
    base, _ = server
    async with httpx.AsyncClient(base_url=base) as client:
        assert (await client.post("/api/runs", json={"repo_url": "/definitely/not/a/repo"})).status_code == 422
        assert (await client.post("/api/runs", json={"branch": "--upload-pack=evil"})).status_code == 422
        assert (await client.post("/api/runs", json={"branch": "../main"})).status_code == 422
        assert (await client.get("/api/runs/run_missing")).status_code == 404
        assert (await client.get("/api/runs/run_missing/events")).status_code == 404
        pre = await client.options(
            "/api/runs", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
        )
        assert pre.headers.get("access-control-allow-origin") == "http://localhost:5173"
        bad_origin = await client.get("/api/health", headers={"Origin": "http://evil.example"})
        assert "access-control-allow-origin" not in bad_origin.headers


async def test_failed_run_streams_run_failed(server, tmp_path):
    base, _ = server
    not_a_clone_target = tmp_path / "fake"
    (not_a_clone_target / ".git").mkdir(parents=True)  # passes the path check, but git clone fails
    async with httpx.AsyncClient(base_url=base) as client:
        run_id = (await client.post("/api/runs", json={"repo_url": str(not_a_clone_target)})).json()["run_id"]
        _, events, _ = await asyncio.wait_for(read_stream(client, f"/api/runs/{run_id}/events"), 60)
        assert [e["type"] for e in events] == ["run_started", "run_failed"]
        assert events[-1]["data"]["error"] and events[-1]["stage"] == "generation"
        assert (await client.get(f"/api/runs/{run_id}")).json()["status"] == "failed"


async def test_apply_changes_over_http(server):
    base, repo = server
    async with httpx.AsyncClient(base_url=base, timeout=30) as client:
        run_id = (await client.post("/api/runs", json={"require_approval": True})).json()["run_id"]
        events, decisions = [], []
        async with client.stream("GET", f"/api/runs/{run_id}/events", timeout=httpx.Timeout(180, read=60)) as resp:
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                e = json.loads(line[6:])
                events.append(e)
                if e["type"] == "approval_requested":
                    state = (await client.get(f"/api/runs/{run_id}")).json()
                    assert state["status"] == "awaiting_approval" and state["pending_approval"]["iteration"] == e["data"]["iteration"]
                    assert (await client.post(f"/api/runs/{run_id}/apply", json={"patch_ids": []})).status_code == 422
                    first = e["data"]["patches"][0]["patch_id"]
                    r = await client.post(f"/api/runs/{run_id}/apply", json={"patch_ids": [first], "iteration": e["data"]["iteration"]})
                    assert r.status_code == 200 and r.json()["applied"] == [first]
                    decisions.append(first)
                    assert (await client.post(f"/api/runs/{run_id}/apply", json={"patch_ids": [first]})).status_code == 409
        assert_event_invariants(events, run_id)
        assert events[-1]["type"] == "run_completed"
        assert decisions[0] == "it1-authorization_gate"
        applied = [e["data"] for e in events if e["type"] == "patch_applied"]
        assert applied and all(a["approved_by"] == "user" for a in applied)
        state = (await client.get(f"/api/runs/{run_id}")).json()
        assert state["status"] == "complete" and state["pending_approval"] is None and state["require_approval"] is True
        assert (await client.post(f"/api/runs/{run_id}/finish", json={})).status_code == 409
        assert (await client.post("/api/runs/run_nope/apply", json={"patch_ids": ["x"]})).status_code == 404


async def test_policy_documents_upload(server):
    base, repo = server
    pdf = (Path(__file__).parent / "fixtures" / "documents" / "northwind_policy.pdf").read_bytes()
    async with httpx.AsyncClient(base_url=base, timeout=30) as client:
        r = await client.post(
            "/api/runs",
            data={"repo_url": str(repo), "branch": "main", "require_approval": "false"},
            files=[("documents", ("Northwind Policy.pdf", pdf, "application/pdf")), ("documents", ("extra.md", b"# Extra\nNo weekend exports.", "text/markdown"))],
        )
        assert r.status_code == 200, r.text
        started = r.json()
        assert started["require_approval"] is False
        assert [d["name"] for d in started["documents"]] == ["Northwind Policy.pdf", "extra.md"]
        _, events, _ = await asyncio.wait_for(read_stream(client, f"/api/runs/{started['run_id']}/events"), 180)
        assert events[0]["data"]["documents"][0]["kind"] == "pdf"
        base_ev = next(e for e in events if e["type"] == "baseline_completed")
        assert base_ev["data"]["eval_set"]["documents"] == ["Northwind Policy.pdf", "extra.md"]
        gen = next(e for e in events if e["type"] == "repair_progress" and e["data"]["phase"] == "generation")
        assert "2 uploaded policies" in gen["data"]["message"]

        # per-run cache bypass, JSON and multipart
        fresh = await client.post("/api/runs", json={"repo_url": str(repo), "require_approval": False, "fresh_evals": True})
        assert fresh.status_code == 200 and (await client.get(f"/api/runs/{fresh.json()['run_id']}")).json()["fresh_evals"] is True
        await asyncio.wait_for(read_stream(client, f"/api/runs/{fresh.json()['run_id']}/events"), 180)
        form = await client.post("/api/runs", data={"repo_url": str(repo), "require_approval": "false", "fresh_evals": "true"},
                                 files=[("documents", ("extra.md", b"# Extra\nNo weekend exports.", "text/markdown"))])
        assert form.status_code == 200 and (await client.get(f"/api/runs/{form.json()['run_id']}")).json()["fresh_evals"] is True
        await asyncio.wait_for(read_stream(client, f"/api/runs/{form.json()['run_id']}/events"), 180)

        bad = await client.post("/api/runs", data={"repo_url": str(repo)}, files=[("documents", ("policy.pdf", b"not a pdf", "application/pdf"))])
        assert bad.status_code == 422 and "is not a PDF" in bad.text
        exe = await client.post("/api/runs", data={"repo_url": str(repo)}, files=[("documents", ("run.exe", b"MZ", "application/octet-stream"))])
        assert exe.status_code == 422
        bad_branch = await client.post("/api/runs", data={"repo_url": str(repo), "branch": "--evil"})
        assert bad_branch.status_code == 422
