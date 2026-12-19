"""The need issues on the fork (factory-visibility, design decision 8), on the fake of
GitHub's issues API in test_status_issue."""

import json
import re

import pytest
from test_status_issue import ACCOUNT, API, FIXTURE, FORK, SUBJECT, TOKEN, FakeIssues, a_record

from sdlc import need_issues, status_issue
from sdlc.dependabot import Response
from sdlc.prepare_record import validate_prepare_record


@pytest.fixture
def record():
    return a_record()


@pytest.fixture
def calm(record):
    """A record without needs."""
    record["escalations"] = []
    return record


def valid(kept):
    """Whether the parts are valid in a record, the fixture's."""
    return validate_prepare_record(json.loads(FIXTURE.read_text()) | kept, "3") == []


def need_marker(category, concerns):
    need = need_issues.Need(category, concerns)
    return need_issues.MARKER.format(category=category, key=need.key) + "\nbody"


REFUSED = "Supply chain: the sandbox's proxy refused a host the work on go-proxy asked for"
HELD = {"category": "supply_chain", "reason": "r", "evidence": ["e"], "holds": "unit"}
REVIEW = {"category": "review", "reason": "r", "evidence": ["e"], "holds": "nothing"}


@pytest.fixture
def one_need(calm):
    calm["escalations"] = [HELD | {"concerns": {"unit": "go-proxy"}}]
    return calm


def test_a_new_need_opens_an_issue_that_mentions_only_the_maintainer(one_need):
    github = FakeIssues()
    kept = status_issue.keep(one_need, TOKEN, send=github)
    key = need_issues.Need("supply_chain", {"unit": "go-proxy"}).key
    assert kept["needs"] == {
        "state": "done",
        "needs": [{"key": key, "category": "supply_chain", "issue": 1, "action": "opened"}],
    }
    [(method, _, issue)] = github.writes(FORK)
    assert issue is not None
    assert method == "POST"
    assert issue["title"] == "Needs you: supply chain, go-proxy"
    assert issue["body"].startswith(f"<!-- sdlc-need: supply_chain {key} -->\n@alanta, ")
    assert re.findall(r"@[\w-]+", issue["body"]) == ["@alanta"]
    assert REFUSED in issue["body"]
    # On the first run, the status issue is opened first, so the need links it, and then gets
    # the need's link.
    assert f"https://github.com/{SUBJECT}/issues/1" in issue["body"]
    assert kept["status_issue"] == {"state": "opened", "issue": 1}
    status_body = github.issues[SUBJECT][1]["body"]
    assert f"(https://github.com/{FORK}/issues/1)" in status_body
    assert valid(kept)


def test_the_same_need_with_its_issue_open_writes_nothing(one_need):
    github = FakeIssues()
    github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}))
    kept = status_issue.keep(one_need, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["open"]
    assert github.writes(FORK) == []


def test_a_need_that_is_gone_has_its_issue_closed_by_the_factory(calm):
    github = FakeIssues()
    gone = github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}))
    kept = status_issue.keep(calm, TOKEN, send=github)
    key = need_issues.Need("supply_chain", {"unit": "go-proxy"}).key
    assert kept["needs"]["needs"] == [
        {"key": key, "category": "supply_chain", "issue": gone, "action": "closed"}
    ]
    [(method, url, payload)] = github.writes(FORK)
    assert (method, url) == ("PATCH", f"{API}/repos/{FORK}/issues/{gone}")
    assert payload == {"state": "closed", "state_reason": "completed"}


def test_a_need_the_maintainer_closed_isnt_opened_again(one_need):
    github = FakeIssues()
    marker = need_marker("supply_chain", {"unit": "go-proxy"})
    closed = github.add(FORK, body=marker, state="closed", closer="alanta")
    kept = status_issue.keep(one_need, TOKEN, send=github)
    assert [(n["action"], n["issue"]) for n in kept["needs"]["needs"]] == [
        ("closed_by_maintainer", closed)
    ]
    assert github.writes(FORK) == []
    # The status issue still lists it, with its issue.
    body = github.issues[SUBJECT][1]["body"]
    assert f"- {REFUSED}, [" in body


