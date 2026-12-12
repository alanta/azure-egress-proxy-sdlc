"""A PR the maintainer closed stays closed: nothing is pushed for its unit, and no PR opened,
until the unit's targets change (the update-delivery spec, "Respect a PR the maintainer
closed")."""

import json

import pytest
from test_deliver import ACCOUNT, FakeGitHub, git
from test_prepare import (
    READ_TOKEN,
    UNIT,
    agent_bump,
    leak,
    on_fork,
    run_once,
    run_whole,
    scan_of,
)
from test_prepare import calls as calls  # a fixture, used by name
from test_prepare import checked as checked  # a fixture, used by name
from test_prepare import repos as repos  # a fixture, used by name

from sdlc import closed
from sdlc.dependabot import Response
from sdlc.prepare_record import validate_prepare_record
from sdlc.prepare_report import render

MAINTAINER = "alanta"


def closed_by(repo, fork_path, github, number, by=MAINTAINER, *, merged=False):
    """Close the PR as `by` does, with the subject keeping its head as refs/pull/<n>/head."""
    github.close(number, by, merged=merged)
    git(repo, "fetch", "--quiet", str(fork_path), f"+sdlc/{UNIT}:refs/pull/{number}/head")


def delivered_and_closed(repo, fork_path, github, scan=None, **close):
    [first] = run_once(repo, fork_path, github, scan)
    assert first["delivery"]["pr"] == "opened"
    closed_by(repo, fork_path, github, first["pr"]["number"], **close)
    github.calls.clear()
    return first


