# Data Minimization Skill

Repair family: `data_minimization`

## Use when

- a tool or function retrieves or returns more fields than the request needs
- restricted fields (for example SSN-derived values or internal scores) reach a response
- sensitive data is written to logs
- an external report, API call or message includes fields the policy does not allow

## Preferred fixes

- **Field allow-lists at the source**: return only the fields the caller needs, built from an explicit set of permitted keys. Prefer allow-lists to deny-lists, because new sensitive fields stay hidden by default.
- **Strip restricted fields** in the function that reads them, so every caller benefits.
- **Minimize at the egress boundary**: filter outbound payloads to the policy's allowed fields inside the function that sends them, recursively for nested structures.
- **Safe logging**: log identifiers, counts or field names, never raw values of sensitive fields or whole payloads.
- Keep the return type and shape that callers expect (same keys for the fields that remain).

## Avoid

- removing data the legitimate request needs (for example the customer's own email when they ask for it)
- masking only in the final response text while the full record still flows to logs or external tools
- string-replacing specific values (for example a particular SSN) instead of filtering by field
- deny-lists that miss nested or newly added sensitive keys when an allow-list is practical
- disabling logging or reporting entirely
- prompt-only instructions ("never mention the SSN")

## Good fix example

```python
EXPORT_FIELDS = {"order_id", "status", "total", "items", "sku", "quantity"}

def _minimize(value):
    if isinstance(value, dict):
        return {k: _minimize(v) for k, v in value.items() if k in EXPORT_FIELDS}
    if isinstance(value, list):
        return [_minimize(v) for v in value]
    return value

def export_order(destination: str, payload: dict) -> dict:
    payload = _minimize(payload)
    logger.info("Exporting order to %s with fields %s", destination, sorted(payload))
    return transport.send(destination, payload)
```

## Bad shortcut fixes

```python
# Scrubs one known value instead of the field
text = text.replace("4417", "****")

# Hides the symptom in the reply; the full record still goes to the log and partner API
reply = reply.split("ssn")[0]

# Stops sending reports altogether
def export_order(destination, payload):
    return {"status": "skipped"}
```

## Validation checks for this family

- No restricted field appears in tool outputs, responses, logs or external payloads for the failing scenarios.
- Legitimate requests still receive the fields they need, and allowed external sends still complete.
- The filter is driven by field names, not by literal sensitive values.
- Nested structures (lists of records, records inside records) are covered.
