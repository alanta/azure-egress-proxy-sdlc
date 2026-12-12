"""A prepare run over local repositories: the subject, a bare fork, and a fake GitHub API.

The check's inventory stage runs Renovate in a container, so a fake check stands in for it:
it lists the changed paths from git and passes or fails as a test says.
"""

import copy
import subprocess

import pytest
from test_deliver import ACCOUNT, SUBJECT, TOKEN, FakeGitHub, git
from test_deliver import calls as calls  # a fixture, used by name

from sdlc import branch, check, closing, deliver, prepare, subject
from sdlc.dependabot import Response
from sdlc.prepare_record import validate_prepare_record
from sdlc.subject import Revision, checkout

READ_TOKEN = "github_pat_read-only-token-for-tests"  # noqa: S105 - a fake
CLAUDE_TOKEN = "sk-ant-oat01-claude-token-for-tests"  # noqa: S105 - a fake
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


def scan_of(
    repo, *, breaking=False, name=UNIT, reasons=("batch",), chosen=True, version="3.15-alpine"
):
    commit = git(repo, "rev-parse", "HEAD")
    current = git(repo, "show", "HEAD:Dockerfile").split()[1].removeprefix("python:")
    selected = {
        "name": name,
        "reasons": list(reasons),
        "subject": {"group": "docker"},
        "breaking": breaking,
        "targets": [
            {
                "dependency": DEP,
                "current": "3.12-alpine",
                "version": version,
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
                "current": current,
                "origin": "declared",
                "location": {"file": "Dockerfile", "line": 1},
                "lookup": {"state": "outdated", "datasource": "docker", "looked_up_at": AT},
            }
        ],
        "candidates": [],
        "gaps": [],
        "selection": {
            "units": [selected] if chosen else [],
            "not_prepared": [],
            "batch_window": {"open": True, "next_opens": "2027-01-01"},
        },
    }


@pytest.fixture
def checked(monkeypatch):
    """The fake check, and how it judges: `passes` and `needs_review` can be changed."""
    verdict = {
        "passes": True,
        "needs_review": False,
        "heads": [],
        "unknown": False,  # a failure is one the check couldn't establish
        "fail_heads": set(),  # heads that fail whatever `passes` says
    }

    def fake_check(checkout_path, base, targets, policy, *, head="HEAD", base_inventory=None):
        assert base_inventory == "base inventory"
        verdict["heads"].append(head)
        head_commit = git(checkout_path, "rev-parse", head)
        paths = check.changed_paths(checkout_path, base, head_commit)
        review = paths if verdict["needs_review"] else []
        passes = verdict["passes"] and head not in verdict["fail_heads"]
        failure = (
            {"kind": "unknown", "detail": "no inventory"}
            if verdict["unknown"]
            else {"kind": "target_not_reached", "dependency": DEP, "detail": "no"}
        )
        failures = [] if passes else [failure]
        return {
            "result": "passed" if passes else "failed",
            "compared": [DEP],
            "failures": failures,
            "changed_paths": paths,
            "transitive_changes": [],
            "needs_review": bool(review),
            "review_paths": review,
            "directive_raises": [],
        }

    monkeypatch.setattr(prepare.check, "check", fake_check)
    monkeypatch.setattr(prepare.check, "inventory_at", lambda *args: "base inventory")
    return verdict


def no_check_runs(url, token):
    assert token == READ_TOKEN
    return Response(200, {}, b'{"total_count": 0, "check_runs": []}')


def run_once(repo, fork_path, github, scan=None, runs=None, **agent):
    return run_whole(repo, fork_path, github, scan, runs, **agent)[0]


