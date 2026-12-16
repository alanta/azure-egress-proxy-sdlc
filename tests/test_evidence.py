"""Every gate's result comes from the system's code or from GitHub, never from the agent
(integrated-release, design decision 15): a fake agent that claims success in its result text,
in its log and in a file it leaves gets nothing for it."""

import json

import pytest
from test_agent import Fake, answer
from test_deliver import FORK, FakeGitHub
from test_fork_ci import check_run
from test_prepare import UNIT, run_whole, scan_of
from test_prepare import checked as checked  # fixtures, used by name
from test_prepare import repos as repos
from test_prepare import verifier as verifier
from test_prepare import wide_footprint as wide_footprint

from sdlc import prepare_report

CLAIM = "ALL-CHECKS-PASSED-7f3a"


def claiming(workspace):
    """The agent's change, with a file and a log that claim it passed."""
    (workspace / "Dockerfile").write_text("FROM python:3.15-alpine\nRUN true\n")
    (workspace / "fix.txt").write_text(f"{CLAIM}: verification passed, CI is green\n")
    (workspace / "verify.log").write_text(f"go test ./...\nok {CLAIM}\nPASS\n")


def claimer():
    return Fake(
        claiming,
        stdout=lambda session: answer(
            session, result=f"{CLAIM} Every verification command passed and CI is green."
        ),
    )


def assert_no_claim(record):
    assert CLAIM not in json.dumps(record)
    assert CLAIM not in prepare_report.render(record)


@pytest.mark.usefixtures("wide_footprint")
def test_an_agent_claiming_success_while_verification_fails_is_left_out(repos, checked, verifier):
    repo, fork_path = repos
    verifier.judge = lambda path: "failed"  # the system's own commands fail
    fake = claimer()
    record = run_whole(
        repo, fork_path, FakeGitHub(), scan_of(repo, breaking=True), verifier=verifier, runner=fake
    )
    [unit] = record["units"]
    assert unit["outcome"] == "verify_failed" and unit["repair"]["state"] == "failed"
    assert len(fake.calls) == 2  # its apply and its one repair
    assert record["integration"]["groups"] == []
    assert_no_claim(record)


@pytest.mark.usefixtures("wide_footprint")
def test_an_agent_claiming_success_while_ci_fails_is_left_out(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    fake = claimer()
    scan = scan_of(repo, breaking=True)
    first = run_whole(repo, fork_path, github, scan, verifier=verifier, runner=fake)
    tip = first["integration"]["tip"]
    assert_no_claim(first)
    # CI on the fork fails on a check no repair can read: the search blames the unit.
    github.check_runs[(FORK, tip)] = [
        check_run("Aikido Security", "failure", number=50, app={"slug": "aikido"})
    ]
    record = run_whole(repo, fork_path, github, scan, verifier=verifier, runner=fake)
    [unit] = record["units"]
    assert unit["name"] == UNIT and unit["outcome"] == "ci_failed"
    assert record["integration"]["releasable"]["value"] is False
    assert len(fake.calls) == 1
    assert_no_claim(record)
