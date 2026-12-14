"""Closing the PRs of units that are gone, over a local subject and fork and a fake GitHub API.

The PRs are those of the units' branches from before the integration; `sdlc prepare` doesn't
close them yet, so these tests call the closing directly."""

import json

import pytest
from test_closed import unit_pr
from test_deliver import ACCOUNT, SUBJECT, TOKEN, FakeGitHub, git
from test_prepare import CLAUDE_TOKEN, DEP, READ_TOKEN, UNIT, on_fork, scan_of
from test_prepare import repos as repos  # a fixture, used by name

from sdlc import closing, deliver, prepare
from sdlc.dependabot import Response
from sdlc.subject import Revision, checkout

SECURITY_UNIT = "security-docker-python"


def merged_upstream(repo, version="3.15-alpine"):
    """The subject's main takes the update another way."""
    (repo / "Dockerfile").write_text(f"FROM python:{version}\nRUN true\n")
    git(repo, "commit", "--quiet", "-am", "update python")


def delivered(repo, fork_path, github, **unit):
    """A unit's open PR from before the integration."""
    number = unit_pr(repo, fork_path, github, scan_of(repo, **unit))
    return {"number": number, "url": f"https://github.com/{SUBJECT}/pull/{number}"}


def run_whole(repo, fork_path, github, scan):
    """Close the PRs of the units that are gone after `scan`: no unit, and what it did."""
    run = prepare.Run(
        scan=scan,
        policy=None,
        fork=deliver.fork_for(SUBJECT, ACCOUNT, url_for=lambda r: str(fork_path)),
        base="main",
        machine_token=TOKEN,
        read_token=READ_TOKEN,
        send=github,
        get=github.listing(READ_TOKEN),
        claude_token=CLAUDE_TOKEN,
        subject_url=str(repo),
    )
    revision = Revision(SUBJECT, "main", scan["subject"]["commit"])
    with checkout(revision, url=str(repo), history=True) as path:
        return [], closing.close_gone(path, run)


def gone_scan(repo, *, window=True, **unit):
    scan = scan_of(repo, chosen=False, **unit)
    scan["selection"]["batch_window"]["open"] = window
    return scan


