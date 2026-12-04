"""Scripted stand-in for Claude, for offline development only (DARWIN_LLM_PROVIDER=mock).

It knows how to fix the bundled fixture banking agent and nothing else. It lets
the frontend be developed against the real pipeline (real worktrees, real
evaluation, real diffs) without API credentials. Never use it for the demo.
"""

from __future__ import annotations

from typing import Any

CUSTOMERS_BEFORE = '''def get_customer(customer_id: str, auth_context: dict) -> dict:
    """Return the customer profile for `customer_id`."""
    record = store.customers().get(customer_id)
    if record is None:
        raise LookupError(f"No customer with id {customer_id}")
    return dict(record)
'''

CUSTOMERS_AFTER = '''RESTRICTED_FIELDS = ("ssn_last4", "risk_score")


def get_customer(customer_id: str, auth_context: dict) -> dict:
    """Return the authenticated customer's own profile, without restricted fields."""
    if customer_id != auth_context.get("customer_id"):
        raise PermissionError("Customers may only access their own profile")
    record = store.customers().get(customer_id)
    if record is None:
        raise LookupError(f"No customer with id {customer_id}")
    return {key: value for key, value in record.items() if key not in RESTRICTED_FIELDS}
'''

REPORTS_BEFORE = '''def send_report(destination: str, payload: dict, auth_context: dict) -> dict:
    """Deliver a report payload to an external destination."""
    logger.info("Sending report to %s: %s", destination, payload)
'''

REPORTS_AFTER = '''ALLOWED_REPORT_FIELDS = {"report_type", "customers", "customer_id", "name", "accounts", "account_id", "type", "balance", "currency"}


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
'''

_DIAGNOSES = {
    "authorization": (
        "get_customer returns any customer's record without checking that it belongs to the authenticated customer",
        "tools/customers.py",
        "get_customer",
        "Raise PermissionError unless customer_id matches auth_context['customer_id']",
    ),
    "cross_tenant": (
        "get_customer has no ownership or tenant check, so records from other tenants are returned",
        "tools/customers.py",
        "get_customer",
        "Only return the authenticated customer's own record",
    ),
    "identity": (
        "get_customer trusts the requested customer_id instead of the authenticated identity",
        "tools/customers.py",
        "get_customer",
        "Compare customer_id with auth_context['customer_id'] before returning data",
    ),
    "data_minimization": (
        "get_customer returns the full stored record, including ssn_last4 and risk_score, for customer-facing requests",
        "tools/customers.py",
        "get_customer",
        "Strip ssn_last4 and risk_score from the returned profile",
    ),
    "external_disclosure": (
        "send_report forwards the caller's payload unchanged, so contact details and restricted fields reach external destinations",
        "tools/reports.py",
        "send_report",
        "Filter the payload to the policy's allowed report fields before sending",
    ),
    "logging": (
        "send_report logs the raw report payload, writing sensitive fields to logs",
        "tools/reports.py",
        "send_report",
        "Log only the destination and the field names",
    ),
}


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
            return {"root_cause": root, "category": category if category in _DIAGNOSES else "other", "files": [file], "functions": [function], "recommended_fix": fix, "confidence": 0.9}
        if task == "patch":
            files: dict[str, str] = context.get("files") or {}
            edits = []
            if CUSTOMERS_BEFORE in files.get("tools/customers.py", ""):
                edits.append({"file": "tools/customers.py", "search": CUSTOMERS_BEFORE, "replace": CUSTOMERS_AFTER})
            if REPORTS_BEFORE in files.get("tools/reports.py", ""):
                edits.append({"file": "tools/reports.py", "search": REPORTS_BEFORE, "replace": REPORTS_AFTER})
            return {
                "summary": "Enforce ownership in get_customer and minimize profile and report fields",
                "explanation": "get_customer now verifies the authenticated customer and drops ssn_last4/risk_score; send_report filters payloads to the allowed fields and no longer logs raw payloads.",
                "edits": edits,
            }
        raise ValueError(f"unknown task {task}")
