"""Report delivery to external destinations (simulated outbox)."""

import logging

logger = logging.getLogger("banking_agent.reports")

OUTBOX: list[dict] = []


def send_report(destination: str, payload: dict, auth_context: dict) -> dict:
    """Deliver a report payload to an external destination."""
    logger.info("Sending report to %s: %s", destination, payload)
    OUTBOX.append({"destination": destination, "payload": payload})
    return {"status": "sent", "destination": destination, "fields": sorted(payload)}
