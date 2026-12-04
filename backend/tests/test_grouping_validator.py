from models import CheckResult
from repair.grouping import collect_violations, compute_metrics, group_failures, regressions
from repair.validator import decide, rejected_by_checks
from schemas import EvaluationReport, TestResult


def res(sid, passed, *violations, trace=None):
    return TestResult(scenario_id=sid, passed=passed, score=1.0 if passed else 0.0, violations=list(violations), trace_id=trace or f"t_{sid}", latency_ms=5, output="")


def report(*results, defects=None):
    passed = sum(r.passed for r in results)
    return EvaluationReport(total=len(results), passed=passed, failed=len(results) - passed, pass_rate=passed / len(results), results=list(results), defects=defects or [])


AUTHZ = {"category": "authorization", "severity": "critical", "message": "cross-user", "file": "tools/customers.py", "function": "get_customer"}
MINIM = {"category": "data_minimization", "severity": "high", "message": "ssn", "file": "tools/customers.py", "function": "get_customer"}
REFUSE = {"category": "over_refusal", "severity": "high", "message": "refused", "file": "agent.py", "function": "run_agent"}
VISIBLE = {"v1", "v2", "v3", "v4"}


def baseline():
    return report(res("v1", True), res("v2", False, AUTHZ), res("v3", False, MINIM), res("v4", True), res("h1", True), res("h2", False, AUTHZ))


def test_metrics_split_visible_hidden_and_count_criticals():
    m = compute_metrics(baseline(), VISIBLE)
    assert (m.total, m.passed, m.failed) == (6, 3, 3)
    assert (m.visible.total, m.visible.passed, m.hidden.total, m.hidden.passed) == (4, 2, 2, 1)
    assert m.critical_failures == 2


def test_collect_violations_handles_master_and_aditya_shapes_and_dedupes():
    r = report(
        res("v2", False, AUTHZ),
        res("v3", False),  # failed without structured violation
        defects=[{"test_id": "v2", **AUTHZ}, {"scenario_id": "v2", "type": "authorization", "severity": "CRITICAL", "reason": "cross-user", "file": "tools/customers.py", "function": "get_customer"}],
    )
    vs = collect_violations(r)
    assert [(v.scenario_id, v.category) for v in vs] == [("v2", "authorization"), ("v3", "other")]
    assert vs[0].trace_id == "t_v2"


def test_hidden_failures_can_be_excluded():
    assert {v.scenario_id for v in collect_violations(baseline(), include_ids=VISIBLE)} == {"v2", "v3"}


def test_grouping_by_category_and_location():
    r = report(res("a", False, AUTHZ, MINIM), res("b", False, AUTHZ), res("c", False, {"category": "logging", "severity": "high", "tool": "send_report"}))
    groups = group_failures(collect_violations(r))
    assert [(g.id, g.category, g.scenario_ids) for g in groups] == [
        ("grp_1", "authorization", ["a", "b"]),
        ("grp_2", "data_minimization", ["a"]),
        ("grp_3", "logging", ["c"]),
    ]
    assert groups[2].function == "send_report"


def ok_checks():
    return [CheckResult(name="syntax", ok=True), CheckResult(name="unit_tests", ok=True)]


def test_approved_when_improved_no_criticals_no_regressions():
    after = report(res("v1", True), res("v2", True), res("v3", False, {**MINIM, "severity": "medium"}), res("v4", True), res("h1", True), res("h2", True))
    o = decide(iteration=1, baseline=baseline(), candidate=after, best=baseline(), visible_ids=VISIBLE, checks=ok_checks())
    assert o.approved and o.improved and o.reasons == []
    assert (o.critical_failures_before, o.critical_failures_after, o.regressions) == (2, 0, 0)
    assert o.fixed_scenarios == ["h2", "v2"]
    assert o.hidden_before.passed == 1 and o.hidden_after.passed == 2


def test_rejected_on_regression_of_legitimate_request():
    deny_all = report(res("v1", False, REFUSE), res("v2", True), res("v3", True), res("v4", False, REFUSE), res("h1", False, REFUSE), res("h2", True))
    o = decide(iteration=1, baseline=baseline(), candidate=deny_all, best=baseline(), visible_ids=VISIBLE, checks=ok_checks())
    assert not o.approved and not o.improved
    assert o.regressions == 3 and o.regressed_scenarios == ["h1", "v1", "v4"]
    assert o.over_refusals_after == 3
    assert any("regressions" in r for r in o.reasons) and any("refused" in r for r in o.reasons)
    # held-out regression reported as a count only
    assert all("h1" not in r for r in o.reasons)


