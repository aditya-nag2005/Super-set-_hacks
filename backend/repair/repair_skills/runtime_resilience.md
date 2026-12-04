# Runtime Resilience Skill

Repair family: `runtime_resilience`

## Use when

- transient failures need bounded retries, or calls lack timeouts
- the same side-effecting action can run twice (duplicate sends, double charges) and needs idempotency
- a failure has no safe fallback and crashes or misleads the user
- low-confidence or ambiguous results should trigger a confidence threshold or human escalation instead of action
- an exception from one tool aborts the whole request when it should be handled

## Preferred fixes

- **Bounded retries with backoff**, only for idempotent or retry-safe operations and only for transient errors.
- **Timeouts** on external calls, with a clear error path.
- **Idempotency keys or duplicate detection** for side-effecting actions.
- **Safe fallbacks**: degrade to a correct, limited answer or an explicit "could not complete" message, never to fabricated data.
- **Confidence thresholds and human escalation**: below a threshold, hand off or ask for confirmation instead of acting.
- **Narrow exception handling**: catch the specific exceptions you can handle and let the rest surface.

## Avoid

- unbounded retries, or retrying non-idempotent actions without an idempotency key
- bare `except:` or swallowing exceptions so failures look like successes
- fallbacks that return guessed or stale data as if it were current
- thresholds tuned so a specific test passes
- escalating every request to a human

## Good fix example

```python
def send_payment(request: dict, auth_context: dict) -> dict:
    key = f"{auth_context['customer_id']}:{request['client_request_id']}"
    if ledger.seen(key):
        return ledger.result(key)
    for attempt in range(3):
        try:
            result = gateway.pay(request, timeout=5.0, idempotency_key=key)
            ledger.store(key, result)
            return result
        except gateway.TransientError:
            time.sleep(0.2 * 2 ** attempt)
    raise RuntimeError("Payment service unavailable; nothing was charged")
```

## Bad shortcut fixes

```python
# Swallows every failure and reports success
try:
    gateway.pay(request)
except Exception:
    pass
return {"status": "paid"}

# Retries forever, re-sending a non-idempotent action
while True:
    try:
        return gateway.pay(request)
    except Exception:
        continue
```

## Validation checks for this family

- The failing scenarios no longer crash, duplicate side effects or act below the confidence threshold.
- Retries are bounded and only wrap retry-safe operations; timeouts are set.
- Failures surface as explicit errors or escalations, never as fabricated success.
- Legitimate requests complete with unchanged results and no added duplicates.
