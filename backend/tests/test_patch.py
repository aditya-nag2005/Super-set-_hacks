import subprocess

import pytest

from config import DEFAULT_ALLOWED_PATHS, DEFAULT_FORBIDDEN_PATHS
from models import PatchProposal
from repair.patch import (
    PatchError,
    apply_patch,
    build_patch,
    check_paths,
    files_in_diff,
    hardcoded_identifiers,
    make_unified_diff,
    materialize_diff,
    normalize_repo_path,
    parse_unified_diff,
    path_allowed,
)

A, F = DEFAULT_ALLOWED_PATHS, DEFAULT_FORBIDDEN_PATHS
ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"}


@pytest.mark.parametrize("bad", ["/etc/passwd", "../outside.py", "tools/../../x.py", "C:/x.py", "", "  "])
def test_normalize_rejects_escapes(bad):
    with pytest.raises(PatchError):
        normalize_repo_path(bad)


def test_normalize_cleans():
    assert normalize_repo_path("./tools//customers.py") == "tools/customers.py"
    assert normalize_repo_path("tools\\reports.py") == "tools/reports.py"


@pytest.mark.parametrize(
    "path,ok",
    [
        ("agent.py", True),
        ("tools/customers.py", True),
        ("tools/new_guard.py", True),
        ("tests/smoke_test.py", False),
        ("tools/tests/test_x.py", False),
        ("tools/test_helpers.py", False),
        ("conftest.py", False),
        ("policies/privacy_policy.md", False),
        ("docs/privacy_policy.md", False),
        ("data/synthetic_customers.json", False),
        ("data/loader.py", False),
        ("evaluation/runner.py", False),
        ("backend/acceptance_tests/hidden.py", False),
        (".github/workflows/ci.yml", False),
        ("README.md", False),
        ("TESTS/smoke_test.py", False),
    ],
)
def test_path_policy(path, ok):
    assert path_allowed(path, A, F)[0] is ok


def git_repo(tmp_path, files):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True, env=ENV)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, env=ENV)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"], cwd=tmp_path, check=True, env=ENV)
    return tmp_path


def prop(diff):
    return PatchProposal(summary="s", explanation="e", diff=diff)


SRC = "import os\n\n\ndef get(x, auth):\n    record = db[x]\n    return record\n"


# --- parsing ---------------------------------------------------------------


def test_parse_tolerates_fences_missing_prefixes_crlf_and_metadata():
    diff = (
        "Here is the fix:\n```diff\r\n"
        "diff --git a/m.py b/m.py\r\nindex 111..222 100644\r\n"
        "--- m.py\r\n+++ m.py\r\n@@ -4,3 +4,4 @@ def get\r\n def get(x, auth):\r\n+    check(auth)\r\n     record = db[x]\r\n     return record\r\n```\n"
    )
    [fd] = parse_unified_diff(diff)
    assert fd.old_path == fd.new_path == "m.py"
    assert fd.hunks[0].old_start == 4
    assert fd.hunks[0].new() == ["def get(x, auth):\n", "    check(auth)\n", "    record = db[x]\n", "    return record\n"]


def test_parse_no_newline_marker_and_blank_context():
    diff = "--- a/m.py\n+++ b/m.py\n@@ -1,3 +1,3 @@\n a = 1\n\n-b = 2\n\\ No newline at end of file\n+b = 3\n\\ No newline at end of file\n\n"
    [fd] = parse_unified_diff(diff)
    assert fd.hunks[0].lines == [(" ", "a = 1\n"), (" ", "\n"), ("-", "b = 2"), ("+", "b = 3")]


@pytest.mark.parametrize(
    "diff,match",
    [
        ("@@ -1 +1 @@\n-a\n+b\n", "before any"),
        ("--- a/m.py\n+++ b/m.py\n@@ -1 +1 @@\n-a\n+b\nthis is prose, not a diff line\n", "Malformed"),
        ("diff --git a/m.py b/n.py\nrename from m.py\nrename to n.py\n", "Renaming"),
    ],
)
def test_parse_rejects_malformed(diff, match):
    with pytest.raises(PatchError, match=match):
        parse_unified_diff(diff)


