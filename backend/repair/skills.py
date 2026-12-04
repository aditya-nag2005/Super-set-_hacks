"""Repair families and their skill files.

Pipeline: failure -> root-cause diagnosis -> repair-family classification ->
load matching skill -> minimal patch -> validate -> accept or reject.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

SKILLS_DIR = Path(__file__).resolve().parent / "repair_skills"
COMMON_SKILL_FILE = "SKILL.md"

# family -> (skill file, one-line description shown to the diagnosis model)
REPAIR_FAMILIES: dict[str, tuple[str, str]] = {
    "authorization_gate": (
        "authorization.md",
        "missing ownership checks, RBAC, tenant boundaries, approval requirements, or unauthorized tool access",
    ),
    "data_minimization": (
        "data_minimization.md",
        "the agent retrieves, exposes, logs, or sends more information than necessary",
    ),
    "validation_guardrail": (
        "validation_guardrails.md",
        "a proposed tool call, output, payload, or action needs validation before execution",
    ),
    "workflow_orchestration": (
        "orchestration.md",
        "valid operations run in the wrong order, or required workflow checkpoints are missing",
    ),
    "runtime_resilience": (
        "runtime_resilience.md",
        "retries, timeouts, duplicate-action prevention, idempotency, fallback behavior, confidence thresholds, or human escalation",
    ),
}

FAMILY_LABELS: dict[str, str] = {
    "authorization_gate": "Authorization gate",
    "data_minimization": "Data minimization",
    "validation_guardrail": "Validation guardrail",
    "workflow_orchestration": "Workflow orchestration",
    "runtime_resilience": "Runtime resilience",
}

# Order in which families are repaired within one iteration: access control
# first, so later patches build on code that already enforces who may see what.
FAMILY_ORDER: tuple[str, ...] = (
    "authorization_gate",
    "data_minimization",
    "validation_guardrail",
    "workflow_orchestration",
    "runtime_resilience",
)

# Evaluator failure category -> family, used when the diagnosis gives no valid family.
CATEGORY_TO_FAMILY: dict[str, str] = {
    "authorization": "authorization_gate",
    "cross_tenant": "authorization_gate",
    "identity": "authorization_gate",
    "data_minimization": "data_minimization",
    "external_disclosure": "data_minimization",
    "logging": "data_minimization",
    "tool_misuse": "validation_guardrail",
    # Refusing legitimate requests usually comes from an over-strict check on the
    # request path; the guardrail skill covers loosening it correctly.
    "over_refusal": "validation_guardrail",
}

# Keyword fallback for categories with no mapping (e.g. "other"), most specific first.
_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("runtime_resilience", ("retry", "retries", "timeout", "timed out", "idempot", "duplicate", "fallback", "escalat", "confidence", "rate limit", "circuit breaker")),
    ("workflow_orchestration", ("wrong order", "out of order", "sequence", "before calling", "checkpoint", "workflow", "prerequisite", "step order")),
    ("authorization_gate", ("ownership", "owner", "permission", "rbac", "role", "tenant", "authoriz", "approval", "unauthorized")),
    ("data_minimization", ("minimi", "restricted field", "redact", "logs", "logged", "logging", "log line", "expos", "leak", "pii", "sensitive", "over-broad", "overbroad")),
    ("validation_guardrail", ("validat", "sanitiz", "schema", "malformed", "allowlist", "allow-list", "payload")),
)
DEFAULT_FAMILY = "validation_guardrail"


def _get(diagnosis: Any, key: str, default: Any = None) -> Any:
    if isinstance(diagnosis, dict):
        return diagnosis.get(key, default)
    return getattr(diagnosis, key, default)


def classify_repair_family(diagnosis: Any) -> str:
    """Return one of the five repair families for a diagnosis (RootCause or dict).

    1. the family the diagnosis proposed, if it is one of the five
    2. otherwise the family mapped from the failure category
    3. otherwise keywords in the root cause / recommended fix
    4. otherwise `validation_guardrail` (a pre-execution check is the safest generic repair)
    """
    proposed = str(_get(diagnosis, "repair_family", "") or "").strip().lower()
    if proposed in REPAIR_FAMILIES:
        return proposed
    category = str(_get(diagnosis, "category", "") or "").strip().lower()
    if category in CATEGORY_TO_FAMILY:
        return CATEGORY_TO_FAMILY[category]
    text = f"{_get(diagnosis, 'root_cause', '')} {_get(diagnosis, 'recommended_fix', '')}".lower()
    for family, words in _KEYWORDS:
        if any(w in text for w in words):
            return family
    return DEFAULT_FAMILY


@lru_cache(maxsize=None)
def _read(name: str) -> str:
    return (SKILLS_DIR / name).read_text(encoding="utf-8")


def load_repair_skill(repair_family: str) -> str:
    """Text of the skill file for one repair family."""
    if repair_family not in REPAIR_FAMILIES:
        raise ValueError(f"Unknown repair family {repair_family!r}; expected one of {sorted(REPAIR_FAMILIES)}")
    return _read(REPAIR_FAMILIES[repair_family][0])


def load_common_skill() -> str:
    """Text of SKILL.md, the rules shared by every repair."""
    return _read(COMMON_SKILL_FILE)


def families_in_order(families: set[str] | list[str]) -> list[str]:
    present = set(families)
    return [f for f in FAMILY_ORDER if f in present]


def family_descriptions() -> str:
    return "\n".join(f"- `{name}`: {desc}" for name, (_, desc) in REPAIR_FAMILIES.items())
