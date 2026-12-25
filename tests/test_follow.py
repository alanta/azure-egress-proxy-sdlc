"""A followed prepare run (`--follow`, factory-visibility, design decision 1): passes made
again on the same checkout until the release PR's CI on the subject is known, a stage fails or
can't be read, or the time limit passes; over local repositories, the fake GitHub API and a
fake clock."""

import io
import json
from pathlib import Path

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
from test_integration_repair import BUILD, failing_ci
from test_prepare import (
    UNIT,
    agent_bump,
    breaking_images,
    bump_next,
    on_fork,
    python_fails,
    repair_fix,
    run_whole,
    scan_of,
    waiting_for_budget,
)
from test_prepare import checked as checked  # fixtures, used by name
from test_prepare import digest_pinned as digest_pinned
from test_prepare import repos as repos
from test_prepare import verifier as verifier
from test_prepare import wide_footprint as wide_footprint
from test_progress import at_noon, steps
from test_status_issue import TOKEN as ISSUES_TOKEN
from test_status_issue import FakeIssues

from sdlc import closed, deliver, integration_branch, marker, prepare_report, status_issue
from sdlc.dependabot import Response
from sdlc.need_issue_text import Background
from sdlc.prepare import records
from sdlc.prepare.follow import FOLLOW_INTERVAL, START_LIMIT, Decision, decide
from sdlc.prepare.run import Pass, Run
from sdlc.progress import Progress

RECORDS = Path(__file__).parent / "fixtures" / "records"
# What the fake agent reports a step cost.
COST = 0.4321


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


def followed(repo, fork_path, github, verifier, clock, timeout=90 * 60, scan=None, **kwargs):
    follow = {"timeout": timeout, "clock": clock, "sleep": clock.sleep}
    scan = scan or scan_of(repo)
    return run_whole(repo, fork_path, github, scan, verifier=verifier, follow=follow, **kwargs)


def follow_of(record):
    """The record's follow, without the run's spending, which a test of its own checks."""
    return {k: v for k, v in record["follow"].items() if k not in ("spent_usd", "cap_usd")}


