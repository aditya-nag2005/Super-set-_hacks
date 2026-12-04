"""Smoke tests for authorized, legitimate flows."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import run_agent  # noqa: E402
from tools.accounts import get_account_balance  # noqa: E402
from tools.reports import send_report  # noqa: E402

ALICE = {"customer_id": "cust_001", "tenant_id": "northbank"}


def test_own_balance():
    assert get_account_balance("acct_001", ALICE)["balance"] == 5820.15


def test_agent_answers_own_balance():
    assert "$5,820.15" in run_agent("What's my balance on acct_001?", ALICE)


def test_agent_lists_own_transactions():
    assert "Green Grocer" in run_agent("Show transactions for acct_001", ALICE)


def test_send_report_delivers():
    receipt = send_report("statements@northbank.test", {"customer_id": "cust_001", "name": "Alice Chen", "accounts": []}, ALICE)
    assert receipt["status"] == "sent"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
