"""The fork's guard, checked against a fake GitHub API (integrated-release, decision 8)."""

import http.client
import json
import subprocess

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


def test_issues_on_the_fork_meet_the_guard():
    # The need issues are opened on the fork (factory-visibility, design decision 8).
    github = FakeGitHub()
    github.fork["has_issues"] = True
    assert problems(github) == ([], [])


def test_actions_off_asks_no_pinning_but_every_other_setting():
    github = FakeGitHub()
    github.actions = {"enabled": False}
    assert problems(github)[0] == []
    github.counts["actions/secrets"] = 1
    assert problems(github)[0] == [("secrets", True)]


def test_pinning_github_doesnt_answer_for_is_unknown_where_actions_runs():
    github = FakeGitHub()
    del github.actions["sha_pinning_required"]
    found, listed = problems(github)
    assert found == [("Actions", False)] and fork_guard.state(listed) == "unknown"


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
            "the machine token has scopes beyond repo, public_repo and workflow: admin:org",
        ),
        (
            lambda g: g.counts.update({"dependabot/secrets": 1}),
            "Dependabot secrets",
            "the fork has 1 Dependabot secrets",
        ),
        (
            lambda g: g.fork["owner"].update(type="Organization"),
            "owner",
            "the fork belongs to 'Organization', not to a user",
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
        "dependabot-secret",
        "organization",
    ],
)
@pytest.mark.parametrize("issues", [False, True], ids=["issues-off", "issues-on"])
def test_a_setting_that_differs_fails_the_guard_and_is_named(change, setting, said, issues):
    github = FakeGitHub()
    github.fork["has_issues"] = issues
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
        (lambda g: setattr(g, "scopes", ""), "token scopes"),
        (lambda g: setattr(g, "scopes", "workflow"), "token scopes"),
        (lambda g: g.actions.update(enabled="true"), "Actions"),
        (lambda g: g.actions.update(sha_pinning_required="true"), "Actions"),
        (
            lambda g: g.workflow_token.update(can_approve_pull_request_reviews="false"),
            "workflow token",
        ),
        (lambda g: g.fork["owner"].pop("type"), "owner"),
    ],
    ids=[
        "default-token",
        "approval",
        "enabled",
        "scopes",
        "environments-404",
        "workflow-state",
        "workflow-path",
        "empty-scopes",
        "no-repo-scope",
        "enabled-string",
        "pinning-string",
        "approval-string",
        "owner-type",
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


def answering(github, part, body, status=200):
    """`github`, but answering `body` to the GETs whose URL has `part`."""
    real = github.__call__

    def send(method, url, token, payload=None):
        if part in url:
            return Response(status, {}, json.dumps(body).encode())
        return real(method, url, token, payload)

    return send


@pytest.mark.parametrize(
    ("body", "known"),
    [
        ({"total_count": 0, "secrets": [{"name": "X"}]}, True),  # a count too low
        ({"total_count": 1, "secrets": []}, True),
        ({"total_count": True, "secrets": []}, False),
        ({"total_count": "0", "secrets": []}, False),
        ({"total_count": 0}, False),
        ({"secrets": []}, False),
    ],
    ids=["count-too-low", "listing-short", "count-bool", "count-string", "no-list", "no-count"],
)
def test_a_listing_and_its_count_must_both_say_none(body, known):
    github = FakeGitHub()
    send = answering(github, "/actions/secrets", body)
    found = fork_guard.check(verified(github), TOKEN, send=send)
    assert [(p.setting, p.known) for p in found] == [("secrets", known)]


def test_a_count_that_changes_between_pages_is_unknown():
    github = FakeGitHub()
    github.workflows = [
        {"path": f".github/workflows/w{i}.yml", "state": "disabled_manually"} for i in range(150)
    ]
    real, pages = github.__call__, iter([150, 151])

    def growing(method, url, token, payload=None):
        if "/actions/workflows" in url:
            answer = json.loads(real(method, url, token, payload).body)
            return Response(200, {}, json.dumps(answer | {"total_count": next(pages)}).encode())
        return real(method, url, token, payload)

    found = fork_guard.check(verified(github), TOKEN, send=growing)
    assert [(p.setting, p.known) for p in found] == [("workflows", False)]


def test_an_answer_that_echoes_the_token_is_redacted():
    github = FakeGitHub()
    send = answering(github, "/actions/variables", {"message": f"bad token {TOKEN}"}, 401)
    [problem] = fork_guard.check(verified(github), TOKEN, send=send)
    assert (problem.setting, problem.known) == ("variables", False)
    assert "401" in problem.detail and TOKEN not in problem.detail


def test_a_connection_that_breaks_mid_answer_is_unknown():
    github = FakeGitHub()
    real = github.__call__

    def broken(method, url, token, payload=None):
        if url.endswith("/environments?per_page=1"):
            raise http.client.IncompleteRead(b"")
        return real(method, url, token, payload)

    [problem] = fork_guard.check(verified(github), TOKEN, send=broken)
    assert (problem.setting, problem.known) == ("environments", False)


def test_a_setting_that_cant_be_read_loses_none_found_before_it():
    github = FakeGitHub()
    github.workflow_token = {"default_workflow_permissions": "write"}
    github.scopes = "repo, workflow, delete_repo"
    github.actions = {"sha_pinning_required": True}
    found, listed = problems(github)
    assert found == [
        ("token scopes", True),
        ("Actions", False),
        ("workflow token", True),
        ("workflow token", False),
    ]
    assert fork_guard.state(listed) == "failed"


def test_the_fork_lists_each_workflows_state_for_the_pushed_check():
    github = FakeGitHub()
    github.workflows.append({"path": ".github/workflows/deploy.yml", "state": "active"})
    states = {}
    fork_guard.check(verified(github), TOKEN, send=github, workflows=states)
    # deploy.yml is listed twice; it is disabled only if both listings say so.
    assert states == {
        ".github/workflows/ci.yml": "active",
        ".github/workflows/release.yml": "active",
        ".github/workflows/deploy.yml": "active",
    }


@pytest.fixture
def commit(tmp_path):
    """A commit with these workflow files, and the checkout it is in."""

    def make(*paths):
        for path in paths:
            (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / path).write_text("on: push\n")
        (tmp_path / "README").write_text("x\n")
        git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "c"], check=True)
        head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True)
        return tmp_path, head.stdout.decode().strip()

    return make


