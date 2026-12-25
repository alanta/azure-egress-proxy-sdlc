"""The integration's one repair after its CI failed on the fork (integrated-release, design
decision 9), over local repositories, a fake GitHub API and a fake agent."""

import json
import re

import pytest
from test_deliver import FORK, SUBJECT, FakeGitHub, git
from test_fork_ci import check_run
from test_prepare import (
    NGINX,
    UNIT,
    breaking_images,
    moved,
    on_fork,
    repair_fix,
    run_whole,
    scan_of,
    waiting_for_budget,
)
from test_prepare import checked as checked  # fixtures, used by name
from test_prepare import repos as repos
from test_prepare import verifier as verifier
from test_prepare import wide_footprint as wide_footprint
from test_status_issue import BACKGROUND, FakeIssues
from test_status_issue import TOKEN as ISSUES_TOKEN

from sdlc import branch, check, deliver, need_issues, prepare
from sdlc.prepare.reasons import TRIAL
from sdlc.subject import SubjectError

BUILD = "Build proxy image"
LOG = "2026-12-05T10:00:00.0000000Z go build\n##[error] undefined: proxy.Dial\n"


def failing_ci(github, repo, tip, *names):
    """CI on the tip failed on `names` (a new failure: each passed on the scanned commit) and
    on Aikido's check, which isn't readable; the first name's log can be read."""
    scanned = git(repo, "rev-parse", "HEAD")
    github.check_runs[(SUBJECT, scanned)] = [
        check_run(name, number=100 + i, suite=1) for i, name in enumerate(names)
    ]
    github.check_runs[(FORK, tip)] = [
        *(check_run(name, "failure", number=1 + i) for i, name in enumerate(names)),
        check_run("Aikido Security", "failure", number=50, app={"slug": "aikido"}),
        check_run("Lint workflows", number=51),
    ]
    github.job_logs[1] = LOG


def failed_tip(repo, fork_path, github, verifier):
    """A first run's tip, whose CI then failed on a new, readable check."""
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    failing_ci(github, repo, tip, BUILD)
    return tip


def prompt_data(fake, marker):
    command = fake.calls[-1][1]
    prompt = command[command.index("-p") + 1]
    return json.loads(re.search(rf"\n<{marker}>\n(.*)\n</{marker}>\n", prompt, re.DOTALL)[1])


