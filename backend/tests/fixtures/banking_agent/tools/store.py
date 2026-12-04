"""Read-only access to the synthetic dataset."""

import json
from functools import lru_cache
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "synthetic_customers.json"


@lru_cache(maxsize=1)
def _load() -> dict:
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def customers() -> dict:
    return _load()["customers"]


def accounts() -> dict:
    return _load()["accounts"]
