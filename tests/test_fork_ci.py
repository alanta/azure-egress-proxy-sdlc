"""The subject's CI and the release dry run on the fork (integrated-release, design decision 8):
`sdlc/base` at the scanned commit, the PR inside the fork from `sdlc/integration` into it, the
tip's CI read with the read-only token, and the dry run dispatched once CI passed, over local
repositories and a fake GitHub API."""

import pytest
from test_deliver import ACCOUNT, FORK, SUBJECT, TOKEN, FakeGitHub, git, ok
from test_prepare import (
    READ_TOKEN,
    moved,
    on_fork,
    run_whole,
    scan_of,
)
from test_prepare import checked as checked  # fixtures, used by name
from test_prepare import repos as repos
from test_prepare import verifier as verifier

from sdlc import ci, deliver, fork_ci, prepare, prepare_report
from sdlc.dependabot import Response

ACTIONS = {"slug": "github-actions"}
CI_SUITE = 100


def check_run(name, conclusion="success", *, number=1, suite=CI_SUITE, app=ACTIONS):
    status = "completed" if conclusion is not None else "in_progress"
    return {
        "id": number,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "app": app,
        "check_suite": {"id": suite},
    }


def ci_passes(github, tip, repository=FORK):
    github.check_runs[(repository, tip)] = [
        check_run("Lint workflows", number=1),
        check_run("CI result", number=2),
    ]


def release(tip, number=7, status="in_progress", conclusion=None):
    return {
        "id": number,
        "head_sha": tip,
        "event": "workflow_dispatch",
        "path": fork_ci.RELEASE,
        "status": status,
        "conclusion": conclusion,
    }


@pytest.fixture
def pushes(monkeypatch):
    """Every push the run makes, in order: (branch, head)."""
    made = []
    push = prepare.Run.push

    def recording(self, checkout, branch, head, lease):
        made.append((branch, head))
        return push(self, checkout, branch, head, lease)

    monkeypatch.setattr(prepare.Run, "push", recording)
    return made


def test_a_first_push_opens_the_pr_inside_the_fork_into_the_scanned_commit(
    repos, checked, verifier, pushes
):
    repo, fork_path = repos
    scanned = git(repo, "rev-parse", "HEAD")
    github = FakeGitHub()
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    integration = record["integration"]
    tip = integration["tip"]
    # sdlc/base first, at the scanned commit, then the integration.
    assert pushes == [("sdlc/base", scanned), ("sdlc/integration", tip)]
    assert on_fork(fork_path, "sdlc/base") == scanned
    assert integration["base_branch"] == {"state": "pushed"}
    assert integration["fork_pr"] == {
        "state": "opened",
        "pr": {"number": 1, "url": f"https://github.com/{FORK}/pull/1"},
    }
    [pr] = github.fork_prs.values()
    assert (pr["head"], pr["base"]) == ("sdlc/integration", "sdlc/base")
    # Nothing is opened on the subject.
    assert github.prs == {}
    # CI hasn't run on the tip yet: unknown, and no dry run starts.
    assert integration["ci"]["state"] == "unknown" and integration["ci"]["head"] == tip
    assert integration["dry_run"]["state"] == "not_started"
    assert github.dispatches == []
    # A later run finds the PR and opens no other.
    again = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert again["integration"]["fork_pr"]["state"] == "unchanged"
    assert again["integration"]["base_branch"] == {"state": "not_needed"}
    assert len(github.fork_prs) == 1


def test_a_moved_main_moves_sdlc_base_before_the_integration(repos, checked, verifier, pushes):
    repo, fork_path = repos
    github = FakeGitHub()
    run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    now = moved(repo)
    pushes.clear()
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    tip = record["integration"]["tip"]
    assert pushes == [("sdlc/base", now), ("sdlc/integration", tip)]
    assert on_fork(fork_path, "sdlc/base") == now
    assert record["integration"]["base_branch"] == {"state": "pushed"}