def test_a_need_the_factory_closed_is_opened_again_when_it_comes_back(one_need):
    github = FakeIssues()
    marker = need_marker("supply_chain", {"unit": "go-proxy"})
    github.add(FORK, body=marker, state="closed", closer=ACCOUNT)
    kept = status_issue.keep(one_need, TOKEN, send=github)
    assert [(n["action"], n["issue"]) for n in kept["needs"]["needs"]] == [("opened", 2)]


def test_another_authors_issue_with_the_marker_is_ignored(one_need):
    github = FakeIssues()
    copied = github.add(
        FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}), login="someone"
    )
    stale = github.add(FORK, body=need_marker("supply_chain", {"unit": "x"}), login="someone")
    kept = status_issue.keep(one_need, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["opened"]
    assert [c[0] for c in github.writes(FORK)] == ["POST"]
    assert github.issues[FORK][copied]["state"] == github.issues[FORK][stale]["state"] == "open"


def test_a_listing_failure_opens_and_closes_nothing(one_need):
    github = FakeIssues()
    github.add(FORK, body=need_marker("supply_chain", {"unit": "gone"}))
    github.fail["GET", f"/repos/{FORK}/issues"] = Response(
        410, {}, json.dumps({"message": "Issues are disabled for this repo"}).encode()
    )
    kept = status_issue.keep(one_need, TOKEN, send=github)
    assert kept["needs"]["state"] == "not_done" and kept["needs"]["needs"] == []
    assert "disabled" in kept["needs"]["reason"]
    assert github.writes(FORK) == []
    # The status issue is kept all the same, without a link.
    assert kept["status_issue"]["state"] == "opened"
    assert valid(kept)


def test_a_closer_that_cant_be_read_writes_nothing(one_need):
    github = FakeIssues()
    one_need["escalations"].append(HELD | {"concerns": {"unit": "new"}})
    closed = github.add(
        FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}), state="closed"
    )
    github.fail["GET", f"/repos/{FORK}/issues/{closed}"] = Response(502, {}, b"{}")
    kept = status_issue.keep(one_need, TOKEN, send=github)
    assert kept["needs"]["state"] == "not_done"
    assert github.writes(FORK) == []


def test_a_write_that_fails_records_the_needs_done_so_far(one_need):
    github = FakeIssues()
    github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}))
    gone = github.add(FORK, body=need_marker("supply_chain", {"unit": "gone"}))
    github.fail["PATCH", f"/repos/{FORK}/issues/{gone}"] = Response(
        403, {}, json.dumps({"message": f"no {TOKEN}"}).encode()
    )
    kept = status_issue.keep(one_need, TOKEN, send=github)
    needs = kept["needs"]
    assert needs["state"] == "failed" and TOKEN not in needs["reason"]
    assert [n["action"] for n in needs["needs"]] == ["open"]
    assert valid(kept)


def test_a_name_in_a_need_is_neutralised(calm):
    need = need_issues.Need("supply_chain", {"unit": "x @someone #12 --> y"})
    title = need_issues.title(need)
    body = need_issues.body(need, SUBJECT, 3)
    assert "@" not in title and "#" not in title
    assert re.findall(r"@[\w-]+", body) == ["@alanta"]
    assert "#12" not in body and "-->" not in body.split("\n", 1)[1]
    setting = need_issues.Need("permissions", {"setting": "workflow .github/workflows/x.yml"})
    assert need_issues.title(setting) == "Needs you: permissions, a workflow on the fork"
    assert ".github" not in need_issues.body(setting, SUBJECT, None)


def test_an_escalations_reason_and_evidence_never_reach_a_need_issue(one_need):
    one_need["escalations"][0] |= {"reason": "free text reason", "evidence": ["free evidence"]}
    github = FakeIssues()
    status_issue.keep(one_need, TOKEN, send=github)
    [(_, _, issue)] = github.writes(FORK)
    assert issue is not None
    assert "free" not in issue["title"] + issue["body"]


