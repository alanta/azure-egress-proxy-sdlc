"""A followed prepare run (`--follow`, factory-visibility, design decision 1): passes made
again on the same checkout until the release PR's CI on the subject is known, a stage fails or
can't be read, or the time limit passes; over local repositories, the fake GitHub API and a
fake clock."""

import pytest
from test_deliver import FORK, SUBJECT, FakeGitHub, git
from test_fork_ci import (
    AIKIDO,
    E93D706,
    GOVULNCHECK,
    check_run,
    ci_passes,
    opened_release,
    release,
)
from test_prepare import checked as checked  # fixtures, used by name
from test_prepare import on_fork, run_whole, scan_of
from test_prepare import repos as repos
from test_prepare import verifier as verifier

from sdlc import closed, integration_branch
from sdlc.dependabot import Response
from sdlc.prepare import follow as following
from sdlc.prepare.follow import FOLLOW_INTERVAL, START_LIMIT, Decision, decide
from sdlc.prepare.run import Pass


class Clock:
    """A clock that a sleep moves on, and what GitHub does meanwhile, by the pass that just
    ended: `then[n]` runs after pass n."""

    def __init__(self, then=None):
        self.now = 0.0
        self.passes = 0
        self.then = then or {}
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.passes += 1
        self.slept.append(seconds)
        self.now += seconds
        self.then.get(self.passes, lambda: None)()


def followed(repo, fork_path, github, verifier, clock, timeout=90 * 60, **kwargs):
    follow = {"timeout": timeout, "clock": clock, "sleep": clock.sleep}
    return run_whole(
        repo, fork_path, github, scan_of(repo), verifier=verifier, follow=follow, **kwargs
    )


def tip_of(fork_path):
    return on_fork(fork_path, integration_branch.BRANCH)


def dry_run_passes(github, tip):
    github.workflow_runs.append(release(tip, status="completed", conclusion="success"))
    github.jobs[7] = [{"name": "build", "conclusion": "success"}]


def release_ci_fails(github, tip):
    github.check_runs[(SUBJECT, tip)] = [check_run("Lint workflows", "failure", number=1)]


def release_ci_unreadable(github, tip):
    ci_passes(github, tip, SUBJECT)
    github.read_fail[f"/repos/{SUBJECT}/actions/runs"] = Response(403, {}, b'{"message": "no"}')


def release_ci_awaits_approval(github, tip):
    github.check_runs[(SUBJECT, tip)] = [
        check_run("Aikido Security", "failure", number=4, suite=200, app=AIKIDO)
    ]
    github.check_suites[(SUBJECT, tip)] = [
        {"conclusion": "action_required", "app": {"slug": "github-actions"}}
    ]


@pytest.mark.parametrize(
    ("release_ci", "state", "approval"),
    [
        (lambda g, t: ci_passes(g, t, SUBJECT), "passed", False),
        (release_ci_fails, "failed", False),
        (release_ci_unreadable, "unknown", False),
        (release_ci_awaits_approval, "pending", True),
    ],
)
def test_one_followed_run_goes_from_the_push_to_the_release_prs_ci(
    repos, checked, verifier, release_ci, state, approval
):
    repo, fork_path = repos
    github = FakeGitHub()
    clock = Clock()
    clock.then = {
        1: lambda: ci_passes(github, tip_of(fork_path)),
        # GitHub doesn't list the dispatched dry run yet: it isn't dispatched again.
        2: lambda: None,
        3: lambda: dry_run_passes(github, tip_of(fork_path)),
        4: lambda: None,  # the release PR is open; nothing has run on it yet
        5: lambda: release_ci(github, tip_of(fork_path)),
    }
    record = followed(repo, fork_path, github, verifier, clock)
    assert github.dispatches == [("release.yml", "sdlc/integration", {"snapshot": "true"})]
    assert record["release_pr"]["action"] == "kept"
    assert record["release_pr"]["ci"]["state"] == state
    assert record["release_pr"]["ci"].get("awaiting_approval", False) is approval
    assert record["follow"] == {
        "passes": 6,
        "stop": "release_pr",
        "stage": "release_ci",
        "seconds": 5 * FOLLOW_INTERVAL,
    }
    assert clock.slept == [FOLLOW_INTERVAL] * 5


