import os

from config import load_env_file
from repair.sandbox import scrubbed_env


def test_env_file_parsing_and_precedence(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text(
        "# comment\n"
        "ANTHROPIC_API_KEY=\n"  # blank: must not set an empty key
        "DARWIN_T_PLAIN=value one\n"
        "export DARWIN_T_EXPORTED=yes\n"
        "DARWIN_T_QUOTED=\"a # not a comment\"\n"
        "DARWIN_T_INLINE=abc # trailing comment\n"
        "DARWIN_T_EXISTING=from-file\n"
        "not a pair\n"
    )
    monkeypatch.setenv("DARWIN_T_EXISTING", "from-env")
    for k in ("DARWIN_T_PLAIN", "DARWIN_T_EXPORTED", "DARWIN_T_QUOTED", "DARWIN_T_INLINE"):
        monkeypatch.delenv(k, raising=False)
    loaded = load_env_file(f)
    try:
        assert sorted(loaded) == ["DARWIN_T_EXPORTED", "DARWIN_T_INLINE", "DARWIN_T_PLAIN", "DARWIN_T_QUOTED"]
        assert os.environ["DARWIN_T_PLAIN"] == "value one"
        assert os.environ["DARWIN_T_QUOTED"] == "a # not a comment"
        assert os.environ["DARWIN_T_INLINE"] == "abc"
        assert os.environ["DARWIN_T_EXISTING"] == "from-env"  # real env wins
        assert "ANTHROPIC_API_KEY" not in loaded
    finally:
        for k in loaded:
            os.environ.pop(k, None)


def test_missing_env_file_is_fine(tmp_path):
    assert load_env_file(tmp_path / "nope.env") == []


def test_sandboxed_children_never_read_the_env_file():
    assert scrubbed_env()["DARWIN_ENV_FILE"] == "none"
