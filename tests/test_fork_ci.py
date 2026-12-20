"""The subject's CI and the release dry run on the fork (integrated-release, design decision 8):
`sdlc/base` at the scanned commit, the PR inside the fork from `sdlc/integration` into it, the
tip's CI read with the read-only token, and the dry run dispatched once CI passed, over local
repositories and a fake GitHub API."""

import copy
import json
from collections import Counter
from pathlib import Path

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

from sdlc import branch, ci, deliver, fork_ci, prepare, prepare_report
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
    # CI passed and the dry run too, on the tip: releasable.
    judged = done["integration"]["releasable"]
    assert (judged["value"], judged["waits_for"]) == (True, [])
    # The release PR isn't open yet, so its CI on the tip hasn't started.
    assert judged["stages"][-1] == {"stage": "release_ci", "state": "not_started"}
    assert record["integration"]["releasable"]["value"] is False
    assert record["integration"]["releasable"]["waits_for"] == [
        "The release dry run on the integration's tip to pass: it is pending"
    ]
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


def test_unreadable_workflow_runs_make_ci_unknown(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    ci_passes(github, tip)
    github.read_fail["/actions/runs"] = Response(500, {}, b"{}")
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert record["integration"]["ci"]["state"] == "unknown"
    assert "The commit's workflow runs couldn't be read" in record["integration"]["ci"]["reason"]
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
    run = workflow(1, status=status, conclusion=conclusion)
    assert fork_ci.state_of(run) == state


def workflow(
    number,
    path=fork_ci.RELEASE,
    *,
    event="workflow_dispatch",
    branch="sdlc/integration",
    status="completed",
    conclusion="success",
):
    return fork_ci.WorkflowRun(number, path, event, branch, status, conclusion, number, "u")


def test_the_latest_release_run_dispatched_on_the_integration_counts():
    runs = [
        workflow(3, conclusion="failure"),
        workflow(9),
        workflow(12, ".github/workflows/other.yml", conclusion="failure"),
        # On another branch at the same commit, or not dispatched: not the dry run.
        workflow(14, branch="sdlc/release", conclusion="failure"),
        workflow(15, event="push", conclusion="failure"),
    ]
    assert fork_ci.release_run(runs, "sdlc/integration").id == 9
    assert fork_ci.release_run(runs[2:], "sdlc/integration") is None


def test_the_latest_run_of_each_name_counts_whatever_the_order():
    runs = [
        {"name": "a", "id": 5, "conclusion": "success"},
        {"name": "b", "id": 7, "conclusion": "failure"},
        {"name": "a", "id": 2, "conclusion": "failure"},
        {"name": "b", "id": 1, "conclusion": "success"},
    ]
    assert ci.latest_per_name(runs) == [runs[0], runs[1]]


def listing(answers):
    def get(url, token):
        assert token == READ_TOKEN
        return answers.pop(0)

    return get


@pytest.mark.parametrize(
    ("pages", "why"),
    [
        ([{"total_count": 2, "workflow_runs": ["one"]}], "Only 1 of 2"),
        ([{"total_count": 2, "workflow_runs": ["one", "one"]}], "twice"),
    ],
)
def test_a_listing_of_workflow_runs_read_short_or_twice_is_unavailable(pages, why):
    tip = "a" * 40
    made = FakeGitHub().workflow_run(release(tip))
    answers = [
        ok(page | {"workflow_runs": [made for _ in page["workflow_runs"]]}) for page in pages
    ]
    with pytest.raises(fork_ci.Unavailable, match=why):
        fork_ci.workflow_runs(FORK, tip, READ_TOKEN, get=listing(answers))


def first_tip(repo, fork_path, github, verifier):
    return run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"][
        "tip"
    ]


