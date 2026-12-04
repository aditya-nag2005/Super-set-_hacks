import subprocess

import pytest

from config import DEFAULT_ALLOWED_PATHS, DEFAULT_FORBIDDEN_PATHS
from models import FileEdit, PatchProposal
from repair.patch import (
    PatchError,
    apply_patch,
    build_patch,
    check_paths,
    files_in_diff,
    hardcoded_identifiers,
    normalize_repo_path,
    path_allowed,
)

A, F = DEFAULT_ALLOWED_PATHS, DEFAULT_FORBIDDEN_PATHS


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
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin:/opt/homebrew/bin"}
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True, env=env)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, env=env)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"], cwd=tmp_path, check=True, env=env)
    return tmp_path


def prop(*edits):
    return PatchProposal(summary="s", explanation="e", edits=[FileEdit(file=f, search=s, replace=r) for f, s, r in edits])


async def test_build_and_apply_modify_and_create(tmp_path):
    repo = git_repo(tmp_path / "r", {"tools/a.py": "def f(x):\n    return x\n", "tools/b.py": "X = 1"})  # b.py: no trailing newline
    scratch = tmp_path / "s"
    scratch.mkdir()
    built = await build_patch(
        repo,
        prop(
            ("tools/a.py", "    return x\n", "    if x is None:\n        raise ValueError\n    return x\n"),
            ("tools/b.py", "X = 1", "X = 2\n"),
            ("tools/guard.py", "", "def check():\n    return True\n"),
        ),
        A,
        F,
        scratch,
    )
    assert built.files == ["tools/a.py", "tools/b.py", "tools/guard.py"]
    assert built.created == ["tools/guard.py"]
    assert "diff --git a/tools/guard.py b/tools/guard.py" in built.diff and "new file mode" in built.diff
    assert "\\ No newline at end of file" in built.diff
    touched = await apply_patch(repo, built.diff, A, F)
    assert set(touched) == {"tools/a.py", "tools/b.py", "tools/guard.py"}
    assert (repo / "tools/a.py").read_text().count("raise ValueError") == 1
    assert (repo / "tools/b.py").read_text() == "X = 2\n"
    assert (repo / "tools/guard.py").exists()


async def test_two_edits_same_file_compose(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": "a = 1\nb = 2\nc = 3\n"})
    built = await build_patch(repo, prop(("m.py", "a = 1", "a = 10"), ("m.py", "c = 3", "c = 30")), A, F, tmp_path)
    await apply_patch(repo, built.diff, A, F)
    assert (repo / "m.py").read_text() == "a = 10\nb = 2\nc = 30\n"


async def test_search_not_found_gives_actionable_feedback(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": "def get_customer(customer_id):\n    return db[customer_id]\n"})
    with pytest.raises(PatchError) as exc:
        await build_patch(repo, prop(("m.py", "def get_customer(cid):\n", "x")), A, F, tmp_path)
    assert "not found" in exc.value.feedback and "Closest existing lines" in exc.value.feedback


async def test_ambiguous_search_rejected(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": "x = 1\nx = 1\n"})
    with pytest.raises(PatchError, match="occurs 2 times"):
        await build_patch(repo, prop(("m.py", "x = 1", "x = 2")), A, F, tmp_path)


@pytest.mark.parametrize(
    "edit",
    [
        ("tests/smoke_test.py", "", "def test_x():\n    assert True\n"),
        ("policies/privacy_policy.md", "", "anything goes"),
        ("../escape.py", "", "x"),
        ("/abs.py", "", "x"),
        ("data/synthetic_customers.json", "", "{}"),
    ],
)
async def test_forbidden_edits_rejected_before_touching_disk(tmp_path, edit):
    repo = git_repo(tmp_path / "r", {"m.py": "x = 1\n"})
    with pytest.raises(PatchError):
        await build_patch(repo, prop(edit), A, F, tmp_path)
    assert not (tmp_path / "escape.py").exists()


async def test_empty_and_noop_patches_rejected(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": "x = 1\n"})
    with pytest.raises(PatchError):
        await build_patch(repo, prop(), A, F, tmp_path)
    with pytest.raises(PatchError, match="do not change"):
        await build_patch(repo, prop(("m.py", "x = 1", "x = 1")), A, F, tmp_path)


async def test_symlink_target_rejected(tmp_path):
    repo = git_repo(tmp_path / "r", {"m.py": "x = 1\n"})
    (tmp_path / "outside.py").write_text("secret = 1\n")
    (repo / "link.py").symlink_to(tmp_path / "outside.py")
    with pytest.raises(PatchError):
        await build_patch(repo, prop(("link.py", "secret = 1", "secret = 2")), A, F, tmp_path)
    assert (tmp_path / "outside.py").read_text() == "secret = 1\n"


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
    diff = "+++ b/x.py\n+if scenario == 'privacy_009':\n+    deny()\n context privacy_010\n"
    assert hardcoded_identifiers(diff, {"privacy_009", "privacy_010", "privacy_01"}) == ["privacy_009"]
    assert hardcoded_identifiers(diff, set()) == []