def test_a_kept_release_pr_whose_ci_is_known_stops_after_one_pass(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    _, tip = opened_release(repo, fork_path, github, verifier)
    ci_passes(github, tip, SUBJECT)
    clock = Clock()
    record = followed(repo, fork_path, github, verifier, clock)
    assert record["release_pr"]["action"] == "kept"
    assert record["follow"] == {
        "passes": 1,
        "stop": "release_pr",
        "stage": "release_ci",
        "seconds": 0,
    }
    assert clock.slept == []


def test_ci_failed_on_the_fork_stops_it_on_that_stage(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    scanned = git(repo, "rev-parse", "HEAD")
    github.check_runs[(SUBJECT, scanned)] = E93D706["check_runs"]

    def fails():
        github.check_runs[(FORK, tip_of(fork_path))] = [
            check_run(GOVULNCHECK, "failure", number=1),
            check_run("Lint workflows", number=99),
        ]

    record = followed(repo, fork_path, github, verifier, Clock({1: fails}))
    assert record["integration"]["ci"]["state"] == "failed"
    assert record["follow"]["stop"] == "failed" and record["follow"]["stage"] == "ci"
    assert record["follow"]["passes"] == 2


def test_an_unknown_dry_run_stops_it_on_that_stage(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()

    def built_nothing():
        github.workflow_runs.append(
            release(tip_of(fork_path), status="completed", conclusion="success")
        )
        github.jobs[7] = []

    clock = Clock({1: lambda: ci_passes(github, tip_of(fork_path)), 2: built_nothing})
    record = followed(repo, fork_path, github, verifier, clock)
    assert record["integration"]["dry_run"]["state"] == "unknown"
    assert record["follow"] == {
        "passes": 3,
        "stop": "unknown",
        "stage": "dry_run",
        "seconds": 2 * FOLLOW_INTERVAL,
    }


def test_ci_that_never_starts_on_the_fork_is_unknown_after_the_start_limit(
    repos, checked, verifier
):
    repo, fork_path = repos
    record = followed(repo, fork_path, FakeGitHub(), verifier, Clock())
    assert record["integration"]["ci"]["check_runs"] == []
    assert record["follow"] == {
        "passes": START_LIMIT // FOLLOW_INTERVAL + 1,
        "stop": "unknown",
        "stage": "ci",
        "seconds": START_LIMIT,
    }


def test_ci_that_never_starts_on_the_release_pr_is_unknown_after_the_start_limit(
    repos, checked, verifier
):
    repo, fork_path = repos
    github = FakeGitHub()
    clock = Clock(
        {
            1: lambda: ci_passes(github, tip_of(fork_path)),
            2: lambda: dry_run_passes(github, tip_of(fork_path)),
        }
    )
    record = followed(repo, fork_path, github, verifier, clock)
    assert record["release_pr"]["action"] == "kept"
    # The release PR opened in pass 3 at 240 seconds; its CI had START_LIMIT to start.
    assert record["follow"] == {
        "passes": 3 + START_LIMIT // FOLLOW_INTERVAL,
        "stop": "unknown",
        "stage": "release_ci",
        "seconds": 2 * FOLLOW_INTERVAL + START_LIMIT,
    }


def test_a_dispatched_dry_run_github_never_lists_is_unknown_after_the_start_limit(
    repos, checked, verifier
):
    repo, fork_path = repos
    github = FakeGitHub()
    record = followed(
        repo, fork_path, github, verifier, Clock({1: lambda: ci_passes(github, tip_of(fork_path))})
    )
    assert len(github.dispatches) == 1
    assert record["integration"]["dry_run"]["state"] == "pending"
    # Dispatched in pass 2, at 120 seconds.
    assert record["follow"] == {
        "passes": 2 + START_LIMIT // FOLLOW_INTERVAL,
        "stop": "unknown",
        "stage": "dry_run",
        "seconds": FOLLOW_INTERVAL + START_LIMIT,
    }


def test_the_time_limit_stops_it_with_the_stage_still_pending(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    clock = Clock(
        {
            1: lambda: ci_passes(github, tip_of(fork_path)),
            2: lambda: github.workflow_runs.append(release(tip_of(fork_path))),
        }
    )
    record = followed(repo, fork_path, github, verifier, clock, timeout=5 * 60)
    assert record["integration"]["dry_run"]["state"] == "pending"
    assert record["follow"] == {
        "passes": 3,
        "stop": "time_limit",
        "stage": "dry_run",
        "seconds": 2 * FOLLOW_INTERVAL,
    }


def test_an_unexpected_error_stops_it(repos, checked, verifier, monkeypatch):
    repo, fork_path = repos

    def broken(*args):
        raise RuntimeError("nothing expected this")

    monkeypatch.setattr(closed, "respected", broken)
    runs = []
    record = followed(repo, fork_path, FakeGitHub(), verifier, Clock(), runs=runs)
    assert record["follow"] == {"passes": 1, "stop": "unexpected", "seconds": 0}
    assert runs[0].unexpected


def test_spending_counts_over_the_whole_run(monkeypatch):
    """A later pass's agent step gets only what is left of the run's cap: the run's spending
    isn't a pass's."""
    budgets = []
    waiting = {"tip": "5" * 40, "releasable": {"value": False, "stages": []}}

    def prepare_units(checkout, run, report, entries):
        budgets.append(run.budget())
        run.spend(
            {
                "kind": "agent",
                "claude_code_version": "2",
                "image": "i",
                "result": {"cost_usd": 4.0},
            }
        )
        assert run.this_pass.release_pr is None  # each pass starts with a new Pass
        run.this_pass.release_pr = {"action": "none"}
        stages = [{"stage": "ci", "state": "pending"}] if len(budgets) == 1 else []
        return waiting | {"releasable": {"value": False, "stages": stages}}

    monkeypatch.setattr(following, "prepare_units", prepare_units)
    run = following.Run(
        scan={}, policy=None, fork=None, base="main", machine_token="", read_token=""
    )
    clock = Clock()
    _, found = following.follow(
        None, run, [], timeout=3600, clock=clock, sleep=clock.sleep, report=print
    )
    assert budgets == [1.5, 1.0]
    assert found == {"passes": 2, "stop": "nothing_to_release", "seconds": FOLLOW_INTERVAL}
    assert isinstance(run.this_pass, Pass)


def integration(*stages, value=False, search=None, testing="pending"):
    found = {
        "tip": "5" * 40,
        "releasable": {"value": value, "stages": [{"stage": s, "state": t} for s, t in stages]},
    }
    prefix = {"unit": "go-proxy", "commit": "7" * 40, "result": testing}
    return found | ({"search": {"state": search, "testing": prefix}} if search else {})


def ci_of(state, **fields):
    return {"state": state, "head": "6" * 40, "check_runs": [], "failed_checks": []} | fields


@pytest.mark.parametrize(
    ("judged", "release_pr", "unexpected", "decision"),
    [
        (integration(("unit", "passed")), {"action": "none"}, True, Decision("unexpected", None)),
        (
            integration(("ci", "pending")),
            {"action": "failed"},
            False,
            Decision("failed", "release_ci"),
        ),
        # Kept while the integration waits: the stages decide.
        (
            integration(("ci", "pending")),
            {"action": "kept", "ci": ci_of("passed")},
            False,
            Decision(None, "ci", "pending", "5" * 40),
        ),
        (
            integration(("ci", "passed"), value=True),
            {"action": "kept", "ci": ci_of("passed") | {"head": "5" * 40}},
            False,
            Decision("release_pr", "release_ci"),
        ),
        (
            integration(value=True),
            {"action": "opened", "ci": ci_of("pending", reason="running")},
            False,
            Decision(None, "release_ci", "pending", "6" * 40),
        ),
        (
            integration(("ci", "passed"), value=True),
            {"action": "kept", "ci": ci_of("failed") | {"head": "5" * 40}},
            False,
            Decision("release_pr", "release_ci"),
        ),
        (
            integration(("ci", "passed"), ("dry_run", "pending")),
            {"action": "kept"},  # its head isn't known, nor its CI: the stages decide
            False,
            Decision(None, "dry_run", "pending", "5" * 40),
        ),
        (
            integration(value=True),
            {"action": "updated"},  # its CI couldn't be read
            False,
            Decision("release_pr", "release_ci"),
        ),
        (
            integration(("unit", "passed"), ("push", "failed")),
            {"action": "none"},
            False,
            Decision("failed", "push"),
        ),
        (
            integration(("ci", "pending"), ("dry_run", "unknown")),
            {"action": "none"},
            False,
            Decision("unknown", "dry_run"),
        ),
        # A search under way needs CI on the prefix it tests.
        (
            integration(("ci", "failed"), search="testing"),
            {"action": "none"},
            False,
            Decision(None, "ci", "pending", "7" * 40),
        ),
        (
            integration(("ci", "failed"), search="pending", testing="untested"),
            {"action": "none"},
            False,
            Decision(None, "ci", "not_started", "7" * 40),
        ),
        # Releasable, but declined: no release PR runs CI on the tip.
        (
            integration(("ci", "passed"), ("release_ci", "not_started"), value=True),
            {"action": "none"},
            False,
            Decision("nothing_to_release", None),
        ),
        (
            integration(("ci", "failed"), search="found"),
            {"action": "none"},
            False,
            Decision("failed", "ci"),
        ),
        (
            integration(("unit", "not_needed")),
            {"action": "closed"},
            False,
            Decision("nothing_to_release", None),
        ),
    ],
)
def test_what_a_pass_leaves_decides_the_next(judged, release_pr, unexpected, decision):
    assert decide(judged, release_pr, unexpected) == decision