def test_a_workflow_run_still_running_keeps_ci_pending(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = first_tip(repo, fork_path, github, verifier)
    ci_passes(github, tip)
    # CI's run hasn't made its later jobs' check runs yet.
    github.workflow_runs.append(
        {
            "id": 3,
            "head_sha": tip,
            "event": "pull_request",
            "path": ".github/workflows/ci.yml",
            "status": "in_progress",
        }
    )
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    found = record["integration"]["ci"]
    assert found["state"] == "pending" and found["workflows_running"] is True
    assert "hasn't completed yet" in found["reason"]
    assert record["integration"]["dry_run"]["state"] == "not_started"
    assert github.dispatches == []


@pytest.mark.parametrize("conclusion", ["failure", None])
def test_ci_that_failed_or_is_pending_dispatches_nothing(repos, checked, verifier, conclusion):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = first_tip(repo, fork_path, github, verifier)
    github.check_runs[(FORK, tip)] = [check_run("Lint workflows", conclusion)]
    # The integration's repair is left to its own tests.
    record = run_whole(
        repo, fork_path, github, scan_of(repo), verifier=verifier, agents=frozenset()
    )
    assert record["integration"]["dry_run"]["state"] == "not_started"
    assert github.dispatches == []


def test_a_dry_run_that_exists_is_recorded_whatever_ci_shows_now(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = first_tip(repo, fork_path, github, verifier)
    github.check_runs[(FORK, tip)] = [check_run("Lint workflows", None)]
    github.workflow_runs.append(release(tip, status="completed", conclusion="failure"))
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert record["integration"]["dry_run"]["state"] == "failed"


def test_a_dispatch_that_fails_leaves_the_dry_run_unknown(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = first_tip(repo, fork_path, github, verifier)
    ci_passes(github, tip)
    github.fail["POST"] = Response(500, {}, b'{"message": "boom"}')
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    dry_run = record["integration"]["dry_run"]
    assert dry_run["state"] == "unknown" and dry_run["dispatched"] is False
    assert "couldn't be dispatched" in dry_run["reason"]


def test_a_tip_that_moved_on_the_fork_isnt_dispatched(repos, checked, verifier, monkeypatch):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = first_tip(repo, fork_path, github, verifier)
    ci_passes(github, tip)
    real, reads = branch.fork_head, []

    def moving(checkout, url, ref):
        head = real(checkout, url, ref)
        if ref == "sdlc/integration":
            reads.append(head)
            if len(reads) > 1:
                return "f" * 40  # someone pushed after the run read the branch
        return head

    monkeypatch.setattr(branch, "fork_head", moving)
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    dry_run = record["integration"]["dry_run"]
    assert dry_run["state"] == "unknown" and "isn't at the tip any more" in dry_run["reason"]
    assert github.dispatches == []


@pytest.mark.parametrize(
    ("jobs", "why"),
    [
        (Response(500, {}, b"{}"), "what it built couldn't be read"),
        ([{"name": "build", "conclusion": "skipped"}], "no build or image job succeeded"),
    ],
)
def test_a_passed_dry_run_whose_outputs_arent_known_is_unknown(repos, checked, verifier, jobs, why):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = first_tip(repo, fork_path, github, verifier)
    ci_passes(github, tip)
    github.workflow_runs.append(release(tip, status="completed", conclusion="success"))
    if isinstance(jobs, Response):
        github.read_fail["/jobs"] = jobs
    else:
        github.jobs[7] = jobs
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    dry_run = record["integration"]["dry_run"]
    assert dry_run["state"] == "unknown" and why in dry_run["reason"]
    assert dry_run["outputs"] == []


def test_a_dry_run_job_named_like_a_failed_ci_job_doesnt_hide_it(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = first_tip(repo, fork_path, github, verifier)
    github.workflow_runs.append(release(tip, status="completed", conclusion="success"))
    github.check_runs[(FORK, tip)] = [
        check_run("build", "failure", number=3),
        check_run("build", "success", number=9, suite=9007),  # the dry run's, later
    ]
    # The integration's repair is left to its own tests.
    record = run_whole(
        repo, fork_path, github, scan_of(repo), verifier=verifier, agents=frozenset()
    )
    assert record["integration"]["ci"]["state"] == "failed"
    assert [c["name"] for c in record["integration"]["ci"]["failed_checks"]] == ["build"]


def test_a_base_moved_under_a_tip_the_fork_has_starts_ci_again(repos, checked, verifier):
    repo, fork_path = repos
    scanned = git(repo, "rev-parse", "HEAD")
    github = FakeGitHub()
    tip = first_tip(repo, fork_path, github, verifier)
    ci_passes(github, tip)
    git(fork_path, "update-ref", "-d", "refs/heads/sdlc/base")
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    integration = record["integration"]
    assert integration["push"] == {"state": "not_needed"}
    assert integration["base_branch"] == {"state": "pushed"}
    assert on_fork(fork_path, "sdlc/base") == scanned
    # The PR is opened again, so CI runs against the scanned commit; nothing is judged now.
    assert integration["fork_pr"]["state"] == "opened"
    assert [pr["state"] for pr in github.fork_prs.values()] == ["closed", "open"]
    assert "ci" not in integration and integration["dry_run"]["state"] == "not_started"
    assert github.dispatches == []


def test_fork_head_reads_only_the_branch_itself(repos):
    repo, fork_path = repos
    head = git(repo, "rev-parse", "HEAD")
    git(fork_path, "update-ref", "refs/heads/x/sdlc/base", head)
    assert branch.fork_head(repo, str(fork_path), "sdlc/base") is None
    git(fork_path, "update-ref", "refs/heads/sdlc/base", head)
    assert branch.fork_head(repo, str(fork_path), "sdlc/base") == head


def test_ci_without_a_suite_while_a_dispatch_ran_is_unknown(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = first_tip(repo, fork_path, github, verifier)
    github.workflow_runs.append(release(tip, status="completed", conclusion="success"))
    github.check_runs[(FORK, tip)] = [check_run("Lint workflows") | {"check_suite": None}]
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert record["integration"]["ci"]["state"] == "unknown"
    assert "can't be told" in record["integration"]["ci"]["reason"]


# The scanned commit e93d706's CI on the subject, as GitHub answered for it (trimmed to the
# fields read): the weekly runs, each with govulncheck ("Scan proxy module for reachable
# vulnerabilities") and "CI result" failed and the path-gated jobs skipped, several per name.
E93D706 = json.loads((Path(__file__).parent / "fixtures" / "ci" / "e93d706-main.json").read_text())
GOVULNCHECK = "Scan proxy module for reachable vulnerabilities"


def test_the_recorded_base_has_several_runs_per_name():
    names = Counter(r["name"] for r in E93D706["check_runs"])
    assert names[GOVULNCHECK] > 1 and names["CI result"] > 1 and names["Proxy image"] > 1


def failing_tip(repo, fork_path, github, verifier, *failed):
    tip = first_tip(repo, fork_path, github, verifier)
    github.check_runs[(FORK, tip)] = [
        check_run(name, "failure", number=i + 1) for i, name in enumerate(failed)
    ] + [check_run("Lint workflows", number=99)]
    return tip


def test_failed_checks_are_classified_against_the_scanned_commits_ci(repos, checked, verifier):
    repo, fork_path = repos
    scanned = git(repo, "rev-parse", "HEAD")
    github = FakeGitHub()
    base = copy.deepcopy(E93D706["check_runs"])
    # A newer run of a name counts over the older ones: this check passed there at last.
    base.append(check_run("Validate Bicep files", number=150733114840, suite=1))
    github.check_runs[(SUBJECT, scanned)] = base
    tip = failing_tip(
        repo,
        fork_path,
        github,
        verifier,
        GOVULNCHECK,
        "CI result",
        "Proxy image",
        "Validate Bicep files",
        "Aikido Security",
    )
    github.check_runs[(FORK, tip)][4]["app"] = {"slug": "aikido-pr-checks"}
    # The integration's repair is left to its own tests.
    record = run_whole(
        repo, fork_path, github, scan_of(repo), verifier=verifier, agents=frozenset()
    )
    found = record["integration"]["ci"]
    assert found["state"] == "failed" and found["base"] == {"state": "read"}
    assert {c["name"]: (c["base"], c["readable"]) for c in found["failed_checks"]} == {
        GOVULNCHECK: ("pre_existing", True),
        "CI result": ("pre_existing", True),
        "Proxy image": ("base_unknown", True),  # skipped on the base
        "Validate Bicep files": ("new", True),
        "Aikido Security": ("base_unknown", False),  # not on the base, and another app's
    }
    # A failure main already has blocks the release and needs the maintainer.
    waits = record["integration"]["releasable"]["waits_for"]
    assert any(GOVULNCHECK in w and "can't fix" in w for w in waits)
    assert record["integration"]["releasable"]["value"] is False
    shown = prepare_report.render(record)
    assert "  - pre-existing on the scanned commit: Scan proxy module" in shown
    assert (
        "  - new or base unknown: Proxy image (base unknown), Validate Bicep files (new)" in shown
    )
    assert "  - unreadable: Aikido Security (base unknown)" in shown
    needs = shown.split("## Needs the maintainer")[1].split("## Units")[0]
    assert "main fails a check the factory can't fix: 'Scan proxy module" in needs


def test_only_pre_existing_failures_start_no_repair_and_no_search(repos, checked, verifier):
    repo, fork_path = repos
    scanned = git(repo, "rev-parse", "HEAD")
    github = FakeGitHub()
    github.check_runs[(SUBJECT, scanned)] = E93D706["check_runs"]
    failing_tip(repo, fork_path, github, verifier, GOVULNCHECK, "CI result")
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    integration = record["integration"]
    assert {c["base"] for c in integration["ci"]["failed_checks"]} == {"pre_existing"}
    assert "repair" not in integration and "search" not in integration
    assert integration["dry_run"]["state"] == "not_started"
    assert all(u["outcome"] == "integrated" for u in record["units"])


def test_an_unreadable_base_makes_every_failure_base_unknown(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    failing_tip(repo, fork_path, github, verifier, GOVULNCHECK, "Proxy image")
    github.read_fail[f"/repos/{SUBJECT}/commits/"] = Response(403, {}, b'{"message": "no"}')
    # The integration's repair is left to its own tests.
    record = run_whole(
        repo, fork_path, github, scan_of(repo), verifier=verifier, agents=frozenset()
    )
    found = record["integration"]["ci"]
    assert found["base"]["state"] == "unknown"
    assert "scanned commit's CI on the subject couldn't be read" in found["base"]["reason"]
    assert {c["base"] for c in found["failed_checks"]} == {"base_unknown"}


def test_aikido_alone_failing_on_the_release_pr_is_unreadable():
    release_pr_ci = {
        "state": "failed",
        "head": "a" * 40,
        "check_runs": [
            {
                "name": "Aikido Security",
                "status": "completed",
                "conclusion": "failure",
                "app": "aikido-pr-checks",
            },
            {
                "name": "CI result",
                "status": "completed",
                "conclusion": "success",
                "app": "github-actions",
            },
        ],
    }
    found = fork_ci.classify(release_pr_ci, [])
    assert found["failed_checks"] == [
        {
            "name": "Aikido Security",
            "conclusion": "failure",
            "base": "base_unknown",
            "readable": False,
        }
    ]


def test_passed_ci_reads_no_base():
    found = fork_ci.classify({"state": "passed", "head": "a" * 40, "check_runs": []}, [])
    assert found["failed_checks"] == [] and "base" not in found


@pytest.mark.parametrize(
    ("base", "kind"),
    [
        ({"conclusion": "failure"}, "pre_existing"),
        ({"conclusion": "timed_out"}, "pre_existing"),
        ({"conclusion": "cancelled"}, "base_unknown"),  # says nothing of main
        ({"conclusion": "startup_failure"}, "base_unknown"),
        ({"conclusion": "neutral"}, "base_unknown"),
        ({"conclusion": None, "status": "in_progress"}, "base_unknown"),
        ({"conclusion": "success"}, "new"),
        ({"conclusion": "failure", "app": "another-app"}, "base_unknown"),
        ({"conclusion": "success", "app": None}, "new"),
    ],
)
def test_a_failed_check_against_its_base_run(base, kind):
    run = {"name": "build", "status": "completed", "conclusion": "failure", "app": "github-actions"}
    on_base = {"name": "build", "status": "completed", "app": "github-actions"} | base
    found = fork_ci.classify({"state": "failed", "head": "a" * 40, "check_runs": [run]}, [on_base])
    assert found["failed_checks"][0]["base"] == kind


# The release PR's CI on the subject (task 10.3, #82).

AIKIDO = {"slug": "aikido-pr-checks"}


def opened_release(repo, fork_path, github, verifier):
    """Run until the integration is releasable and the release PR opens: its record and tip."""
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    ci_passes(github, tip)
    github.workflow_runs.append(release(tip, status="completed", conclusion="success"))
    github.jobs[7] = [{"name": "build", "conclusion": "success"}]
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert record["release_pr"]["action"] == "opened"
    return record, tip


def test_the_opened_release_prs_ci_on_the_subject_is_read_for_its_head(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    record, tip = opened_release(repo, fork_path, github, verifier)
    # Nothing has run on it yet: unknown, never passed.
    assert record["release_pr"]["ci"] == {
        "state": "unknown",
        "head": tip,
        "check_runs": [],
        "reason": ci.NO_RUNS,
        "failed_checks": [],
    }
    ci_passes(github, tip, SUBJECT)
    again = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert again["release_pr"]["action"] == "kept"
    assert again["release_pr"]["ci"]["state"] == "passed"
    assert again["release_pr"]["ci"]["head"] == tip
    judged = again["integration"]["releasable"]
    assert (judged["value"], judged["waits_for"]) == (True, [])
    assert judged["stages"][-1] == {"stage": "release_ci", "state": "passed"}
    shown = prepare_report.render(again)
    assert f"Its CI on the subject:\n\n- CI: passed on commit {tip}" in shown


def test_a_release_pr_failure_is_grouped_against_mains_ci(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    record, tip = opened_release(repo, fork_path, github, verifier)
    scanned = record["scan"]["commit"]
    github.check_runs[(SUBJECT, tip)] = [
        check_run("Lint workflows", "failure", number=1),
        check_run(GOVULNCHECK, "failure", number=2),
        check_run("CI result", number=3),
        check_run("Aikido Security", "failure", number=4, suite=200, app=AIKIDO),
    ]
    github.check_runs[(SUBJECT, scanned)] = [
        check_run("Lint workflows", number=1),
        check_run(GOVULNCHECK, "failure", number=2),
    ]
    pushed = len([c for c in github.calls if c[0] != "GET"])
    again = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    found = again["release_pr"]["ci"]
    assert found["state"] == "failed" and found["base"] == {"state": "read"}
    assert {c["name"]: (c["base"], c["readable"]) for c in found["failed_checks"]} == {
        "Lint workflows": ("new", True),
        GOVULNCHECK: ("pre_existing", True),
        "Aikido Security": ("base_unknown", False),
    }
    # A readable failure on the tip counts against it; the PR is kept as it is.
    assert again["integration"]["releasable"]["value"] is False
    assert again["integration"]["releasable"]["waits_for"] == [
        prepare.WAITS_RELEASE_CI.format(checks=f"Lint workflows, {GOVULNCHECK}")
    ]
    assert again["release_pr"]["action"] == "kept"
    assert len([c for c in github.calls if c[0] != "GET"]) == pushed
    shown = prepare_report.render(again)
    assert f"- CI: failed on commit {tip}" in shown
    assert "  - unreadable: Aikido Security (base unknown)" in shown
    assert f"  - {fork_ci.PRE_EXISTING}: {GOVULNCHECK} (pre existing)" in shown


def test_release_pr_ci_awaiting_approval_is_pending(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    _, tip = opened_release(repo, fork_path, github, verifier)
    github.check_runs[(SUBJECT, tip)] = [
        check_run("Aikido Security", "failure", number=4, suite=200, app=AIKIDO)
    ]
    github.check_suites[(SUBJECT, tip)] = [
        {"conclusion": "action_required", "app": {"slug": "github-actions"}}
    ]
    again = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    found = again["release_pr"]["ci"]
    assert found["state"] == "pending" and found["awaiting_approval"] is True
    assert ci.AWAITING_APPROVAL in found["reason"]


def test_release_pr_ci_that_cant_be_read_is_unknown(repos, checked, verifier):
    repo, fork_path = repos
    github = FakeGitHub()
    _, tip = opened_release(repo, fork_path, github, verifier)
    ci_passes(github, tip, SUBJECT)
    github.read_fail[f"/repos/{SUBJECT}/actions/runs"] = Response(403, {}, b'{"message": "no"}')
    again = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    found = again["release_pr"]["ci"]
    assert found["state"] == "unknown" and found["head"] == tip
    assert found["reason"].startswith("The commit's workflow runs couldn't be read")
    assert again["release_pr"]["action"] == "kept"


def test_a_readable_failure_on_the_subject_for_the_tip_opens_no_release_pr(
    repos, checked, verifier
):
    repo, fork_path = repos
    github = FakeGitHub()
    tip = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)["integration"]["tip"]
    ci_passes(github, tip)
    github.workflow_runs.append(release(tip, status="completed", conclusion="success"))
    github.jobs[7] = [{"name": "build", "conclusion": "success"}]
    # Check runs belong to the commit: an earlier PR's failure there counts before opening.
    github.check_runs[(SUBJECT, tip)] = [check_run("CI result", "failure", number=1)]
    record = run_whole(repo, fork_path, github, scan_of(repo), verifier=verifier)
    assert record["integration"]["releasable"]["value"] is False
    assert record["release_pr"]["action"] == "none" and "ci" not in record["release_pr"]
    assert not [w for w in github.writes() if w[1].endswith(f"/repos/{SUBJECT}/pulls")]
