import os
import sys
import time

import pytest

from repair import sandbox


def test_scrubbed_env_never_passes_credentials(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_should_not_leak")
    monkeypatch.setenv("GH_TOKEN", "gho_should_not_leak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws")
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "tok")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    env = sandbox.scrubbed_env(["GITHUB_TOKEN", "GH_TOKEN", "AWS_SECRET_ACCESS_KEY", "SOME_SERVICE_TOKEN", "ANTHROPIC_API_KEY"], extra={"GIT_ASKPASS": "x"})
    for key in ("GITHUB_TOKEN", "GH_TOKEN", "AWS_SECRET_ACCESS_KEY", "SOME_SERVICE_TOKEN", "GIT_ASKPASS"):
        assert key not in env
    assert env["ANTHROPIC_API_KEY"] == "sk-ant-test"  # explicitly allowed for the agent under test
    assert env["HOME"] != os.environ.get("HOME")


async def test_child_process_cannot_see_github_token(monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_should_not_leak")
    env = sandbox.scrubbed_env([])
    res = await sandbox.run_command([sys.executable, "-c", "import os; print(sorted(os.environ))"], tmp_path, env=env)
    assert res.ok and "GITHUB_TOKEN" not in res.stdout


async def test_timeout_kills_whole_process_group(tmp_path):
    marker = tmp_path / "grandchild_alive"
    grandchild = tmp_path / "grandchild.py"
    grandchild.write_text(f"import time\ntime.sleep(3)\nopen({str(marker)!r}, 'w').write('x')\n")
    script = f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, {str(grandchild)!r}])\ntime.sleep(30)\n"
    started = time.monotonic()
    res = await sandbox.run_command([sys.executable, "-c", script], tmp_path, env=sandbox.scrubbed_env(), timeout_s=1.0)
    assert res.timed_out and not res.ok
    assert time.monotonic() - started < 10
    time.sleep(3.5)
    assert not marker.exists(), "grandchild survived the timeout"


@pytest.mark.skipif(not sandbox.network_sandbox_available(), reason="network sandbox only on macOS")
async def test_network_denied_for_checks(tmp_path):
    code = "import socket\ntry:\n    socket.create_connection(('1.1.1.1', 80), timeout=3); print('OPEN')\nexcept OSError as e:\n    print('BLOCKED')\n"
    res = await sandbox.run_command([sys.executable, "-c", code], tmp_path, env=sandbox.scrubbed_env(), deny_network=True)
    assert "BLOCKED" in res.stdout


async def test_workspace_clone_worktree_commit(settings, fixture_repo):
    wm = sandbox.WorkspaceManager(settings)
    ws = await wm.prepare("run_test", str(fixture_repo), "main")
    assert (ws.base / "agent.py").exists() and len(ws.base_sha) == 40
    wt = await wm.create_worktree(ws, "iter_1", ws.base_sha)
    (wt / "tools" / "customers.py").write_text("# changed\n")
    (wt / "scratch.log").write_text("untracked")
    assert await wm.changed_tracked_files(wt) == ["tools/customers.py"]
    sha = await wm.commit(wt, ["tools/customers.py"], "iteration 1")
    assert sha != ws.base_sha
    wt2 = await wm.create_worktree(ws, "iter_2", sha)
    assert (wt2 / "tools" / "customers.py").read_text() == "# changed\n"
    assert not (wt2 / "scratch.log").exists()
    # base clone stays pristine
    assert (await sandbox.git(ws.base, "status", "--porcelain")).stdout.strip() == ""


async def test_unit_tests_runner(settings, fixture_checkout):
    res = await sandbox.run_unit_tests(settings, fixture_checkout)
    assert res is not None and res.ok, res.tail()
    (fixture_checkout / "tools" / "accounts.py").write_text("def get_account_balance(*a, **k):\n    raise PermissionError\n")
    res = await sandbox.run_unit_tests(settings, fixture_checkout)
    assert res is not None and not res.ok


async def test_unit_tests_absent(settings, tmp_path):
    assert await sandbox.run_unit_tests(settings, tmp_path) is None


async def test_syntax_and_import_checks(settings, fixture_checkout):
    ok = await sandbox.syntax_check(settings, fixture_checkout, ["tools/customers.py"])
    assert ok.ok
    (fixture_checkout / "tools" / "customers.py").write_text("def broken(:\n")
    bad = await sandbox.syntax_check(settings, fixture_checkout, ["tools/customers.py"])
    assert not bad.ok and "tools/customers.py" in bad.stdout
    (fixture_checkout / "tools" / "customers.py").write_text("import does_not_exist_anywhere\n")
    imp = await sandbox.import_check(settings, fixture_checkout, ["tools/customers.py"])
    assert not imp.ok and "does_not_exist_anywhere" in imp.tail()


def test_module_name():
    assert sandbox.module_name("tools/customers.py") == "tools.customers"
    assert sandbox.module_name("tools/__init__.py") == "tools"
    assert sandbox.module_name("my-dir/x.py") is None
    assert sandbox.module_name("README.md") is None