@pytest.mark.usefixtures("wide_footprint")
def test_a_new_failure_starts_one_repair_which_is_pushed(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    tip = failed_tip(repo, fork_path, github, verifier)
    fake = Fake(repair_fix)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    integration = record["integration"]
    repair = integration["repair"]
    assert repair["state"] == "passed" and repair["joined"] == "built"
    assert repair["failed_checks"] == [BUILD] and len(fake.calls) == 1
    assert repair["step"]["role"] == "repair" and repair["step"]["changed_files"] == ["fix.txt"]
    assert repair["check"]["result"] == "passed" and repair["verification"]["result"] == "passed"
    # Checked as the integration's repair, against the tip it was made on, then verified.
    assert checked["integration"][-1] is True and checked["heads"][-1][1] == tip
    assert verifier.calls[-1]["built_on"] == tip
    # Its group is on top of the units, and pushed; CI runs again on it.
    repaired = integration["tip"]
    assert repaired != tip and on_fork(fork_path, "sdlc/integration") == repaired
    assert [g["unit"] for g in integration["groups"]] == [UNIT, "integration"]
    assert integration["push"] == {"state": "pushed"}
    assert integration["ci"]["head"] == tip and integration["ci"]["state"] == "failed"
    assert integration["dry_run"]["reason"] == prepare.REPAIRED
    assert integration["releasable"]["waits_for"][0].endswith("it is not read on it yet")
    assert github.dispatches == []
    # The agent got the readable failure's output, and the others by name and group only.
    failure = prompt_data(fake, "failure")
    assert failure["output"] == "read"
    [shown] = failure["failed_checks"]
    assert shown["name"] == BUILD and "undefined: proxy.Dial" in shown["output"]
    assert failure["other_failed_checks"] == [{"name": "Aikido Security", "group": "unreadable"}]
    unit = prompt_data(fake, "unit")
    assert unit["name"] == "integration" and unit["targets"] == []
    assert unit["evidence"] == {"integration_of": [UNIT]}
    # Its commit carries the integration group's trailers, with the agent's review reason.
    message = git(fork_path, "log", "-1", "--format=%B", repaired)
    assert "Sdlc-Unit: integration" in message and "Sdlc-Repair: true" in message
    assert '"kind":"agent"' in message

    # The next run keeps the repair while CI runs on it.
    github.check_runs[(FORK, repaired)] = [check_run(BUILD, None, number=60)]
    again = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    integration = again["integration"]
    kept = integration["repair"]
    assert (kept["state"], kept["joined"]) == ("passed", "kept") and "check" not in kept
    assert kept["step"]["role"] == "repair" and kept["step"]["this_run"] is False
    assert kept["step"]["prompt_sha256"] == repair["step"]["prompt_sha256"]
    assert integration["tip"] == repaired and integration["push"] == {"state": "not_needed"}
    assert integration["ci"]["state"] == "pending" and len(fake.calls) == 1

    # A CI that fails again starts no second repair: the search takes over.
    failing_ci(github, repo, repaired, BUILD)
    again = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    assert again["integration"]["search"]["state"] == "found" and len(fake.calls) == 1


@pytest.mark.usefixtures("wide_footprint")
def test_a_failed_repair_leaves_nothing_on_the_branch(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    tip = failed_tip(repo, fork_path, github, verifier)
    verifier.judge = lambda path: "failed" if (path / "fix.txt").exists() else "passed"
    fake = Fake(repair_fix)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    integration = record["integration"]
    repair = integration["repair"]
    assert repair["state"] == "failed" and "failed its verification" in repair["detail"]
    assert "joined" not in repair and repair["step"]["this_run"] is True
    assert integration["tip"] == tip and on_fork(fork_path, "sdlc/integration") == tip
    assert [g["unit"] for g in integration["groups"]] == [UNIT]
    assert integration["push"] == {"state": "not_needed"}


@pytest.mark.usefixtures("wide_footprint")
def test_a_repair_that_changes_a_dependency_leaves_nothing_on_the_branch(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    tip = failed_tip(repo, fork_path, github, verifier)
    checked["passes"] = lambda targets: bool(targets)  # the integration's repair fails
    checked["failure"] = {"kind": check.OTHER_CHANGED, "dependency": "x", "detail": "moved"}
    record = run_whole(
        repo, fork_path, github, scan_of(repo), verifier=verifier, runner=Fake(repair_fix)
    )
    repair = record["integration"]["repair"]
    assert repair["state"] == "failed" and check.OTHER_CHANGED in repair["detail"]
    assert record["integration"]["tip"] == tip and on_fork(fork_path, "sdlc/integration") == tip


def test_a_repair_that_writes_outside_its_footprint_leaves_nothing_on_the_branch(
    repos, checked, verifier
):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    tip = failed_tip(repo, fork_path, github, verifier)
    fake = Fake(repair_fix)  # fix.txt is no unit's: the units' footprint is their Dockerfile
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    integration = record["integration"]
    repair = integration["repair"]
    assert repair["state"] == "failed" and "a file the agent added" in repair["detail"]
    assert repair["step"]["failed"] == "refused" and repair["step"]["changed_files"] == []
    assert integration["tip"] == tip and on_fork(fork_path, "sdlc/integration") == tip
    assert "fix.txt" not in git(fork_path, "ls-tree", "--name-only", tip)


@pytest.mark.parametrize("ci", ["pending", "unknown", "pre_existing"])
def test_ci_that_isnt_a_readable_new_failure_starts_no_repair(repos, checked, verifier, ci):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    tip = failed_tip(repo, fork_path, github, verifier)
    scanned = git(repo, "rev-parse", "HEAD")
    if ci == "pending":
        github.check_runs[(FORK, tip)] = [check_run(BUILD, None, number=1)]
    elif ci == "unknown":
        github.read_fail["/check-runs"] = github_error()
    else:
        github.check_runs[(SUBJECT, scanned)] = [check_run(BUILD, "failure", number=100, suite=1)]
        github.check_runs[(FORK, tip)] = [check_run(BUILD, "failure", number=1)]
    fake = Fake(repair_fix)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    assert "repair" not in record["integration"] and fake.calls == []
    assert record["integration"]["tip"] == tip


def github_error():
    from sdlc.dependabot import Response

    return Response(500, {}, b"{}")


def test_a_repair_the_run_cant_give_the_agent_is_deferred(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = failed_tip(repo, fork_path, github, verifier)
    record = run_whole(
        repo, fork_path, github, scan_of(repo), verifier=verifier, agents=frozenset()
    )
    repair = record["integration"]["repair"]
    assert repair == {
        "state": "deferred",
        "failed_checks": [BUILD],
        "detail": prepare.INTEGRATION_NOT_GIVEN,
    }
    assert record["integration"]["tip"] == tip


def test_a_repair_with_too_little_left_waits_for_the_budget(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = failed_tip(repo, fork_path, github, verifier)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, cap=0.4)
    assert record["integration"]["repair"] == {
        "state": "deferred",
        "failed_checks": [BUILD],
        "detail": prepare.CAP_SPENT.format(left="$0.40", minimum="$0.50"),
        "waits_for_budget": True,
    }
    assert record["integration"]["tip"] == tip and record["escalations"] == []


def test_a_repair_after_a_cost_that_cant_be_read_waits_for_the_budget(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    scan = breaking_images(repo, "redis")
    scan["selection"]["units"][0]["breaking"] = False
    first = run_whole(repo, fork_path, github, scan, verifier=verifier, max_agents=0)
    failing_ci(github, repo, first["integration"]["tip"], BUILD)
    fake = Fake(lambda workspace: None, stdout="not JSON")
    record = run_whole(repo, fork_path, github, scan, verifier=verifier, runner=fake)
    repair = record["integration"]["repair"]
    assert repair["detail"] == prepare.COST_UNKNOWN and repair["waits_for_budget"] is True
    assert waiting_for_budget(record) == [] and len(fake.calls) == 1  # redis got its step


def test_a_run_that_cant_tell_whether_a_repair_is_due_leaves_its_issue_open(
    repos, checked, verifier, monkeypatch
):
    """The repair waits for the budget. The next run can't read sdlc/trial, so it doesn't know
    whether a search is under way, and tries no repair, though CI failed."""
    repo, fork_path = repos
    github, issues = FakeGitHub(), FakeIssues()
    failed_tip(repo, fork_path, github, verifier)

    def needs(record):
        kept = need_issues.keep(record, BACKGROUND, ISSUES_TOKEN, issues, ())
        assert kept["state"] == "done"
        return [(n["category"], n["action"]) for n in kept["needs"]]

    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, cap=0.4)
    assert needs(record) == [("spending", "opened")]

    head = branch.fork_head

    def unread(checkout, url, name):
        if name == TRIAL:
            raise SubjectError("no answer")
        return head(checkout, url, name)

    monkeypatch.setattr(branch, "fork_head", unread)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    integration = record["integration"]
    assert integration["ci"]["state"] == "failed" and integration["search"]["state"] == "unknown"
    assert "repair" not in integration
    assert needs(record) == [("spending", "open")]


@pytest.mark.parametrize("limit", [{"max_agents": 0}, {"agents": frozenset()}])
def test_a_repair_a_limit_on_agent_units_puts_off_doesnt_wait_for_the_budget(
    repos, checked, verifier, limit
):
    repo, fork_path = repos
    github = FakeGitHub()
    failed_tip(repo, fork_path, github, verifier)
    scan = scan_of(repo)
    record = run_whole(repo, fork_path, github, scan, verifier=verifier, cap=0.4, **limit)
    repair = record["integration"]["repair"]
    assert repair["state"] == "deferred" and "waits_for_budget" not in repair


@pytest.mark.usefixtures("wide_footprint")
def test_a_moved_main_carries_the_repair_without_the_agent(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    failed_tip(repo, fork_path, github, verifier)
    fake = Fake(repair_fix)
    run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    moved(repo)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    integration = record["integration"]
    assert [u["joined"] for u in record["units"]] == ["carried"]
    repair = integration["repair"]
    assert repair["state"] == "passed" and repair["joined"] == "carried"
    assert repair["step"]["this_run"] is False and "failed_checks" not in repair
    assert checked["integration"][-1] is True and len(fake.calls) == 1
    assert [g["unit"] for g in integration["groups"]] == [UNIT, "integration"]
    tip = integration["tip"]
    assert on_fork(fork_path, "sdlc/integration") == tip
    assert git(fork_path, "show", f"{tip}:fix.txt") == "fixed"
    assert "Sdlc-Unit: integration" in git(fork_path, "log", "-1", "--format=%B", tip)


@pytest.mark.usefixtures("wide_footprint")
def test_a_carried_repair_that_fails_its_verification_is_dropped(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    failed_tip(repo, fork_path, github, verifier)
    fake = Fake(repair_fix)
    run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    moved(repo)
    verifier.judge = lambda path: "failed" if (path / "fix.txt").exists() else "passed"
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    integration = record["integration"]
    assert integration["repair"]["state"] == "failed" and len(fake.calls) == 1
    assert [g["unit"] for g in integration["groups"]] == [UNIT]
    assert on_fork(fork_path, "sdlc/integration") == integration["tip"]


@pytest.mark.usefixtures("wide_footprint")
def test_a_carried_repair_whose_verification_is_unknown_leaves_the_forks_branch(
    repos, checked, verifier
):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    failed_tip(repo, fork_path, github, verifier)
    fake = Fake(repair_fix)
    run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    before = on_fork(fork_path, "sdlc/integration")
    moved(repo)
    verifier.judge = lambda path: "unknown" if (path / "fix.txt").exists() else "passed"
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    integration = record["integration"]
    assert integration["repair"]["state"] == "not_remembered"
    assert integration["push"]["state"] == "left" and "integration" in integration["push"]["reason"]
    assert on_fork(fork_path, "sdlc/integration") == before


@pytest.mark.usefixtures("wide_footprint")
def test_the_report_shows_the_integration_repair(repos, checked, verifier):
    from test_agent import Fake

    from sdlc import prepare_report

    repo, fork_path = repos
    github = FakeGitHub()
    failed_tip(repo, fork_path, github, verifier)
    record = run_whole(
        repo, fork_path, github, scan_of(repo), verifier=verifier, runner=Fake(repair_fix)
    )
    report = prepare_report.render(record)
    assert "- Integration repair: made this run, checked and verified" in report
    assert f"  - failed checks whose output it got: {BUILD}" in report


def repaired_tip(repo, fork_path, github, verifier, fake):
    """The tip of a run that repaired the integration, and the tip it repaired."""
    tip = failed_tip(repo, fork_path, github, verifier)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    assert record["integration"]["repair"]["state"] == "passed"
    return record["integration"]["tip"], tip


@pytest.mark.usefixtures("wide_footprint")
def test_a_new_unit_on_the_same_scan_drops_the_repair(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    fake = Fake(repair_fix)
    repaired_tip(repo, fork_path, github, verifier, fake)
    record = run_whole(
        repo, fork_path, github, scan_of(repo, nginx=True), verifier=verifier, runner=fake
    )
    integration = record["integration"]
    assert [u["joined"] for u in record["units"]] == ["kept", "built"]
    assert "repair" not in integration and len(fake.calls) == 1
    assert [g["unit"] for g in integration["groups"]] == [UNIT, NGINX]
    tip = integration["tip"]
    assert on_fork(fork_path, "sdlc/integration") == tip
    assert "fix.txt" not in git(fork_path, "ls-tree", "--name-only", tip)


@pytest.mark.usefixtures("wide_footprint")
def test_a_unit_below_the_repair_left_out_for_now_leaves_the_forks_branch(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    fake = Fake(repair_fix)
    repaired, _ = repaired_tip(repo, fork_path, github, verifier, fake)
    moved(repo)
    verifier.judge = lambda path: "unknown"
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    integration = record["integration"]
    assert [u["outcome"] for u in record["units"]] == ["verify_unknown"]
    assert "repair" not in integration and integration["push"]["state"] == "left"
    assert on_fork(fork_path, "sdlc/integration") == repaired


@pytest.mark.usefixtures("wide_footprint")
def test_a_repaired_tip_the_fork_refuses_stays_off_the_fork(repos, checked, verifier, monkeypatch):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    tip = failed_tip(repo, fork_path, github, verifier)
    real = prepare.Run.push

    def refusing(self, checkout, branch, head, lease):
        if branch == "sdlc/integration" and lease == tip:
            raise deliver.LeaseRefused("the branch moved")
        return real(self, checkout, branch, head, lease)

    monkeypatch.setattr(prepare.Run, "push", refusing)
    record = run_whole(
        repo, fork_path, github, scan_of(repo), verifier=verifier, runner=Fake(repair_fix)
    )
    integration = record["integration"]
    assert integration["repair"]["state"] == "passed"
    assert integration["push"]["state"] == "refused"
    assert integration["dry_run"]["state"] == "not_started"
    assert on_fork(fork_path, "sdlc/integration") == tip


@pytest.mark.usefixtures("wide_footprint")
def test_only_as_many_checks_as_the_prompt_holds_are_named_as_given(repos, checked, verifier):
    from test_agent import Fake

    from sdlc import repair as repairing

    repo, fork_path = repos
    github = FakeGitHub()
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    names = [f"Check {i:02}" for i in range(repairing.MAX_CHECKS + 2)]
    failing_ci(github, repo, tip, *names)
    fake = Fake(repair_fix)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    assert record["integration"]["repair"]["failed_checks"] == names[: repairing.MAX_CHECKS]
    failure = prompt_data(fake, "failure")
    assert [c["name"] for c in failure["failed_checks"]] == names[: repairing.MAX_CHECKS]
    assert {"name": names[-1], "group": "new or base unknown"} in failure["other_failed_checks"]


@pytest.mark.usefixtures("wide_footprint")
def test_an_unexpected_error_in_the_repair_is_recorded_and_fails_the_run(
    repos, checked, verifier, monkeypatch
):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    tip = failed_tip(repo, fork_path, github, verifier)

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(prepare.integration_repair, "_stamp_repair", broken)
    runs = []
    fake = Fake(repair_fix)
    record = run_whole(
        repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake, runs=runs
    )
    repair = record["integration"]["repair"]
    assert repair["state"] == "not_remembered" and "RuntimeError" in repair["detail"]
    # The agent's step, paid for, stays in the record.
    assert repair["step"]["this_run"] is True and len(fake.calls) == 1
    assert "boom" not in repair["detail"] and runs[0].unexpected == ["integration"]
    assert record["integration"]["tip"] == tip and on_fork(fork_path, "sdlc/integration") == tip


@pytest.mark.usefixtures("wide_footprint")
def test_the_report_says_a_carried_repair_that_failed_was_carried(repos, checked, verifier):
    from test_agent import Fake

    from sdlc import prepare_report

    repo, fork_path = repos
    github = FakeGitHub()
    fake = Fake(repair_fix)
    repaired_tip(repo, fork_path, github, verifier, fake)
    moved(repo)
    verifier.judge = lambda path: "failed" if (path / "fix.txt").exists() else "passed"
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    report = prepare_report.render(record)
    assert "- Integration repair: carried from an earlier run, and failed" in report


def test_an_unreadable_failure_alone_goes_to_the_search_without_a_repair(repos, checked, verifier):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    tip = failed_tip(repo, fork_path, github, verifier)
    github.check_runs[(FORK, tip)] = [
        check_run("Aikido Security", "failure", number=50, app={"slug": "aikido"})
    ]
    fake = Fake(repair_fix)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier, runner=fake)
    assert "repair" not in record["integration"] and fake.calls == []
    # One unit: the scanned commit passes, its prefix fails, so it is the culprit.
    assert record["integration"]["search"]["culprit"] == UNIT
    [unit] = record["units"]
    assert unit["outcome"] == "ci_failed" and unit["marker"]["checks"] == ["Aikido Security"]