def run_whole(
    repo, fork_path, github, scan=None, runs=None, *, agents=None, runner=None, max_agents=None
):
    """A run's units, and what it did with the PRs of units that are gone."""
    scan = scan or scan_of(repo)
    github.head_of = lambda branch: on_fork(fork_path, branch.removeprefix("sdlc/"))
    reading = github.listing(READ_TOKEN)

    def get(url, token):
        listed = "/pulls?" in url or "/issues/" in url
        return reading(url, token) if listed else no_check_runs(url, token)

    run = prepare.Run(
        scan=scan,
        policy=None,
        fork=deliver.fork_for(SUBJECT, ACCOUNT, url_for=lambda r: str(fork_path)),
        base="main",
        machine_token=TOKEN,
        read_token=READ_TOKEN,
        send=github,
        get=get,
        claude_token=CLAUDE_TOKEN,
        subject_url=str(repo),
        agent_units=agents,
        **({"agent_runner": runner} if runner is not None else {}),
        **({"max_agent_units": max_agents} if max_agents is not None else {}),
    )
    if runs is not None:
        runs.append(run)
    revision = Revision(SUBJECT, "main", scan["subject"]["commit"])
    with checkout(revision, url=str(repo), history=True) as path:
        units = prepare.prepare_units(path, run, report=lambda line: None)
        gone = closing.close_gone(path, run)
    record = {
        "schema_version": "1",
        "scan": {"path": "record.json", "commit": scan["subject"]["commit"]},
        "subject": {"repository": SUBJECT},
        "fork": {"account": ACCOUNT, "repository": f"{ACCOUNT}/demo"},
        "prepared_at": AT,
        "units": units,
        **gone,
    }
    assert validate_prepare_record(record) == []
    return units, gone


def on_fork(fork_path, unit=UNIT):
    listing = git(fork_path, "ls-remote", str(fork_path), f"refs/heads/sdlc/{unit}")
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