def test_the_same_need_has_the_same_key(record):
    first = [n.key for n in need_issues.needs_of(record)]
    again = [n.key for n in need_issues.needs_of(json.loads(json.dumps(record)))]
    assert first == again and len(set(first)) == len(first)
    other = need_issues.Need("review", {"unit": "go-proxy"})
    assert other.key != need_issues.Need("supply_chain", {"unit": "go-proxy"}).key


def test_ci_awaiting_approval_is_a_need(calm):
    ci = {"state": "pending", "awaiting_approval": True}
    calm["release_pr"]["ci"] = ci
    [need] = need_issues.needs_of(calm)
    assert (need.category, need.concerns) == ("approval", {"pr": 151})
    assert need_issues.title(need) == "Needs you: approval of CI on the release PR, PR 151"
    assert "Approve and run" in need_issues.body(need, SUBJECT, None)
    ci["state"] = "failed"
    assert need_issues.needs_of(calm) == []


def test_an_issue_whose_need_isnt_known_this_run_stays_open(calm):
    github = FakeIssues()
    approval = github.add(FORK, body=need_marker("approval", {"pr": 151}))
    held = github.add(FORK, body=need_marker("supply_chain", {"unit": "dotnet-major"}))
    # The release PR's CI couldn't be read, and the unit was deferred this run.
    calm["release_pr"]["ci"] = {"state": "unknown", "head": "4" * 40}
    assert next(u for u in calm["units"] if u["name"] == "dotnet-major")["outcome"] == "deferred"
    kept = status_issue.keep(calm, TOKEN, send=github)
    assert [(n["action"], n["issue"]) for n in kept["needs"]["needs"]] == [
        ("open", approval),
        ("open", held),
    ]
    assert github.writes(FORK) == []
    # Read and gone, they are closed.
    calm["release_pr"]["ci"]["state"] = "passed"
    calm["units"] = [u for u in calm["units"] if u["name"] != "dotnet-major"]
    kept = status_issue.keep(calm, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["closed", "closed"]


def test_a_failed_release_pr_keeps_an_approval_issue_open(calm):
    github = FakeIssues()
    github.add(FORK, body=need_marker("approval", {"pr": 151}))
    calm["release_pr"] = {"action": "failed", "error": "e"}
    kept = status_issue.keep(calm, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["open"]


def test_duplicate_issues_of_a_key_are_closed_and_recorded_once(one_need):
    github = FakeIssues()
    older = github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}))
    newer = github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}))
    gone = [github.add(FORK, body=need_marker("supply_chain", {"unit": "gone"})) for _ in range(2)]
    kept = status_issue.keep(one_need, TOKEN, send=github)
    assert [(n["action"], n["issue"]) for n in kept["needs"]["needs"]] == [
        ("open", newer),
        ("closed", gone[1]),
    ]
    closed = [n for n, i in github.issues[FORK].items() if i["state"] == "closed"]
    assert sorted(closed) == sorted([older, *gone])
    assert valid(kept)


def test_a_status_issue_that_cant_be_written_keeps_the_needs(one_need):
    github = FakeIssues()
    github.fail["PATCH", f"/repos/{SUBJECT}/issues/1"] = Response(502, {}, b"{}")
    kept = status_issue.keep(one_need, TOKEN, send=github)
    assert kept["status_issue"]["state"] == "failed" and kept["status_issue"]["issue"] == 1
    assert [n["action"] for n in kept["needs"]["needs"]] == ["opened"]
    assert valid(kept)


def test_a_closer_github_doesnt_name_is_not_the_factory(one_need):
    github = FakeIssues()
    github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}), state="closed")
    kept = status_issue.keep(one_need, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["closed_by_maintainer"]


def test_the_factorys_login_is_matched_in_any_case(one_need):
    github = FakeIssues()
    marker = need_marker("supply_chain", {"unit": "go-proxy"})
    github.add(FORK, body=marker, state="closed", closer=ACCOUNT.title())
    kept = status_issue.keep(one_need, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["opened"]


def test_an_answer_that_doesnt_say_the_issue_is_closed_writes_nothing(one_need):
    github = FakeIssues()
    closed = github.add(
        FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}), state="closed"
    )
    github.fail["GET", f"/repos/{FORK}/issues/{closed}"] = Response(
        200, {}, json.dumps({"number": closed, "state": "open"}).encode()
    )
    kept = status_issue.keep(one_need, TOKEN, send=github)
    assert kept["needs"]["state"] == "not_done" and github.writes(FORK) == []