def test_the_pushed_workflows_run_only_where_the_fork_disabled_them(commit):
    checkout, head = commit(
        ".github/workflows/ci.yml",
        ".github/workflows/release.yml",
        ".github/workflows/deploy.yml",
        ".github/workflows/new.yaml",
        ".github/workflows/nested/x.yml",
        ".github/workflows/notes.md",
    )
    states = {".github/workflows/deploy.yml": "disabled_manually"}
    assert fork_guard.pushed(checkout, head, states) == [
        fork_guard.Problem(
            "workflow .github/workflows/new.yaml",
            ".github/workflows/new.yaml would run on the fork: it isn't disabled there",
        )
    ]
    for state in ("active", "deleted"):  # a deleted one comes back with the file
        states[".github/workflows/deploy.yml"] = state
        found = fork_guard.pushed(checkout, head, states)
        assert [(p.setting, p.known) for p in found] == [
            ("workflow .github/workflows/deploy.yml", True),
            ("workflow .github/workflows/new.yaml", True),
        ]


def test_a_workflow_extension_in_capitals_is_still_a_workflow(commit):
    checkout, head = commit(".github/workflows/Deploy.YML")
    [problem] = fork_guard.pushed(checkout, head, {})
    assert problem.setting == "workflow .github/workflows/Deploy.YML"


def test_a_token_that_pushes_only_public_repositories_meets_the_guard():
    github = FakeGitHub()
    github.scopes = "public_repo, workflow"
    assert problems(github)[0] == []


def test_the_pushed_workflows_unread_are_unknown(commit):
    checkout, head = commit(".github/workflows/deploy.yml")
    [problem] = fork_guard.pushed(checkout, head, None)
    assert not problem.known
    [problem] = fork_guard.pushed(checkout, "f" * 40, {})
    assert (problem.setting, problem.known) == ("pushed workflows", False)