def test_a_breaking_unit_the_run_doesnt_give_the_agent_is_deferred(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    [unit] = run_once(repo, fork_path, github, scan_of(repo, breaking=True), agents=frozenset())
    assert unit["outcome"] == "deferred"
    assert unit["stopped"] == {"detail": prepare.AGENT_NOT_GIVEN}
    assert on_fork(fork_path) is None and github.calls == []


def test_breaking_units_beyond_the_maximum_are_deferred(repos, checked):
    from test_agent import Fake

    repo, fork_path = repos
    scan = scan_of(repo, breaking=True)
    first = scan["selection"]["units"][0]
    scan["selection"]["units"] = [first | {"name": n} for n in ("one", "two", "three")]
    fake = Fake(agent_bump)
    units = run_once(repo, fork_path, FakeGitHub(), scan, runner=fake, max_agents=2)
    assert [u["outcome"] for u in units] == ["checks_unknown", "checks_unknown", "deferred"]
    assert "as many units as it may (2)" in units[2]["stopped"]["detail"]
    assert len(fake.calls) == 2 and on_fork(fork_path, "three") is None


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


SECRETS = {
    "SDLC_GITHUB_TOKEN": READ_TOKEN,
    "SDLC_MACHINE_TOKEN": TOKEN,
    "SDLC_CLAUDE_TOKEN": "sk-ant-oat01-claude-token-for-tests",
    "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-oauth-token-for-tests",
}


def test_no_process_but_the_push_gets_a_token(repos, checked, monkeypatch):
    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    seen = []
    real = subprocess.run

    def recording(args, **kwargs):
        seen.append((list(args), kwargs.get("env")))
        return real(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording)
    repo, fork_path = repos
    github = FakeGitHub()
    run_once(repo, fork_path, github)
    run_once(repo, fork_path, github)
    # The tests' own git, which builds the repositories, is left out.
    ours = [(args, env) for args, env in seen if args[:3] != ["git", "-c", "user.name=t"]]
    assert len([args for args, _ in ours if "push" in args]) == 1
    for args, env in ours:
        # Without an env of its own, a process would inherit every token.
        assert env is not None, args
        given = {name for name in SECRETS if name in env} | {
            name for name, value in env.items() if value in SECRETS.values()
        }
        assert given == ({"SDLC_MACHINE_TOKEN"} if "push" in args else set()), args


def test_a_kept_branch_whose_check_is_unknown_is_left_as_it_is(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    run_once(repo, fork_path, github)
    head, writes = on_fork(fork_path), len(github.writes())
    checked["passes"] = False
    checked["unknown"] = True
    [unit] = run_once(repo, fork_path, github)
    assert unit["outcome"] == "check_failed"
    assert unit["stopped"] == {"detail": prepare.NOT_RECHECKED}
    assert unit["check"]["failures"][0]["kind"] == "unknown"
    assert unit["branch"]["state"] == "unchanged"
    assert [s["this_run"] for s in unit["steps"]] == [False]
    assert "delivery" not in unit and "pr" not in unit
    assert on_fork(fork_path) == head and len(github.writes()) == writes
    # The kept branch was checked, and nothing was rebuilt.
    assert checked["heads"][-1] == f"refs/sdlc-fork/{UNIT}"


def test_a_kept_branch_git_cant_read_is_left_as_it_is(repos, checked, monkeypatch):
    repo, fork_path = repos
    github = FakeGitHub()
    run_once(repo, fork_path, github)
    head, writes = on_fork(fork_path), len(github.writes())

    def unreadable(*args, **kwargs):
        raise subject.SubjectError("git rev-parse failed: bad object")

    monkeypatch.setattr(prepare.check, "check", unreadable)
    [unit] = run_once(repo, fork_path, github)
    assert unit["outcome"] == "check_failed"
    assert unit["stopped"] == {"detail": prepare.NOT_RECHECKED}
    assert "bad object" in unit["check"]["failures"][0]["detail"]
    assert on_fork(fork_path) == head and len(github.writes()) == writes


def test_a_kept_branch_that_definitely_fails_is_rebuilt(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    run_once(repo, fork_path, github)
    head = on_fork(fork_path)
    # The kept branch fails; the rebuilt change passes.
    checked["fail_heads"] = {f"refs/sdlc-fork/{UNIT}"}
    [unit] = run_once(repo, fork_path, github)
    assert unit["delivery"]["push"] == "pushed"
    assert [s["this_run"] for s in unit["steps"]] == [True]
    # The kept branch was checked, then the rebuilt change; the rebuild may be the same commit.
    assert checked["heads"][-2:] == [f"refs/sdlc-fork/{UNIT}", "HEAD"]
    assert on_fork(fork_path) == unit["ci"]["head"] and head is not None


def repaired_on_fork(repo, fork_path, scan):
    """Add a repair step to the unit's branch on the fork."""
    scanned = scan["subject"]["commit"]
    targets = [{f: t[f] for f in ("dependency", "current", "version")} for t in scan_targets(scan)]
    with checkout(Revision(SUBJECT, "main", scanned), url=str(repo), history=True) as path:
        git(path, "fetch", "--quiet", str(fork_path), f"refs/heads/sdlc/{UNIT}")
        branch.start(path, UNIT, git(path, "rev-parse", "FETCH_HEAD"))
        (path / "fix.txt").write_text("fixed\n")
        branch.commit_step(path, "Repair", REPAIR, scanned, targets, True, reasons=["batch"])
        git(path, "push", "--quiet", str(fork_path), f"HEAD:refs/heads/sdlc/{UNIT}")


def scan_targets(scan):
    return scan["selection"]["units"][0]["targets"]


REPAIR = {
    "kind": "agent",
    "role": "repair",
    "model": "claude-sonnet-5-5",
    "image": "sdlc-agent@sha256:" + "0" * 64,
    "claude_code_version": "2.0.0",
    "prompt_sha256": "1" * 64,
    "result": {"turns": 3, "cost_usd": 0.1, "session_id": "0c3e1a52-1b2c-4d5e-8f90-123456789abc"},
}


def test_a_repaired_branch_that_fails_its_check_is_never_rebuilt(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    scan = scan_of(repo)
    run_once(repo, fork_path, github, scan)
    repaired_on_fork(repo, fork_path, scan)
    head, writes = on_fork(fork_path), len(github.writes())
    checked["passes"] = False
    [unit] = run_once(repo, fork_path, github, scan)
    assert unit["outcome"] == "check_failed"
    assert unit["stopped"] == {"detail": prepare.REPAIRED_FAILED}
    assert unit["branch"]["repair"] is True and unit["branch"]["state"] == "unchanged"
    assert [s.get("role", "apply") for s in unit["steps"]] == ["apply", "repair"]
    assert on_fork(fork_path) == head and len(github.writes()) == writes


def test_a_fork_that_cant_be_read_is_a_failed_read_not_a_failed_push(repos, checked, tmp_path):
    repo, _ = repos
    github = FakeGitHub()
    [unit] = run_once(repo, tmp_path / "missing.git", github)
    assert unit["outcome"] == "delivery_failed"
    assert unit["delivery"]["push"] == "read_failed"
    assert unit["delivery"]["pr"] == "not_attempted"
    assert "can't read sdlc/" in unit["delivery"]["error"]
    assert github.calls == []


def test_a_branch_that_moved_since_it_was_read_is_a_refused_push(repos, checked, monkeypatch):
    repo, fork_path = repos
    github = FakeGitHub()
    run_once(repo, fork_path, github)
    (repo / "README").write_text("moved\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "moved")
    real = branch.read

    def read_then_moved(checkout_path, url, name):
        found = real(checkout_path, url, name)
        # Someone pushes to the fork's branch after this run read it.
        git(repo, "push", "--quiet", "--force", str(fork_path), f"HEAD:refs/heads/sdlc/{UNIT}")
        return found

    monkeypatch.setattr(prepare.branch, "read", read_then_moved)
    [unit] = run_once(repo, fork_path, github)
    assert unit["outcome"] == "delivery_failed"
    assert unit["delivery"]["push"] == "refused"
    assert "branch" not in unit
    assert on_fork(fork_path) == git(repo, "rev-parse", "HEAD")


def test_an_unexpected_error_after_the_push_is_still_recorded(repos, checked, monkeypatch):
    repo, fork_path = repos
    github = FakeGitHub()

    def broken(*args, **kwargs):
        raise RuntimeError(f"broken with {TOKEN}")

    monkeypatch.setattr(prepare.deliver, "ensure_pr", broken)
    [unit] = run_once(repo, fork_path, github)
    assert unit["outcome"] == "delivery_failed"
    assert unit["delivery"]["push"] == "pushed" and unit["delivery"]["pr"] == "failed"
    assert "RuntimeError" in unit["delivery"]["error"] and TOKEN not in unit["delivery"]["error"]
    assert unit["branch"]["state"] == "pushed" and on_fork(fork_path) is not None


def test_an_unexpected_error_reading_ci_leaves_ci_unknown(repos, checked, monkeypatch):
    repo, fork_path = repos

    def broken(*args, **kwargs):
        raise RuntimeError("broken")

    monkeypatch.setattr(prepare.ci, "read_ci", broken)
    [unit] = run_once(repo, fork_path, FakeGitHub())
    assert unit["outcome"] == "checks_unknown"
    assert "RuntimeError" in unit["ci"]["reason"]


def test_an_unexpected_error_before_a_push_stops_only_its_unit(repos, checked, monkeypatch):
    repo, fork_path = repos
    scan = scan_of(repo)
    other = copy.deepcopy(scan["selection"]["units"][0]) | {"name": "docker-other"}
    scan["selection"]["units"].append(other)
    real = prepare.apply_unit

    def broken_once(checkout_path, unit, *args):
        if unit["name"] == UNIT:
            raise RuntimeError("broken")
        return real(checkout_path, unit, *args)

    monkeypatch.setattr(prepare, "apply_unit", broken_once)
    units = run_once(repo, fork_path, FakeGitHub(), scan)
    assert [u["outcome"] for u in units] == ["apply_failed", "checks_unknown"]
    assert "RuntimeError" in units[0]["stopped"]["detail"]


def test_a_guard_refusal_is_a_failed_delivery_and_fails_the_run(repos, checked, monkeypatch):
    repo, fork_path = repos

    def refused(*args, **kwargs):
        raise prepare.deliver.PushRefused("a push to somewhere else")

    monkeypatch.setattr(prepare.deliver, "push", refused)
    runs = []
    [unit] = run_once(repo, fork_path, FakeGitHub(), runs=runs)
    assert unit["outcome"] == "delivery_failed"
    assert "somewhere else" in unit["delivery"]["error"]
    assert runs[0].unexpected == [UNIT]


def test_an_unexpected_error_in_the_push_says_the_push_state_is_unknown(
    repos, checked, monkeypatch
):
    repo, fork_path = repos

    def broken(*args, **kwargs):
        raise RuntimeError(f"broken with {TOKEN}")

    monkeypatch.setattr(prepare.deliver, "push", broken)
    runs = []
    [unit] = run_once(repo, fork_path, FakeGitHub(), runs=runs)
    assert unit["outcome"] == "delivery_failed"
    assert unit["delivery"]["push"] == "failed"
    assert "isn't known" in unit["stopped"]["detail"] and TOKEN not in unit["stopped"]["detail"]
    assert runs[0].unexpected == [UNIT]


def test_an_unexpected_error_checking_a_kept_branch_says_the_push_state_is_unknown(
    repos, checked, monkeypatch
):
    repo, fork_path = repos
    run_once(repo, fork_path, FakeGitHub())

    def broken(*args, **kwargs):
        raise RuntimeError("broken")

    monkeypatch.setattr(prepare.check, "check", broken)
    [unit] = run_once(repo, fork_path, FakeGitHub())
    assert unit["outcome"] == "delivery_failed"
    assert "isn't known" in unit["stopped"]["detail"]


def agent_bump(workspace):
    (workspace / "Dockerfile").write_text("FROM python:3.15-alpine\nRUN true\n")


def test_a_breaking_unit_goes_to_the_agent_and_its_pr_needs_review(repos, checked):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    fake = Fake(agent_bump, refused=["example.com:443"])
    scan = scan_of(repo, breaking=True)
    [unit] = run_once(repo, fork_path, github, scan, runner=fake)
    assert len(fake.calls) == 1 and fake.calls[0][2] == CLAUDE_TOKEN
    assert unit["outcome"] == "checks_unknown"
    [step] = unit["steps"]
    assert step["kind"] == "agent" and step["model"] == "claude-sonnet-5-5"
    assert step["refused_hosts"] == ["example.com:443"]
    # The check judged the agent's commit, and found nothing the paths would mark.
    assert checked["heads"] == ["HEAD"] and unit["check"]["needs_review"] is False
    pr = github.prs[1]
    assert pr["title"] == f"[needs review] Update {UNIT}"
    assert "**Needs review:** the agent made part of it." in pr["body"]
    assert "example.com" not in pr["body"]
    assert git(fork_path, "show", f"sdlc/{UNIT}:Dockerfile").startswith("FROM python:3.15")

    # The next run keeps the checked branch: the agent doesn't run again.
    [again] = run_once(repo, fork_path, github, scan, runner=fake)
    assert len(fake.calls) == 1
    assert again["delivery"] == {"push": "not_needed", "pr": "unchanged"}
    assert [s["this_run"] for s in again["steps"]] == [False]
    assert "refused_hosts" not in again["steps"][0]


def leak(workspace):
    agent_bump(workspace)
    (workspace / "notes").write_text(CLAUDE_TOKEN)


def marker_trailers(fork_path, unit=UNIT):
    tip = on_fork(fork_path, unit)
    return branch.parse(git(fork_path, "log", "-1", "--format=%B", tip))


def test_a_refused_agent_change_is_remembered_by_a_marker_and_not_attempted_again(repos, checked):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    fake = Fake(leak)
    scan = scan_of(repo, breaking=True)
    [unit] = run_once(repo, fork_path, github, scan, runner=fake)
    assert unit["outcome"] == "apply_failed"
    assert "the value of a token" in unit["stopped"]["detail"]
    [step] = unit["steps"]
    assert step["kind"] == "agent" and step["changed_files"] == []
    assert step["failed"] == "refused"
    assert unit["marker"] == {"state": "pushed"} and unit["branch"]["state"] == "marked"
    assert checked["heads"] == [] and github.writes() == [] and "pr" not in unit

    # The marker is an empty commit on the scanned commit: nothing unchecked was pushed.
    tip = on_fork(fork_path)
    base = scan["subject"]["commit"]
    assert git(fork_path, "rev-parse", f"{tip}^") == base
    assert git(fork_path, "rev-parse", f"{tip}^{{tree}}") == git(
        fork_path, "rev-parse", f"{base}^{{tree}}"
    )
    trailers = marker_trailers(fork_path)
    assert trailers["base"] == base and trailers["repair"] is False
    assert trailers["step"]["failed"] == "refused" and "refused_hosts" not in trailers["step"]
    assert CLAUDE_TOKEN not in git(fork_path, "log", "-1", "--format=%B", tip)

    # The next run reads the marker, and doesn't give the unit to the agent again.
    [again] = run_once(repo, fork_path, github, scan, runner=fake)
    assert len(fake.calls) == 1
    assert again["outcome"] == "already_attempted"
    assert "what the agent left was refused" in again["stopped"]["detail"]
    assert again["branch"]["state"] == "unchanged" and "marker" not in again
    assert [(s["this_run"], s["failed"]) for s in again["steps"]] == [(False, "refused")]
    assert on_fork(fork_path) == tip and github.writes() == []


def test_an_agent_change_that_fails_its_check_is_remembered(repos, checked):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    checked["passes"] = False
    scan = scan_of(repo, breaking=True)
    [unit] = run_once(repo, fork_path, github, scan, runner=Fake(agent_bump))
    assert unit["outcome"] == "check_failed" and unit["check"]["result"] == "failed"
    [step] = unit["steps"]
    assert step["failed"] == "check_failed" and step["changed_files"] == ["Dockerfile"]
    assert unit["marker"] == {"state": "pushed"}
    assert marker_trailers(fork_path)["step"]["failed"] == "check_failed"
    # The agent's change itself never reaches the fork.
    assert git(fork_path, "show", f"sdlc/{UNIT}:Dockerfile").startswith("FROM python:3.12")

    [again] = run_once(repo, fork_path, github, scan, runner=Fake(agent_bump))
    assert again["outcome"] == "already_attempted"
    assert "failed its check" in again["stopped"]["detail"]


def test_an_agent_change_whose_check_is_only_unknown_isnt_remembered(repos, checked):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    checked["passes"] = False
    checked["unknown"] = True  # every failure is one the check couldn't establish
    scan = scan_of(repo, breaking=True)
    fake = Fake(agent_bump)
    [unit] = run_once(repo, fork_path, github, scan, runner=fake)
    assert unit["outcome"] == "check_failed"
    assert "isn't remembered" in unit["stopped"]["detail"]
    [step] = unit["steps"]
    assert "failed" not in step and "marker" not in unit
    assert on_fork(fork_path) is None and github.writes() == []

    # The next run gives the unit to the agent again.
    checked["unknown"] = False
    checked["passes"] = True
    [again] = run_once(repo, fork_path, github, scan, runner=fake)
    assert len(fake.calls) == 2 and again["outcome"] == "checks_unknown"


def test_a_container_that_couldnt_run_isnt_remembered(repos, checked):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    scan = scan_of(repo, breaking=True)
    fake = Fake(agent_bump, error="the agent's container couldn't run")
    [unit] = run_once(repo, fork_path, github, scan, runner=fake)
    assert unit["outcome"] == "apply_failed"
    assert "isn't remembered" in unit["stopped"]["detail"]
    [step] = unit["steps"]
    assert step["this_run"] and "failed" not in step and "marker" not in unit
    assert on_fork(fork_path) is None and github.writes() == []

    [again] = run_once(repo, fork_path, github, scan, runner=Fake(agent_bump))
    assert again["outcome"] == "checks_unknown"


def max_turns(session):
    """Claude Code's JSON result when the agent stopped at its turns; it exits 1 with it."""
    from test_agent import answer

    return answer(session, subtype="error_max_turns", is_error=True)


@pytest.mark.parametrize(
    "fake",
    [
        {"error": "the agent ran out of time after 2700 seconds", "timed_out": True},
        {
            "returncode": 1,
            "stdout": max_turns,
        },
    ],
    ids=["timeout", "max-turns"],
)
def test_the_agents_own_stop_is_remembered(repos, checked, fake):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    scan = scan_of(repo, breaking=True)
    [unit] = run_once(repo, fork_path, github, scan, runner=Fake(agent_bump, **fake))
    assert unit["outcome"] == "apply_failed"
    assert unit["steps"][0]["failed"] == "agent_error"
    assert unit["marker"] == {"state": "pushed"} and unit["branch"]["state"] == "marked"
    assert marker_trailers(fork_path)["step"]["failed"] == "agent_error"

    [again] = run_once(repo, fork_path, github, scan, runner=Fake(agent_bump))
    assert again["outcome"] == "already_attempted"


def test_a_unit_refused_before_the_agent_runs_isnt_counted(repos, checked):
    from test_agent import Fake

    repo, fork_path = repos
    scan = scan_of(repo, breaking=True)
    first = scan["selection"]["units"][0]
    too_long = first | {
        "name": "long",
        "targets": [first["targets"][0] | {"version": "9" * 201}],
    }
    scan["selection"]["units"] = [too_long, first | {"name": "one"}]
    fake = Fake(agent_bump)
    runs = []
    units = run_once(repo, fork_path, FakeGitHub(), scan, runs, runner=fake, max_agents=1)
    assert [u["outcome"] for u in units] == ["apply_failed", "checks_unknown"]
    assert "longer than 200" in units[0]["stopped"]["detail"]
    assert len(fake.calls) == 1 and runs[0].given == 1


def test_a_moved_main_attempts_a_remembered_unit_again(repos, checked):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    fake = Fake(leak)
    run_once(repo, fork_path, github, scan_of(repo, breaking=True), runner=fake)
    (repo / "README").write_text("moved\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "moved")
    fake.edit = agent_bump
    [unit] = run_once(repo, fork_path, github, scan_of(repo, breaking=True), runner=fake)
    assert len(fake.calls) == 2
    assert unit["outcome"] == "checks_unknown" and unit["delivery"]["push"] == "pushed"
    assert git(fork_path, "show", f"sdlc/{UNIT}:Dockerfile").startswith("FROM python:3.15")


def test_a_failed_attempt_keeps_an_open_pr_and_pushes_no_marker(repos, checked):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    # An earlier change, on an older commit, has its PR.
    run_once(repo, fork_path, github, scan_of(repo, breaking=True), runner=Fake(agent_bump))
    delivered = on_fork(fork_path)
    (repo / "README").write_text("moved\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "moved")
    [unit] = run_once(repo, fork_path, github, scan_of(repo, breaking=True), runner=Fake(leak))
    assert unit["outcome"] == "apply_failed"
    assert unit["marker"] == {"state": "not_pushed", "detail": prepare.MARKER_KEPT_PR}
    assert unit["pr"]["number"] == 1 and unit["branch"]["state"] == "unchanged"
    assert on_fork(fork_path) == delivered


def test_nothing_is_pushed_while_actions_is_on_the_fork(repos, checked):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    github.actions = {"enabled": True}
    [unit] = run_once(repo, fork_path, github)
    assert unit["outcome"] == "delivery_failed"
    assert "Actions is on" in unit["delivery"]["error"]
    github.actions = {"message": "Not what was asked"}
    [unit] = run_once(repo, fork_path, github, scan_of(repo, breaking=True), runner=Fake(leak))
    assert unit["marker"]["state"] == "failed" and "not known" in unit["marker"]["detail"]
    assert on_fork(fork_path) is None and github.writes() == []
