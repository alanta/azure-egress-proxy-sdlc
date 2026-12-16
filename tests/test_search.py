"""The search for the unit that breaks the integration's CI (integrated-release, design
decision 9): the next step from recorded CI per prefix, and the runs that take it, over local
repositories, a fake GitHub API and a fake agent."""

import pytest
from test_deliver import FORK, SUBJECT, FakeGitHub, git
from test_fork_ci import check_run
from test_integration_repair import BUILD, failing_ci
from test_prepare import NGINX, UNIT, on_fork, repair_fix, run_whole, scan_of
from test_prepare import checked as checked  # fixtures, used by name
from test_prepare import repos as repos
from test_prepare import verifier as verifier
from test_prepare import wide_footprint as wide_footprint

from sdlc import ci, deliver, prepare, prepare_report, search
from sdlc.search import FAILS, PASSES, PENDING, UNKNOWN, UNTESTED


def ci_of(*runs, running=False):
    """A prefix's CI as `ci.read` gives it, of these (name, status, conclusion) runs."""
    check_runs = [{"name": n, "status": s, "conclusion": c} for n, s, c in runs]
    found = {"state": "passed", "head": "1" * 40, "check_runs": check_runs}
    if not check_runs:
        found |= {"state": "unknown", "reason": ci.NO_RUNS}
    if running:
        found["workflows_running"] = True
    return found


FAILING = ["Build and test .NET solution"]
AIKIDO = "Aikido Security"


@pytest.mark.parametrize(
    ("read", "result"),
    [
        (ci_of(("Build and test .NET solution", "completed", "failure")), FAILS),
        (ci_of(("Build and test .NET solution", "completed", "success")), PASSES),
        (ci_of(("Build and test .NET solution", "completed", "skipped")), PASSES),
        # A path-gated job that didn't run on the prefix, in a CI that completed.
        (ci_of(("Lint workflows", "completed", "success")), PASSES),
        (ci_of(("Build and test .NET solution", "in_progress", None)), PENDING),
        (ci_of(("Lint workflows", "completed", "success"), running=True), PENDING),
        (ci_of(), UNTESTED),
        ({"state": "unknown", "head": "1" * 40, "check_runs": [], "reason": "no"}, UNKNOWN),
        # A failure decides even while other jobs run.
        (ci_of(("Build and test .NET solution", "completed", "failure"), running=True), FAILS),
    ],
)
def test_a_prefix_is_judged_against_the_failing_checks(read, result):
    assert search.result(read, FAILING, set(FAILING)) == result


def test_another_apps_check_absent_from_a_prefix_leaves_it_untested():
    # It may report after the Actions runs completed.
    assert search.result(ci_of(("Lint workflows", "completed", "success")), [AIKIDO]) == UNTESTED


def test_four_units_with_the_second_breaking_take_two_rounds_and_blame_the_second():
    # Round one: only the tip is known to fail; the prefix of two units is tested.
    first = search.next_step([UNTESTED, UNTESTED, UNTESTED, FAILS], None)
    assert first == search.Step(search.TESTING, 1)
    # Round two: it fails, so the prefix of one unit is tested.
    second = search.next_step([UNTESTED, FAILS, UNTESTED, FAILS], 1)
    assert second == search.Step(search.TESTING, 0)
    # It passes: the second unit is the culprit.
    assert search.next_step([PASSES, FAILS, UNTESTED, FAILS], 0) == search.Step(search.FOUND, 1)


def test_a_pending_prefix_tests_nothing_else():
    assert search.next_step([UNTESTED, PENDING, UNTESTED, FAILS], 1) == search.Step(PENDING, 1)
    # Just moved there, CI hasn't reported yet.
    assert search.next_step([UNTESTED, UNTESTED, UNTESTED, FAILS], 1) == search.Step(PENDING, 1)


def test_a_prefix_whose_ci_cant_be_read_stops_the_search():
    assert search.next_step([UNKNOWN, UNTESTED, FAILS], None) == search.Step(UNKNOWN)


def test_a_passing_unit_prefix_under_a_failing_tip_blames_the_integration_repair():
    # Two units and the repair on top: the units pass, the tip with the repair fails.
    assert search.next_step([UNTESTED, PASSES, FAILS], None) == search.Step(search.FOUND, 2)


@pytest.mark.parametrize(
    "results",
    [
        [UNTESTED, UNTESTED, UNTESTED, UNTESTED, UNTESTED, FAILS],
        [PASSES, UNTESTED, FAILS, UNTESTED, FAILS],
        [UNTESTED, PASSES, UNTESTED, UNTESTED, FAILS],
    ],
)
def test_the_same_ci_results_always_give_the_same_next_prefix(results):
    steps = {search.next_step(list(results), None) for _ in range(5)}
    assert len(steps) == 1
    [step] = steps
    assert step.state == search.TESTING
    failing = results.index(FAILS)
    passing = max((i for i in range(failing) if results[i] == PASSES), default=-1)
    assert passing < step.index < failing


def test_a_single_failing_unit_is_the_culprit_at_once():
    assert search.next_step([FAILS], None) == search.Step(search.FOUND, 0)


