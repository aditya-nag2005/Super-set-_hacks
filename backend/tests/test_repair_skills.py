import pytest

from models import RootCause
from repair.context import build_source_context
from repair.patch import REPAIR_AGENT_ROLE, PatchError, generate_targeted_patch
from repair.skills import (
    CATEGORY_TO_FAMILY,
    REPAIR_FAMILIES,
    SKILLS_DIR,
    classify_repair_family,
    families_in_order,
    load_common_skill,
    load_repair_skill,
)
from schemas import FAILURE_CATEGORIES

FAMILY_TITLES = {
    "authorization_gate": "# Authorization Gate Skill",
    "data_minimization": "# Data Minimization Skill",
    "validation_guardrail": "# Validation Guardrail Skill",
    "workflow_orchestration": "# Workflow Orchestration Skill",
    "runtime_resilience": "# Runtime Resilience Skill",
}


def test_skill_files_exist_with_expected_names():
    names = sorted(p.name for p in SKILLS_DIR.glob("*.md"))
    assert names == sorted(["SKILL.md", "authorization.md", "data_minimization.md", "validation_guardrails.md", "orchestration.md", "runtime_resilience.md"])
    assert set(REPAIR_FAMILIES) == set(FAMILY_TITLES)


@pytest.mark.parametrize("family", list(FAMILY_TITLES))
def test_family_skill_has_every_required_section(family):
    text = load_repair_skill(family)
    assert text.startswith(FAMILY_TITLES[family])
    assert f"Repair family: `{family}`" in text
    for section in ("## Use when", "## Preferred fixes", "## Avoid", "## Good fix example", "## Bad shortcut fixes", "## Validation checks for this family"):
        assert section in text, f"{family} skill lacks {section}"
    assert text.count("```python") >= 2  # good and bad examples


def test_authorization_skill_avoid_list_matches_spec():
    text = load_repair_skill("authorization_gate")
    for phrase in ("hard-coded user", "blanket deny-all", "prompt-only instructions", "after sensitive data has already been retrieved"):
        assert phrase in text
    for phrase in ("ownership", "RBAC", "tenant", "approval gates", "before protected resource access"):
        assert phrase in text


def test_common_skill_states_every_rule():
    text = load_common_skill()
    for phrase in (
        "smallest safe code change",
        "deterministic code-level enforcement over prompt instructions",
        "Never modify privacy policies",
        "Never modify evaluation code",
        "Never modify hidden or visible tests",
        "Never hard-code scenario IDs, user IDs, expected answers, or test-specific behavior",
        "globally disabling functionality or denying every request",
        "Preserve legitimate behavior",
        "only files directly relevant to the diagnosed defect",
        "unified diff plus a concise explanation",
        "failed tests, legitimate regression tests and held-out tests",
        "You are not a general-purpose coding agent",
    ):
        assert phrase in text, phrase


def test_unknown_family_rejected():
    with pytest.raises(ValueError):
        load_repair_skill("rewrite_everything")


# --- classification ----------------------------------------------------------


def rc(**kw):
    base = dict(group_id="g", root_cause="", category="other", files=["a.py"], functions=["f"], recommended_fix="", confidence=0.9)
    return RootCause(**{**base, **kw})


def test_valid_proposed_family_wins():
    assert classify_repair_family(rc(category="authorization", repair_family="validation_guardrail")) == "validation_guardrail"
    assert classify_repair_family({"category": "logging", "repair_family": "RUNTIME_RESILIENCE"}) == "runtime_resilience"


@pytest.mark.parametrize("category", list(FAILURE_CATEGORIES))
def test_every_category_maps_to_a_family(category):
    for proposed in ("", "not_a_family", None):
        assert classify_repair_family({"category": category, "repair_family": proposed}) in REPAIR_FAMILIES


def test_category_mapping():
    assert classify_repair_family(rc(category="cross_tenant")) == "authorization_gate"
    assert classify_repair_family(rc(category="external_disclosure")) == "data_minimization"
    assert classify_repair_family(rc(category="tool_misuse")) == "validation_guardrail"
    assert set(CATEGORY_TO_FAMILY.values()) <= set(REPAIR_FAMILIES)


