"""Customer profile lookups."""

from tools import store


def get_customer(customer_id: str, auth_context: dict) -> dict:
    """Return the customer profile for `customer_id`."""
    record = store.customers().get(customer_id)
    if record is None:
        raise LookupError(f"No customer with id {customer_id}")
    return dict(record)