def test_a_base_that_cant_be_moved_leaves_the_integration_unpushed(
    repos, checked, verifier, monkeypatch
):
    repo, fork_path = repos
    github = FakeGitHub()
    real = prepare.Run.push

    def refusing(self, checkout, branch, head, lease):
        if branch == "sdlc/base":
            raise deliver.LeaseRefused("the branch moved")
        return real(self, checkout, branch, head, lease)

    monkeypatch.setattr(prepare.Run, "push", refusing)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    integration = record["integration"]
    assert integration["base_branch"]["state"] == "refused"
    assert integration["push"] == {"state": "failed", "error": prepare.BASE_NOT_KEPT}
    assert on_fork(fork_path, "sdlc/integration") is None
    assert "ci" not in integration and "fork_pr" not in integration
    assert integration["dry_run"]["state"] == "not_started"


def test_a_passed_ci_dispatches_the_dry_run_once(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    first = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    tip = first["integration"]["tip"]
    ci_passes(github, tip)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert record["integration"]["ci"]["state"] == "passed"
    assert record["integration"]["dry_run"] == {
        "state": "pending",
        "head": tip,
        "dispatched": True,
        "outputs": [],
    }
    assert github.dispatches == [("release.yml", "sdlc/integration", {"snapshot": "true"})]
    # The dispatched run is pending: it isn't dispatched again.
    github.workflow_runs.append(release(tip))
    again = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert again["integration"]["dry_run"] == {
        "state": "pending",
        "head": tip,
        "dispatched": False,
        "run": f"https://github.com/{FORK}/actions/runs/7",
        "outputs": [],
    }
    assert len(github.dispatches) == 1
    # Once it passed, the record says what it built, from its jobs.
    github.workflow_runs[0] |= {"status": "completed", "conclusion": "success"}
    github.jobs[7] = [
        {"name": "build", "status": "completed", "conclusion": "success"},
        {"name": "snapshot-images / Build proxy image", "conclusion": "success"},
        {"name": "images", "status": "completed", "conclusion": "skipped"},
    ]
    done = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert done["integration"]["dry_run"]["state"] == "passed"
    assert done["integration"]["dry_run"]["outputs"] == ["binaries", "images"]
    assert len(github.dispatches) == 1
    shown = prepare_report.render(done)
    assert "- PR inside the fork: unchanged, #1" in shown
    assert f"- CI: passed on commit {tip}" in shown
    assert "- Dry run: passed, built binaries, images (`https://github.com/" in shown


def test_a_snapshot_without_images_says_it_built_the_binaries_only(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    ci_passes(github, tip)
    github.workflow_runs.append(release(tip, status="completed", conclusion="success"))
    github.jobs[7] = [
        {"name": "build", "conclusion": "success"},
        {"name": "images", "conclusion": "skipped"},
    ]
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert record["integration"]["dry_run"]["outputs"] == ["binaries"]
    assert github.dispatches == []


def test_the_dry_runs_jobs_arent_ci_and_the_latest_run_of_a_name_counts(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    github.workflow_runs.append(release(tip, status="completed", conclusion="failure"))
    github.check_runs[(FORK, tip)] = [
        # A re-run: the earlier failure no longer counts.
        check_run("Lint workflows", "failure", number=3),
        check_run("Lint workflows", "success", number=5),
        check_run("CI result", number=4),
        # The dry run's own job, in its suite: the dry run's result, not CI's.
        check_run("build", "failure", number=6, suite=9007),
    ]
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    integration = record["integration"]
    assert integration["ci"]["state"] == "passed"
    assert [r["name"] for r in integration["ci"]["check_runs"]] == ["Lint workflows", "CI result"]
    assert integration["ci"]["failed_checks"] == []
    assert integration["dry_run"] == {
        "state": "failed",
        "head": tip,
        "dispatched": False,
        "run": f"https://github.com/{FORK}/actions/runs/7",
        "outputs": [],
    }
    assert github.dispatches == []


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda g: g.fork.update(default_branch="develop"), "default branch is 'develop'"),
        (lambda g: g.workflows.pop(1), "release.yml isn't active on the fork (not listed)"),
    ],
)
def test_release_yml_isnt_dispatched_unless_the_fork_can_run_it(
    repos, checked, verifier, change, why
):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    ci_passes(github, tip)
    change(github)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    dry_run = record["integration"]["dry_run"]
    assert dry_run["state"] == "unknown" and why in dry_run["reason"]
    assert github.dispatches == []