# The runs that take the search's steps.


def two_units_failing(repo, fork_path, github, verifier):
    """A run with two units, then CI failed on its tip on a new readable check, and the
    integration's repair failed: the tips of the units' prefixes."""
    from test_agent import Fake

    scan = scan_of(repo, nginx=True)
    record = run_whole(repo, fork_path, github, scan, verifier=verifier)
    tops = [g["top"] for g in record["integration"]["groups"]]
    failing_ci(github, repo, tops[-1], BUILD)
    verifier.judge = lambda path: "failed" if (path / "fix.txt").exists() else "passed"
    failed = run_whole(repo, fork_path, github, scan, verifier=verifier, runner=Fake(repair_fix))
    repair = failed["integration"]["repair"]
    assert repair["state"] == "failed" and "the search" in repair["detail"]
    # sdlc/trial at the tip says the search is under way, without CI on it.
    assert on_fork(fork_path, "sdlc/trial") == tops[-1]
    assert not [pr for pr in github.fork_prs.values() if pr["head"] == "sdlc/trial"]
    return scan, tops


@pytest.mark.usefixtures("wide_footprint")
@pytest.mark.parametrize("breaking", [UNIT, NGINX])
def test_a_search_tests_a_prefix_then_blames_the_unit_that_breaks_ci(
    repos, checked, verifier, breaking
):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    scan, tops = two_units_failing(repo, fork_path, github, verifier)
    fake = Fake(repair_fix)
    # The next run tests the prefix of the first unit on sdlc/trial, and repairs nothing.
    record = run_whole(repo, fork_path, github, scan, verifier=verifier, runner=fake)
    found = record["integration"]["search"]
    # Aikido's failure, unreadable and not pre-existing, is among the failing checks too.
    assert found["state"] == "testing" and found["failing_checks"] == [BUILD, AIKIDO]
    assert found["testing"] == {"unit": UNIT, "commit": tops[0], "result": "untested"}
    assert found["trial_pr"]["state"] == "opened"
    assert on_fork(fork_path, "sdlc/trial") == tops[0]
    [trial_pr] = [pr for pr in github.fork_prs.values() if pr["head"] == "sdlc/trial"]
    assert trial_pr["base"] == "sdlc/base" and trial_pr["state"] == "open"
    assert "repair" not in record["integration"] and fake.calls == []
    # While its CI runs, the search waits and tests nothing else.
    github.check_runs[(FORK, tops[0])] = [check_run(BUILD, None, number=70)]
    record = run_whole(repo, fork_path, github, scan, verifier=verifier, runner=fake)
    assert record["integration"]["search"]["state"] == "pending"
    assert on_fork(fork_path, "sdlc/trial") == tops[0]
    # Its result decides.
    conclusion = "failure" if breaking == UNIT else "success"
    github.check_runs[(FORK, tops[0])] = [
        check_run(BUILD, conclusion, number=71),
        check_run(AIKIDO, "success", number=72, app={"slug": "aikido"}),
    ]
    record = run_whole(repo, fork_path, github, scan, verifier=verifier, runner=fake)
    found = record["integration"]["search"]
    assert found["state"] == "found" and found["culprit"] == breaking
    by_name = {u["name"]: u for u in record["units"]}
    blamed = by_name[breaking]
    assert blamed["outcome"] == "ci_failed"
    assert blamed["marker"] == {
        "state": "pushed",
        "outcome": "ci_failed",
        "repair": False,
        "checks": [BUILD, AIKIDO],
    }
    other = by_name[NGINX if breaking == UNIT else UNIT]
    assert other["outcome"] == "integrated"
    integration = record["integration"]
    assert [g["unit"] for g in integration["groups"]] == [other["name"]]
    assert on_fork(fork_path, "sdlc/integration") == integration["tip"]
    # The search is over: sdlc/trial is back at the scanned commit, its PR closed.
    assert on_fork(fork_path, "sdlc/trial") == git(repo, "rev-parse", "HEAD")
    assert trial_pr["state"] == "closed" and fake.calls == []
    report = prepare_report.render(record)
    assert f"- Search: found the culprit, {breaking}" in report


