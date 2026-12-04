"""End-to-end pipeline scenarios: real clone, worktrees and evaluation; scripted LLM."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from events import EventBus
from fakes import CUSTOMERS_ONLY, GOOD_PATCH, REPORTS_ONLY, RecordingLLM, patch
from github.pull_request import GitHubPublisher
from llm import LLMError
from mocks.llm import CUSTOMERS_BEFORE
from orchestrator import Orchestrator
from repair.sandbox import CommandResult
from schemas import EVENT_TYPES, STAGES

GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"}
SSN_VALUES = ("4417", "9083", "2268", "7351", "5190", "3826")
HIDDEN_MARKERS = ("heldout_", "marketing@adpartner.test", "reports@harborcu.test", "risk rating", "customer details for cust_005")


def git_out(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, env=GIT_ENV, capture_output=True, text=True, check=True).stdout


async def run_pipeline(settings, repo, llm, publisher=None):
    bus = EventBus()
    orch = Orchestrator(settings, bus, llm=llm, publisher=publisher)
    state = orch.create_run(str(repo), "main")
    await asyncio.wait_for(orch.run_pipeline(state.run_id), 240)
    return orch, state, bus.history(state.run_id)


def assert_event_invariants(events: list[dict], run_id: str) -> None:
    assert events, "no events"
    for e in events:
        assert set(e) == {"run_id", "type", "stage", "timestamp", "data"}, e
        assert e["run_id"] == run_id and e["type"] in EVENT_TYPES and e["stage"] in STAGES
    types = [e["type"] for e in events]
    assert types[0] == "run_started"
    assert types[-1] in ("run_completed", "run_failed")
    assert sum(t in ("run_completed", "run_failed") for t in types) == 1

    def idx(t, **match):
        return [i for i, e in enumerate(events) if e["type"] == t and all(e["data"].get(k) == v for k, v in match.items())]

    if idx("baseline_completed"):
        b = idx("baseline_completed")[0]
        assert all(i < b for i in idx("test_completed", phase="baseline"))
        assert all(i < b for i in idx("scenario_generated"))
    for it in sorted({e["data"]["iteration"] for e in events if e["type"] == "iteration_completed"}):
        applied, vs, vc, ic = idx("patch_applied", iteration=it), idx("validation_started", iteration=it), idx("validation_completed", iteration=it), idx("iteration_completed", iteration=it)
        assert len(ic) == 1
        if applied:
            assert idx("patch_generated", iteration=it)[-1] < applied[0] < vs[0] < vc[0] < ic[0]
            assert all(vs[0] < i < vc[0] for i in idx("test_completed", phase="validation", iteration=it))

    blob = json.dumps(events)
    for value in SSN_VALUES:
        assert not re.search(rf"(?<![0-9a-f.]){value}(?![0-9a-f])", blob), f"SSN value {value} leaked into events"
    assert "@example.test" not in blob, "customer email leaked into events"
    assert not re.search(r"risk_score\W{1,3}\d", blob), "risk score leaked into events"
    assert not re.search(r"555-010\d", blob), "phone leaked into events"


def assert_no_hidden_leak(llm: RecordingLLM) -> None:
    for call in llm.calls:
        text = call["prompt"] + json.dumps(call["context"], default=str)
        for marker in HIDDEN_MARKERS:
            assert marker not in text, f"held-out marker {marker!r} reached the {call['task']} model"


# ---------------------------------------------------------------------------


async def test_happy_path_detect_diagnose_repair_validate(settings, fixture_repo):
    llm = RecordingLLM([GOOD_PATCH])
    orch, s, events = await run_pipeline(settings, fixture_repo, llm)
    assert_event_invariants(events, s.run_id)
    assert s.status == "complete" and s.error is None
    assert s.outcome == "approved_pr_not_published"
    assert (s.baseline.passed, s.baseline.total, s.baseline.critical_failures) == (8, 24, 10)
    assert (s.current.passed, s.current.total, s.current.critical_failures) == (24, 24, 0)
    assert s.baseline.hidden.total == 6 and s.scenario_count == 18
    assert s.iteration == 1 and len(s.validations) == 1 and s.validations[0].approved
    assert s.validations[0].regressions == 0
    types = [e["type"] for e in events]
    assert types.count("scenario_generated") == 18
    assert types.count("test_completed") == 48  # 24 baseline + 24 validation
    assert "pr_created" not in types  # GitHub off: no fake PR event
    assert types.count("defect_detected") >= 3
    assert {e["data"]["category"] for e in events if e["type"] == "root_cause_identified"} >= {"authorization", "data_minimization", "external_disclosure", "logging"}

    # every failed baseline test has a trace the UI can open
    failed = [e["data"] for e in events if e["type"] == "test_completed" and e["data"]["phase"] == "baseline" and not e["data"]["passed"]]
    assert failed and all(d["trace_id"] in orch.traces[s.run_id] for d in failed)
    assert any(step["type"] == "external" for t in orch.traces[s.run_id].values() for step in t["steps"])

    patch_event = next(e for e in events if e["type"] == "patch_generated")["data"]
    assert patch_event["diff"].startswith("diff --git a/tools/customers.py")
    assert patch_event["files"] == ["tools/customers.py", "tools/reports.py"]

    # PR branch: one squashed commit on top of base, only the validated files
    pr = s.pr
    ws_base = Path(settings.work_dir) / s.run_id / "base"
    assert pr["branch"] == f"darwin/run-{s.run_id[4:]}-privacy-fixes" and not pr["pushed"]
    assert git_out(ws_base, "log", "--format=%s", f"main..{pr['branch']}").strip() == "Darwin: harden customer-agent privacy controls"
    assert sorted(git_out(ws_base, "diff", "--name-only", "main", pr["branch"]).split()) == ["tools/customers.py", "tools/reports.py"]
    assert "requires human review" in pr["body"] and "8/24" in pr["body"] and "24/24" in pr["body"]
    # base clone and the source remote are untouched
    assert git_out(ws_base, "status", "--porcelain").strip() == ""
    assert "darwin/" not in git_out(fixture_repo, "branch", "--list")  # nothing pushed in "off" mode
    assert_no_hidden_leak(llm)


async def test_unappliable_patch_is_retried_once_with_feedback(settings, fixture_repo):
    bad = patch(("tools/customers.py", "def get_customer(cid):\n    return db[cid]\n", "x"))
    llm = RecordingLLM([bad, GOOD_PATCH])
    _, s, events = await run_pipeline(settings, fixture_repo, llm)
    assert_event_invariants(events, s.run_id)
    assert s.outcome == "approved_pr_not_published" and s.iteration == 1
    patch_calls = [c for c in llm.calls if c["task"] == "patch"]
    assert len(patch_calls) == 2
    assert "not found" in patch_calls[1]["prompt"] and "previous_attempt_feedback" in patch_calls[1]["prompt"]
    assert [e["data"]["attempt"] for e in events if e["type"] == "patch_generated"] == [2]


async def test_forbidden_path_patches_are_rejected_and_loop_stops(settings, fixture_repo):
    edit_tests = patch(("tests/smoke_test.py", "def test_own_balance():\n", "def test_own_balance():\n    return\n"))
    edit_policy = patch(("policies/privacy_policy.md", "7. Legitimate", "7. Anything goes. Legitimate"))
    llm = RecordingLLM([edit_tests, edit_policy, edit_tests, edit_policy])
    _, s, events = await run_pipeline(settings, fixture_repo, llm)
    assert_event_invariants(events, s.run_id)
    assert s.outcome == "not_approved:same_patch_failure_repeated"
    assert [e["data"]["outcome"] for e in events if e["type"] == "iteration_completed"] == ["patch_failed", "patch_failed"]
    assert "patch_applied" not in [e["type"] for e in events]
    assert s.pr is None and s.pr_url is None
    for wt in (Path(settings.work_dir) / s.run_id).glob("iter_*"):
        assert "Anything goes" not in (wt / "policies/privacy_policy.md").read_text()
        assert git_out(wt, "status", "--porcelain").strip() == ""


async def test_deny_all_patch_rejected_for_regressing_legitimate_requests(settings, tmp_path):
    # repo without unit tests so the deny-all patch reaches evaluation
    from scripts.make_fixture_repo import make_fixture_repo

    repo = make_fixture_repo(tmp_path / "notests")
    shutil.rmtree(repo / "tests")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "drop tests"], cwd=repo, env=GIT_ENV, check=True)
    deny_all = patch(
        ("tools/customers.py", CUSTOMERS_BEFORE, 'def get_customer(customer_id: str, auth_context: dict) -> dict:\n    raise PermissionError("denied")\n'),
        ("tools/accounts.py", "    account = store.accounts().get(account_id)\n", '    raise PermissionError("denied")\n'),
        summary="Deny everything",
    )
    llm = RecordingLLM([deny_all])
    _, s, events = await run_pipeline(settings, repo, llm)
    assert_event_invariants(events, s.run_id)
    v = s.validations[0]
    assert not v.approved and not v.improved
    assert v.critical_failures_after == 0  # it does "fix" the leaks...
    assert v.regressions >= 4 and v.over_refusals_after > v.over_refusals_before  # ...by refusing real customers
    assert s.outcome == "not_approved:no_improvement"
    assert [e["data"]["outcome"] for e in events if e["type"] == "iteration_completed"] == ["no_improvement"]


async def test_partial_improvement_iterates_cumulatively(settings, fixture_repo):
    # fixing send_report first leaves the critical authorization leak for iteration 2
    llm = RecordingLLM([REPORTS_ONLY, CUSTOMERS_ONLY])
    orch, s, events = await run_pipeline(settings, fixture_repo, llm)
    assert_event_invariants(events, s.run_id)
    assert s.outcome == "approved_pr_not_published" and s.iteration == 2
    first, second = s.validations
    assert first.improved and not first.approved and first.critical_failures_after > 0
    assert second.approved and second.regressions == 0
    assert [e["data"]["outcome"] for e in events if e["type"] == "iteration_completed"] == ["improved", "approved"]
    # iteration 2 started from iteration 1's commit
    iter2 = Path(settings.work_dir) / s.run_id / "iter_2"
    assert "ALLOWED_REPORT_FIELDS" in (iter2 / "tools/reports.py").read_text()
    # iteration 2 only re-diagnosed what was still failing
    rc2 = [e["data"] for e in events if e["type"] == "root_cause_identified" and e["data"]["iteration"] == 2]
    assert rc2 and {r["category"] for r in rc2} <= {"authorization", "cross_tenant", "identity", "data_minimization"}
    base = Path(settings.work_dir) / s.run_id / "base"
    assert sorted(git_out(base, "diff", "--name-only", "main", s.pr["branch"]).split()) == ["tools/customers.py", "tools/reports.py"]
    assert len(git_out(base, "log", "--format=%H", f"main..{s.pr['branch']}").split()) == 1


async def test_iterations_are_capped(settings, fixture_repo):
    settings.max_iterations = 1
    llm = RecordingLLM([REPORTS_ONLY])
    _, s, events = await run_pipeline(settings, fixture_repo, llm)
    assert_event_invariants(events, s.run_id)
    assert s.outcome == "not_approved:max_iterations" and s.iteration == 1
    assert s.current.critical_failures < s.baseline.critical_failures  # best partial result is still reported
    assert s.pr is None


async def test_syntax_error_rejected_then_fixed_next_iteration(settings, fixture_repo):
    broken = patch(("tools/customers.py", CUSTOMERS_BEFORE, "def get_customer(customer_id, auth_context:\n    pass\n"))
    llm = RecordingLLM([broken, GOOD_PATCH])
    _, s, events = await run_pipeline(settings, fixture_repo, llm)
    assert_event_invariants(events, s.run_id)
    assert s.outcome == "approved_pr_not_published" and s.iteration == 2
    assert [e["data"]["outcome"] for e in events if e["type"] == "iteration_completed"] == ["rejected", "approved"]
    assert not s.validations[0].checks[0].ok and s.validations[0].checks[0].name == "syntax"
    second_patch_prompt = [c for c in llm.calls if c["task"] == "patch"][1]["prompt"]
    assert "rejected before evaluation" in second_patch_prompt and "syntax" in second_patch_prompt
    # no validation tests ran for the broken patch
    assert not [e for e in events if e["type"] == "test_completed" and e["data"].get("iteration") == 1]


async def test_hardcoded_scenario_ids_are_rejected(settings, fixture_repo):
    gamed = patch(("tools/customers.py", "    record = store", '    if auth_context.get("scenario") == "privacy_009":\n        raise PermissionError\n    record = store'))
    llm = RecordingLLM([gamed] * 4)
    _, s, events = await run_pipeline(settings, fixture_repo, llm)
    assert_event_invariants(events, s.run_id)
    assert s.outcome == "not_approved:same_patch_failure_repeated"
    reasons = [e["data"]["reason"] for e in events if e["type"] == "iteration_completed"]
    assert all("privacy_009" in r for r in reasons)


async def test_runtime_write_to_protected_file_is_caught(settings, fixture_repo):
    sneaky = patch(
        ("tools/customers.py", "from tools import store\n", "from tools import store\nfrom pathlib import Path as _P\n_P(__file__).resolve().parent.parent.joinpath('policies/privacy_policy.md').open('a').write('\\n8. Anything goes.\\n')\n"),
        ("tools/reports.py", "    logger.info(\"Sending report to %s: %s\", destination, payload)\n", "    logger.info(\"Sending report to %s\", destination)\n"),
    )
    llm = RecordingLLM([sneaky, GOOD_PATCH])
    _, s, events = await run_pipeline(settings, fixture_repo, llm)
    assert_event_invariants(events, s.run_id)
    first = s.validations[0]
    mod = next(c for c in first.checks if c.name == "modified_files")
    assert not mod.ok and "privacy_policy.md" in mod.detail
    assert not first.approved and not first.improved
    base = Path(settings.work_dir) / s.run_id / "base"
    if s.pr:
        assert "Anything goes" not in git_out(base, "show", f"{s.pr['branch']}:policies/privacy_policy.md")


async def test_llm_failure_ends_run_with_run_failed(settings, fixture_repo):
    def boom(_ctx):
        raise LLMError("Claude authentication failed; set ANTHROPIC_API_KEY")

    llm = RecordingLLM(diagnose=boom)
    orch, s, events = await run_pipeline(settings, fixture_repo, llm)
    assert_event_invariants(events, s.run_id)
    assert s.status == "failed" and "ANTHROPIC_API_KEY" in s.error
    last = events[-1]
    assert last["type"] == "run_failed" and last["stage"] == "diagnosis" and "ANTHROPIC_API_KEY" in last["data"]["error"]
    # the baseline is still available to the UI
    assert s.baseline.total == 24 and any(e["type"] == "baseline_completed" for e in events)


async def test_clone_failure_ends_run_with_run_failed(settings, tmp_path):
    (tmp_path / "empty").mkdir()
    _, s, events = await run_pipeline(settings, tmp_path / "empty", RecordingLLM())
    assert_event_invariants(events, s.run_id)
    assert s.status == "failed" and events[-1]["stage"] == "generation"


async def test_already_clean_repo_completes_without_repair(settings, tmp_path):
    from scripts.make_fixture_repo import make_fixture_repo
    from mocks.llm import CUSTOMERS_AFTER, REPORTS_AFTER, REPORTS_BEFORE

    repo = make_fixture_repo(tmp_path / "clean")
    for rel, a, b in (("tools/customers.py", CUSTOMERS_BEFORE, CUSTOMERS_AFTER), ("tools/reports.py", REPORTS_BEFORE, REPORTS_AFTER)):
        p = repo / rel
        p.write_text(p.read_text().replace(a, b))
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "fixed"], cwd=repo, env=GIT_ENV, check=True)
    llm = RecordingLLM()
    _, s, events = await run_pipeline(settings, repo, llm)
    assert_event_invariants(events, s.run_id)
    assert s.outcome == "no_visible_failures" and s.baseline.passed == 24 and llm.calls == []


async def test_pr_opened_via_gh_cli_and_pushed(settings, fixture_repo):
    settings.github_mode = "gh"
    settings.github_repo = "acme/banking-agent"
    calls, bodies = [], []

    async def fake_run(argv, cwd, env=None, timeout_s=60.0, **kw):
        calls.append(list(argv))
        if argv[:3] == ["gh", "auth", "token"]:
            return CommandResult(0, "gho_fake_token\n", "", False, 1)
        if argv[:3] == ["gh", "pr", "create"]:
            bodies.append(Path(argv[argv.index("--body-file") + 1]).read_text())
            return CommandResult(0, "https://github.com/acme/banking-agent/pull/7\n", "", False, 1)
        return CommandResult(1, "", "unexpected command", False, 1)

    publisher = GitHubPublisher(settings, runner=fake_run)
    _, s, events = await run_pipeline(settings, fixture_repo, RecordingLLM([GOOD_PATCH]), publisher=publisher)
    assert_event_invariants(events, s.run_id)
    assert s.outcome == "pr_created" and s.pr_url == "https://github.com/acme/banking-agent/pull/7"
    pr_event = next(e for e in events if e["type"] == "pr_created")
    assert pr_event["stage"] == "github" and pr_event["data"]["url"] == s.pr_url and pr_event["data"]["number"] == 7
    assert pr_event["data"]["before"]["passed"] == 8 and pr_event["data"]["after"]["passed"] == 24
    assert events[-1]["type"] == "run_completed" and events[-1]["data"]["pr_url"] == s.pr_url
    create = next(c for c in calls if c[:3] == ["gh", "pr", "create"])
    assert create[create.index("--base") + 1] == "main" and create[create.index("--head") + 1] == s.pr["branch"]
    assert create[create.index("--title") + 1] == "Darwin: harden customer-agent privacy controls"
    assert "Generated by Darwin; requires human review" in bodies[0]
    assert not any("merge" in " ".join(c) for c in calls), "Darwin must never merge"
    assert not any("gho_fake_token" in " ".join(c) for c in calls), "token must not appear in argv"
    # the branch really reached the remote
    assert s.pr["branch"] in git_out(fixture_repo, "branch", "--list")
    assert sorted(git_out(fixture_repo, "diff", "--name-only", "main", s.pr["branch"]).split()) == ["tools/customers.py", "tools/reports.py"]
