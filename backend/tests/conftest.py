from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Tests never read backend/.env (it may hold a real API key); set before importing config.
os.environ["DARWIN_ENV_FILE"] = "none"

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from config import Settings  # noqa: E402
from scripts.make_fixture_repo import make_fixture_repo  # noqa: E402

FIXTURE_DIR = BACKEND / "tests" / "fixtures" / "banking_agent"


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    # Tests must never pick up real credentials or publish anywhere.
    for key in list(os.environ):
        if (key.startswith("DARWIN_") and key != "DARWIN_ENV_FILE") or key in ("GITHUB_TOKEN", "GH_TOKEN", "ANTHROPIC_API_KEY"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DARWIN_GITHUB_MODE", "off")


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings()
    s.work_dir = tmp_path / "work"
    s.llm_provider = "mock"
    s.github_mode = "off"
    s.eval_backend = "mock"
    s.eval_isolation = "subprocess"
    s.eval_timeout_s = 120
    s.eval_cache_enabled = False  # cache tests switch it on explicitly
    s.eval_cache_bypass = False
    s.eval_cache_dir = tmp_path / "eval-cache"
    s.eval_cache_replay_s = 0.0
    return s


@pytest.fixture
def fixture_repo(tmp_path) -> Path:
    """Working repo + bare remote; the bare remote is what Darwin clones from."""
    make_fixture_repo(tmp_path / "banking-agent", bare_remote=tmp_path / "remote.git")
    return tmp_path / "remote.git"


@pytest.fixture
def fixture_checkout(tmp_path) -> Path:
    return make_fixture_repo(tmp_path / "checkout")