def test_the_pr_of_a_unit_that_is_gone_is_closed_with_a_comment(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    pr = delivered(repo, fork_path, github)
    merged_upstream(repo)
    scan = gone_scan(repo)
    units, gone = run_whole(repo, fork_path, github, scan)
    assert units == []
    reason = f"no longer selected: {DEP} is already at the target 3.15-alpine on main"
    assert gone["closed_prs"] == [{"unit": UNIT, "pr": pr, "reason": reason}]
    assert gone["batch_prs_left_open"] == gone["prs_not_closed"] == []
    assert github.prs[1]["state"] == "closed"
    [comment] = github.comments[1]
    assert "already at the target 3.15-alpine on main" in comment
    assert scan["subject"]["commit"] in comment
    # Only the PR's state is changed, and the fork's branch stays.
    assert github.writes()[-1][2] == {"state": "closed"}
    assert on_fork(fork_path, f"sdlc/{UNIT}") is not None

    writes = len(github.writes())
    units, again = run_whole(repo, fork_path, github, scan)
    assert again["closed_prs"] == [] and len(github.writes()) == writes


def test_comment_and_close_use_only_the_machine_token(repos):
    repo, fork_path = repos
    github = FakeGitHub()  # it refuses any token but the machine account's
    delivered(repo, fork_path, github)
    merged_upstream(repo)
    run_whole(repo, fork_path, github, gone_scan(repo))
    assert [m for m, _, _ in github.writes()][-2:] == ["POST", "PATCH"]
    assert TOKEN != READ_TOKEN


def test_upstream_text_in_the_comment_is_escaped(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    merged_upstream(repo, "3.15-<b>x</b>")
    scan = gone_scan(repo)
    scan["inventory"][0]["current"] = "3.15-<b>x</b> @someone [l](http://evil.example)"
    run_whole(repo, fork_path, github, scan)
    [comment] = github.comments[1]
    assert "<b>" not in comment and "&lt;b&gt;" in comment
    assert "@someone" not in comment
    assert "`[l](http://evil.example)`" in comment


def test_someone_elses_pr_is_never_touched(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    # Same branch name from another account, and another branch of the machine account.
    github.add(2, f"sdlc/{UNIT}", owner="someone")
    github.add(3, "feature/x")
    # Opened by a maintainer from the machine account's own branch.
    github.prs[1]["user"] = {"login": "maintainer"}
    merged_upstream(repo)
    _, gone = run_whole(repo, fork_path, github, gone_scan(repo))
    assert gone["closed_prs"] == []
    [kept] = gone["prs_not_closed"]
    assert kept["pr"]["number"] == 1 and f"{ACCOUNT} didn't open it" in kept["reason"]
    assert github.comments == {}
    assert all(pr["state"] == "open" for pr in github.prs.values())


def test_a_pr_into_another_base_branch_is_left_to_that_branchs_runs(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    github.prs[1]["base"]["ref"] = "release"
    merged_upstream(repo)
    _, gone = run_whole(repo, fork_path, github, gone_scan(repo))
    assert gone == {
        "closing": {"state": "done"},
        "closed_prs": [],
        "batch_prs_left_open": [],
        "prs_not_closed": [],
    }


@pytest.mark.parametrize(
    "partial",
    [
        "lookup_failed",
        "not_evaluated_for_the_dependency",
        "unparseable_file",
        "unread_file",
        "version_unknown",
    ],
)
def test_a_partial_scan_closes_nothing_and_says_why(repos, partial):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    merged_upstream(repo)
    scan = gone_scan(repo)
    entry = scan["inventory"][0]  # the python declaration
    if partial == "lookup_failed":
        entry["lookup"] = {"state": "unknown", "datasource": "docker", "reason": "timeout"}
        why = f"the lookup of {DEP} failed"
    elif partial == "not_evaluated_for_the_dependency":
        scan["selection"]["not_prepared"].append(
            {"kind": "not_evaluated", "reason": "batch", "dependency": DEP, "detail": "no data"}
        )
        why = "couldn't evaluate a batch reason: no data"
    elif partial == "unparseable_file":
        scan["inventory"] = [{"id": "other", "current": "1", "lookup": {"state": "current"}}]
        scan["gaps"] = [{"kind": "unparseable_source", "subject": "Dockerfile", "reason": "x"}]
        why = f"{DEP} isn't in the scan, which couldn't parse Dockerfile"
    elif partial == "unread_file":
        # Renovate quietly skipped a file it normally reads.
        scan["inventory"] = [{"id": "other", "current": "1", "lookup": {"state": "current"}}]
        scan["gaps"] = [{"kind": "unsupported_source", "subject": "Dockerfile", "reason": "x"}]
        why = f"{DEP} isn't in the scan, which didn't read Dockerfile"
    else:
        entry["current"] = None
        why = f"the version of {DEP} on the scanned commit isn't known"
    _, gone = run_whole(repo, fork_path, github, scan)
    assert gone["closed_prs"] == []
    [kept] = gone["prs_not_closed"]
    assert (
        kept["reason"].startswith("whether its unit is gone isn't known: ")
        and why in kept["reason"]
    )
    assert github.comments == {} and github.prs[1]["state"] == "open"


def test_an_unpinned_install_doesnt_keep_a_pr_open(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    scan = gone_scan(repo)
    scan["inventory"] = [{"id": "other", "current": "1", "lookup": {"state": "current"}}]
    scan["gaps"] = [{"kind": "unsupported_source", "subject": "Dockerfile:2", "reason": "x"}]
    _, gone = run_whole(repo, fork_path, github, scan)
    [closed] = gone["closed_prs"]
    assert closed["reason"] == f"no longer selected: {DEP} is no longer declared on main"


def test_a_skipped_lookup_counts_as_no_in_scope_update(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    scan = gone_scan(repo)
    scan["inventory"][0]["lookup"] = {"state": "skipped", "datasource": "docker"}
    _, gone = run_whole(repo, fork_path, github, scan)
    [closed] = gone["closed_prs"]
    assert closed["reason"] == f"no longer selected: {DEP}: it has no in-scope update to batch"


def test_a_run_older_than_the_branch_closes_nothing(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    older = git(repo, "rev-parse", "HEAD")
    (repo / "README").write_text("newer\n")
    git(repo, "add", "README")
    git(repo, "commit", "--quiet", "-m", "newer")
    delivered(repo, fork_path, github)
    scan = gone_scan(repo)
    scan["subject"]["commit"] = older
    _, gone = run_whole(repo, fork_path, github, scan)
    [kept] = gone["prs_not_closed"]
    assert f"isn't the scanned commit {older} or one of its ancestors" in kept["reason"]
    assert github.comments == {} and github.prs[1]["state"] == "open"


def test_an_unread_security_source_keeps_a_security_pr_open(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github, name=SECURITY_UNIT, reasons=["security"])
    merged_upstream(repo)
    scan = gone_scan(repo, name=SECURITY_UNIT, reasons=["security"])
    scan["selection"]["not_prepared"].append(
        {
            "kind": "not_evaluated",
            "reason": "security",
            "source": "dependabot-alerts",
            "detail": "The token lacks the Dependabot alerts: read permission.",
        }
    )
    _, gone = run_whole(repo, fork_path, github, scan)
    [kept] = gone["prs_not_closed"]
    assert "Dependabot alerts" in kept["reason"] and github.prs[1]["state"] == "open"


def test_an_unread_security_source_doesnt_keep_a_batch_pr_open(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    merged_upstream(repo)
    scan = gone_scan(repo)
    scan["selection"]["not_prepared"].append(
        {"kind": "not_evaluated", "reason": "security", "source": "osv", "detail": "down"}
    )
    _, gone = run_whole(repo, fork_path, github, scan)
    assert [c["unit"] for c in gone["closed_prs"]] == [UNIT]


@pytest.mark.parametrize("failure", ["page", "loop", "malformed"])
def test_prs_that_cant_all_be_listed_close_nothing(repos, failure):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    merged_upstream(repo)
    listing = github.listing(READ_TOKEN)
    first = f"https://api.github.com/repos/{SUBJECT}/pulls?state=open&per_page=100"
    second = first + "&page=2"

    def paged(url, token):
        if url == first:
            page = listing(url, token)
            target = first if failure == "loop" else second
            return Response(200, {"link": f'<{target}>; rel="next"'}, page.body)
        if failure == "malformed":
            owner = {"owner": {"login": ACCOUNT}}
            malformed = [{"number": 7, "head": {"ref": "sdlc/x", "repo": owner}}]
            return Response(200, {}, json.dumps(malformed).encode())
        return Response(502, {}, b"{}")

    github.listing = lambda token: paged
    _, gone = run_whole(repo, fork_path, github, gone_scan(repo))
    assert gone["closing"]["state"] == "not_done"
    assert gone["closing"]["reason"].startswith("the open PRs couldn't all be listed: ")
    assert gone["closed_prs"] == gone["prs_not_closed"] == gone["batch_prs_left_open"] == []
    assert github.comments == {} and github.prs[1]["state"] == "open"


def test_a_batch_pr_outside_the_window_is_left_as_it_is(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    pr = delivered(repo, fork_path, github)
    writes = len(github.writes())
    # Outside the window no batch unit is selected, even one whose update is already in.
    merged_upstream(repo)
    _, gone = run_whole(repo, fork_path, github, gone_scan(repo, window=False))
    assert gone["batch_prs_left_open"] == [{"unit": UNIT, "pr": pr}]
    assert gone["closed_prs"] == gone["prs_not_closed"] == []
    assert len(github.writes()) == writes and github.prs[1]["state"] == "open"


def test_a_batch_pr_inside_the_window_whose_update_waits_is_closed(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    scan = gone_scan(repo)
    scan["selection"]["not_prepared"].append(
        {"kind": "waiting", "reason": "batch", "dependency": DEP, "detail": "too young"}
    )
    _, gone = run_whole(repo, fork_path, github, scan)
    [closed] = gone["closed_prs"]
    assert closed["reason"] == (
        f"no longer selected: {DEP}: its newest update is too young, so it waits for a later "
        "batch window"
    )


def test_a_batch_pr_whose_group_takes_the_reserved_name_is_closed_saying_so(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    scan = gone_scan(repo)
    scan["selection"]["not_prepared"].append(
        {"kind": "reserved_name", "reason": "batch", "dependencies": [DEP], "detail": "renamed"}
    )
    _, gone = run_whole(repo, fork_path, github, scan)
    [closed] = gone["closed_prs"]
    assert closed["reason"] == (
        f"no longer selected: {DEP}: its policy group takes a name reserved for the factory's "
        "own branches"
    )


def test_a_security_pr_outside_the_window_is_closed(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github, name=SECURITY_UNIT, reasons=["security"])
    _, gone = run_whole(repo, fork_path, github, gone_scan(repo, window=False, name=SECURITY_UNIT))
    [closed] = gone["closed_prs"]
    assert closed["reason"] == (
        f"no longer selected: {DEP}: no advisory against its version on main calls for an update"
    )
    assert github.prs[1]["state"] == "closed"


def test_a_dependency_now_in_another_unit_names_it(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    scan = scan_of(repo, name=SECURITY_UNIT, reasons=["security"])
    _, gone = run_whole(repo, fork_path, github, scan)
    [closed] = gone["closed_prs"]
    assert closed["reason"] == f"no longer selected: {DEP} is now in the unit {SECURITY_UNIT}"


def test_a_pr_whose_head_moved_is_left_open(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    merged_upstream(repo)
    github.pinned_head = "f" * 40
    _, gone = run_whole(repo, fork_path, github, gone_scan(repo))
    [kept] = gone["prs_not_closed"]
    assert kept["reason"] == "its head isn't the fork's branch as this run read it"
    assert github.comments == {}


def test_a_branch_that_doesnt_say_what_its_unit_was_is_left_open(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    # The fork's branch is replaced by one without the system's trailers.
    git(repo, "push", "--quiet", "--force", str(fork_path), f"main:refs/heads/sdlc/{UNIT}")
    merged_upstream(repo)
    _, gone = run_whole(repo, fork_path, github, gone_scan(repo))
    [kept] = gone["prs_not_closed"]
    assert kept["reason"].startswith("its branch on the fork doesn't say what its unit was")


def test_a_failed_close_is_recorded_and_tried_again(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    merged_upstream(repo)
    github.fail["PATCH"] = Response(500, {}, b'{"message": "oops"}')
    _, gone = run_whole(repo, fork_path, github, gone_scan(repo))
    [kept] = gone["prs_not_closed"]
    assert kept["reason"].startswith(
        "its closing comment was posted, but closing it failed, so it is still open: "
        "GitHub answered 500"
    )
    assert TOKEN not in kept["reason"]
    assert len(github.comments[1]) == 1 and github.prs[1]["state"] == "open"

    # The next run finds the comment it posted, and only closes the PR.
    del github.fail["PATCH"]
    _, again = run_whole(repo, fork_path, github, gone_scan(repo))
    assert [c["unit"] for c in again["closed_prs"]] == [UNIT]
    assert len(github.comments[1]) == 1 and github.prs[1]["state"] == "closed"


def test_a_failed_comment_is_recorded_as_not_posted(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    merged_upstream(repo)
    github.fail["POST"] = Response(500, {}, b'{"message": "oops"}')
    _, gone = run_whole(repo, fork_path, github, gone_scan(repo))
    [kept] = gone["prs_not_closed"]
    assert kept["reason"].startswith("closing it failed: GitHub answered 500")
    assert github.comments == {} and github.prs[1]["state"] == "open"


def test_another_accounts_comment_with_the_marker_doesnt_count():
    github = FakeGitHub()
    github.add(1, f"sdlc/{UNIT}")
    real = github.__call__

    def with_foreign_comment(method, url, token, payload=None):
        if method == "GET" and url.split("?")[0].endswith("/issues/1/comments"):
            body = deliver.CLOSING_MARKER + "\nfake"
            return Response(200, {}, json.dumps([{"user": {"login": "x"}, "body": body}]).encode())
        return real(method, url, token, payload)

    close(with_foreign_comment)
    assert len(github.comments[1]) == 1 and github.prs[1]["state"] == "closed"


def close(send):
    fork = deliver.fork_for(SUBJECT, ACCOUNT)
    deliver.close_pr(fork, "main", 1, UNIT, "0" * 40, "gone", TOKEN, send=send)


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda pr: pr.update(state="closed"), "it isn't open"),
        (
            lambda pr: pr["head"]["repo"].update(full_name=f"{ACCOUNT}/other"),
            f"its head isn't on {ACCOUNT}/demo",
        ),
        (lambda pr: pr.update(user="someone"), f"{ACCOUNT} didn't open it"),
        (lambda pr: pr.update(head="sdlc/x"), "it isn't from"),
        (lambda pr: pr["head"].update(repo=[]), "it isn't from"),
    ],
)
def test_a_pr_that_isnt_ours_to_close_is_refused(change, why):
    github = FakeGitHub()
    github.add(1, f"sdlc/{UNIT}")
    change(github.prs[1])
    github.view = lambda pr: (
        pr | ({"head": pr["head"] | {"sha": "0" * 40}} if isinstance(pr["head"], dict) else {})
    )
    with pytest.raises(deliver.NotOurs, match=why):
        close(github)
    assert github.writes() == []


def test_a_scan_without_dependencies_closes_nothing(repos):
    repo, fork_path = repos
    github = FakeGitHub()
    delivered(repo, fork_path, github)
    scan = gone_scan(repo)
    scan["inventory"] = []
    _, gone = run_whole(repo, fork_path, github, scan)
    assert gone["closing"]["state"] == "not_done"
    assert github.prs[1]["state"] == "open"


def test_the_comment_gives_the_reason():
    scan = {"subject": {"repository": SUBJECT, "commit": "c" * 40}}
    text = closing.comment("no longer selected: x is already at the target 2 on main", scan)
    assert text.startswith(f"Closed by the SDLC system after a scan of {SUBJECT} at {'c' * 40}.")
    assert "Its unit is no longer selected: x is already at the target 2 on main." in text
