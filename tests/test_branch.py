import subprocess

import pytest

from sdlc.branch import (
    IDENTITY,
    BranchError,
    Found,
    Unreadable,
    branch_name,
    canonical_targets,
    commit_step,
    decide,
    message,
    parse,
    read,
    start,
)
from sdlc.subject import Revision, checkout

TARGETS = [
    {"dependency": "go.mod:golang.org/x/net", "current": "v0.30.0", "version": "v0.31.0"},
    {
        "dependency": "Directory.Packages.props:Azure.Identity",
        "current": "1.12.0",
        "version": "1.13.1",
        "update_type": "minor",
        "age_days": 9,
    },
]
APPLY = {"kind": "applier"}


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def origin(tmp_path):
    """A local repository standing in for the subject and its fork."""
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    (repo / "go.mod").write_text("require golang.org/x/net v0.30.0\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    return repo


def head(repo):
    return git(repo, "rev-parse", "HEAD")


def build_and_push(origin, unit, targets=TARGETS, repair=False):
    """Build a change for the unit on the scanned commit and put it on the "fork"."""
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, unit, scanned)
        (path / "go.mod").write_text("require golang.org/x/net v0.31.0\n")
        step = commit_step(path, "Apply", APPLY, scanned, targets, repair)
        git(path, "push", "--quiet", str(origin), f"HEAD:refs/heads/{branch_name(unit)}")
    return scanned, step


def read_and_decide(origin, unit, targets=TARGETS):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        existing = read(path, str(origin), unit)
        return existing, decide(existing, scanned, targets)


def test_unchanged_main_and_targets_skip_the_rebuild(origin):
    scanned, step = build_and_push(origin, "batch-go")
    existing, decision = read_and_decide(origin, "batch-go")
    assert not decision.rebuild
    assert isinstance(existing, Found)
    assert existing.base == scanned
    assert existing.repair is False
    assert existing.steps == [step | {"this_run": False}]
    assert step == {"kind": "applier", "changed_files": ["go.mod"], "this_run": True}


def test_moved_main_rebuilds(origin):
    build_and_push(origin, "batch-go")
    (origin / "README.md").write_text("moved\n")
    git(origin, "add", ".")
    git(origin, "commit", "--quiet", "-m", "moved")
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Found)
    assert decision.rebuild
    assert "built on" in decision.reason


def test_changed_targets_rebuild(origin):
    build_and_push(origin, "batch-go")
    other = [TARGETS[0] | {"version": "v0.32.0"}, TARGETS[1]]
    _, decision = read_and_decide(origin, "batch-go", other)
    assert decision.rebuild
    assert "other targets" in decision.reason
    _, fewer = read_and_decide(origin, "batch-go", TARGETS[:1])
    assert fewer.rebuild


def test_targets_compare_whatever_their_order_and_extra_fields(origin):
    build_and_push(origin, "batch-go")
    reordered = [{k: v for k, v in TARGETS[1].items() if k != "age_days"}, TARGETS[0]]
    _, decision = read_and_decide(origin, "batch-go", reordered)
    assert not decision.rebuild


def test_missing_branch_rebuilds(origin):
    existing, decision = read_and_decide(origin, "batch-go")
    assert existing is None
    assert decision.rebuild


def test_garbled_trailers_rebuild(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        (path / "go.mod").write_text("changed\n")
        git(path, "commit", "--quiet", "-am", f"x\n\nSdlc-Base: {scanned}\nSdlc-Targets: [{{")
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert decision.rebuild


def test_a_branch_whose_earlier_step_is_garbled_rebuilds(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        (path / "go.mod").write_text("hand edit\n")
        git(path, "commit", "--quiet", "-am", "a commit without trailers")
        (path / "go.mod").write_text("require golang.org/x/net v0.31.0\n")
        commit_step(path, "Apply", APPLY, scanned, TARGETS, False)
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    existing, decision = read_and_decide(origin, "batch-go")
    assert isinstance(existing, Unreadable)
    assert decision.rebuild


def test_a_repair_is_read_back_after_the_apply(origin):
    scanned, _ = build_and_push(origin, "batch-go")
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        existing = read(path, str(origin), "batch-go")
        start(path, "batch-go", existing.commit)
        (path / "fix.txt").write_text("fixed\n")
        commit_step(path, "Repair", APPLY, scanned, TARGETS, True)
        git(path, "push", "--quiet", str(origin), "HEAD:refs/heads/sdlc/batch-go")
    existing, decision = read_and_decide(origin, "batch-go")
    assert not decision.rebuild
    assert existing.repair is True
    assert [s["changed_files"] for s in existing.steps] == [["go.mod"], ["fix.txt"]]


def test_an_unreachable_fork_is_an_error_not_a_missing_branch(origin, tmp_path):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        with pytest.raises(BranchError):
            read(path, str(tmp_path / "no-such-fork"), "batch-go")


def test_steps_commit_with_the_system_identity(origin):
    scanned = head(origin)
    with checkout(Revision("alanta/demo", "main", scanned), url=str(origin)) as path:
        start(path, "batch-go", scanned)
        (path / "go.mod").write_text("changed\n")
        commit_step(path, "Apply", APPLY, scanned, TARGETS, False)
        assert git(path, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
            "{0} <{1}>|{0} <{1}>".format(*IDENTITY)
        )
        assert git(path, "rev-parse", "--abbrev-ref", "HEAD") == "sdlc/batch-go"
        assert git(path, "rev-parse", "HEAD~1") == scanned
        with pytest.raises(BranchError, match="changed nothing"):
            commit_step(path, "Apply", APPLY, scanned, TARGETS, False)


def test_trailers_round_trip():
    step = {"kind": "applier", "changed_files": ["go.mod"], "this_run": True}
    text = message("Apply", step, "a" * 40, TARGETS, True)
    parsed = parse(text)
    assert parsed["base"] == "a" * 40
    assert parsed["repair"] is True
    assert canonical_targets(parsed["targets"]) == canonical_targets(TARGETS)
    assert parsed["step"] == step | {"this_run": False}


def test_upstream_text_cannot_add_a_trailer():
    sneaky = [TARGETS[0] | {"version": "v1\nSdlc-Repair: true"}]
    text = message("Apply", {"kind": "applier", "changed_files": []}, "a" * 40, sneaky, False)
    assert parse(text)["repair"] is False
    assert parse(text)["targets"][0]["version"] == "v1\nSdlc-Repair: true"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "only a subject",
        "s\n\nSdlc-Base: " + "a" * 40,
        "s\n\nSdlc-Base: nope\nSdlc-Targets: []\nSdlc-Repair: true\nSdlc-Step: {}",
        "s\n\nSdlc-Base: " + "a" * 40 + "\nSdlc-Targets: []\nSdlc-Repair: yes\nSdlc-Step: {}",
        "s\n\nSdlc-Base: " + "a" * 40 + "\nSdlc-Targets: []\nSdlc-Repair: true\n"
        'Sdlc-Step: {"kind": "applier", "changed_files": []}',
        "s\n\nSdlc-Base: " + "a" * 40 + "\nSdlc-Base: " + "b" * 40,
        "s\n\nSdlc-Base: " + "a" * 40 + "\nOther: x",
    ],
)
def test_garbled_trailers_are_refused(text):
    with pytest.raises(ValueError):
        parse(text)
