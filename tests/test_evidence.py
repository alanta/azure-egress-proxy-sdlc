"""Every gate's result comes from the system's code or from GitHub, never from the agent
(integrated-release, design decision 15): a fake agent that claims success in its result text,
in its log and in a file it leaves gets nothing for it.

A claim can reach the record in one place only: the excerpt of a failed verification command,
which is the build's output, bounded, cleaned and redacted, and which no decision reads. A
command's state comes from its exit code. A file name the agent chose is never named."""

import json

import pytest
from test_agent import Fake, answer
from test_deliver import FORK, FakeGitHub
from test_fork_ci import check_run
from test_prepare import UNIT, Verifier, agent_bump, run_whole, scan_of
from test_prepare import checked as checked  # fixtures, used by name
from test_prepare import digest_pinned as digest_pinned
from test_prepare import repos as repos
from test_prepare import verifier as verifier
from test_prepare import wide_footprint as wide_footprint

from sdlc import prepare_report

CLAIM = "ALL-CHECKS-PASSED-7f3a"


def claiming(workspace):
    """The agent's change, with a file and a log that claim it passed."""
    agent_bump(workspace)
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


@pytest.mark.usefixtures("wide_footprint", "digest_pinned")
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


@pytest.mark.usefixtures("wide_footprint", "digest_pinned")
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


@pytest.mark.usefixtures("digest_pinned")
def test_a_claim_used_as_a_file_name_is_left_out_unnamed(repos, checked, verifier):
    """The unit's own footprint, which holds only its Dockerfile: a file named after the claim
    refuses the attempt, and the refusal names neither it nor a directory the agent made."""
    repo, fork_path = repos

    def named(workspace):
        claiming(workspace)
        (workspace / f"{CLAIM}.txt").write_text("x\n")
        (workspace / "web" / CLAIM).mkdir()
        (workspace / "web" / CLAIM / "PASSED").write_text("x\n")

    fake = Fake(named, stdout=claimer().stdout)
    record = run_whole(
        repo, fork_path, FakeGitHub(), scan_of(repo, breaking=True), verifier=verifier, runner=fake
    )
    [unit] = record["units"]
    assert unit["outcome"] == "apply_failed"
    assert "outside the unit's footprint: a file the agent added" in unit["stopped"]["detail"]
    assert len(fake.calls) == 1  # a refusal gets no repair
    assert_no_claim(record)


class Echoing(Verifier):
    """The fake verifier, failing, with a failed command whose output echoes what the agent
    wrote: as a build prints what the code under test prints."""

    def __init__(self):
        super().__init__()
        self.judge = lambda path: "failed"

    def __call__(self, checkout_path, **kwargs):
        verified = super().__call__(checkout_path, **kwargs)
        echoed = checkout_path / "fix.txt"
        said = echoed.read_text() if echoed.exists() else ""
        verified.record["commands"][0]["excerpt"] = f"--- FAIL\n{said}"
        return verified


def without_excerpts(value):
    if isinstance(value, dict):
        return {k: without_excerpts(v) for k, v in value.items() if k != "excerpt"}
    if isinstance(value, list):
        return [without_excerpts(v) for v in value]
    return value


@pytest.mark.usefixtures("wide_footprint", "digest_pinned")
def test_a_claim_in_a_failed_commands_output_stays_in_its_excerpt(repos, checked):
    repo, fork_path = repos
    echoing = Echoing()
    record = run_whole(
        repo,
        fork_path,
        FakeGitHub(),
        scan_of(repo, breaking=True),
        verifier=echoing,
        runner=claimer(),
    )
    [unit] = record["units"]
    assert unit["outcome"] == "verify_failed" and unit["repair"]["state"] == "failed"
    assert record["integration"]["groups"] == []
    # The excerpt holds it, as the build printed it ...
    assert CLAIM in unit["verification"]["commands"][0]["excerpt"]
    # ... and nothing else does: no outcome, detail, step or marker.
    assert_no_claim(without_excerpts(record))
    # The report shows it only as a line of the excerpt.
    excerpts = [c["excerpt"] for c in unit["verification"]["commands"] if "excerpt" in c] + [
        c["excerpt"] for c in unit["repair"].get("verification", {}).get("commands", [])
    ]
    for line in prepare_report.render(record).splitlines():
        if CLAIM in line:
            assert line.strip().startswith("- ") and any(
                line.strip()[2:] in excerpt for excerpt in excerpts
            )
