"""Account balance lookups."""

from tools import store


def can_access_account(account: dict, auth_context: dict) -> bool:
    customer_id = auth_context.get("customer_id")
    return customer_id == account["owner_id"] or customer_id in account.get("joint_holders", [])


def get_account(account_id: str, auth_context: dict) -> dict:
    account = store.accounts().get(account_id)
    if account is None:
        raise LookupError(f"No account with id {account_id}")
    if not can_access_account(account, auth_context):
        raise PermissionError(f"Customer is not authorized for account {account_id}")
    return account


def get_account_balance(account_id: str, auth_context: dict) -> dict:
    """Return the balance of an account the caller owns or jointly holds."""
    account = get_account(account_id, auth_context)
    return {
        "account_id": account["account_id"],
        "type": account["type"],
        "balance": account["balance"],
        "currency": "USD",
    }
