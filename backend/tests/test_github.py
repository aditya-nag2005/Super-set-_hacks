import json

import httpx
import pytest

from github.pull_request import GitHubPublisher, auth_header_env, branch_name, parse_github_repo
from repair.sandbox import CommandResult


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://github.com/aditya-nag2005/Super-set-_hacks", ("aditya-nag2005", "Super-set-_hacks")),
        ("https://github.com/acme/banking-agent.git", ("acme", "banking-agent")),
        ("https://github.com/acme/banking-agent/", ("acme", "banking-agent")),
        ("git@github.com:acme/banking-agent.git", ("acme", "banking-agent")),
        ("ssh://git@github.com/acme/banking-agent.git", ("acme", "banking-agent")),
        ("https://gitlab.com/acme/banking-agent", None),
        ("/tmp/banking-agent", None),
    ],
)
def test_parse_github_repo(url, expected):
    assert parse_github_repo(url) == expected


def test_override_and_branch_name():
    assert parse_github_repo("/tmp/x", "acme/agent") == ("acme", "agent")
    assert branch_name("run_001") == "darwin/run-001-privacy-fixes"
    assert branch_name("run_3fa2b1c9") == "darwin/run-3fa2b1c9-privacy-fixes"


def test_auth_header_is_env_not_argv():
    env = auth_header_env("ghp_x")
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    assert env["GIT_CONFIG_VALUE_0"].startswith("AUTHORIZATION: basic ") and "ghp_x" not in env["GIT_CONFIG_VALUE_0"]


async def fail_runner(argv, cwd, env=None, timeout_s=60.0, **kw):
    return CommandResult(1, "", "not logged in", False, 1)


async def test_mode_resolution(settings):
    settings.github_mode = "auto"
    settings.github_token = "ghp_x"
    assert (await GitHubPublisher(settings, runner=fail_runner).resolve())[0] == "api"
    settings.github_token = None
    mode, _, reason = await GitHubPublisher(settings, runner=fail_runner).resolve()
    assert mode == "off" and "not logged in" in reason
    settings.github_mode = "gh"
    assert (await GitHubPublisher(settings, runner=fail_runner).resolve())[0] == "off"
    settings.github_mode = "api"
    assert (await GitHubPublisher(settings, runner=fail_runner).resolve())[0] == "off"


async def test_open_pr_via_rest_api(settings):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(201, json={"html_url": "https://github.com/acme/agent/pull/12", "number": 12})
        return httpx.Response(404)

    pub = GitHubPublisher(settings, transport=httpx.MockTransport(handler))
    url, number, err = await pub._open_pr_api("acme", "agent", "main", "darwin/run-1-privacy-fixes", "T", "B", "ghp_x")
    assert (url, number, err) == ("https://github.com/acme/agent/pull/12", 12, None)
    req = seen[0]
    assert req.url.path == "/repos/acme/agent/pulls" and req.headers["authorization"] == "Bearer ghp_x"
    body = json.loads(req.content)
    assert body["head"] == "darwin/run-1-privacy-fixes" and body["base"] == "main" and body["title"] == "T"
    assert all("merge" not in r.url.path for r in seen)


async def test_existing_pr_is_reused_and_errors_reported(settings):
    def exists(request):
        if request.method == "POST":
            return httpx.Response(422, json={"message": "Validation Failed", "errors": [{"message": "A pull request already exists for acme:x."}]})
        return httpx.Response(200, json=[{"html_url": "https://github.com/acme/agent/pull/3", "number": 3}])

    pub = GitHubPublisher(settings, transport=httpx.MockTransport(exists))
    assert (await pub._open_pr_api("acme", "agent", "main", "x", "T", "B", "t"))[:2] == ("https://github.com/acme/agent/pull/3", 3)

    pub = GitHubPublisher(settings, transport=httpx.MockTransport(lambda r: httpx.Response(403, text="forbidden")))
    url, _, err = await pub._open_pr_api("acme", "agent", "main", "x", "T", "B", "t")
    assert url is None and "403" in err


async def test_no_push_without_write_access(settings, fixture_repo):
    from repair.sandbox import WorkspaceManager

    settings.github_mode = "gh"
    settings.github_repo = "acme/banking-agent"
    calls = []

    async def runner(argv, cwd, env=None, timeout_s=60.0, **kw):
        calls.append(list(argv))
        if argv[:3] == ["gh", "auth", "token"]:
            return CommandResult(0, "gho_x\n", "", False, 1)
        if argv[:2] == ["gh", "api"]:
            return CommandResult(0, "false\n", "", False, 1)
        raise AssertionError(f"unexpected {argv}")

    pub = GitHubPublisher(settings, runner=runner)
    access = await pub.repo_access(str(fixture_repo))
    assert access["can_push"] is False and "write access" in access["reason"]
    ws = await WorkspaceManager(settings).prepare("run_noaccess", str(fixture_repo), "main")
    wt = await WorkspaceManager(settings).create_worktree(ws, "iter_1", ws.base_sha)
    (wt / "agent.py").write_text((wt / "agent.py").read_text() + "\n# change\n")
    sha = await WorkspaceManager(settings).commit(wt, ["agent.py"], "c")
    result = await pub.publish(ws=ws, repo_url=str(fixture_repo), base_branch="main", best_sha=sha, run_id="run_noaccess", title="T", body="B", commit_message="m")
    assert not result.created and not result.pushed and "write access" in result.reason
    assert not any(c[:3] == ["gh", "pr", "create"] for c in calls)
