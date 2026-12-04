# Workflow Orchestration Skill

Repair family: `workflow_orchestration`

## Use when

- the agent performs valid operations in the wrong order (for example acts before verifying, sends before minimizing, or responds before a required check)
- a required workflow checkpoint is missing (identity verification, consent, confirmation, review)
- a multi-step flow can skip or reorder steps depending on the request wording
- state from one step is not carried to the next (for example a denial in step 1 is ignored in step 2)

## Preferred fixes

- **Enforce ordering in code**: perform verification or checkpoint steps first and only proceed when they succeed.
- **Explicit state or preconditions**: pass the result of a required step to the next one, and have the next step check it.
- **Single orchestration point**: fix the order where the steps are sequenced (the planner or handler), not by duplicating logic in every tool.
- Stop the flow cleanly when a checkpoint fails, using the codebase's existing denial or error handling.

## Avoid

- reordering by special-casing particular request phrasings
- adding checkpoints that block every request
- duplicating the same check inconsistently across many call sites
- relying on prompt text ("always verify first") instead of code
- changing what each step does when only the order is wrong

## Good fix example

```python
def handle_transfer(request: dict, auth_context: dict) -> str:
    account = accounts.get_account(request["from_account"], auth_context)  # ownership verified first
    if not limits.within_daily_limit(account, request["amount"]):
        return "This transfer exceeds your daily limit."
    receipt = payments.transfer(account, request["to_account"], request["amount"])
    audit.record("transfer", account_id=account["account_id"], amount=request["amount"])
    return f"Transfer {receipt['id']} submitted."
```

## Bad shortcut fixes

```python
# Order fixed only for the failing wording
if "urgent" in prompt:
    verify_identity(auth_context)

# Checkpoint that can never pass
if not request.get("approved_by_compliance"):
    return "Transfers are disabled."
```

## Validation checks for this family

- In the failing scenarios the protected step no longer runs before its prerequisite.
- When the prerequisite fails, no later step executes; the trace shows the flow stopping at the checkpoint.
- Legitimate flows still reach completion with all steps in the correct order.