def moved(repo):
    (repo / "README").write_text("moved\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "moved")


def respected(unit, number=1, closer="maintainer"):
    assert unit["outcome"] == "closed_by_maintainer"
    assert unit["closed_pr"]["closed_by"] == closer
    assert unit["closed_pr"].get("pr", {}).get("number") == number
    assert unit["steps"] == []
    for key in ("branch", "pr", "delivery", "check", "ci", "marker"):
        assert key not in unit
    return unit


def test_a_pr_the_maintainer_closed_isnt_reopened_or_replaced(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    first = delivered_and_closed(repo, fork_path, github)
    tip = on_fork(fork_path)
    moved(repo)  # a new base would rebuild the branch, were the close not respected
    github.calls.clear()
    for _ in range(2):  # and the next run does the same
        [unit] = run_once(repo, fork_path, github, scan_of(repo))
        respected(unit)
        assert unit["closed_pr"]["targets"] == first["targets"]
        assert "closed by the maintainer" in unit["stopped"]["detail"]
        assert github.writes() == [] and on_fork(fork_path) == tip
        assert list(github.prs) == [1] and github.prs[1]["state"] == "closed"
        assert checked["heads"] == ["HEAD"]  # only the first run's change was checked


def test_the_closed_prs_targets_are_read_when_its_branch_is_gone(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered_and_closed(repo, fork_path, github)
    git(fork_path, "update-ref", "-d", f"refs/heads/sdlc/{UNIT}")
    [unit] = run_once(repo, fork_path, github, scan_of(repo))
    respected(unit)
    assert unit["closed_pr"]["targets"] is not None
    assert on_fork(fork_path) is None and github.writes() == []


def test_new_targets_get_a_new_pr(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered_and_closed(repo, fork_path, github)
    [unit] = run_once(repo, fork_path, github, scan_of(repo, version="3.16-alpine"))
    assert unit["outcome"] == "checks_unknown"
    assert unit["delivery"] == {"push": "pushed", "pr": "opened"}
    assert unit["pr"]["number"] == 2 and github.prs[1]["state"] == "closed"
    assert git(fork_path, "show", f"sdlc/{UNIT}:Dockerfile").startswith("FROM python:3.16")


def test_a_pr_the_system_closed_is_handled_as_usual(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    run_once(repo, fork_path, github)
    # The unit isn't selected: the run closes its PR, with its closing comment.
    _, gone = run_whole(repo, fork_path, github, scan_of(repo, chosen=False))
    assert [c["pr"]["number"] for c in gone["closed_prs"]] == [1]
    git(repo, "fetch", "--quiet", str(fork_path), f"+sdlc/{UNIT}:refs/pull/1/head")
    # It is selected again for the same targets: it gets a new PR.
    [unit] = run_once(repo, fork_path, github, scan_of(repo))
    assert unit["outcome"] == "checks_unknown" and unit["delivery"]["pr"] == "opened"
    assert unit["pr"]["number"] == 2


def test_a_merged_pr_is_handled_as_usual(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered_and_closed(repo, fork_path, github, merged=True)
    [unit] = run_once(repo, fork_path, github, scan_of(repo))
    assert unit["outcome"] == "checks_unknown" and unit["pr"]["number"] == 2


def test_an_open_pr_after_a_closed_one_is_handled_as_usual(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered_and_closed(repo, fork_path, github)
    run_once(repo, fork_path, github, scan_of(repo, version="3.16-alpine"))
    [unit] = run_once(repo, fork_path, github, scan_of(repo, version="3.16-alpine"))
    assert unit["delivery"] == {"push": "not_needed", "pr": "unchanged"}


def test_the_most_recent_closed_pr_decides(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered_and_closed(repo, fork_path, github)  # #1, for 3.15
    [second] = run_once(repo, fork_path, github, scan_of(repo, version="3.16-alpine"))
    closed_by(repo, fork_path, github, second["pr"]["number"])  # #2, for 3.16
    # Back at #1's targets: the most recent close was for other targets.
    [unit] = run_once(repo, fork_path, github, scan_of(repo))
    assert unit["outcome"] == "checks_unknown" and unit["pr"]["number"] == 3
    closed_by(repo, fork_path, github, 3)
    [unit] = run_once(repo, fork_path, github, scan_of(repo))
    respected(unit, number=3)


@pytest.mark.parametrize(
    ("setup", "why"),
    [
        (
            lambda github: github.read_fail.update(events=Response(502, {}, b"{}")),
            "its events couldn't be read",
        ),
        (lambda github: github.events.update({1: []}), "name no one who closed it"),
        (
            lambda github: github.events.update(
                {1: [{"event": "closed", "actor": {"login": ACCOUNT}}]}
            ),
            "without the system's closing comment",
        ),
        (
            lambda github: (
                github.events.update({1: [{"event": "closed", "actor": {"login": ACCOUNT}}]}),
                github.read_fail.update(comments=Response(502, {}, b"{}")),
            ),
            "its comments couldn't be read",
        ),
    ],
    ids=[
        "events-unreadable",
        "no-closer",
        "machine-account-without-comment",
        "comments-unreadable",
    ],
)
def test_a_close_by_someone_unknown_is_respected(repos, checked, setup, why):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered_and_closed(repo, fork_path, github)
    tip = on_fork(fork_path)
    github.calls.clear()
    setup(github)
    [unit] = run_once(repo, fork_path, github, scan_of(repo, version="3.15-alpine"))
    respected(unit, closer="unknown")
    assert why in unit["stopped"]["detail"]
    assert "Unknown is respected" in unit["stopped"]["detail"]
    assert github.writes() == [] and on_fork(fork_path) == tip


def test_targets_that_cant_be_read_are_respected(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered_and_closed(repo, fork_path, github)
    git(repo, "update-ref", "-d", "refs/pull/1/head")
    [unit] = run_once(repo, fork_path, github, scan_of(repo, version="3.16-alpine"))
    respected(unit)
    assert unit["closed_pr"]["targets"] is None
    assert "couldn't be read" in unit["stopped"]["detail"]
    assert github.writes() == []


def test_a_head_that_isnt_the_one_github_gave_is_unreadable(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered_and_closed(repo, fork_path, github)
    github.prs[1]["closed_sha"] = "1" * 40
    [unit] = run_once(repo, fork_path, github, scan_of(repo, version="3.16-alpine"))
    respected(unit)
    assert unit["closed_pr"]["targets"] is None
    assert "not " + "1" * 40 in unit["stopped"]["detail"]


@pytest.mark.parametrize("failure", ["status", "malformed"])
def test_prs_that_cant_all_be_listed_are_respected(repos, checked, failure):
    repo, fork_path = repos
    github = FakeGitHub()
    listing = github.listing(READ_TOKEN)

    def broken(url, token):
        if "head=" not in url:
            return listing(url, token)
        if failure == "status":
            return Response(502, {}, b"{}")
        malformed = {
            "number": "x",
            "state": "closed",
            "head": {"ref": f"sdlc/{UNIT}", "repo": {"owner": {"login": ACCOUNT}}},
            "base": {"ref": "main", "repo": {"full_name": "alanta/demo"}},
        }
        return Response(200, {}, json.dumps([malformed]).encode())

    github.listing = lambda token: broken
    [unit] = run_once(repo, fork_path, github, scan_of(repo))
    assert unit["outcome"] == "closed_by_maintainer"
    assert unit["closed_pr"] == {"closed_by": "unknown", "targets": None}
    assert "couldn't all be listed" in unit["stopped"]["detail"]
    assert on_fork(fork_path) is None and github.writes() == []


def test_no_marker_is_pushed_over_a_closed_prs_branch(repos, checked):
    from test_agent import Fake

    repo, fork_path = repos
    github = FakeGitHub()
    scan = scan_of(repo, breaking=True)
    [first] = run_once(repo, fork_path, github, scan, runner=Fake(agent_bump))
    closed_by(repo, fork_path, github, first["pr"]["number"])
    github.calls.clear()
    tip = on_fork(fork_path)
    moved(repo)  # the branch would be rebuilt, and the failed attempt marked
    fake = Fake(leak)
    [unit] = run_once(repo, fork_path, github, scan_of(repo, breaking=True), runner=fake)
    respected(unit)
    assert fake.calls == [] and "marker" not in unit
    assert on_fork(fork_path) == tip and github.writes() == []


def test_the_record_and_report_show_the_closed_pr(repos, checked):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered_and_closed(repo, fork_path, github)
    units, gone = run_whole(repo, fork_path, github, scan_of(repo))
    record = {
        "schema_version": "1",
        "scan": {"path": "record.json", "commit": git(repo, "rev-parse", "HEAD")},
        "subject": {"repository": "alanta/demo"},
        "fork": {"account": ACCOUNT, "repository": f"{ACCOUNT}/demo"},
        "prepared_at": "2026-12-12T10:00:00+00:00",
        "units": units,
        **gone,
    }
    assert validate_prepare_record(record) == []
    report = render(record)
    assert "- Outcome: closed by the maintainer, left closed" in report
    assert "- Closed PR: [#1](https://github.com/alanta/demo/pull/1), closed by the maintainer" in (
        report
    )
    assert "closed PR target: dockerfile:Dockerfile:python" in report


def test_who_closed_a_pr_is_read_from_its_last_close(repos):
    github = FakeGitHub()
    github.events[1] = [
        {"event": "closed", "actor": {"login": MAINTAINER}},
        {"event": "reopened", "actor": {"login": MAINTAINER}},
        {"event": "closed", "actor": {"login": ACCOUNT}},
    ]
    github.comments[1] = ["<!-- sdlc:closing -->\nClosed"]
    reader = closed.Reader(
        "alanta/demo", "", ACCOUNT, "main", READ_TOKEN, github.listing(READ_TOKEN)
    )
    assert closed._closer(reader, 1) is None
    github.events[1].append({"event": "closed", "actor": {"login": MAINTAINER}})
    assert closed._closer(reader, 1) == ("maintainer", "closed by the maintainer")


def reader_of(github):
    return closed.Reader("alanta/demo", "", ACCOUNT, "main", READ_TOKEN, github.listing(READ_TOKEN))


def test_a_closing_comment_by_someone_else_isnt_the_systems_close(repos):
    github = FakeGitHub()
    github.events[1] = [{"event": "closed", "actor": {"login": ACCOUNT}}]
    github.comments[1] = [(MAINTAINER, "<!-- sdlc:closing -->\nClosed")]
    found = closed._closer(reader_of(github), 1)
    assert found is not None and found[0] == "unknown"
    assert "without the system's closing comment" in found[1]
    github.comments[1].append((ACCOUNT, "<!-- sdlc:closing -->\nClosed"))
    assert closed._closer(reader_of(github), 1) is None


def test_a_pr_from_another_owner_with_the_same_branch_isnt_the_units(repos):
    github = FakeGitHub()
    github.add(1, f"sdlc/{UNIT}", owner="someone", state="closed")
    github.add(2, f"sdlc/{UNIT}", owner=ACCOUNT, state="closed")
    github.add(3, f"sdlc/{UNIT}", owner="someone")
    reader = reader_of(github)
    assert [pr["number"] for pr in closed._prs(reader, UNIT)] == [2]
    assert not closed._from(github.view(github.prs[1]), reader, f"sdlc/{UNIT}")
    assert closed._from(github.view(github.prs[2]), reader, f"sdlc/{UNIT}")


def test_listings_spread_over_pages_are_read_in_full(repos):
    github = FakeGitHub()
    github.page_size = 2
    for number in range(1, 6):
        github.add(number, f"sdlc/{UNIT}", state="closed")
    github.events[5] = [{"event": "labeled", "actor": {"login": MAINTAINER}}] * 3 + [
        {"event": "closed", "actor": {"login": ACCOUNT}}
    ]
    github.comments[5] = [(MAINTAINER, "x")] * 3 + ["<!-- sdlc:closing -->\nClosed"]
    reader = reader_of(github)
    assert sorted(pr["number"] for pr in closed._prs(reader, UNIT)) == [1, 2, 3, 4, 5]
    assert closed._closer(reader, 5) is None  # the close and its comment are on the last page


def test_a_page_that_fails_is_unknown_and_respected(repos):
    github = FakeGitHub()
    github.page_size = 1
    github.add(1, f"sdlc/{UNIT}", state="closed")
    github.add(2, f"sdlc/{UNIT}", state="closed")
    github.events[2] = [{"event": "closed", "actor": {"login": ACCOUNT}}] * 2
    github.comments[2] = ["<!-- sdlc:closing -->\nClosed"] * 2
    listing = github.listing(READ_TOKEN)

    def second_page_fails(url, token):
        return Response(502, {}, b"{}") if "page=2" in url else listing(url, token)

    reader = closed.Reader("alanta/demo", "", ACCOUNT, "main", READ_TOKEN, second_page_fails)
    found = closed.respected(None, reader, UNIT, [])
    assert found is not None and found.closed_by == "unknown" and found.pr is None
    assert "couldn't all be listed" in found.detail
    for number in (1, 2):
        found = closed._closer(reader, number)
        assert found is not None and found[0] == "unknown"
