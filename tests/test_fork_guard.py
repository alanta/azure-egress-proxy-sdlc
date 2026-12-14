"""The fork's guard, checked against a fake GitHub API (integrated-release, decision 8)."""

import pytest
from test_deliver import TOKEN, FakeGitHub, verified

from sdlc import fork_guard
from sdlc.dependabot import Response


def problems(github):
    found = fork_guard.check(verified(github), TOKEN, send=github)
    return [(p.setting, p.known) for p in found], found


def test_the_guarded_settings_pass():
    github = FakeGitHub()
    assert problems(github) == ([], [])
    assert fork_guard.state([]) == "passed"
    # Only reads, all with the machine token.
    assert github.writes() == []


def test_actions_off_meets_the_guard():
    github = FakeGitHub()
    github.actions = {"enabled": False, "sha_pinning_required": True}
    assert problems(github)[0] == []


def test_a_setting_github_doesnt_offer_isnt_a_problem():
    github = FakeGitHub()
    del github.actions["sha_pinning_required"]
    assert problems(github)[0] == []


@pytest.mark.parametrize(
    ("change", "setting", "said"),
    [
        (
            lambda g: g.workflows.append(
                {"path": ".github/workflows/deploy.yml", "state": "active"}
            ),
            "workflow .github/workflows/deploy.yml",
            ".github/workflows/deploy.yml is active on the fork",
        ),
        (
            lambda g: g.workflow_token.update(default_workflow_permissions="write"),
            "workflow token",
            "the default workflow token is 'write'",
        ),
        (
            lambda g: g.workflow_token.update(can_approve_pull_request_reviews=True),
            "PR approval by Actions",
            "Actions can create and approve PRs",
        ),
        (
            lambda g: g.counts.update({"actions/secrets": 1}),
            "secrets",
            "the fork has 1 Actions secrets",
        ),
        (
            lambda g: g.counts.update({"actions/variables": 2}),
            "variables",
            "the fork has 2 variables",
        ),
        (
            lambda g: g.counts.update({"environments": 1}),
            "environments",
            "the fork has 1 environments",
        ),
        (
            lambda g: g.actions.update(sha_pinning_required=False),
            "SHA pinning",
            "pinning actions to a full commit SHA is not required",
        ),
        (
            lambda g: setattr(g, "scopes", "repo, workflow, admin:org"),
            "token scopes",
            "the machine token has scopes beyond repo and workflow: admin:org",
        ),
    ],
    ids=[
        "active-workflow",
        "write-token",
        "approves-prs",
        "secret",
        "variable",
        "environment",
        "unpinned",
        "broader-scope",
    ],
)
def test_a_setting_that_differs_fails_the_guard_and_is_named(change, setting, said):
    github = FakeGitHub()
    change(github)
    found, [problem] = problems(github)
    assert found == [(setting, True)] and problem.detail == said
    assert fork_guard.state([problem]) == "failed"


@pytest.mark.parametrize(
    ("change", "setting"),
    [
        (lambda g: g.workflow_token.pop("default_workflow_permissions"), "workflow token"),
        (lambda g: g.workflow_token.pop("can_approve_pull_request_reviews"), "workflow token"),
        (lambda g: g.actions.pop("enabled"), "Actions"),
        (lambda g: setattr(g, "scopes", None), "token scopes"),
        (lambda g: g.counts.pop("environments"), "environments"),
        (lambda g: g.workflows.append({"path": "x.yml", "state": "new"}), "workflow x.yml"),
        (lambda g: g.workflows.append({"state": "active"}), "workflows"),
    ],
    ids=[
        "default-token",
        "approval",
        "enabled",
        "scopes",
        "environments-404",
        "workflow-state",
        "workflow-path",
    ],
)
def test_a_setting_that_cant_be_read_is_unknown_never_met(change, setting):
    github = FakeGitHub()
    change(github)
    found, listed = problems(github)
    assert found == [(setting, False)]
    assert fork_guard.state(listed) == "unknown"


def test_every_workflow_is_read_across_pages(monkeypatch):
    github = FakeGitHub()
    github.workflows = [
        {"path": f".github/workflows/w{i}.yml", "state": "disabled_manually"} for i in range(150)
    ]
    github.workflows.append({"path": ".github/workflows/last.yml", "state": "active"})
    found, _ = problems(github)
    assert found == [("workflow .github/workflows/last.yml", True)]


def test_a_listing_that_doesnt_add_up_is_unknown():
    github = FakeGitHub()
    real = github.__call__

    def short(method, url, token, payload=None):
        if "/actions/workflows" in url:
            return Response(200, {}, b'{"total_count": 5, "workflows": []}')
        return real(method, url, token, payload)

    found = fork_guard.check(verified(github), TOKEN, send=short)
    assert [(p.setting, p.known) for p in found] == [("workflows", False)]


def test_an_error_answer_is_unknown_and_names_no_token():
    github = FakeGitHub()
    real = github.__call__

    def failing(method, url, token, payload=None):
        if url.endswith("/actions/permissions/workflow"):
            return Response(502, {}, b'{"message": "bad gateway"}')
        return real(method, url, token, payload)

    [problem] = fork_guard.check(verified(github), TOKEN, send=failing)
    assert problem.setting == "workflow token" and not problem.known
    assert "GitHub answered 502" in problem.detail and TOKEN not in problem.detail


def test_problems_of_several_settings_are_all_named():
    github = FakeGitHub()
    github.workflows.append({"path": ".github/workflows/deploy.yml", "state": "active"})
    github.counts["actions/secrets"] = 3
    found, listed = problems(github)
    assert found == [("workflow .github/workflows/deploy.yml", True), ("secrets", True)]
    assert fork_guard.state(listed) == "failed"
