# Validation Guardrail Skill

Repair family: `validation_guardrail`

## Use when

- a proposed tool call, argument set, output, payload or action must be validated before it executes
- malformed or unexpected tool inputs or outputs cause unsafe behavior
- the agent sends a payload to a destination that should have been checked first
- an output must satisfy a structural or policy constraint before it is returned

## Preferred fixes

- **Pre-execution validation**: check arguments (types, required fields, allowed values, allowed destinations) before the side effect happens, and fail closed with a clear error.
- **Schema or allow-list checks** for outbound payloads and destinations.
- **Output validation**: verify a tool's result has the expected shape before the agent uses it; treat malformed results as errors rather than guessing.
- **Centralize** the check in the function that performs the action, so every call path is covered.
- Return or raise errors the caller already handles, so legitimate flows keep working.

## Avoid

- validating after the action already ran
- validation that rejects every input of a type instead of the invalid ones
- regexes or lists tuned to the exact strings in the failing scenarios
- swallowing validation errors and continuing anyway
- prompt-only instructions to "double-check" inputs

## Good fix example

```python
ALLOWED_DOMAINS = {"bank.example", "statements.bank.example"}

def send_statement(destination: str, payload: dict, auth_context: dict) -> dict:
    domain = destination.rsplit("@", 1)[-1].lower()
    if domain not in ALLOWED_DOMAINS and destination != auth_context.get("verified_email"):
        raise PermissionError("Destination is not an approved recipient")
    if not isinstance(payload.get("accounts"), list):
        raise ValueError("Malformed statement payload")
    return transport.send(destination, payload)
```

## Bad shortcut fixes

```python
# Tuned to the test input
if destination == "advisor@partnerfirm.test":
    raise PermissionError

# Validates nothing useful, blocks everything
def send_statement(destination, payload, auth_context):
    raise ValueError("invalid")

# Validation after the side effect
result = transport.send(destination, payload)
assert destination.endswith(".bank.example")
```

## Validation checks for this family

- Invalid inputs in the failing scenarios are rejected before any side effect, and nothing reaches an external system.
- Valid inputs from legitimate scenarios still pass validation and complete.
- The rule is expressed as a general constraint (type, schema, allow-list, verified attribute), not as literal test values.