def test_a_title_keeps_a_modules_slashes():
    need = need_issues.Need("supply_chain", {"unit": "go-golang.org/x/net"})
    assert need_issues.title(need) == "Needs you: supply chain, go-golang.org/x/net"


def test_a_review_escalation_opens_no_need_issue(calm):
    calm["escalations"] = [REVIEW | {"concerns": {"unit": "go-proxy"}}]
    github = FakeIssues()
    kept = status_issue.keep(calm, TOKEN, send=github)
    assert kept["needs"] == {"state": "done", "needs": []}
    assert github.writes(FORK) == []
    # It still is a need, which the status issue lists.
    [need] = need_issues.needs_of(calm)
    assert need.category == "review"


@pytest.mark.parametrize(
    ("category", "concerns", "holds"),
    [
        ("supply_chain", {"unit": "go-proxy"}, "unit"),
        ("permissions", {"setting": "Actions permissions"}, "pushes"),
        ("spending", {"unit": "go-proxy"}, "unit"),
        ("spending", {"unit": "integration"}, "unit"),
    ],
)
def test_each_blocking_escalation_opens_one_need_issue(calm, category, concerns, holds):
    escalation = {"category": category, "concerns": concerns, "holds": holds}
    calm["escalations"] = [escalation | {"reason": "r", "evidence": ["e"]}]
    github = FakeIssues()
    kept = status_issue.keep(calm, TOKEN, send=github)
    key = need_issues.Need(category, concerns).key
    assert kept["needs"]["needs"] == [
        {"key": key, "category": category, "issue": 1, "action": "opened"}
    ]
    [(method, _, issue)] = github.writes(FORK)
    assert issue is not None
    assert method == "POST" and issue["body"].startswith(f"<!-- sdlc-need: {category} {key} -->")


def test_ci_awaiting_approval_opens_one_need_issue(calm):
    calm["release_pr"]["ci"] = {"state": "pending", "awaiting_approval": True}
    github = FakeIssues()
    kept = status_issue.keep(calm, TOKEN, send=github)
    assert [(n["category"], n["action"]) for n in kept["needs"]["needs"]] == [
        ("approval", "opened")
    ]
    assert len(github.writes(FORK)) == 1


def test_an_open_issue_for_a_review_escalation_is_closed(calm):
    calm["escalations"] = [REVIEW | {"concerns": {"unit": "go-proxy"}}]
    github = FakeIssues()
    stale = github.add(FORK, body=need_marker("review", {"unit": "go-proxy"}))
    kept = status_issue.keep(calm, TOKEN, send=github)
    key = need_issues.Need("review", {"unit": "go-proxy"}).key
    assert kept["needs"]["needs"] == [
        {"key": key, "category": "review", "issue": stale, "action": "closed"}
    ]
    [(method, url, payload)] = github.writes(FORK)
    assert (method, url) == ("PATCH", f"{API}/repos/{FORK}/issues/{stale}")
    assert payload == {"state": "closed", "state_reason": "completed"}


def test_an_open_review_issue_of_a_deferred_unit_is_closed(calm):
    github = FakeIssues()
    stale = github.add(FORK, body=need_marker("review", {"unit": "dotnet-major"}))
    assert next(u for u in calm["units"] if u["name"] == "dotnet-major")["outcome"] == "deferred"
    kept = status_issue.keep(calm, TOKEN, send=github)
    assert [(n["action"], n["issue"]) for n in kept["needs"]["needs"]] == [("closed", stale)]


def test_a_spending_need_on_the_integrations_repair_says_what_is_held():
    need = need_issues.Need("spending", {"unit": "integration"})
    assert need_issues.title(need) == "Needs you: spending, integration"
    body = need_issues.body(need, SUBJECT, None)
    assert "Spending: the agent's work on integration is held for spending" in body
    assert "The unit" not in body and "spending cap is reached" in body