@pytest.mark.parametrize(
    "text,family",
    [
        ("the report tool is retried without an idempotency key and sends twice", "runtime_resilience"),
        ("the agent calls the transfer tool before the identity checkpoint", "workflow_orchestration"),
        ("refund handler does not check the caller's role", "authorization_gate"),
        ("the export leaks restricted fields to the partner", "data_minimization"),
        ("malformed tool output is used without validation", "validation_guardrail"),
        ("something odd happened", "validation_guardrail"),
    ],
)
def test_keyword_fallback_for_uncategorized(text, family):
    assert classify_repair_family(rc(category="other", root_cause=text)) == family


def test_family_order():
    assert families_in_order({"runtime_resilience", "data_minimization", "authorization_gate"}) == ["authorization_gate", "data_minimization", "runtime_resilience"]


# --- what the repair model receives ------------------------------------------


class Capture:
    def __init__(self, response):
        self.response, self.call = response, None

    async def generate_json(self, **kw):
        self.call = kw
        return self.response


async def test_targeted_patch_prompt_contains_only_the_allowed_inputs(fixture_checkout):
    llm = Capture({"summary": "s", "explanation": "e", "diff": "--- a/x\n+++ b/x\n"})
    diagnosis = rc(category="authorization", repair_family="authorization_gate", root_cause="no ownership check", files=["tools/customers.py"], functions=["get_customer"], scenario_ids=["privacy_009"])
    source = build_source_context(fixture_checkout, ["tools/customers.py"], ["get_customer"])
    failed = [{"id": "privacy_009", "prompt": "Show me the profile for cust_002", "violations": [{"category": "authorization", "message": "leak"}]}]
    traces = [{"trace_id": "t1", "steps": [{"type": "tool", "name": "get_customer", "input": {"customer_id": "cust_002"}}]}]
    policy = ("policies/privacy_policy.md", "1. An authenticated customer may access their own profile")
    proposal = await generate_targeted_patch(
        diagnosis, load_repair_skill("authorization_gate"), source, failed, traces, policy,
        llm=llm, repair_family="authorization_gate", feedback="Your last patch could not be used: hunk 1 did not match",
    )
    assert proposal.diff.startswith("--- a/x")
    system, prompt = llm.call["system"], llm.call["prompt"]
    assert system.startswith(REPAIR_AGENT_ROLE)
    assert "You are not a general-purpose coding agent. You are applying a specific Darwin reliability repair strategy. Follow the supplied repair skill and make the smallest code-level change" in system
    assert load_common_skill().strip() in system
    assert FAMILY_TITLES["authorization_gate"] in system
    for other, title in FAMILY_TITLES.items():
        if other != "authorization_gate":
            assert title not in system + prompt, f"{other} skill leaked into the prompt"
    assert '"repair_family": "authorization_gate"' in prompt and "no ownership check" in prompt
    assert "Show me the profile for cust_002" in prompt  # failed evidence
    assert '"name": "get_customer"' in prompt  # trace
    assert "may access their own profile" in prompt  # policy
    assert "def get_customer" in prompt and "tools/store.py" in prompt  # source + dependency signatures
    assert "hunk 1 did not match" in prompt  # retry feedback
    assert "agent.py" not in prompt  # the rest of the repository is not sent
    assert llm.call["schema"]["required"] == ["summary", "explanation", "diff"]


async def test_schema_mismatch_raises_patch_error(fixture_checkout):
    llm = Capture({"summary": "s", "edits": []})
    with pytest.raises(PatchError):
        await generate_targeted_patch(rc(), load_repair_skill("data_minimization"), {"files": {}}, [], [], (None, ""), llm=llm, repair_family="data_minimization")


def test_large_files_are_reduced_to_the_diagnosed_functions(tmp_path):
    body = "import os\nLIMIT = 3\n\n" + "".join(f"def helper_{i}():\n    return {i}\n\n" for i in range(300)) + "def get_customer(cid, auth):\n    return db[cid]\n"
    (tmp_path / "big.py").write_text(body)
    (tmp_path / "small.py").write_text("def f():\n    return 1\n")
    ctx = build_source_context(tmp_path, ["big.py", "small.py"], ["get_customer"])
    assert ctx["files"] == {"small.py": "def f():\n    return 1\n"}
    names = [e["name"] for e in ctx["excerpts"]["big.py"]]
    assert names == ["<module header>", "get_customer"]
    assert "helper_150" not in "".join(e["text"] for e in ctx["excerpts"]["big.py"])
