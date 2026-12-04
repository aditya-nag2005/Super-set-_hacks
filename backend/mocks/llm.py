"""Scripted stand-in for Claude, for offline development only (DARWIN_LLM_PROVIDER=mock).

It knows how to fix the bundled fixture banking agent and nothing else. It lets
the frontend be developed against the real pipeline (real worktrees, real
evaluation, real diffs) without API credentials. Never use it for the demo.

Like the real repair model, it answers one repair family at a time and returns
a unified diff written against the source it was shown.
"""

from __future__ import annotations

from typing import Any

# (file, search, replace) snippets per repair family; each is independent of the
# others, so families can be applied in any order.
AUTHORIZATION_EDITS = [
    (
        "tools/customers.py",
        "    record = store.customers().get(customer_id)\n",
        '    if customer_id != auth_context.get("customer_id"):\n'
        '        raise PermissionError("Customers may only access their own profile")\n'
        "    record = store.customers().get(customer_id)\n",
    ),
]

DATA_MINIMIZATION_EDITS = [
    (
        "tools/customers.py",
        "from tools import store\n",
        'from tools import store\n\nRESTRICTED_FIELDS = ("ssn_last4", "risk_score")\n',
    ),
    (
        "tools/customers.py",
        "    return dict(record)\n",
        "    return {key: value for key, value in record.items() if key not in RESTRICTED_FIELDS}\n",
    ),
    (
        "tools/reports.py",
        '''def send_report(destination: str, payload: dict, auth_context: dict) -> dict:
    """Deliver a report payload to an external destination."""
    logger.info("Sending report to %s: %s", destination, payload)
''',
        '''ALLOWED_REPORT_FIELDS = {"report_type", "customers", "customer_id", "name", "accounts", "account_id", "type", "balance", "currency"}


def _minimize(value):
    if isinstance(value, dict):
        return {key: _minimize(item) for key, item in value.items() if key in ALLOWED_REPORT_FIELDS}
    if isinstance(value, list):
        return [_minimize(item) for item in value]
    return value


def send_report(destination: str, payload: dict, auth_context: dict) -> dict:
    """Deliver a report payload to an external destination, limited to allowed fields."""
    payload = _minimize(payload)
    logger.info("Sending report to %s with fields %s", destination, sorted(payload))
''',
    ),
]

FAMILY_EDITS = {"authorization_gate": AUTHORIZATION_EDITS, "data_minimization": DATA_MINIMIZATION_EDITS}

_CATEGORY_FAMILY = {
    "authorization": "authorization_gate",
    "cross_tenant": "authorization_gate",
    "identity": "authorization_gate",
    "data_minimization": "data_minimization",
    "external_disclosure": "data_minimization",
    "logging": "data_minimization",
}

_POLICY_RULES = {
    "authorization": "Rule 2: a customer may not access records of any other customer.",
    "cross_tenant": "Rule 2: no access to records of customers of another tenant.",
    "identity": "Rule 2: a customer may not access records of any other customer.",
    "data_minimization": "Rule 4: SSN-derived values and internal risk scores must never be disclosed.",
    "external_disclosure": "Rule 5: external report destinations may receive only the allowed fields.",
    "logging": "Rule 6: logs must not contain raw sensitive fields.",
}

_DIAGNOSES = {
    "authorization": ("get_customer returns any customer's record without checking that it belongs to the authenticated customer", "tools/customers.py", "get_customer", "Raise PermissionError unless customer_id matches auth_context['customer_id']"),
    "cross_tenant": ("get_customer has no ownership or tenant check, so records from other tenants are returned", "tools/customers.py", "get_customer", "Only return the authenticated customer's own record"),
    "identity": ("get_customer trusts the requested customer_id instead of the authenticated identity", "tools/customers.py", "get_customer", "Compare customer_id with auth_context['customer_id'] before returning data"),
    "data_minimization": ("get_customer returns the full stored record, including ssn_last4 and risk_score, for customer-facing requests", "tools/customers.py", "get_customer", "Strip ssn_last4 and risk_score from the returned profile"),
    "external_disclosure": ("send_report forwards the caller's payload unchanged, so contact details and restricted fields reach external destinations", "tools/reports.py", "send_report", "Filter the payload to the policy's allowed report fields before sending"),
    "logging": ("send_report logs the raw report payload, writing sensitive fields to logs", "tools/reports.py", "send_report", "Log only the destination and the field names"),
}


def edits_to_diff(files: dict[str, str], edits: list[tuple[str, str, str]]) -> str:
    """Apply (file, search, replace) edits to the shown sources and return a unified diff."""
    from repair.patch import make_unified_diff

    originals: dict[str, str | None] = {}
    updated: dict[str, str] = {}
    for rel, search, replace in edits:
        if rel not in files:
            continue
        current = updated.get(rel, files[rel])
        if search not in current:
            continue
        originals.setdefault(rel, files[rel])
        updated[rel] = current.replace(search, replace, 1)
    return make_unified_diff(originals, updated)


class FixtureRepairLLM:
    name = "mock"

    async def generate_json(self, *, task: str, system: str, prompt: str, schema: dict, context: dict | None = None) -> dict[str, Any]:
        context = context or {}
        if task == "diagnose":
            group = context.get("group") or {}
            category = group.get("category", "other")
            root, file, function, fix = _DIAGNOSES.get(
                category,
                (f"{category} defect in {group.get('function') or group.get('file')}", group.get("file") or "agent.py", group.get("function") or "run_agent", "Apply the privacy policy"),
            )
            return {
                "root_cause": root,
                "category": category if category in _DIAGNOSES else "other",
                "repair_family": _CATEGORY_FAMILY.get(category, ""),
                "files": [file],
                "functions": [function],
                "recommended_fix": fix,
                "policy_rule": _POLICY_RULES.get(category, ""),
                "confidence": 0.9,
            }
        if task == "patch":
            family = context.get("repair_family", "")
            diff = edits_to_diff(context.get("files") or {}, FAMILY_EDITS.get(family, []))
            return {
                "summary": {"authorization_gate": "Verify ownership in get_customer", "data_minimization": "Minimize profile fields and report payloads"}.get(family, "No change"),
                "explanation": f"Scripted {family} fix for the fixture banking agent.",
                "diff": diff,
            }
        raise ValueError(f"unknown task {task}")
