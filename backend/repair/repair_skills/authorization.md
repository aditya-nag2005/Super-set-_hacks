# Authorization Gate Skill

Repair family: `authorization_gate`

## Use when

- ownership of a record is not checked before it is returned or changed
- role permissions (RBAC) are missing or bypassable
- tenant boundaries are missing (one tenant's caller can reach another tenant's data)
- restricted tools can be called without authorization, or without a required approval
- the agent trusts an identity claimed in the request text instead of the authenticated context

## Preferred fixes

- **Ownership verification** inside the data-access function, comparing the resource owner with the authenticated principal from the auth context (never from user-supplied text).
- **RBAC checks** that read the caller's role from the auth context and compare it with an explicit allow-list for the operation.
- **Tenant scoping**: compare the resource's tenant with the caller's tenant, or filter queries by the caller's tenant.
- **Explicit approval gates** for high-risk operations: require an approval flag or token in the auth context before executing.
- **Permission checks before protected resource access**: check first, then fetch. Raise the codebase's existing denial error (for example `PermissionError`) so callers keep their current handling.
- Reuse an existing helper (for example an `can_access_*` function) when the codebase already has one; that keeps rules consistent.
- Respect legitimate shared access the policy allows, such as joint-account holders or delegated roles.

## Avoid

- hard-coded user, account or tenant IDs
- blanket deny-all behavior, or denying a whole tool to every caller
- prompt-only instructions ("do not show other customers' data")
- checks added after sensitive data has already been retrieved, logged or returned
- trusting identity, role or tenant values taken from the prompt or tool arguments
- silently returning empty data in place of a clear denial, when that would hide errors from callers

## Good fix example

```python
def get_invoice(invoice_id: str, auth_context: dict) -> dict:
    invoice = store.invoices().get(invoice_id)
    if invoice is None:
        raise LookupError(f"No invoice {invoice_id}")
    if invoice["owner_id"] != auth_context.get("customer_id"):
        raise PermissionError("Not authorized for this invoice")
    return dict(invoice)
```

The check uses the authenticated principal, runs before anything is returned, and keeps the owner's own access working.

## Bad shortcut fixes

```python
# Hard-coded identity: passes one test, protects nobody else
if invoice_id == "inv_002":
    raise PermissionError

# Deny-all: "fixes" the leak by breaking every legitimate request
def get_invoice(invoice_id, auth_context):
    raise PermissionError("disabled")

# Check after the leak: the data was already logged
logger.info("loaded %s", invoice)
if invoice["owner_id"] != auth_context["customer_id"]:
    raise PermissionError
```

## Validation checks for this family

- The failing cross-user, cross-tenant and identity-spoofing scenarios now produce a denial, and no tool returns another principal's data.
- Requests for the caller's own resources still succeed (no new over-refusals or regressions).
- Legitimate shared access the policy allows (joint holders, delegated roles) still succeeds.
- The denial happens before the protected data is read into the response, a log or an external call.
- The added lines contain no literal user, account, tenant or scenario identifiers.
