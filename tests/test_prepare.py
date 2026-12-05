"""A prepare run over local repositories: the subject, a bare fork, and a fake GitHub API.

The check's inventory stage runs Renovate in a container, so a fake check stands in for it:
it lists the changed paths from git and passes or fails as a test says.
"""

import copy
import subprocess

import pytest
from test_deliver import ACCOUNT, SUBJECT, TOKEN, FakeGitHub, git
from test_deliver import calls as calls  # a fixture, used by name

from sdlc import check, deliver, prepare, subject
from sdlc.dependabot import Response
from sdlc.prepare_record import validate_prepare_record
from sdlc.subject import Revision, checkout

READ_TOKEN = "github_pat_read-only-token-for-tests"  # noqa: S105 - a fake
DEP = "dockerfile:Dockerfile:python"
UNIT = "docker-minor-patch"
AT = "2026-12-05T10:00:00+00:00"


@pytest.fixture
def repos(tmp_path):
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    (repo / "Dockerfile").write_text("FROM python:3.12-alpine\nRUN true\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    fork = tmp_path / "fork.git"
    git(tmp_path, "clone", "--quiet", "--bare", str(repo), str(fork))
    return repo, fork


def scan_of(repo, *, breaking=False, name=UNIT):
    commit = git(repo, "rev-parse", "HEAD")
    selected = {
        "name": name,
        "reasons": ["batch"],
        "subject": {"group": "docker"},
        "breaking": breaking,
        "targets": [
            {
                "dependency": DEP,
                "current": "3.12-alpine",
                "version": "3.15-alpine",
                "update_type": "major" if breaking else "minor",
                "age_days": "unknown",
            }
        ],
        "evidence": {
            "batch_window": {"first_day": 1, "last_day": 7},
            "minimum_release_age_days": 7,
        },
    }
    return {
        "subject": {"repository": SUBJECT, "ref": "main", "commit": commit},
        "inventory": [
            {
                "id": DEP,
                "ecosystem": "docker",
                "name": "python",
                "current": "3.12-alpine",
                "origin": "declared",
                "location": {"file": "Dockerfile", "line": 1},
                "lookup": {"state": "outdated", "datasource": "docker", "looked_up_at": AT},
            }
        ],
        "candidates": [],
        "gaps": [],
        "selection": {"units": [selected]},
    }


@pytest.fixture
def checked(monkeypatch):
    """The fake check, and how it judges: `passes` and `needs_review` can be changed."""
    verdict = {"passes": True, "needs_review": False, "heads": []}

    def fake_check(checkout_path, base, targets, policy, *, head="HEAD", base_inventory=None):
        assert base_inventory == "base inventory"
        verdict["heads"].append(head)
        head_commit = git(checkout_path, "rev-parse", head)
        paths = check.changed_paths(checkout_path, base, head_commit)
        review = paths if verdict["needs_review"] else []
        failures = (
            []
            if verdict["passes"]
            else [{"kind": "target_not_reached", "dependency": DEP, "detail": "no"}]
        )
        return {
            "result": "passed" if verdict["passes"] else "failed",
            "compared": [DEP],
            "failures": failures,
            "changed_paths": paths,
            "transitive_changes": [],
            "needs_review": bool(review),
            "review_paths": review,
        }

    monkeypatch.setattr(prepare.check, "check", fake_check)
    monkeypatch.setattr(prepare.check, "inventory_at", lambda *args: "base inventory")
    return verdict


def no_check_runs(url, token):
    assert token == READ_TOKEN
    return Response(200, {}, b'{"total_count": 0, "check_runs": []}')


def run_once(repo, fork_path, github, scan=None):
    scan = scan or scan_of(repo)
    run = prepare.Run(
        scan=scan,
        policy=None,
        fork=deliver.fork_for(SUBJECT, ACCOUNT, url_for=lambda r: str(fork_path)),
        base="main",
        machine_token=TOKEN,
        read_token=READ_TOKEN,
        send=github,
        get=no_check_runs,
    )
    revision = Revision(SUBJECT, "main", scan["subject"]["commit"])
    with checkout(revision, url=str(repo), history=True) as path:
        units = prepare.prepare_units(path, run, report=lambda line: None)
    record = {
        "schema_version": "1",
        "scan": {"path": "record.json", "commit": scan["subject"]["commit"]},
        "subject": {"repository": SUBJECT},
        "fork": {"account": ACCOUNT, "repository": f"{ACCOUNT}/demo"},
        "prepared_at": AT,
        "units": units,
        "closed_prs": [],
        "batch_prs_left_open": [],
    }
    assert validate_prepare_record(record) == []
    return units


def on_fork(fork_path):
    listing = git(fork_path, "ls-remote", str(fork_path), f"refs/heads/sdlc/{UNIT}")
    return listing.split("\t")[0] if listing else None


def pushes(seen):
    return [args for args, _ in seen if "push" in args]


def test_a_checked_change_is_pushed_and_gets_a_draft_pr(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    [unit] = run_once(repo, fork_path, github)
    assert unit["outcome"] == "checks_unknown"
    assert unit["delivery"] == {"push": "pushed", "pr": "opened"}
    assert unit["branch"]["state"] == "pushed"
    assert unit["pr"] == {"number": 1, "url": "https://github.com/alanta/demo/pull/1"}
    assert on_fork(fork_path) == unit["ci"]["head"]
    assert github.prs[1]["draft"] is True
    assert github.prs[1]["title"] == f"Update {UNIT}"
    assert "3.15-alpine" in github.prs[1]["body"]
    assert git(fork_path, "show", f"sdlc/{UNIT}:Dockerfile").startswith("FROM python:3.15-alpine")


def test_an_unchanged_unit_pushes_nothing_and_keeps_its_one_pr(repos, checked, calls):
    repo, fork_path = repos
    github = FakeGitHub()
    [first] = run_once(repo, fork_path, github)
    head = on_fork(fork_path)
    pushed = len(pushes(calls))
    writes = len(github.writes())

    [again] = run_once(repo, fork_path, github)
    assert again["outcome"] == "checks_unknown"
    assert again["delivery"] == {"push": "not_needed", "pr": "unchanged"}
    assert again["branch"]["state"] == "unchanged"
    assert [s["this_run"] for s in again["steps"]] == [False]
    assert again["pr"] == first["pr"]
    assert on_fork(fork_path) == head == again["ci"]["head"]
    assert len(pushes(calls)) == pushed == 1
    assert len(github.writes()) == writes == 1
    assert list(github.prs) == [1]
    # The branch the fork has is what was checked, not a rebuild.
    assert checked["heads"][-1] == f"refs/sdlc-fork/{UNIT}"


def test_a_change_that_needs_review_is_marked_and_its_pr_updated_not_duplicated(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    run_once(repo, fork_path, github)
    checked["needs_review"] = True
    [unit] = run_once(repo, fork_path, github)
    assert unit["delivery"] == {"push": "not_needed", "pr": "updated"}
    assert github.prs[1]["title"] == f"[needs review] Update {UNIT}"
    assert "**Needs review:** it changes Dockerfile." in github.prs[1]["body"]
    assert github.prs[1]["draft"] is True
    assert list(github.prs) == [1]
    method, _, payload = github.writes()[-1]
    assert method == "PATCH" and set(payload) == {"title", "body"}


def test_a_moved_main_rebuilds_and_replaces_the_branch(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    run_once(repo, fork_path, github)
    before = on_fork(fork_path)
    (repo / "README").write_text("moved\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "moved")
    [unit] = run_once(repo, fork_path, github)
    assert unit["delivery"] == {"push": "pushed", "pr": "updated"}
    assert on_fork(fork_path) not in (before, None)
    assert unit["branch"]["base"] == git(repo, "rev-parse", "HEAD")
    assert list(github.prs) == [1]


def test_a_change_that_fails_its_check_is_never_pushed(repos, checked):
    repo, fork_path = repos
    checked["passes"] = False
    github = FakeGitHub()
    [unit] = run_once(repo, fork_path, github)
    assert unit["outcome"] == "check_failed"
    assert "delivery" not in unit and "pr" not in unit
    assert on_fork(fork_path) is None
    assert github.calls == []


def test_a_breaking_unit_waits_for_the_agent(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    [unit] = run_once(repo, fork_path, github, scan_of(repo, breaking=True))
    assert unit["outcome"] == "no_applier_yet"
    assert unit["stopped"] == {"detail": prepare.AGENT_NOT_YET, "dependency": DEP}
    assert on_fork(fork_path) is None and github.calls == []


def test_a_fork_that_isnt_the_subjects_gets_no_push(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    github.fork = github.fork | {"parent": {"full_name": "someone/demo"}}
    [unit] = run_once(repo, fork_path, github)
    assert unit["outcome"] == "delivery_failed"
    assert unit["delivery"]["push"] == "failed" and unit["delivery"]["pr"] == "not_attempted"
    assert "isn't a fork of alanta/demo" in unit["delivery"]["error"]
    assert on_fork(fork_path) is None
    assert github.writes() == []


def test_a_refused_pr_is_a_failed_delivery_and_the_next_run_tries_again(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    github.fail["POST"] = Response(422, {}, b'{"message": "Validation Failed"}')
    [unit] = run_once(repo, fork_path, github)
    assert unit["outcome"] == "delivery_failed"
    assert unit["delivery"]["push"] == "pushed" and unit["delivery"]["pr"] == "failed"
    assert "422" in unit["stopped"]["detail"] and "pr" not in unit
    assert on_fork(fork_path) is not None

    del github.fail["POST"]
    [again] = run_once(repo, fork_path, github)
    assert again["delivery"] == {"push": "not_needed", "pr": "opened"}
    assert github.prs[1]["draft"] is True


def test_the_tokens_are_in_no_argument_of_a_whole_run(repos, checked, calls, tmp_path):
    repo, fork_path = repos
    run_once(repo, fork_path, FakeGitHub())
    run_once(repo, fork_path, FakeGitHub())
    assert calls
    for args, env in calls:
        assert all(TOKEN not in arg and READ_TOKEN not in arg for arg in args)
        if "push" not in args:
            assert TOKEN not in env.values()
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert TOKEN.encode() not in path.read_bytes()


def test_the_fork_is_verified_once_per_run(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    scan = scan_of(repo)
    other = copy.deepcopy(scan["selection"]["units"][0]) | {"name": "docker-other"}
    scan["selection"]["units"].append(other)
    units = run_once(repo, fork_path, github, scan)
    assert [u["delivery"]["push"] for u in units] == ["pushed", "pushed"]
    assert [u["outcome"] for u in units] == ["checks_unknown", "checks_unknown"]
    verifies = [c for c in github.calls if c[1].endswith(f"/repos/{ACCOUNT}/demo")]
    assert len(verifies) == 1


def test_subprocess_is_the_one_the_subject_module_runs():
    # The `calls` fixture patches subject.subprocess; delivery's git must go through it.
    assert deliver._git is subject._git
    assert subject.subprocess is subprocess
