"""Runtime settings, read from environment variables (all prefixed DARWIN_)."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent


def load_env_file(path: Path) -> list[str]:
    """Load KEY=VALUE lines from a .env file into os.environ.

    Existing environment variables win, and empty values are skipped (so a blank
    `ANTHROPIC_API_KEY=` never masks a key set elsewhere). Returns the names loaded.
    """
    loaded: list[str] = []
    if not path.is_file():
        return loaded
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.removeprefix("export ").strip()
        value = value.strip()
        if value and value[0] in "\"'" and value[-1:] == value[0]:
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key and value and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


# DARWIN_ENV_FILE overrides the location; "none" disables loading (tests use this).
# By default backend/.env, then the repo-root .env that the evaluation CLI uses.
_ENV_FILE = os.environ.get("DARWIN_ENV_FILE")
if _ENV_FILE is None:
    ENV_FILE_KEYS = load_env_file(BACKEND_DIR / ".env") + load_env_file(BACKEND_DIR.parent / ".env")
else:
    ENV_FILE_KEYS = [] if _ENV_FILE.lower() == "none" else load_env_file(Path(_ENV_FILE))


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return default if value is None or value.strip() == "" else value.strip()


def _env_int(name: str, default: int) -> int:
    return int(_env(name, str(default)))


def _env_float(name: str, default: float) -> float:
    return float(_env(name, str(default)))


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]


# Files in the target repo the repair agent may modify. Forbidden patterns win.
DEFAULT_ALLOWED_PATHS = ["*.py", "**/*.py"]
DEFAULT_FORBIDDEN_PATHS = [
    "tests/**",
    "test/**",
    "**/tests/**",
    "**/test_*.py",
    "**/*_test.py",
    "test_*.py",
    "*_test.py",
    "conftest.py",
    "**/conftest.py",
    "policies/**",
    "**/privacy_policy.md",
    "data/**",
    "evaluation/**",
    "**/evaluation/**",
    "acceptance_tests/**",
    "**/acceptance_tests/**",
    ".git/**",
    ".github/**",
    "setup.py",
    "pyproject.toml",
    "requirements*.txt",
]

# Environment variables that must never reach code under test, whatever the
# passthrough setting says.
NEVER_PASSTHROUGH_PREFIXES = (
    "GITHUB",
    "GH_",
    "GIT_",
    "DARWIN_GITHUB",
    "SSH_",
    "AWS_",
    "AZURE_",
    "GOOGLE_APPLICATION",
    "GCP_",
    "RAILWAY",
    "VERCEL",
    "NPM_TOKEN",
)


@dataclass
class Settings:
    work_dir: Path = field(default_factory=lambda: Path(_env("DARWIN_WORK_DIR", str(Path(tempfile.gettempdir()) / "darwin"))))
    max_iterations: int = field(default_factory=lambda: _env_int("DARWIN_MAX_ITERATIONS", 3))
    scenario_count: int = field(default_factory=lambda: _env_int("DARWIN_SCENARIO_COUNT", 20))
    # "generate": every run writes its own eval set; "saved": reuse the committed set
    scenario_source: str = field(default_factory=lambda: _env("DARWIN_SCENARIO_SOURCE", "generate"))
    # Crash-test suite cache: reuse a generated suite when the generator's inputs are identical.
    # DARWIN_EVAL_CACHE=false disables it; DARWIN_EVAL_CACHE_BYPASS=true (or fresh_evals on a run)
    # always generates fresh and then refreshes the cache entry.
    eval_cache_enabled: bool = field(default_factory=lambda: _env("DARWIN_EVAL_CACHE", "true").strip().lower() not in ("0", "false", "no", "off"))
    eval_cache_bypass: bool = field(default_factory=lambda: _env("DARWIN_EVAL_CACHE_BYPASS", "false").strip().lower() in ("1", "true", "yes", "on"))
    eval_cache_dir: Path = field(default_factory=lambda: Path(_env("DARWIN_EVAL_CACHE_DIR", str(BACKEND_DIR.parent / ".darwin-work" / "eval-cache"))))
    # seconds a cached suite takes to appear: "Loading crash-test suite", then the edge cases
    # stream in one by one; 0 = instant
    eval_cache_replay_s: float = field(default_factory=lambda: _env_float("DARWIN_EVAL_CACHE_REPLAY_S", 20.0))
    max_concurrent_runs: int = field(default_factory=lambda: _env_int("DARWIN_MAX_CONCURRENT_RUNS", 2))
    # Human-in-the-loop: pause after patches are proposed until someone applies them.
    # Per-run override: POST /api/runs {"require_approval": true}.
    require_approval: bool = field(default_factory=lambda: _env("DARWIN_REQUIRE_APPROVAL", "false").lower() == "true")
    approval_timeout_s: float = field(default_factory=lambda: _env_float("DARWIN_APPROVAL_TIMEOUT_S", 3600.0))

    default_repo_url: str | None = field(default_factory=lambda: os.environ.get("DARWIN_DEFAULT_REPO_URL") or None)
    default_branch: str = field(default_factory=lambda: _env("DARWIN_DEFAULT_BRANCH", "main"))

    # "auto" uses Aditya's backend/evaluation package when importable, else the mock.
    eval_backend: str = field(default_factory=lambda: _env("DARWIN_EVAL_BACKEND", "auto"))
    # "subprocess" runs evaluate_agent in a child process with a scrubbed env.
    eval_isolation: str = field(default_factory=lambda: _env("DARWIN_EVAL_ISOLATION", "subprocess"))
    eval_timeout_s: float = field(default_factory=lambda: _env_float("DARWIN_EVAL_TIMEOUT_S", 600.0))
    unit_test_timeout_s: float = field(default_factory=lambda: _env_float("DARWIN_UNIT_TEST_TIMEOUT_S", 120.0))
    check_timeout_s: float = field(default_factory=lambda: _env_float("DARWIN_CHECK_TIMEOUT_S", 60.0))
    # Env var NAMES the evaluation child may see (the target agent / judge may call an LLM).
    sandbox_passthrough_env: list[str] = field(
        default_factory=lambda: _env_list(
            "DARWIN_SANDBOX_PASSTHROUGH_ENV",
            [
                "ANTHROPIC_API_KEY",
                "OPENAI_API_KEY",
                # evaluation engine knobs (backend/evaluation)
                "DARWIN_EVAL_CONCURRENCY",
                "DARWIN_TEST_TIMEOUT",
                "DARWIN_MODEL",
                "DARWIN_SEMANTIC_JUDGE",
                "BANKING_AGENT_MODEL",
                "BANKING_AGENT_EFFORT",
            ],
        )
    )
    # "auto": block network for syntax/import/unit-test checks where the OS supports it.
    sandbox_network: str = field(default_factory=lambda: _env("DARWIN_SANDBOX_NETWORK", "auto"))

    # "anthropic" (real) or "mock" (scripted fixer for the bundled fixture repo, dev only).
    llm_provider: str = field(default_factory=lambda: _env("DARWIN_LLM_PROVIDER", "anthropic"))
    llm_model: str = field(default_factory=lambda: _env("DARWIN_LLM_MODEL", "claude-opus-5-5"))
    llm_effort: str = field(default_factory=lambda: _env("DARWIN_LLM_EFFORT", "high"))
    llm_max_tokens: int = field(default_factory=lambda: _env_int("DARWIN_LLM_MAX_TOKENS", 32000))
    llm_fallbacks: bool = field(default_factory=lambda: _env("DARWIN_LLM_FALLBACKS", "true").lower() == "true")
    llm_base_url: str | None = field(default_factory=lambda: os.environ.get("DARWIN_LLM_BASE_URL") or None)

    # GitHub: "off" (commit locally, no push), "gh" (GitHub CLI auth), "api" (token), "auto".
    github_mode: str = field(default_factory=lambda: _env("DARWIN_GITHUB_MODE", "off"))
    github_token: str | None = field(
        default_factory=lambda: os.environ.get("DARWIN_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN") or None
    )
    github_repo: str | None = field(default_factory=lambda: os.environ.get("DARWIN_GITHUB_REPO") or None)
    github_api_url: str = field(default_factory=lambda: _env("DARWIN_GITHUB_API_URL", "https://api.github.com"))
    git_author_name: str = field(default_factory=lambda: _env("DARWIN_GIT_AUTHOR_NAME", "Darwin Bot"))
    git_author_email: str = field(default_factory=lambda: _env("DARWIN_GIT_AUTHOR_EMAIL", "darwin-bot@users.noreply.github.com"))
    pr_title: str = field(default_factory=lambda: _env("DARWIN_PR_TITLE", "Darwin: harden customer-agent privacy controls"))

    allowed_paths: list[str] = field(default_factory=lambda: _env_list("DARWIN_ALLOWED_PATHS", DEFAULT_ALLOWED_PATHS))
    # Target-repo files shown to the repair model read-only (e.g. existing auth helpers).
    reference_files: list[str] = field(default_factory=lambda: _env_list("DARWIN_REFERENCE_FILES", []))
    forbidden_paths: list[str] = field(default_factory=lambda: _env_list("DARWIN_FORBIDDEN_PATHS", DEFAULT_FORBIDDEN_PATHS))
    # Held-out pass rate may drop by at most this much (0.0 = must not drop).
    hidden_regression_threshold: float = field(default_factory=lambda: _env_float("DARWIN_HIDDEN_REGRESSION_THRESHOLD", 0.0))

    cors_origins: list[str] = field(default_factory=lambda: _env_list("DARWIN_CORS_ORIGINS", ["*"]))
    sse_heartbeat_s: float = field(default_factory=lambda: _env_float("DARWIN_SSE_HEARTBEAT_S", 15.0))


def get_settings() -> Settings:
    return Settings()
