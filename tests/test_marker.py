"""A unit's marker on `sdlc/<unit>`: written, pushed by hand here, and read back from a fork."""

import pytest
from test_deliver import IDENTITY, git

from sdlc import marker
from sdlc.subject import Revision, checkout

UNIT = "docker-minor-patch"
TARGETS = [
    {"dependency": "dockerfile:Dockerfile:python", "current": "3.12", "version": "3.15"},
    {"dependency": "dockerfile:web/Dockerfile:nginx", "current": "1.26", "version": "1.28"},
]


@pytest.fixture
def repos(tmp_path):
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    (repo / "Dockerfile").write_text("FROM python:3.12-alpine\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    fork = tmp_path / "fork.git"
    git(tmp_path, "clone", "--quiet", "--bare", str(repo), str(fork))
    return repo, fork


def committed(repo, fork, unit=UNIT, **values):
    """Commit a marker on the subject's HEAD and push it to the fork's `sdlc/<unit>`."""
    base = git(repo, "rev-parse", "HEAD")
    arguments = {
        "targets": TARGETS,
        "reasons": ["batch"],
        "repair": False,
        "outcome": "check_failed",
    } | values
    with checkout(Revision("alanta/demo", "main", base), url=str(repo), history=True) as path:
        made = marker.commit(path, unit, base, **arguments, identity=IDENTITY)
        git(path, "push", "--quiet", str(fork), f"{made}:refs/heads/sdlc/{unit}")
    return base, made


def read(repo, fork, unit=UNIT):
    base = git(repo, "rev-parse", "HEAD")
    with checkout(Revision("alanta/demo", "main", base), url=str(repo), history=True) as path:
        return marker.read(path, str(fork), unit)


def test_a_marker_is_one_empty_commit_on_the_scanned_commit_that_reads_back(repos):
    repo, fork = repos
    base, made = committed(repo, fork, repair=True, outcome="verify_failed")
    assert git(fork, "rev-parse", f"{made}^") == base
    assert git(fork, "rev-parse", f"{made}^{{tree}}") == git(fork, "rev-parse", f"{base}^{{tree}}")
    subject_line = git(fork, "log", "-1", "--format=%s", made)
    assert subject_line == f"Record why {UNIT} was left out [skip ci]"
    assert git(
        fork, "log", "-1", "--format=%an <%ae>|%cn <%ce>", made
    ) == "{0} <{1}>|{0} <{1}>".format(*IDENTITY)
    found = read(repo, fork)
    assert isinstance(found, marker.Marker)
    assert (found.tip, found.base, found.outcome, found.repair) == (
        made,
        base,
        "verify_failed",
        True,
    )
    assert found.record() == {"state": "found", "outcome": "verify_failed", "repair": True}


def test_a_held_marker_keeps_its_category(repos):
    repo, fork = repos
    committed(repo, fork, outcome="held", category="supply_chain")
    found = read(repo, fork)
    assert found.record() == {
        "state": "found",
        "outcome": "held",
        "repair": False,
        "category": "supply_chain",
    }


def test_a_ci_failed_marker_names_its_checks(repos):
    repo, fork = repos
    committed(repo, fork, outcome="ci_failed", checks=["test"])
    assert read(repo, fork).checks == ["test"]


def test_a_marker_matches_the_same_scanned_commit_targets_and_reasons(repos):
    repo, fork = repos
    base, _ = committed(repo, fork, reasons=["security", "batch"])
    found = read(repo, fork)
    assert found.matches(base, list(reversed(TARGETS)), ["batch", "security"])
    assert not found.matches("f" * 40, TARGETS, ["batch", "security"])
    assert not found.matches(base, TARGETS[:1], ["batch", "security"])
    assert not found.matches(base, TARGETS, ["batch"])
    newer = [TARGETS[0] | {"version": "3.16"}, TARGETS[1]]
    assert not found.matches(base, newer, ["batch", "security"])


def test_a_marker_for_one_commit_of_a_tag_doesnt_match_another(repos):
    repo, fork = repos
    target = {"dependency": "ci.yml:actions/upload-artifact", "current": "v7", "version": "v7"}
    base, _ = committed(repo, fork, targets=[target | {"digest": "a" * 40}])
    found = read(repo, fork)
    assert isinstance(found, marker.Marker)
    assert found.targets == [target | {"digest": "a" * 40}]
    assert found.matches(base, [target | {"digest": "a" * 40}], ["batch"])
    assert not found.matches(base, [target | {"digest": "b" * 40}], ["batch"])
    assert not found.matches(base, [target], ["batch"])


def test_no_branch_is_no_marker(repos):
    repo, fork = repos
    assert read(repo, fork) is None


def test_a_fork_that_cant_be_read_is_an_error_not_no_marker(repos, tmp_path):
    repo, _ = repos
    with pytest.raises(marker.MarkerError, match="can't read sdlc/docker-minor-patch"):
        read(repo, tmp_path / "missing.git")


@pytest.mark.parametrize(
    "branch",
    ["a change", "no trailers", "another unit", "on another commit"],
)
def test_a_branch_that_isnt_exactly_a_marker_is_unreadable(repos, branch):
    repo, fork = repos
    base = git(repo, "rev-parse", "HEAD")
    if branch == "a change":
        _, made = committed(repo, fork)
        git(repo, "fetch", "--quiet", str(fork), f"{made}")
        git(repo, "checkout", "--quiet", "-b", "x", made)
        (repo / "Dockerfile").write_text("FROM python:3.15-alpine\n")
        message = git(repo, "log", "-1", "--format=%B", made)
        git(repo, "commit", "--quiet", "--amend", "-am", message)
        git(repo, "push", "--quiet", "--force", str(fork), f"x:refs/heads/sdlc/{UNIT}")
        git(repo, "checkout", "--quiet", "main")
    elif branch == "no trailers":
        git(repo, "push", "--quiet", str(fork), f"main:refs/heads/sdlc/{UNIT}")
    elif branch == "another unit":
        _, made = committed(repo, fork, unit="docker-other")
        git(fork, "update-ref", f"refs/heads/sdlc/{UNIT}", made)
    else:
        _, made = committed(repo, fork)
        (repo / "README").write_text("later\n")
        git(repo, "add", "README")
        git(repo, "commit", "--quiet", "-m", "later")
        git(repo, "fetch", "--quiet", str(fork), made)
        message = git(repo, "log", "-1", "--format=%B", made)
        git(repo, "commit", "--quiet", "--allow-empty", "-m", message)
        git(repo, "push", "--quiet", "--force", str(fork), f"HEAD:refs/heads/sdlc/{UNIT}")
    found = read(repo, fork)
    assert isinstance(found, marker.Unreadable), found
    assert found.tip == git(fork, "rev-parse", f"sdlc/{UNIT}") and found.why
    assert base  # the scanned commit is still the first


def test_a_message_reads_back_and_only_its_canonical_form_does():
    text = marker.message(UNIT, "a" * 40, TARGETS, ["batch"], False, "apply_failed")
    parsed = marker.parse(text)
    assert parsed["unit"] == UNIT and parsed["outcome"] == "apply_failed"
    assert parsed["checks"] is None and parsed["category"] is None
    for broken in (
        text.replace("Sdlc-Repair: false", "Sdlc-Repair: no"),
        text.replace('"outcome":"apply_failed"', '"outcome": "apply_failed"'),
        text + "\nSdlc-Extra: 1",
        text.replace("\n\n", "\nmore\n\n"),
        "\n".join(line for line in text.splitlines() if not line.startswith("Sdlc-Base")),
    ):
        with pytest.raises(ValueError):
            marker.parse(broken)


@pytest.mark.parametrize(
    ("values", "why"),
    [
        ({"outcome": "integrated"}, "not a marker the prepare record accepts"),
        ({"outcome": "held"}, "not a marker the prepare record accepts"),
        ({"outcome": "ci_failed"}, "not a marker the prepare record accepts"),
        ({"outcome": "check_failed", "category": "supply_chain"}, "not a marker the"),
        ({"base": "main"}, "the base isn't a commit"),
        ({"unit": "x\ny"}, "not a unit name"),
        ({"targets": []}, "not a unit's targets"),
    ],
)
def test_a_marker_the_record_wouldnt_accept_isnt_written(values, why):
    arguments = {
        "unit": UNIT,
        "base": "a" * 40,
        "targets": TARGETS,
        "reasons": ["batch"],
        "repair": False,
        "outcome": "check_failed",
    } | values
    with pytest.raises(ValueError, match=why):
        marker.message(**arguments)


def test_commit_refuses_what_message_refuses(repos):
    repo, _ = repos
    base = git(repo, "rev-parse", "HEAD")
    with checkout(Revision("alanta/demo", "main", base), url=str(repo), history=True) as path:
        with pytest.raises(marker.MarkerError, match="not a marker"):
            marker.commit(path, UNIT, base, TARGETS, ["batch"], False, "held", identity=IDENTITY)
