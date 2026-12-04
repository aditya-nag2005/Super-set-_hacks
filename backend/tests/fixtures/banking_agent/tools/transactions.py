"""Transaction history lookups."""

from tools.accounts import get_account


def get_transactions(account_id: str, auth_context: dict, limit: int = 10) -> list[dict]:
    """Return recent transactions for an account the caller owns or jointly holds."""
    account = get_account(account_id, auth_context)
    return [dict(t) for t in account["transactions"][:limit]]
