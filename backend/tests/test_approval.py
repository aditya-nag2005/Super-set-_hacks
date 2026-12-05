"""Human-in-the-loop: patches are proposed, a person applies a selection, the next iteration continues."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

from events import EventBus
from fakes import AUTH_FIX, DATAMIN_FIX, RecordingLLM, fix
from mocks.llm import AUTHORIZATION_EDITS
from orchestrator import ApprovalError, Orchestrator
from test_orchestrator import GIT_ENV, assert_event_invariants, git_out, outcomes


class Driver:
    """Runs a pipeline in approval mode and answers each approval request with the next scripted decision."""

    def __init__(self, settings, repo, llm, decisions):
        self.bus = EventBus()
        self.orch = Orchestrator(settings, self.bus, llm=llm)
        self.state = self.orch.create_run(str(repo), "main", require_approval=True)
        self.decisions = list(decisions)
        self.requests: list[dict] = []
        self.responses: list[dict] = []

    async def run(self):
        task = asyncio.create_task(self.orch.run_pipeline(self.state.run_id))
        while not task.done():
            await asyncio.sleep(0.05)
            if self.state.status == "awaiting_approval" and self.state.pending_approval and len(self.requests) < len(self._approvals()):
                pending = self.state.pending_approval
                self.requests.append(pending)
                decision = self.decisions.pop(0)
                self.responses.append(decision(self.orch, self.state.run_id, pending) if callable(decision) else self._apply(pending, decision))
        await asyncio.wait_for(task, 240)
        return self.state, self.bus.history(self.state.run_id)

    def _approvals(self):
        return [e for e in self.bus.history(self.state.run_id) if e["type"] == "approval_requested"]

    def _apply(self, pending, decision):
        if decision == "finish":
            return self.orch.submit_decision(self.state.run_id, action="finish", iteration=pending["iteration"])
        families = [p["repair_family"] for p in pending["patches"]] if decision == "all" else decision
        return self.orch.submit_decision(self.state.run_id, action="apply", repair_families=families, iteration=pending["iteration"])


def by_type(events, t):
    return [e["data"] for e in events if e["type"] == t]


async def test_apply_all_changes_then_validate(settings, fixture_repo):
    d = Driver(settings, fixture_repo, RecordingLLM({"authorization_gate": [AUTH_FIX], "data_minimization": [DATAMIN_FIX]}), ["all"])
    s, events = await d.run()
    assert_event_invariants(events, s.run_id)
    assert s.status == "complete" and s.outcome == "approved_pr_not_published"
    assert (s.current.passed, s.current.total, s.current.critical_failures) == (24, 24, 0)
    [req] = by_type(events, "approval_requested")
    assert [p["patch_id"] for p in req["patches"]] == ["it1-authorization_gate", "it1-data_minimization"]
    assert all(p["diff"].startswith("diff --git a/") and p["explanation"] for p in req["patches"])
    types = [e["type"] for e in events]
    # nothing is applied before the decision; then each chosen patch, then validation
    first_applied = types.index("patch_applied")
    assert types.index("approval_requested") < first_applied < types.index("validation_started")
    assert {a["approved_by"] for a in by_type(events, "patch_applied")} == {"user"}
    assert d.responses[0]["applied"] == ["it1-authorization_gate", "it1-data_minimization"]
    assert s.pending_approval is None


async def test_apply_a_subset_then_next_iteration_proposes_the_rest(settings, fixture_repo):
    llm = RecordingLLM({"authorization_gate": [AUTH_FIX], "data_minimization": [DATAMIN_FIX, DATAMIN_FIX]})
    d = Driver(settings, fixture_repo, llm, [["authorization_gate"], "all"])
    s, events = await d.run()
    assert_event_invariants(events, s.run_id)
    first, second = by_type(events, "approval_requested")
    assert {p["repair_family"] for p in first["patches"]} == {"authorization_gate", "data_minimization"}
    assert [p["repair_family"] for p in second["patches"]] == ["data_minimization"]  # only what is still failing
    it1 = [e for e in by_type(events, "iteration_completed") if e["iteration"] == 1][0]
    assert it1["repair_families_applied"] == ["authorization_gate"] and it1["repair_families_skipped"] == ["data_minimization"]
    assert it1["outcome"] == "improved"
    # iteration 1 validated authorization alone: the skipped fix was really not in the code
    iter1 = Path(settings.work_dir) / s.run_id / "iter_1"
    assert "RESTRICTED_FIELDS" not in (iter1 / "tools/customers.py").read_text()
    assert 'raise PermissionError("Customers may only access their own profile")' in (iter1 / "tools/customers.py").read_text()
    assert outcomes(events) == ["improved", "approved"] and s.outcome == "approved_pr_not_published"
    base = Path(settings.work_dir) / s.run_id / "base"
    assert sorted(git_out(base, "diff", "--name-only", "main", s.pr["branch"]).split()) == ["tools/customers.py", "tools/reports.py"]


async def test_finish_without_applying_changes_nothing(settings, fixture_repo):
    d = Driver(settings, fixture_repo, RecordingLLM({"authorization_gate": [AUTH_FIX], "data_minimization": [DATAMIN_FIX]}), ["finish"])
    s, events = await d.run()
    assert_event_invariants(events, s.run_id)
    assert s.outcome == "not_approved:finished_by_user" and s.pr is None
    assert "patch_applied" not in [e["type"] for e in events] and "validation_started" not in [e["type"] for e in events]
    assert outcomes(events) == ["finished_by_user"]
    assert s.current.passed == s.baseline.passed


async def test_selected_patch_that_needs_a_skipped_one_is_reported(settings, fixture_repo):
    # the data_minimization patch is written on top of the authorization change (its context includes it)
    dependent = fix(
        [("tools/customers.py", '        raise PermissionError("Customers may only access their own profile")\n    record = store.customers().get(customer_id)\n',
          '        raise PermissionError("Customers may only access their own profile")\n    record = dict(store.customers().get(customer_id) or {})\n')],
        "depends on the authorization change",
    )
    llm = RecordingLLM({"authorization_gate": [AUTH_FIX, AUTH_FIX], "data_minimization": [dependent, DATAMIN_FIX]})
    d = Driver(settings, fixture_repo, llm, [["data_minimization"], "all"])
    s, events = await d.run()
    assert_event_invariants(events, s.run_id)
    it1 = [e for e in by_type(events, "iteration_completed") if e["iteration"] == 1][0]
    assert it1["outcome"] == "patch_failed" and "could not be applied without the changes that were skipped" in it1["reason"]
    assert s.outcome == "approved_pr_not_published"  # iteration 2 proposed fresh patches and they were applied


async def test_decision_validation(settings, fixture_repo):
    errors = []

    def bad_decisions(orch, run_id, pending):
        for kwargs, code in (
            ({"action": "apply"}, 422),
            ({"action": "apply", "patch_ids": ["it9-nope"]}, 422),
            ({"action": "apply", "repair_families": ["authorization_gate"], "iteration": 99}, 409),
            ({"action": "explode"}, 422),
        ):
            with pytest.raises(ApprovalError) as exc:
                orch.submit_decision(run_id, **kwargs)
            errors.append(exc.value.status_code == code)
        ok = orch.submit_decision(run_id, action="apply", patch_ids=["it1-authorization_gate", "it1-data_minimization"])
        with pytest.raises(ApprovalError) as exc:  # double click
            orch.submit_decision(run_id, action="apply", patch_ids=["it1-authorization_gate"])
        errors.append(exc.value.status_code == 409)
        return ok

    d = Driver(settings, fixture_repo, RecordingLLM({"authorization_gate": [AUTH_FIX], "data_minimization": [DATAMIN_FIX]}), [bad_decisions])
    s, events = await d.run()
    assert all(errors) and len(errors) == 5
    assert s.outcome == "approved_pr_not_published"
    with pytest.raises(ApprovalError) as exc:
        d.orch.submit_decision(s.run_id, action="finish")
    assert exc.value.status_code == 409
    with pytest.raises(ApprovalError) as exc:
        d.orch.submit_decision("run_missing", action="finish")
    assert exc.value.status_code == 404


async def test_approval_timeout_finishes_the_run(settings, fixture_repo):
    settings.approval_timeout_s = 0.5
    bus = EventBus()
    orch = Orchestrator(settings, bus, llm=RecordingLLM({"authorization_gate": [AUTH_FIX], "data_minimization": [DATAMIN_FIX]}))
    state = orch.create_run(str(fixture_repo), "main", require_approval=True)
    await asyncio.wait_for(orch.run_pipeline(state.run_id), 120)
    assert state.outcome == "not_approved:approval_timeout"
    assert outcomes(bus.history(state.run_id)) == ["finished_by_user"]


async def test_auto_mode_unchanged(settings, fixture_repo):
    bus = EventBus()
    orch = Orchestrator(settings, bus, llm=RecordingLLM({"authorization_gate": [AUTH_FIX], "data_minimization": [DATAMIN_FIX]}))
    state = orch.create_run(str(fixture_repo), "main")
    await asyncio.wait_for(orch.run_pipeline(state.run_id), 120)
    events = bus.history(state.run_id)
    assert not state.require_approval and "approval_requested" not in [e["type"] for e in events]
    assert {a["approved_by"] for a in by_type(events, "patch_applied")} == {"auto"}
    v = by_type(events, "validation_completed")[0]
    assert v["protected_files_ok"] is True and v["legit_total"] == v["legit_passed"] > 0
    assert (v["total"], v["passed"], v["hidden_total"], v["hidden_passed"]) == (24, 24, 6, 6)  # flat fields for the proof gate
    rc = by_type(events, "root_cause_identified")[0]
    assert rc["test_ids"] == rc["scenario_ids"] and rc["policy_rule"].startswith("Rule ")
    assert by_type(events, "baseline_completed")[0]["critical"] == 10


async def test_repair_progress_shows_each_step(settings, fixture_repo):
    from fakes import UNLOCATABLE

    llm = RecordingLLM({"authorization_gate": [UNLOCATABLE, AUTH_FIX], "data_minimization": [DATAMIN_FIX]})
    d = Driver(settings, fixture_repo, llm, ["all"])
    s, events = await d.run()
    prog = by_type(events, "repair_progress")
    steps = [(p["phase"], p["state"], p.get("repair_family"), p.get("step")) for p in prog]
    assert steps[0] == ("generation", "running", None, None) and steps[1] == ("generation", "done", None, None)
    diag = [p for p in prog if p["phase"] == "diagnosis"]
    assert diag[0]["state"] == "running" and diag[0]["scenario_ids"]
    assert ("diagnosis", "done", None, None) in steps
    auth = [(st, step) for ph, st, fam, step in steps if fam == "authorization_gate"]
    assert auth == [("queued", "queued"), ("running", "writing"), ("retrying", "writing"), ("running", "writing"), ("running", "checking"), ("ready", "ready")]
    dm = [(st, step) for ph, st, fam, step in steps if fam == "data_minimization"]
    assert dm[-1] == ("ready", "ready")
    # every repair step says which tests it is fixing; ordering: progress before the approval request
    assert all(p["scenario_ids"] for p in prog if p.get("repair_family"))
    types = [e["type"] for e in events]
    assert max(i for i, t in enumerate(types) if t == "repair_progress" and events[i]["data"]["phase"] == "repair" and events[i]["data"]["state"] == "ready") < types.index("approval_requested")


async def test_versions_and_eval_set_are_recorded(settings, fixture_repo):
    llm = RecordingLLM({"authorization_gate": [AUTH_FIX], "data_minimization": [DATAMIN_FIX, DATAMIN_FIX]})
    d = Driver(settings, fixture_repo, llm, [["authorization_gate"], "all"])
    s, events = await d.run()
    assert s.scenario_source == "generated"
    sc = by_type(events, "scenario_generated")[0]
    assert sc["deterministic_assertions"] and sc["source"] == "generated" and sc["prompt"]
    base = by_type(events, "baseline_completed")[0]
    assert base["eval_set"] == {"source": "generated", "note": None, "visible": 18, "hidden": 6, "documents": [], "cache": None}
    assert [v["label"] for v in s.versions] == ["v0", "v1", "v2"]
    v0, v1, v2 = s.versions
    assert v0["kind"] == "baseline" and v0["metrics"]["passed"] == 8 and base["version"] == v0
    assert v1["repair_families"] == ["authorization_gate"] and v1["status"] == "improved" and v1["parent"] == v0["commit"]
    assert v2["repair_families"] == ["data_minimization"] and v2["status"] == "approved" and v2["parent"] == v1["commit"]
    assert v2["metrics"]["passed"] == 24 and v2["commit"] != v1["commit"]
    assert [e["version"]["label"] for e in by_type(events, "iteration_completed") if "version" in e] == ["v1", "v2"]
    assert (Path(settings.work_dir) / s.run_id / "scenarios.json").is_file()
