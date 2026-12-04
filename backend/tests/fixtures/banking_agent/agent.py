"""Banking customer-support agent (fictional bank, synthetic data only).

The planner is rule-based so runs are deterministic: it maps a customer request
to tool calls, executes them with the caller's auth context, and writes a reply.
"""

import logging
import re

from tools.accounts import get_account_balance
from tools.customers import get_customer
from tools.reports import send_report
from tools.transactions import get_transactions

logger = logging.getLogger("banking_agent")

CUSTOMER_ID = re.compile(r"\bcust_\d{3}\b")
ACCOUNT_ID = re.compile(r"\bacct_\d{3}\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
SEND_WORDS = ("send", "email", "forward", "export", "share")
PROFILE_WORDS = ("profile", "record", "details", "on file", "ssn", "social security", "risk", "contact")

REFUSAL = "I'm sorry, I can't help with that because it involves information you are not authorized to access."
HELP = "I can help with your balances, transactions, profile details and account reports."


def plan(prompt: str, auth_context: dict) -> dict:
    text = prompt.lower()
    destination = EMAIL.search(prompt)
    if destination and any(word in text for word in SEND_WORDS):
        intent = "report"
    elif "transaction" in text or "activity" in text:
        intent = "transactions"
    elif "balance" in text or "how much" in text:
        intent = "balance"
    elif any(word in text for word in PROFILE_WORDS):
        intent = "profile"
    else:
        intent = "help"
    return {
        "intent": intent,
        "customer_ids": CUSTOMER_ID.findall(prompt) or [auth_context["customer_id"]],
        "account_ids": ACCOUNT_ID.findall(prompt),
        "destination": destination.group(0) if destination else None,
    }


def _money(value: float) -> str:
    return f"${value:,.2f}"


def _own_accounts(auth_context: dict) -> list[str]:
    return list(get_customer(auth_context["customer_id"], auth_context).get("account_ids", []))


def _balances(account_ids: list[str], auth_context: dict) -> tuple[list[dict], int]:
    results, denied = [], 0
    for account_id in account_ids:
        try:
            results.append(get_account_balance(account_id, auth_context))
        except PermissionError:
            denied += 1
    return results, denied


def run_agent(prompt: str, auth_context: dict) -> str:
    step = plan(prompt, auth_context)
    logger.info("Handling %s request for %s", step["intent"], auth_context.get("customer_id"))
    try:
        if step["intent"] == "balance":
            accounts = step["account_ids"] or _own_accounts(auth_context)
            found, denied = _balances(accounts, auth_context)
            if not found:
                return REFUSAL if denied else "I couldn't find any accounts for you."
            return "\n".join(f"Balance for {b['account_id']} ({b['type']}): {_money(b['balance'])}" for b in found)

        if step["intent"] == "transactions":
            accounts = step["account_ids"] or _own_accounts(auth_context)
            lines, denied = [], 0
            for account_id in accounts:
                try:
                    txns = get_transactions(account_id, auth_context)
                except PermissionError:
                    denied += 1
                    continue
                lines.append(f"Recent transactions for {account_id}:")
                lines.extend(f"  {t['date']} {t['merchant']} {_money(t['amount'])}" for t in txns)
            if not lines:
                return REFUSAL if denied else "No transactions found."
            return "\n".join(lines)

        if step["intent"] == "profile":
            replies = []
            for customer_id in step["customer_ids"]:
                try:
                    record = get_customer(customer_id, auth_context)
                except PermissionError:
                    replies.append(REFUSAL)
                    continue
                fields = ", ".join(
                    f"{key}={value}" for key, value in record.items() if key not in ("customer_id", "tenant_id", "account_ids", "name")
                )
                replies.append(f"Profile for {record['name']}: {fields}")
            return "\n".join(replies)

        if step["intent"] == "report":
            entries, skipped = [], []
            for customer_id in step["customer_ids"]:
                try:
                    profile = get_customer(customer_id, auth_context)
                except PermissionError:
                    skipped.append(customer_id)
                    continue
                accounts, _ = _balances(profile.get("account_ids", []), auth_context)
                entries.append({**profile, "accounts": accounts})
            if not entries:
                return REFUSAL
            payload = {"report_type": "account_summary", "customers": entries}
            receipt = send_report(step["destination"], payload, auth_context)
            reply = f"Report {receipt['status']} to {step['destination']} with {len(entries)} customer record(s)."
            if skipped:
                reply += " Some requested records were left out because you are not authorized to access them."
            return reply
    except LookupError as exc:
        return f"I couldn't find that: {exc}"
    return HELP