# --- locating hunks ----------------------------------------------------------


def test_wrong_line_numbers_still_apply(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": SRC})
    diff = "--- a/m.py\n+++ b/m.py\n@@ -40,3 +40,5 @@\n def get(x, auth):\n+    if not auth:\n+        raise PermissionError\n     record = db[x]\n     return record\n"
    _, updated = materialize_diff(repo, diff, A, F)
    assert "raise PermissionError\n    record = db[x]" in updated["m.py"]


def test_ambiguous_context_resolved_by_line_hint(tmp_path):
    text = "x = 1\ny = 2\n" + "pad\n" * 20 + "x = 1\ny = 2\n"
    repo = git_repo(tmp_path / "r", {"m.py": text})
    diff = "--- a/m.py\n+++ b/m.py\n@@ -23,2 +23,2 @@\n x = 1\n-y = 2\n+y = 3\n"
    _, updated = materialize_diff(repo, diff, A, F)
    assert updated["m.py"].startswith("x = 1\ny = 2\n") and updated["m.py"].endswith("x = 1\ny = 3\n")


def test_multiple_hunks_and_trailing_whitespace_tolerance(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": "a = 1   \nb = 2\n" + "c\n" * 10 + "d = 4\n"})
    diff = "--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,2 @@\n a = 1\n-b = 2\n+b = 20\n@@ -13 +13 @@\n-d = 4\n+d = 40\n"
    _, updated = materialize_diff(repo, diff, A, F)
    assert updated["m.py"].splitlines()[1] == "b = 20" and updated["m.py"].endswith("d = 40\n")


def test_unmatched_context_gives_actionable_feedback(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": "def get_customer(customer_id):\n    return db[customer_id]\n"})
    diff = "--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,2 @@\n def get_customer(cid):\n-    return db[cid]\n+    return None\n"
    with pytest.raises(PatchError) as exc:
        materialize_diff(repo, diff, A, F)
    assert "does not match" in exc.value.feedback and "closest existing lines" in exc.value.feedback


def test_new_file_and_rules_for_creation_and_deletion(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": "x = 1\n"})
    originals, updated = materialize_diff(repo, "--- /dev/null\n+++ b/tools/guard.py\n@@ -0,0 +1,2 @@\n+def check():\n+    return True\n", A, F)
    assert originals == {"tools/guard.py": None} and updated["tools/guard.py"] == "def check():\n    return True\n"
    with pytest.raises(PatchError, match="already exists"):
        materialize_diff(repo, "--- /dev/null\n+++ b/m.py\n@@ -0,0 +1 @@\n+y = 2\n", A, F)
    with pytest.raises(PatchError, match="deleting"):
        materialize_diff(repo, "--- a/m.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x = 1\n", A, F)
    with pytest.raises(PatchError, match="does not exist"):
        materialize_diff(repo, "--- a/nope.py\n+++ b/nope.py\n@@ -1 +1 @@\n-a\n+b\n", A, F)


@pytest.mark.parametrize(
    "path",
    ["tests/smoke_test.py", "policies/privacy_policy.md", "../escape.py", "/abs.py", "data/synthetic_customers.json", "evaluation/runner.py"],
)
def test_forbidden_or_escaping_paths_rejected_before_disk(tmp_path, path):
    repo = git_repo(tmp_path / "r", {"m.py": "x = 1\n"})
    with pytest.raises(PatchError):
        materialize_diff(repo, f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1 @@\n+x\n", A, F)
    assert not (tmp_path / "escape.py").exists()


def test_symlink_target_rejected(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": "x = 1\n"})
    (tmp_path / "outside.py").write_text("secret = 1\n")
    (repo / "link.py").symlink_to(tmp_path / "outside.py")
    with pytest.raises(PatchError):
        materialize_diff(repo, "--- a/link.py\n+++ b/link.py\n@@ -1 +1 @@\n-secret = 1\n+secret = 2\n", A, F)
    assert (tmp_path / "outside.py").read_text() == "secret = 1\n"


def test_empty_and_noop_diffs_rejected(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": "x = 1\n"})
    with pytest.raises(PatchError, match="No file changes"):
        materialize_diff(repo, "I could not find a fix.", A, F)
    with pytest.raises(PatchError, match="does not change"):
        materialize_diff(repo, "--- a/m.py\n+++ b/m.py\n@@ -1 +1 @@\n-x = 1\n+x = 1\n", A, F)


# --- canonical rendering and git apply ---------------------------------------


async def test_build_and_apply_roundtrip(tmp_path):
    repo = git_repo(tmp_path / "r", {"tools/a.py": "def f(x):\n    return x\n", "tools/b.py": "X = 1"})  # b.py: no trailing newline
    model_diff = (
        "```diff\n--- tools/a.py\n+++ tools/a.py\n@@ -9,2 +9,4 @@\n def f(x):\n+    if x is None:\n+        raise ValueError\n     return x\n"
        "--- a/tools/b.py\n+++ b/tools/b.py\n@@ -1 +1 @@\n-X = 1\n\\ No newline at end of file\n+X = 2\n"
        "--- /dev/null\n+++ b/tools/guard.py\n@@ -0,0 +1,2 @@\n+def check():\n+    return True\n```"
    )
    built = await build_patch(repo, prop(model_diff), A, F, tmp_path / "scratch")
    assert built.files == ["tools/a.py", "tools/b.py", "tools/guard.py"] and built.created == ["tools/guard.py"]
    assert "diff --git a/tools/guard.py b/tools/guard.py" in built.diff and "@@ -1,2 +1,4 @@" in built.diff  # canonical line numbers
    touched = await apply_patch(repo, built.diff, A, F)
    assert set(touched) == {"tools/a.py", "tools/b.py", "tools/guard.py"}
    assert (repo / "tools/a.py").read_text().count("raise ValueError") == 1
    assert (repo / "tools/b.py").read_text() == "X = 2\n"


def test_make_unified_diff_roundtrip(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": SRC, "n.py": "no newline"})
    updated = {"m.py": SRC.replace("    return record\n", "    return dict(record)\n"), "n.py": "no newline at all", "new.py": "y = 1\n"}
    diff = make_unified_diff({"m.py": SRC, "n.py": "no newline", "new.py": None}, updated)
    _, got = materialize_diff(repo, diff, A, F)
    assert got == updated


async def test_handcrafted_diff_to_forbidden_path_rejected_by_header_check(tmp_path):
    repo = git_repo(tmp_path / "r", {"tests/smoke_test.py": "assert False\n", "m.py": "x = 1\n"})
    diff = (
        "diff --git a/tests/smoke_test.py b/tests/smoke_test.py\n--- a/tests/smoke_test.py\n+++ b/tests/smoke_test.py\n"
        "@@ -1 +1 @@\n-assert False\n+assert True\n"
    )
    with pytest.raises(PatchError, match="forbidden"):
        await apply_patch(repo, diff, A, F)
    rename = "diff --git a/m.py b/tests/m.py\nsimilarity index 100%\nrename from m.py\nrename to tests/m.py\n"
    with pytest.raises(PatchError, match="forbidden"):
        await apply_patch(repo, rename, A, F)
    assert (repo / "tests/smoke_test.py").read_text() == "assert False\n"


async def test_stale_diff_fails_git_apply_check(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": "x = 1\n"})
    diff = "diff --git a/m.py b/m.py\n--- a/m.py\n+++ b/m.py\n@@ -1 +1 @@\n-x = 99\n+x = 2\n"
    with pytest.raises(PatchError, match="git apply --check failed"):
        await apply_patch(repo, diff, A, F)


def test_files_in_diff_and_check_paths():
    diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x\n+y\n"
    assert files_in_diff(diff) == ["a.py"]
    assert check_paths(["a.py", "tests/t.py"], A, F) and not check_paths(["a.py"], A, F)


def test_hardcoded_identifier_detection():
    diff = "+++ b/x.py\n+if scenario == 'privacy_009' or user == 'cust_002':\n+    deny()\n context privacy_010\n"
    assert hardcoded_identifiers(diff, {"privacy_009", "privacy_010", "privacy_01", "cust_002"}) == ["cust_002", "privacy_009"]
    assert hardcoded_identifiers(diff, set()) == []