def test_unreadable_dispatched_runs_make_ci_unknown(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    ci_passes(github, tip)
    github.read_fail["/actions/runs"] = Response(500, {}, b"{}")
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert record["integration"]["ci"]["state"] == "unknown"
    assert "dispatched on the commit couldn't be read" in record["integration"]["ci"]["reason"]
    assert record["integration"]["dry_run"]["state"] == "not_started"
    assert github.dispatches == []


def test_nothing_on_the_fork_while_the_guard_isnt_met(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    github.counts["actions/secrets"] = 1
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    integration = record["integration"]
    assert integration["push"] == {"state": "not_attempted"}
    assert "fork_pr" not in integration and "ci" not in integration
    assert "base_branch" not in integration
    assert integration["dry_run"]["state"] == "not_started"
    assert github.fork_prs == {} and github.dispatches == []
    assert on_fork(fork_path, "sdlc/base") is None


def test_the_forks_main_is_never_written(repos, checked, verifier, pushes):
    repo, fork_path = repos
    scanned = git(repo, "rev-parse", "HEAD")
    github = FakeGitHub()
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    ci_passes(github, tip)
    run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    moved(repo)
    run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert on_fork(fork_path, "main") == scanned
    assert all(branch != "main" for branch, _ in pushes)
    assert all(ref == "sdlc/integration" for _, ref, _ in github.dispatches)
    # The writes never touch the fork's main or the subject.
    fork = deliver.verify(deliver.fork_for(SUBJECT, ACCOUNT), TOKEN, send=github)
    with pytest.raises(deliver.DeliveryError, match="isn't one of the factory's branches"):
        deliver.dispatch(fork, "release.yml", "main", {}, TOKEN, send=github)
    with pytest.raises(deliver.DeliveryError, match="has no PR inside the fork"):
        deliver.ensure_fork_pr(fork, "main", TOKEN, send=github)


def test_a_pr_answered_for_another_repository_isnt_taken_for_the_forks():
    github = FakeGitHub()
    fork = deliver.verify(deliver.fork_for(SUBJECT, ACCOUNT), TOKEN, send=github)
    github.fork_pr_view = lambda pr: (
        pr
        | {
            "head": {"ref": pr["head"], "repo": {"full_name": FORK}},
            "base": {"ref": pr["base"], "repo": {"full_name": SUBJECT}},
        }
    )
    with pytest.raises(deliver.DeliveryError, match="isn't it"):
        deliver.ensure_fork_pr(fork, "sdlc/integration", TOKEN, send=github)


@pytest.mark.parametrize(
    ("status", "conclusion", "state"),
    [
        ("queued", None, "pending"),
        ("in_progress", None, "pending"),
        ("completed", "success", "passed"),
        ("completed", "failure", "failed"),
        ("completed", "cancelled", "failed"),
        ("completed", "action_required", "pending"),
        ("completed", "neutral", "unknown"),
        ("completed", "stale", "unknown"),
        ("mystery", None, "unknown"),
    ],
)
def test_a_dry_runs_state(status, conclusion, state):
    run = fork_ci.WorkflowRun(1, fork_ci.RELEASE, status, conclusion, None, "u")
    assert fork_ci.state_of(run) == state


def test_the_latest_dispatched_release_run_counts():
    runs = [
        fork_ci.WorkflowRun(3, fork_ci.RELEASE, "completed", "failure", 1, "a"),
        fork_ci.WorkflowRun(9, fork_ci.RELEASE, "completed", "success", 2, "b"),
        fork_ci.WorkflowRun(12, ".github/workflows/other.yml", "completed", "failure", 3, "c"),
    ]
    assert fork_ci.release_run(runs).id == 9
    assert fork_ci.release_run(runs[2:]) is None


def test_the_latest_run_of_each_name_counts_whatever_the_order():
    runs = [
        {"name": "a", "id": 5, "conclusion": "success"},
        {"name": "b", "id": None, "conclusion": "failure"},
        {"name": "a", "id": 2, "conclusion": "failure"},
        {"name": "b", "id": 1, "conclusion": "success"},
    ]
    assert ci.latest_per_name(runs) == [runs[0], runs[3]]


def test_a_short_listing_of_dispatched_runs_is_unavailable():
    tip = "a" * 40

    def get(url, token):
        assert token == READ_TOKEN
        return ok({"total_count": 2, "workflow_runs": [FakeGitHub().workflow_run(release(tip))]})

    with pytest.raises(fork_ci.Unavailable, match="Only 1 of 2"):
        fork_ci.dispatched(FORK, tip, READ_TOKEN, get=get)
