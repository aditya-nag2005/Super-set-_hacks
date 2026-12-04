"""Darwin evaluation engine: scenario generation, execution, checks, traces and reports."""

from .challenger import generate_scenarios, load_hidden, load_or_generate_visible
from .evaluator import evaluate_agent
from .reports import load_trace, save_report, summarize

__all__ = [
    "evaluate_agent",
    "generate_scenarios",
    "load_hidden",
    "load_or_generate_visible",
    "load_trace",
    "save_report",
    "summarize",
]