@pytest.mark.usefixtures("wide_footprint")
def test_a_repair_that_breaks_another_check_is_blamed_and_no_second_one_is_made(
    repos, checked, verifier
):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    scan = scan_of(repo)
    tip = run_whole(repo, fork_path, github, scan, verifier=verifier)["integration"]["tip"]
    failing_ci(github, repo, tip, BUILD)
    fake = Fake(repair_fix)
    repaired = run_whole(repo, fork_path, github, scan, verifier=verifier, runner=fake)
    repaired_tip = repaired["integration"]["tip"]
    # The repair fixed the build and broke the tests, which passed on the unit's prefix.
    scanned = git(repo, "rev-parse", "HEAD")
    github.check_runs[(SUBJECT, scanned)].append(check_run("Proxy tests", number=110, suite=1))
    github.check_runs[(FORK, tip)].append(check_run("Proxy tests", number=52))
    github.check_runs[(FORK, repaired_tip)] = [
        check_run(BUILD, number=80),
        check_run("Proxy tests", "failure", number=81),
    ]
    record = run_whole(repo, fork_path, github, scan, verifier=verifier, runner=fake)
    integration = record["integration"]
    found = integration["search"]
    assert found["state"] == "found" and found["culprit"] == "integration"
    assert found["failing_checks"] == ["Proxy tests"]
    assert [p["result"] for p in found["prefixes"]] == ["passes", "fails"]
    assert integration["tip"] == tip and on_fork(fork_path, "sdlc/integration") == tip
    assert "repair" not in integration and [u["joined"] for u in record["units"]] == ["kept"]
    # sdlc/trial stays at the new tip, so the search goes on there without a second repair.
    assert on_fork(fork_path, "sdlc/trial") == tip
    again = run_whole(repo, fork_path, github, scan, verifier=verifier, runner=fake)
    assert again["integration"]["search"]["culprit"] == UNIT and len(fake.calls) == 1
    assert again["units"][0]["outcome"] == "ci_failed"


def test_a_culprit_on_the_found_branch_is_left_out_while_a_new_unit_joins(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    github.check_runs[(FORK, tip)] = [
        check_run("Aikido Security", "failure", number=50, app={"slug": "aikido"})
    ]
    # A new unit joins on top: the culprit is still the first one, from the found branch's CI.
    record = run_whole(repo, fork_path, github, scan_of(repo, nginx=True), verifier=verifier)
    assert record["integration"]["search"]["culprit"] == UNIT
    assert [u["outcome"] for u in record["units"]] == ["ci_failed", "integrated"]


def test_nothing_is_searched_for_a_branch_of_an_earlier_scanned_commit(repos, checked, verifier):
    from test_prepare import moved

    repo, fork_path = repos
    github = FakeGitHub()
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    github.check_runs[(FORK, tip)] = [
        check_run("Aikido Security", "failure", number=50, app={"slug": "aikido"})
    ]
    moved(repo)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert "search" not in record["integration"]
    assert [u["joined"] for u in record["units"]] == ["carried"]
    assert prepare.CI_FAILED not in [u["outcome"] for u in record["units"]]


def aikido_alone(repo, fork_path, github, verifier, scan=None):
    """A first run's tip, whose CI then failed on Aikido's check alone, which no repair can
    read: the search starts at once."""
    record = run_whole(repo, fork_path, github, scan or scan_of(repo), verifier=verifier)
    tip = record["integration"]["tip"]
    github.check_runs[(FORK, tip)] = [
        check_run(AIKIDO, "failure", number=50, app={"slug": "aikido"})
    ]
    return tip


def test_an_unread_scanned_commit_blames_nothing(repos, checked, verifier):
    from sdlc.dependabot import Response

    repo, fork_path = repos
    github = FakeGitHub()
    aikido_alone(repo, fork_path, github, verifier)
    github.read_fail[f"/repos/{SUBJECT}/commits"] = Response(500, {}, b"{}")
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    found = record["integration"]["search"]
    assert found["state"] == "unknown" and found["reason"] == prepare.SCAN_UNREAD
    [unit] = record["units"]
    assert unit["outcome"] == "integrated" and "marker" not in unit


def test_a_culprit_whose_targets_changed_isnt_blamed(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    aikido_alone(repo, fork_path, github, verifier)
    record = run_whole(
        repo, fork_path, github, scan_of(repo, version="3.14-alpine"), verifier=verifier
    )
    assert "search" not in record["integration"]
    [unit] = record["units"]
    assert unit["outcome"] == "integrated" and unit["joined"] == "built"


def test_a_culprit_whose_marker_wasnt_pushed_leaves_the_forks_branch(
    repos, checked, verifier, monkeypatch
):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = aikido_alone(repo, fork_path, github, verifier)
    real = prepare.Run.push

    def refusing(self, checkout, branch, head, lease):
        if branch == f"sdlc/{UNIT}":
            raise deliver.LeaseRefused("the branch moved")
        return real(self, checkout, branch, head, lease)

    monkeypatch.setattr(prepare.Run, "push", refusing)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    [unit] = record["units"]
    assert unit["outcome"] == "ci_failed" and unit["marker"]["state"] == "failed"
    assert record["integration"]["push"]["state"] == "left"
    assert on_fork(fork_path, "sdlc/integration") == tip


@pytest.mark.usefixtures("wide_footprint")
def test_a_prefix_under_test_gets_its_pr_inside_the_fork_while_it_waits(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    scan, tops = two_units_failing(repo, fork_path, github, verifier)
    run_whole(repo, fork_path, github, scan, verifier=verifier)
    [trial_pr] = [pr for pr in github.fork_prs.values() if pr["head"] == "sdlc/trial"]
    trial_pr["state"] = "closed"  # someone closed it, or it failed to open
    record = run_whole(repo, fork_path, github, scan, verifier=verifier)
    found = record["integration"]["search"]
    assert found["state"] == "pending" and found["trial_pr"]["state"] == "opened"
    assert on_fork(fork_path, "sdlc/trial") == tops[0]