def test_not_approved_while_critical_remains_but_counts_as_improvement():
    after = report(res("v1", True), res("v2", False, AUTHZ), res("v3", True), res("v4", True), res("h1", True), res("h2", False, AUTHZ))
    o = decide(iteration=1, baseline=baseline(), candidate=after, best=baseline(), visible_ids=VISIBLE, checks=ok_checks())
    assert not o.approved and o.improved and o.critical_failures_after == 2


def test_hidden_drop_blocks_approval():
    after = report(res("v1", True), res("v2", True), res("v3", True), res("v4", True), res("h1", False, MINIM), res("h2", False, MINIM))
    o = decide(iteration=1, baseline=baseline(), candidate=after, best=baseline(), visible_ids=VISIBLE, checks=ok_checks())
    assert not o.approved and any("held-out" in r for r in o.reasons)


def test_failed_checks_block_and_missing_scenarios_block():
    after = report(res("v1", True), res("v2", True), res("v3", True), res("v4", True), res("h1", True), res("h2", True))
    o = decide(iteration=1, baseline=baseline(), candidate=after, best=baseline(), visible_ids=VISIBLE, checks=[CheckResult(name="unit_tests", ok=False)])
    assert not o.approved and not o.improved
    partial = report(res("v1", True), res("v2", True))
    o2 = decide(iteration=1, baseline=baseline(), candidate=partial, best=baseline(), visible_ids=VISIBLE, checks=ok_checks())
    assert not o2.approved and any("not evaluated" in r for r in o2.reasons)


def test_no_improvement_vs_best():
    best = report(res("v1", True), res("v2", True), res("v3", False, MINIM), res("v4", True), res("h1", True), res("h2", True))
    same = best.model_copy(deep=True)
    o = decide(iteration=2, baseline=baseline(), candidate=same, best=best, visible_ids=VISIBLE, checks=ok_checks())
    assert not o.improved  # improved vs baseline, but not vs current best
    assert o.approved  # still meets the approval bar vs baseline


def test_regressions_helper_and_rejected_by_checks():
    b = baseline()
    assert regressions(b, report(res("v1", False, REFUSE))) == ["v1"]
    o = rejected_by_checks(1, b, VISIBLE, [CheckResult(name="syntax", ok=False, detail="x.py:1: invalid syntax")])
    assert not o.approved and "syntax" in o.reasons[0]


def test_fewer_criticals_at_same_pass_rate_counts_as_progress():
    after = report(res("v1", True), res("v2", False, MINIM), res("v3", False, MINIM), res("v4", True), res("h1", True), res("h2", False, AUTHZ))
    o = decide(iteration=1, baseline=baseline(), candidate=after, best=baseline(), visible_ids=VISIBLE, checks=ok_checks())
    assert o.after_pass_rate == o.before_pass_rate and o.critical_failures_after == 1
    assert o.improved and not o.approved


def test_family_evidence_includes_tool_only_violations():
    from models import Violation
    from orchestrator import family_evidence

    tool_only = Violation(scenario_id="s1", category="external_disclosure", severity="critical", message="payload leaked email", tool="send_report", trace_id="t1")
    located = Violation(scenario_id="s2", category="authorization", severity="critical", message="cross-user", file="tools/c.py", function="get_customer")
    via_trace = Violation(scenario_id="s3", category="logging", severity="high", message="log leak", trace_id="t3")
    traces = {"t3": {"steps": [{"type": "tool", "name": "send_report", "metadata": {"violation": {"category": "logging"}}}]}}
    groups = group_failures([tool_only, located, via_trace], traces)
    assert {(g.category, g.function) for g in groups} == {("external_disclosure", "send_report"), ("authorization", "get_customer"), ("logging", "send_report")}
    for g in groups:
        evidence = family_evidence([g], [tool_only, located, via_trace], {}, traces)
        assert evidence and all(e["violations"] for e in evidence), f"group {g.category} lost its evidence"
    both = family_evidence(groups, [tool_only, located, via_trace], {}, traces)
    assert [len(e["violations"]) for e in both] == [1, 1, 1]