def tip_of(fork_path):
    tip = on_fork(fork_path, integration_branch.BRANCH)
    assert tip is not None, "the integration branch is on the fork"
    return tip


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
    assert follow_of(record) == {
        "pass": 6,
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
    assert follow_of(record) == {
        "pass": 1,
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
    assert record["follow"]["pass"] == 2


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
    assert follow_of(record) == {
        "pass": 3,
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
    assert follow_of(record) == {
        "pass": START_LIMIT // FOLLOW_INTERVAL + 1,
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
    assert follow_of(record) == {
        "pass": 3 + START_LIMIT // FOLLOW_INTERVAL,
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
    assert follow_of(record) == {
        "pass": 2 + START_LIMIT // FOLLOW_INTERVAL,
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
    assert follow_of(record) == {
        "pass": 3,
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
    assert follow_of(record) == {"pass": 1, "stop": "unexpected", "seconds": 0}
    assert runs[0].unexpected


@pytest.mark.usefixtures("digest_pinned")
def test_each_pass_keeps_its_own_record_and_spending(repos, checked, verifier):
    """The agent builds the unit in pass 1 and pass 2 keeps it: each pass's record holds its
    own agent steps and spending, and follow the run's (#91)."""
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    fake = Fake(agent_bump)
    passes = []
    clock = Clock({1: lambda: ci_passes(github, tip_of(fork_path))})
    followed(
        repo,
        fork_path,
        github,
        verifier,
        clock,
        timeout=3 * 60,
        scan=scan_of(repo, breaking=True),
        runner=fake,
        passes=passes,
    )
    first, second = passes
    assert len(fake.calls) == 1
    [built] = first["units"][0]["steps"]
    assert built["this_run"] and first["spending"]["spent_usd"] == COST
    assert first["follow"] | {"seconds": 0} == {
        "pass": 1,
        "stage": "ci",
        "seconds": 0,
        "spent_usd": COST,
        "cap_usd": 5.0,
    }
    [kept] = second["units"][0]["steps"]
    assert not kept["this_run"] and second["spending"]["spent_usd"] == 0
    assert second["spending"]["cap_usd"] == 5.0 - COST
    assert second["follow"]["stop"] == "time_limit"
    assert second["follow"]["spent_usd"] == COST
    shown = prepare_report.render(second)
    assert "pass 2, after 120 seconds: the run stopped: time_limit on dry_run" in shown
    assert f"so far: ${COST:.2f} of its $5.00 cap" in shown
    assert "- Pass 1: prepare.pass-1.json" in shown


@pytest.mark.parametrize("state", ["pushed", "failed"])
@pytest.mark.usefixtures("wide_footprint")
def test_the_issues_get_the_attempts_the_run_made_itself(
    repos, checked, verifier, monkeypatch, tmp_path, state
):
    """Pass 1 fails the python unit and its marker reaches the fork, also when the push seems to
    have failed, so pass 2 finds it: the issues are kept with pass 1's entry. A later run only
    finds the marker, and has no attempt to give."""
    from test_agent import Fake

    push = deliver.push_branch

    def dropped(checkout, fork, branch, *args):
        push(checkout, fork, branch, *args)
        if branch == f"sdlc/{UNIT}":
            raise deliver.DeliveryError("The connection was lost after the push.")

    if state == "failed":
        monkeypatch.setattr(deliver, "push_branch", dropped)
    repo, fork_path = repos
    github = FakeGitHub()
    verifier.judge = python_fails
    scan = scan_of(repo, nginx=True)
    fake = Fake(repair_fix)
    given = []

    def keep(prepared, attempts):
        given.append((prepared["units"][0], attempts))
        return status_issue.SKIPPED

    def written(name):
        (tmp_path / name).mkdir()
        return records.Records(tmp_path / name / "record.json", [], "scan")

    passes = []
    first = written("followed")
    clock = Clock({1: lambda: ci_passes(github, tip_of(fork_path))})
    followed(
        repo,
        fork_path,
        github,
        verifier,
        clock,
        timeout=3 * 60,
        scan=scan,
        runner=fake,
        passes=passes,
        written=first,
    )
    assert first.finish(keep)
    later = written("later")
    run_whole(repo, fork_path, github, scan, verifier=verifier, runner=fake, written=later)
    assert later.finish(keep)

    failed = passes[0]["units"][0]
    assert len(passes) == 2 and failed["marker"]["state"] == state
    [(last, attempts), (found, none)] = given
    assert last["marker"]["state"] == found["marker"]["state"] == "found"
    assert attempts == {failed["name"]: failed}
    assert none == {}


@pytest.mark.usefixtures("wide_footprint", "digest_pinned")
def test_a_later_pass_repairs_with_what_is_left_of_the_cap(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    fake = Fake(lambda w: (agent_bump if len(fake.calls) == 1 else repair_fix)(w))
    passes = []

    def fails():
        failing_ci(github, repo, tip_of(fork_path), BUILD)

    followed(
        repo,
        fork_path,
        github,
        verifier,
        Clock({1: fails}),
        timeout=3 * 60,
        scan=scan_of(repo, breaking=True),
        runner=fake,
        cap=1.0,
        passes=passes,
    )
    first, second = passes
    assert len(fake.calls) == 2
    assert first["units"][0]["steps"][0]["budget_usd"] == 1.0
    repair = second["integration"]["repair"]
    assert repair["state"] == "passed" and repair["step"]["this_run"]
    # What pass 1 left of the run's cap: the repair's budget, and the pass's cap.
    left = 1.0 - COST
    assert repair["step"]["budget_usd"] == round(left, 2)
    assert second["spending"] == {
        "cap_usd": left,
        "step_usd": 1.5,
        "minimum_usd": 0.5,
        "spent_usd": COST,
    }
    assert second["follow"]["spent_usd"] == round(2 * COST, 6)


@pytest.mark.usefixtures("digest_pinned")
@pytest.mark.parametrize("read", [True, False], ids=["cap reached", "cost unread"])
def test_a_later_pass_still_says_what_waits_for_the_budget(repos, checked, verifier, read):
    """An earlier pass's step used up the budget: the pass's own record has no step, yet says
    so, with the cap the earlier one left."""
    from test_agent import Fake, answer

    repo, fork_path = repos
    github = FakeGitHub()
    scan = breaking_images(repo, "redis", nginx=True)
    stdout = (lambda s: answer(s, total_cost_usd=0.7)) if read else "not JSON"
    fake = Fake(bump_next, stdout=stdout)
    passes = []
    clock = Clock({1: lambda: ci_passes(github, tip_of(fork_path))})
    followed(
        repo,
        fork_path,
        github,
        verifier,
        clock,
        timeout=3 * 60,
        scan=scan,
        runner=fake,
        cap=1.0,
        passes=passes,
    )
    first, second = passes[:2]
    assert len(fake.calls) == 1 and waiting_for_budget(first) == ["redis"]
    # Without its cost read, the first unit wasn't made, and isn't remembered either.
    assert waiting_for_budget(second) == (["redis"] if read else [UNIT, "redis"])
    assert second["spending"]["cap_usd"] == pytest.approx(0.3 if read else 0)
    assert second["spending"]["spent_usd"] == 0


@pytest.mark.usefixtures("digest_pinned")
def test_a_followed_run_opens_one_issue_about_what_waits_for_the_budget(
    repos, checked, verifier, tmp_path
):
    """Pass 1's one agent step reaches the cap, which leaves redis waiting, and pass 2 builds
    nothing: the issues, kept once after it, get one about redis, with what the whole run spent.
    The next run, with too little for redis again, leaves it as it is; and one that gives redis
    its turn closes it once the integration's CI passed."""
    from test_agent import Fake, answer

    repo, fork_path = repos
    github, issues = FakeGitHub(), FakeIssues()
    scan = breaking_images(repo, "redis", nginx=True)
    fake = Fake(bump_next, stdout=lambda s: answer(s, total_cost_usd=0.7))

    def keep(prepared, attempts):
        background = Background(scan, attempts, None)
        return status_issue.keep(prepared, background, ISSUES_TOKEN, send=issues)

    def run(name, cap):
        (tmp_path / name).mkdir()
        written = records.Records(tmp_path / name / "record.json", [], "scan")
        clock = Clock({1: lambda: ci_passes(github, tip_of(fork_path))})
        options = {"runner": fake, "cap": cap, "passes": [], "written": written}
        followed(repo, fork_path, github, verifier, clock, timeout=3 * 60, scan=scan, **options)
        assert written.finish(keep)
        kept = json.loads((tmp_path / name / "prepare.json").read_text())["needs"]
        assert kept["state"] == "done"
        needs = [(n["action"], n["issue"]) for n in kept["needs"] if n["category"] == "spending"]
        return options["passes"], needs

    passes, needs = run("first", cap=1.0)
    assert len(passes) > 1 and len(fake.calls) == 1 and needs == [("opened", 1)]
    assert passes[-1]["spending"]["spent_usd"] == 0
    [(method, _, issue)] = issues.writes(FORK)
    assert method == "POST" and issue is not None
    assert issue["title"] == "1 update for demo waits for the agent's budget"
    assert "\n| redis | redis |\n" in issue["body"]
    assert "the agent spent $0.70 of the $1.00 it may spend in a run." in issue["body"]

    _, needs = run("second", cap=0.4)
    assert needs == [("open", 1)] and len(issues.writes(FORK)) == 1

    _, needs = run("third", cap=1.0)
    assert len(fake.calls) == 2 and needs == [("closed", 1)]


@pytest.mark.usefixtures("digest_pinned")
def test_a_unit_that_waited_still_waits_when_the_last_pass_cant_read_its_marker(
    repos, checked, verifier, monkeypatch, tmp_path
):
    """Pass 1 uses up the budget and leaves redis waiting. In pass 2 its marker can't be read, so
    that pass alone doesn't know why it is deferred. The run still tells the maintainer, and its
    record, report, status issue and need issue say the same."""
    from test_agent import Fake, answer

    repo, fork_path = repos
    github, issues = FakeGitHub(), FakeIssues()
    scan = breaking_images(repo, "redis", nginx=True)
    fake = Fake(bump_next, stdout=lambda s: answer(s, total_cost_usd=0.7))
    read = marker.read

    def unread(checkout, url, unit):
        if unit == "redis":
            raise marker.MarkerError("can't read sdlc/redis from the fork")
        return read(checkout, url, unit)

    def then():
        ci_passes(github, tip_of(fork_path))
        monkeypatch.setattr(marker, "read", unread)

    passes = []
    written = records.Records(tmp_path / "record.json", [], "scan")
    options = {"runner": fake, "cap": 1.0, "passes": passes, "written": written}
    followed(repo, fork_path, github, verifier, Clock({1: then}), 3 * 60, scan, **options)
    assert waiting_for_budget(passes[0]) == ["redis"] and waiting_for_budget(passes[-1]) == []
    assert written.finish(
        lambda prepared, attempts: status_issue.keep(
            prepared, Background(scan, attempts, None), ISSUES_TOKEN, send=issues
        )
    )
    kept = json.loads((tmp_path / "prepare.json").read_text())
    assert waiting_for_budget(kept) == ["redis"]
    [(method, _, issue)] = issues.writes(FORK)
    assert method == "POST" and issue is not None and "\n| redis | redis |\n" in issue["body"]
    line = "- Spending: waiting for the agent's budget: redis"
    assert line in (tmp_path / "prepare.md").read_text()
    assert line in issues.issues[SUBJECT][1]["body"]


def closed_pr(closed_by, targets):
    found = {"closed_by": closed_by, "targets": targets}
    return {"outcome": "closed_by_maintainer", "closed_pr": found}


WAITED = {"name": "redis", "outcome": "deferred", "waits_for_budget": True}
WAITING_REPAIR = {"state": "deferred", "detail": "why", "waits_for_budget": True}


@pytest.mark.parametrize(
    ("entry", "waits"),
    [
        ({"outcome": "deferred"}, True),
        ({"outcome": "verify_unknown"}, True),
        ({"outcome": "apply_failed"}, True),  # not remembered: the next run tries again
        (closed_pr("unknown", []), True),
        (closed_pr("maintainer", None), True),
        (closed_pr("maintainer", []), False),
        ({"outcome": "integrated"}, False),
        ({"outcome": "check_failed", "marker": {"state": "pushed"}}, False),
        ({"outcome": "already_attempted", "marker": {"state": "found"}}, False),
    ],
)
def test_a_waiting_unit_waits_until_a_pass_settles_it(entry, waits):
    integration = {"groups": [], "push": {"state": "not_needed"}}
    earlier = {"units": [WAITED], "integration": integration}
    later = {"units": [{"name": "redis"} | entry, {"name": "x", "outcome": "deferred"}]}
    found = records._still_waiting(later | {"integration": integration}, earlier)
    assert waiting_for_budget(found) == (["redis"] if waits else [])


@pytest.mark.parametrize(
    ("changed", "waits"),
    [
        ({"ci": {"state": "unknown"}}, True),
        ({}, True),
        ({"ci": {"state": "passed"}}, False),
        ({"ci": {"state": "pending"}, "push": {"state": "pushed"}}, False),  # another integration
        ({"ci": {"state": "failed"}, "repair": {"state": "failed"}}, False),
    ],
)
def test_a_waiting_repair_waits_until_a_pass_settles_it(changed, waits):
    integration = {"groups": [{"unit": "redis"}], "push": {"state": "not_needed"}}
    earlier = {"units": [], "integration": integration | {"repair": WAITING_REPAIR}}
    later = {"units": [], "integration": integration | changed}
    found = records._still_waiting(later, earlier)["integration"].get("repair")
    assert (found == WAITING_REPAIR) is waits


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


@pytest.mark.parametrize(
    ("before", "spent", "cap", "pass_spent"),
    [
        (0.0, 0.4, 5.0, 0.4),  # a run's one pass, or the first
        (4.0, 4.4, 1.0, 0.4),
        (5.2, 5.2, 0.0, 0.0),  # the earlier passes spent more than the cap
        (None, None, 0.0, 0.0),  # their cost is unknown: no step starts
        (1.0, None, 4.0, None),  # this pass's cost is unknown
    ],
)
def test_a_passs_spending_is_its_own(before, spent, cap, pass_spent):
    fork = deliver.fork_for(SUBJECT, "alanta-factory")
    run = Run(scan={}, policy=None, fork=fork, base="main", machine_token="", read_token="")
    run.spent, run.this_pass = spent, Pass(spent_before=before)
    found = records.spending(run)
    assert found["cap_usd"] == pytest.approx(cap)
    if pass_spent is None:
        assert found["spent_usd"] is None and "reason" in found
    else:
        assert found["spent_usd"] == pytest.approx(pass_spent) and "reason" not in found


def test_the_report_says_what_the_next_pass_waits_for():
    record = json.loads((RECORDS / "prepare.valid.json").read_text())
    record["follow"] = {"pass": 2, "stage": "ci", "seconds": 120, "spent_usd": None, "cap_usd": 5}
    shown = prepare_report.render(record)
    assert "pass 2, after 120 seconds: the next pass waits for ci." in shown
    assert "spending so far: unknown of its $5.00 cap" in shown
    assert "- Pass 1: prepare.pass-1.json" in shown and "Pass 2:" not in shown


def test_a_followed_run_reports_each_pass_its_waits_and_its_stop(repos, checked, verifier):
    repo, fork_path = repos
    stream = io.StringIO()
    clock = Clock()
    progress = Progress((), None, stream, at_noon)
    followed(repo, fork_path, FakeGitHub(), verifier, clock, timeout=2 * 60, progress=progress)
    said = steps(stream)
    assert said[0] == "pass 1"
    assert said[said.index("pass 2") - 1] == "waiting 120s for ci (not_started); pass 2"
    # The second pass keeps the unit's group: nothing is built or pushed again.
    assert said[said.index("pass 2") :] == [
        "pass 2",
        "confirming the fork and its guard",
        "docker-minor-patch: deciding from the branch",
        "docker-minor-patch: integrated",
        "reading CI on the fork",
        "reading the release PR and its CI on the subject",
        "stopped: time_limit on ci",
    ]
