"""The need issues on the fork (factory-visibility, design decision 8), on the fake of
GitHub's issues API in test_status_issue."""

import json
import re
from textwrap import dedent

import pytest
from test_deliver import TOKEN as FORK_TOKEN
from test_deliver import FakeGitHub, verified
from test_status_issue import (
    ACCOUNT,
    API,
    BACKGROUND,
    FIXTURE,
    FORK,
    SUBJECT,
    TOKEN,
    FakeIssues,
    a_record,
    without_needs,
)

from sdlc import fork_guard, need_issue_text, need_issues, status_issue
from sdlc.dependabot import Response
from sdlc.prepare_record import AGENT_ERROR, CHANGED_NOTHING, validate_prepare_record


@pytest.fixture
def record():
    return a_record()


@pytest.fixture
def calm(record):
    """A record without needs."""
    return without_needs(record)


def valid(kept):
    """Whether the parts are valid in a record, the fixture's."""
    return validate_prepare_record(json.loads(FIXTURE.read_text()) | kept) == []


def need_marker(category, concerns):
    need = need_issue_text.Need(category, concerns)
    return need_issue_text.MARKER.format(category=category, key=need.key) + "\nbody"


REFUSED = "Supply chain: the sandbox's proxy refused a host the work on go-proxy asked for"
HELD = {"category": "supply_chain", "reason": "r", "evidence": ["e"], "holds": "unit"}
REVIEW = {"category": "review", "reason": "r", "evidence": ["e"], "holds": "nothing"}


@pytest.fixture
def one_need(calm):
    return holding(calm, "go-proxy")


def holding(calm, name):
    """The record with one unit `name`, which this run held for a refused host."""
    target = {"dependency": "gomod:proxy/go.mod:go", "current": "1.25.14", "version": "1.27.5"}
    unit = {"name": name, "outcome": "held", "targets": [target], "steps": []}
    unit["stopped"] = {"detail": "The proxy refused evil.example.org"}
    unit["marker"] = {"state": "pushed", "outcome": "held", "repair": False}
    escalation = HELD | {"concerns": {"unit": name}, "evidence": ["refused evil.example.org"]}
    others = [u for u in calm["units"] if u["name"] != name]
    return calm | {"units": [*others, unit], "escalations": [escalation]}


def test_a_new_need_opens_an_issue_that_mentions_only_the_maintainer(one_need):
    github = FakeIssues()
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
    key = need_issue_text.Need("supply_chain", {"unit": "go-proxy"}).key
    assert kept["needs"] == {
        "state": "done",
        "needs": [{"key": key, "category": "supply_chain", "issue": 1, "action": "opened"}],
    }
    [(method, _, issue)] = github.writes(FORK)
    assert issue is not None
    assert method == "POST"
    assert issue["title"] == (
        "An update for azure-egress-proxy is held over a blocked internet address (go-proxy)"
    )
    assert issue["body"].startswith(f"<!-- sdlc-need: supply_chain {key} -->\n@alanta, ")
    assert re.findall(r"@[\w-]+", issue["body"]) == ["@alanta"]
    # The status issue, opened in the same run, gets the need's link.
    assert kept["status_issue"] == {"state": "opened", "issue": 1}
    status_body = github.issues[SUBJECT][1]["body"]
    assert f"(https://github.com/{FORK}/issues/1)" in status_body
    assert valid(kept)


def test_the_same_need_with_its_issue_open_writes_nothing(one_need):
    github = FakeIssues()
    github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}))
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["open"]
    assert github.writes(FORK) == []


def test_a_need_that_is_gone_has_its_issue_closed_by_the_factory(calm):
    github = FakeIssues()
    gone = github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}))
    kept = status_issue.keep(calm, BACKGROUND, TOKEN, send=github)
    key = need_issue_text.Need("supply_chain", {"unit": "go-proxy"}).key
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
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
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
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
    assert [(n["action"], n["issue"]) for n in kept["needs"]["needs"]] == [("opened", 2)]


def test_another_authors_issue_with_the_marker_is_ignored(one_need):
    github = FakeIssues()
    copied = github.add(
        FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}), login="someone"
    )
    stale = github.add(FORK, body=need_marker("supply_chain", {"unit": "x"}), login="someone")
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["opened"]
    assert [c[0] for c in github.writes(FORK)] == ["POST"]
    assert github.issues[FORK][copied]["state"] == github.issues[FORK][stale]["state"] == "open"


def test_a_listing_failure_opens_and_closes_nothing(one_need):
    github = FakeIssues()
    github.add(FORK, body=need_marker("supply_chain", {"unit": "gone"}))
    github.fail["GET", f"/repos/{FORK}/issues"] = Response(
        410, {}, json.dumps({"message": "Issues are disabled for this repo"}).encode()
    )
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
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
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
    assert kept["needs"]["state"] == "not_done"
    assert github.writes(FORK) == []


def test_a_write_that_fails_records_the_needs_done_so_far(one_need):
    github = FakeIssues()
    github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}))
    gone = github.add(FORK, body=need_marker("supply_chain", {"unit": "gone"}))
    github.fail["PATCH", f"/repos/{FORK}/issues/{gone}"] = Response(
        403, {}, json.dumps({"message": f"no {TOKEN}"}).encode()
    )
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
    needs = kept["needs"]
    assert needs["state"] == "failed" and TOKEN not in needs["reason"]
    assert [n["action"] for n in needs["needs"]] == ["open"]
    assert valid(kept)


@pytest.mark.parametrize("marker", [{}, {"state": "found"}])
def test_a_name_in_a_need_is_neutralised(calm, marker):
    record = holding(calm, "x @someone #12 --> [y](z) y")
    record["units"][-1]["marker"] |= marker
    [need] = need_issues.needs_of(record)
    title = need_issue_text.title(need, record, BACKGROUND)
    body = need_issue_text.body(need, record, BACKGROUND)
    assert "@" not in title and "#" not in title
    assert re.findall(r"@[\w-]+", body) == ["@alanta"]
    assert "#12" not in body and "-->" not in body.split("\n", 1)[1] and "[y](z)" not in body


def test_the_refused_host_and_an_escalations_words_never_reach_a_need_issue(one_need):
    one_need["escalations"][0]["reason"] = "free text reason"
    one_need["units"][-1]["steps"] = [{"kind": "agent", "refused_hosts": ["evil.example.org"]}]
    github = FakeIssues()
    status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
    [(_, _, issue)] = github.writes(FORK)
    assert issue is not None
    for hidden in ("free text", "evil", "example.org"):
        assert hidden not in issue["title"] + issue["body"]


def test_the_same_need_has_the_same_key(record):
    first = [n.key for n in need_issues.needs_of(record)]
    again = [n.key for n in need_issues.needs_of(json.loads(json.dumps(record)))]
    assert first == again and len(set(first)) == len(first)
    other = need_issue_text.Need("review", {"unit": "go-proxy"})
    assert other.key != need_issue_text.Need("supply_chain", {"unit": "go-proxy"}).key


def test_ci_awaiting_approval_is_a_need(calm):
    ci = {"state": "pending", "awaiting_approval": True}
    calm["release_pr"]["ci"] = ci
    [need] = need_issues.needs_of(calm)
    assert (need.category, need.concerns) == ("approval", {"pr": 151})
    ci["state"] = "failed"
    assert need_issues.needs_of(calm) == []


def test_an_issue_whose_need_isnt_known_this_run_stays_open(calm):
    github = FakeIssues()
    approval = github.add(FORK, body=need_marker("approval", {"pr": 151}))
    held = github.add(FORK, body=need_marker("supply_chain", {"unit": "dotnet-major"}))
    # The release PR's CI couldn't be read, and the unit was deferred this run.
    calm["release_pr"]["ci"] = {"state": "unknown", "head": "4" * 40}
    assert next(u for u in calm["units"] if u["name"] == "dotnet-major")["outcome"] == "deferred"
    kept = status_issue.keep(calm, BACKGROUND, TOKEN, send=github)
    assert [(n["action"], n["issue"]) for n in kept["needs"]["needs"]] == [
        ("open", approval),
        ("open", held),
    ]
    assert github.writes(FORK) == []
    # Read and gone, they are closed.
    calm["release_pr"]["ci"]["state"] = "passed"
    calm["units"] = [u for u in calm["units"] if u["name"] != "dotnet-major"]
    kept = status_issue.keep(calm, BACKGROUND, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["closed", "closed"]


def test_a_failed_release_pr_keeps_an_approval_issue_open(calm):
    github = FakeIssues()
    github.add(FORK, body=need_marker("approval", {"pr": 151}))
    calm["release_pr"] = {"action": "failed", "error": "e"}
    kept = status_issue.keep(calm, BACKGROUND, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["open"]


def test_duplicate_issues_of_a_key_are_closed_and_recorded_once(one_need):
    github = FakeIssues()
    older = github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}))
    newer = github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}))
    gone = [github.add(FORK, body=need_marker("supply_chain", {"unit": "gone"})) for _ in range(2)]
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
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
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
    assert kept["status_issue"]["state"] == "failed" and kept["status_issue"]["issue"] == 1
    assert [n["action"] for n in kept["needs"]["needs"]] == ["opened"]
    assert valid(kept)


def test_a_closer_github_doesnt_name_is_not_the_factory(one_need):
    github = FakeIssues()
    github.add(FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}), state="closed")
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["closed_by_maintainer"]


def test_the_factorys_login_is_matched_in_any_case(one_need):
    github = FakeIssues()
    marker = need_marker("supply_chain", {"unit": "go-proxy"})
    github.add(FORK, body=marker, state="closed", closer=ACCOUNT.title())
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
    assert [n["action"] for n in kept["needs"]["needs"]] == ["opened"]


def test_an_answer_that_doesnt_say_the_issue_is_closed_writes_nothing(one_need):
    github = FakeIssues()
    closed = github.add(
        FORK, body=need_marker("supply_chain", {"unit": "go-proxy"}), state="closed"
    )
    github.fail["GET", f"/repos/{FORK}/issues/{closed}"] = Response(
        200, {}, json.dumps({"number": closed, "state": "open"}).encode()
    )
    kept = status_issue.keep(one_need, BACKGROUND, TOKEN, send=github)
    assert kept["needs"]["state"] == "not_done" and github.writes(FORK) == []


def test_a_title_keeps_a_modules_slashes(calm):
    need = need_issue_text.Need("supply_chain", {"unit": "go-golang.org/x/net"})
    assert need_issue_text.title(need, calm, BACKGROUND).endswith(" (go-golang.org/x/net)")


def test_a_review_escalation_opens_no_need_issue(calm):
    calm["escalations"] = [REVIEW | {"concerns": {"unit": "go-proxy"}}]
    github = FakeIssues()
    kept = status_issue.keep(calm, BACKGROUND, TOKEN, send=github)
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
    ],
)
def test_each_blocking_escalation_opens_one_need_issue(one_need, category, concerns, holds):
    calm = one_need
    escalation = {"category": category, "concerns": concerns, "holds": holds}
    calm["escalations"] = [escalation | {"reason": "r", "evidence": ["e"]}]
    github = FakeIssues()
    kept = status_issue.keep(calm, BACKGROUND, TOKEN, send=github)
    key = need_issue_text.Need(category, concerns).key
    assert kept["needs"]["needs"] == [
        {"key": key, "category": category, "issue": 1, "action": "opened"}
    ]
    [(method, _, issue)] = github.writes(FORK)
    assert issue is not None
    assert method == "POST" and issue["body"].startswith(f"<!-- sdlc-need: {category} {key} -->")


def test_ci_awaiting_approval_opens_one_need_issue(calm):
    calm["release_pr"]["ci"] = {"state": "pending", "awaiting_approval": True}
    github = FakeIssues()
    kept = status_issue.keep(calm, BACKGROUND, TOKEN, send=github)
    assert [(n["category"], n["action"]) for n in kept["needs"]["needs"]] == [
        ("approval", "opened")
    ]
    assert len(github.writes(FORK)) == 1


def test_an_open_issue_for_a_review_escalation_is_closed(calm):
    calm["escalations"] = [REVIEW | {"concerns": {"unit": "go-proxy"}}]
    github = FakeIssues()
    stale = github.add(FORK, body=need_marker("review", {"unit": "go-proxy"}))
    kept = status_issue.keep(calm, BACKGROUND, TOKEN, send=github)
    key = need_issue_text.Need("review", {"unit": "go-proxy"}).key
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
    kept = status_issue.keep(calm, BACKGROUND, TOKEN, send=github)
    assert [(n["action"], n["issue"]) for n in kept["needs"]["needs"]] == [("closed", stale)]


# Stuck units (applier-first, design decision 6)

PUSHED = {"state": "pushed", "outcome": "apply_failed", "repair": False}
FOUND = PUSHED | {"state": "found"}
NOT_PUSHED = PUSHED | {"state": "not_pushed", "detail": "The fork's guard isn't met."}
TARGET = {"dependency": "Aspire.AppHost.Sdk", "current": "9.0.0", "version": "13.6.5"}


def with_unit(calm, outcome, marker=None, version="13.6.5"):
    """The record with `nuget-root` as its only unit."""
    unit = {"name": "nuget-root", "outcome": outcome, "targets": [TARGET | {"version": version}]}
    unit |= {"stopped": {"detail": "free text of a stopped detail"}, "steps": []}
    return calm | {"units": [unit | ({"marker": marker} if marker else {})]}


def kept_actions(record, github):
    needs = status_issue.keep(record, BACKGROUND, TOKEN, send=github)["needs"]
    assert needs["state"] == "done"
    return [(n["category"], n["action"], n["issue"]) for n in needs["needs"]]


@pytest.fixture
def stuck(calm):
    """The fork's issues after the run whose attempt at `nuget-root` failed."""
    github = FakeIssues()
    failed = with_unit(calm, "apply_failed", PUSHED)
    assert kept_actions(failed, github) == [("stuck", "opened", 1)]
    return github


def test_a_failed_attempt_opens_one_issue_about_the_stuck_unit(stuck):
    [(method, _, issue)] = stuck.writes(FORK)
    assert issue is not None
    assert method == "POST"
    assert issue["title"] == "An update for azure-egress-proxy is stuck (nuget-root)"
    assert re.findall(r"@[\w-]+", issue["body"]) == ["@alanta"]
    assert "free text" not in issue["title"] + issue["body"]
    status = stuck.issues[SUBJECT][1]["body"]
    assert "- Stuck: the attempt at nuget-root failed" in status
    assert f"(https://github.com/{FORK}/issues/1)" in status


def test_later_runs_that_find_the_marker_write_nothing(calm, stuck):
    writes = stuck.writes(FORK)
    attempted = with_unit(calm, "already_attempted", FOUND)
    # The next day's scan lists the same targets, in fields the key doesn't hold.
    attempted["units"][0]["targets"][0]["pseudo_version"] = False
    for _ in range(2):
        assert kept_actions(attempted, stuck) == [("stuck", "open", 1)]
    assert stuck.writes(FORK) == writes


def test_a_stuck_unit_that_joins_has_its_issue_closed(calm, stuck):
    assert kept_actions(with_unit(calm, "integrated"), stuck) == [("stuck", "closed", 1)]
    assert stuck.issues[FORK][1]["state"] == "closed"


@pytest.mark.parametrize(
    ("outcome", "marker"),
    [
        ("deferred", None),
        ("verify_unknown", None),
        ("refusals_unknown", None),
        ("apply_failed", None),
        ("check_failed", NOT_PUSHED | {"outcome": "check_failed"}),
    ],
)
def test_a_failure_that_isnt_remembered_leaves_the_stuck_issue_open(calm, stuck, outcome, marker):
    writes = stuck.writes(FORK)
    assert kept_actions(with_unit(calm, outcome, marker), stuck) == [("stuck", "open", 1)]
    assert stuck.writes(FORK) == writes


PR = {"number": 140, "url": f"https://github.com/{SUBJECT}/pull/140"}


def left_alone(calm, closed_pr):
    record = with_unit(calm, "closed_by_maintainer")
    record["units"][0]["closed_pr"] = closed_pr
    return record


@pytest.mark.parametrize(
    "closed_pr",
    [
        {"closed_by": "unknown", "targets": None},  # its PRs couldn't be listed
        {"closed_by": "unknown", "targets": [TARGET], "pr": PR},
        {"closed_by": "maintainer", "targets": None, "pr": PR},
    ],
)
def test_a_closed_pr_that_cant_be_read_between_two_stuck_runs_keeps_one_issue(
    calm, stuck, closed_pr
):
    writes = stuck.writes(FORK)
    for record in (left_alone(calm, closed_pr), with_unit(calm, "already_attempted", FOUND)):
        assert kept_actions(record, stuck) == [("stuck", "open", 1)]
    assert stuck.writes(FORK) == writes
    assert list(stuck.issues[FORK]) == [1]


def test_a_unit_the_maintainer_closed_has_its_stuck_issue_closed(calm, stuck):
    closed_pr = {"closed_by": "maintainer", "targets": [TARGET], "pr": PR}
    assert kept_actions(left_alone(calm, closed_pr), stuck) == [("stuck", "closed", 1)]


def test_a_stuck_unit_keeps_its_issue_when_its_targets_change_order(calm):
    github = FakeIssues()
    failed = with_unit(calm, "apply_failed", PUSHED)
    targets = [TARGET, TARGET | {"dependency": "Aspire.Hosting"}, TARGET | {"current": None}]
    failed["units"][0]["targets"] = targets
    assert kept_actions(failed, github) == [("stuck", "opened", 1)]
    attempted = with_unit(calm, "already_attempted", FOUND)
    attempted["units"][0]["targets"] = targets[::-1]
    assert kept_actions(attempted, github) == [("stuck", "open", 1)]


def test_new_targets_that_fail_open_a_new_issue_once_the_maintainer_closed_one(calm, stuck):
    stuck.issues[FORK][1] |= {"state": "closed", "closed_by": {"login": "alanta"}}
    same = with_unit(calm, "already_attempted", FOUND)
    assert kept_actions(same, stuck) == [("stuck", "closed_by_maintainer", 1)]
    other = with_unit(calm, "apply_failed", PUSHED, version="13.7.0")
    assert kept_actions(other, stuck) == [("stuck", "opened", 2)]


def test_other_targets_close_the_stuck_issue_of_the_earlier_ones(calm, stuck):
    other = with_unit(calm, "deferred", version="13.7.0")
    assert kept_actions(other, stuck) == [("stuck", "closed", 1)]


def test_another_commit_of_a_tag_that_fails_opens_a_new_issue(calm):
    github = FakeIssues()
    record = with_unit(calm, "apply_failed", PUSHED, version="v7")
    [target] = record["units"][0]["targets"]
    target["digest"] = "a" * 40
    assert kept_actions(record, github) == [("stuck", "opened", 1)]
    target["digest"] = "b" * 40
    assert ("stuck", "opened", 2) in kept_actions(record, github)


@pytest.mark.parametrize("marker", [None, NOT_PUSHED, NOT_PUSHED | {"state": "failed"}])
def test_a_unit_whose_marker_wasnt_pushed_isnt_stuck(calm, marker):
    github = FakeIssues()
    assert kept_actions(with_unit(calm, "apply_failed", marker), github) == []
    assert github.writes(FORK) == []


@pytest.mark.parametrize("state", ["pushed", "found"])
def test_a_held_unit_is_only_its_escalations_need(calm, state):
    marker = {"state": state, "outcome": "held", "repair": False, "category": "supply_chain"}
    held = with_unit(calm, "held", marker)
    held["escalations"] = [HELD | {"concerns": {"unit": "nuget-root"}}]
    assert [n.category for n in need_issues.needs_of(held)] == ["supply_chain"]
    assert kept_actions(held, FakeIssues()) == [("supply_chain", "opened", 1)]


def test_a_record_with_stuck_needs_is_valid(record):
    kept = status_issue.keep(record, BACKGROUND, TOKEN, send=FakeIssues())
    assert "stuck" in [n["category"] for n in kept["needs"]["needs"]]
    assert valid(kept)


# The run's page (actionable-needs, design decision 6)

ON_ACTIONS = {
    "GITHUB_ACTIONS": "true",
    "GITHUB_REPOSITORY": "alanta/azure-egress-proxy-sdlc",
    "GITHUB_RUN_ID": "51049905377",
}


def test_a_run_on_github_actions_has_its_page():
    assert need_issue_text.run_url(ON_ACTIONS) == (
        "https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51049905377"
    )


@pytest.mark.parametrize("name", ON_ACTIONS)
def test_a_run_without_one_of_githubs_variables_has_no_page(name):
    assert need_issue_text.run_url({k: v for k, v in ON_ACTIONS.items() if k != name}) is None


@pytest.mark.parametrize(
    "changed",
    [
        {"GITHUB_ACTIONS": "false"},
        {"GITHUB_REPOSITORY": "alanta"},
        {"GITHUB_REPOSITORY": "alanta/x/y"},
        {"GITHUB_REPOSITORY": "alanta/x) @someone"},
        {"GITHUB_REPOSITORY": "alanta/x\n"},
        {"GITHUB_RUN_ID": ""},
        {"GITHUB_RUN_ID": "12/../../evil"},
        {"GITHUB_RUN_ID": "12\n"},
    ],
)
def test_a_run_whose_address_isnt_a_runs_has_no_page(changed):
    assert need_issue_text.run_url(ON_ACTIONS | changed) is None


# What an issue says (actionable-needs, design, "The issues"). The texts below are the design's,
# to which the maintainer agreed. A table's delimiter row and empty cells are as `report.table`
# writes them.

FACTORY = "https://github.com/alanta/azure-egress-proxy-sdlc"
RUN = f"{FACTORY}/actions/runs/51049905377"
LOCK = "locked:src/AppHost/packages.lock.json:"
NUGET = {  # package: from, to, advisories
    "Aspire.Dashboard.Sdk.linux-x64": ("13.5.4", "13.6.5", ["GHSA-4g86-54fm-h9h8"]),
    "Aspire.Hosting": ("13.5.4", "13.6.5", ["GHSA-f7vh-h5g3-7jrh"]),
    "Aspire.Hosting.AppHost": ("13.5.4", "13.6.5", ["GHSA-f7vh-h5g3-7jrh"]),
    "MessagePack": ("2.5.302", "2.5.303", ["GHSA-qhrr-8q5h-9q3h"]),
    "YamlDotNet": ("16.3.0", "18.1.2", ["GHSA-r5w3-c3gf-w53h"]),
    "Microsoft.Bcl.Cryptography": ("10.0.2", "10.0.16", ["GHSA-jhxf-6qff-p2jg"]),
}


def go(*numbers):
    return [f"GO-2026-{n}" for n in numbers]


GO_PROXY = {
    "docker.io/library/golang": ("1.25-alpine", "1.27-alpine", []),
    "go": ("1.25", "1.27", []),
    "Go": ("1.25.14", "1.27.5", go(6599, 6600, 6603, 6610, 6611, *range(6620, 6635))),
    "github.com/klauspost/compress": ("v1.19.2", "v1.20.2", go(6865)),
    "golang.org/x/crypto": (
        "v0.55.0",
        "v0.58.1-0.20261009181718-2f1f834330b2",
        go(5932, 6354, 6355),
    ),
    "golang.org/x/net": (
        "v0.58.0",
        "v0.64.0",
        go(6603, 6610, 6611, *range(6620, 6624), 6640, 6641),
    ),
}


def a_unit(name, packages, marker, detail="free text", steps=(), files=(LOCK,)):
    """A unit's entry in the record that updates each package in each of the files."""
    targets = [
        {"dependency": f"{file}{package}", "current": current, "version": to}
        for file in files
        for package, (current, to, _) in packages.items()
    ]
    outcome = {"found": "already_attempted"}.get(marker["state"], marker["outcome"])
    unit = {"name": name, "outcome": outcome, "targets": targets, "marker": marker}
    return unit | {"stopped": {"detail": detail}, "steps": list(steps)}


def a_run(calm, unit, packages, *, attempts=None, run_url: str | None = RUN):
    """The record with only `unit`, and the background of a run that scanned its packages."""
    ids = [(t["dependency"], t["dependency"].split(":", 2)[2]) for t in unit["targets"]]
    advisories = [
        {"advisory": advisory, "dependency": dependency}
        for dependency, name in ids
        for advisory in packages[name][2]
    ]
    evidence = {"advisories": advisories} if advisories else {}
    scan = {
        "inventory": [{"id": dependency, "name": name} for dependency, name in ids],
        "selection": {"units": [{"name": unit["name"], "evidence": evidence}]},
    }
    escalations = []
    if unit["marker"]["outcome"] == "held":
        unit["outcome"] = "held"
        escalations = [HELD | {"concerns": {"unit": unit["name"]}}]
    record = calm | {"units": [unit], "escalations": escalations}
    return record, need_issue_text.Background(scan, attempts or {}, run_url)


def said(record, background):
    """The title and body of the record's one need."""
    [need] = need_issues.needs_of(record)
    title = need_issue_text.title(need, record, background)
    body = need_issue_text.body(need, record, background)
    # Outside the marker, the links' addresses and the table, as the requirement counts.
    words = "\n".join(line for line in body.split("\n")[1:] if not line.startswith("|"))
    limit = 125 if "An earlier run" in body or "on the machine it ran on" in body else 100
    counted = [w for w in re.sub(r"\]\([^)]*\)", "]", words).split() if re.search(r"\w", w)]
    assert len(counted) <= limit
    assert re.findall(r"@[\w-]+", title + body) == ["@alanta"]
    return title, body


def rows(body):
    """The cells of the table, its head included and its delimiter row left out."""
    lines = [line for line in body.split("\n") if line.startswith("|")]
    return [
        [c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]] for line in (lines[0], *lines[2:])
    ]


def why(body):
    [line] = [line for line in body.split("\n") if line.startswith("**Why:**")]
    return line.removeprefix("**Why:** ")


def nuget_root(marker=PUSHED, **unit):
    return a_unit("nuget-root", NUGET, marker, **unit)


HERE = f"[See what happened]({RUN}) or [download all files]({RUN}#artifacts)."
EARLIER = (
    "An earlier run found this and its details aren't known here; look in [the factory's runs]"
    f"({FACTORY}/actions/workflows/factory.yml) around the date of the latest commit on "
    "[the branch](https://github.com/alanta-factory/azure-egress-proxy/commits/sdlc/nuget-root)."
)
ELSEWHERE = "The run wasn't on GitHub Actions, so its report is only on the machine it ran on."


def test_the_stuck_issue_is_the_designs(calm):
    unit = nuget_root(detail=CHANGED_NOTHING)
    # Microsoft.Bcl.Cryptography is in two lock files, as in run 51049905377.
    [crypto] = [t for t in unit["targets"] if "Microsoft" in t["dependency"]]
    crypto["dependency"] = "locked:src/ControlPlane/packages.lock.json:Microsoft.Bcl.Cryptography"
    other = "locked:src/ControlPlane.Tests/packages.lock.json:Microsoft.Bcl.Cryptography"
    unit["targets"].append(crypto | {"dependency": other})
    title, body = said(*a_run(calm, unit, NUGET))
    assert title == "5 security fixes for azure-egress-proxy are stuck (nuget-root)"
    assert body == dedent("""\
        <!-- sdlc-need: stuck bda9e705797b09ec7c39e557c36b36949ef3c4a44ef3b4c609799805566779a9 -->
        @alanta, the factory couldn't deliver this update, so `main` still has these versions:

        | Package | On `main` | Update to | Security advisories |
        |---|---|---|---|
        | Aspire.Dashboard.Sdk.linux-x64 | 13.5.4 | 13.6.5 | [GHSA-4g86-54fm-h9h8](https://osv.dev/vulnerability/GHSA-4g86-54fm-h9h8) |
        | Aspire.Hosting | 13.5.4 | 13.6.5 | [GHSA-f7vh-h5g3-7jrh](https://osv.dev/vulnerability/GHSA-f7vh-h5g3-7jrh) |
        | Aspire.Hosting.AppHost | 13.5.4 | 13.6.5 | [GHSA-f7vh-h5g3-7jrh](https://osv.dev/vulnerability/GHSA-f7vh-h5g3-7jrh) |
        | MessagePack | 2.5.302 | 2.5.303 | [GHSA-qhrr-8q5h-9q3h](https://osv.dev/vulnerability/GHSA-qhrr-8q5h-9q3h) |
        | Microsoft.Bcl.Cryptography | 10.0.2 | 10.0.16 | [GHSA-jhxf-6qff-p2jg](https://osv.dev/vulnerability/GHSA-jhxf-6qff-p2jg) |
        | YamlDotNet | 16.3.0 | 18.1.2 | [GHSA-r5w3-c3gf-w53h](https://osv.dev/vulnerability/GHSA-r5w3-c3gf-w53h) |

        **Why:** the agent changed nothing. [See what happened](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51049905377) or [download all files](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51049905377#artifacts).

        **Your options**

        - **Fix it yourself** in a PR. The first run after `main` has the new versions closes this issue.
        - **Retry:** delete [the branch that marks the failure](https://github.com/alanta-factory/azure-egress-proxy/branches/all?query=sdlc%2Fnuget-root), then [start a run](https://github.com/alanta/azure-egress-proxy-sdlc/actions/workflows/factory.yml).
        - **Ignore it:** close this issue. You won't be told again that these versions are stuck.
        """)  # noqa: E501


def test_the_supply_chain_issue_is_the_designs(calm):
    marker = {"state": "pushed", "outcome": "held", "repair": False, "category": "supply_chain"}
    record, background = a_run(calm, a_unit("go-proxy", GO_PROXY, marker), GO_PROXY)
    title, body = said(record, background)
    assert title == (
        "26 security fixes for azure-egress-proxy are held over a blocked internet address "
        "(go-proxy)"
    )
    assert body == dedent("""\
        <!-- sdlc-need: supply_chain 1416805d040ebf4cacd866fdb41e6d360fb81a6779bdeb36b54892bf1166b7ae -->
        @alanta, the factory holds this update for you, so `main` still has these versions:

        | Package | On `main` | Update to | Security advisories |
        |---|---|---|---|
        | github.com/klauspost/compress | v1.19.2 | v1.20.2 | [GO-2026-6865](https://osv.dev/vulnerability/GO-2026-6865) |
        | Go | 1.25.14 | 1.27.5 | [GO-2026-6599](https://osv.dev/vulnerability/GO-2026-6599), [GO-2026-6600](https://osv.dev/vulnerability/GO-2026-6600), [GO-2026-6603](https://osv.dev/vulnerability/GO-2026-6603) and 17 more |
        | golang.org/x/crypto | v0.55.0 | v0.58.1-0.20261009181718-2f1f834330b2 | [GO-2026-5932](https://osv.dev/vulnerability/GO-2026-5932), [GO-2026-6354](https://osv.dev/vulnerability/GO-2026-6354), [GO-2026-6355](https://osv.dev/vulnerability/GO-2026-6355) |
        | golang.org/x/net | v0.58.0 | v0.64.0 | [GO-2026-6603](https://osv.dev/vulnerability/GO-2026-6603), [GO-2026-6610](https://osv.dev/vulnerability/GO-2026-6610), [GO-2026-6611](https://osv.dev/vulnerability/GO-2026-6611) and 6 more |
        | docker.io/library/golang | 1.25-alpine | 1.27-alpine |  |
        | go | 1.25 | 1.27 |  |

        **Why:** the agent or a build asked for an internet address that isn't allowed. [See which one](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51049905377) or [download all files](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51049905377#artifacts).

        **Your options**

        - **Allow it:** add it to [the allowlist](https://github.com/alanta/azure-egress-proxy-sdlc/blob/main/src/sdlc/containers/proxy/allowlist) in a PR, merge that, then retry.
        - **Retry:** delete [the branch that marks the hold](https://github.com/alanta-factory/azure-egress-proxy/branches/all?query=sdlc%2Fgo-proxy) if it exists, then [start a run](https://github.com/alanta/azure-egress-proxy-sdlc/actions/workflows/factory.yml).
        - **Fix it yourself** in a PR. The first run after `main` has the new versions closes this issue.
        - **Ignore it:** close this issue. Later blocked addresses for go-proxy are silenced too.
        """)  # noqa: E501


def test_a_hold_whose_marker_wasnt_pushed_says_the_branch_may_not_exist(calm):
    marker = {"state": "not_pushed", "outcome": "held", "repair": False, "detail": "free text"}
    _, body = said(*a_run(calm, a_unit("go-proxy", GO_PROXY, marker), GO_PROXY))
    assert (
        f"- **Retry:** delete [the branch that marks the hold](https://github.com/{FORK}/branches/"
        "all?query=sdlc%2Fgo-proxy) if it exists, then [start a run]"
    ) in body
    # This run was refused the address, so its page names it.
    assert why(body).endswith(f"[See which one]({RUN}) or [download all files]({RUN}#artifacts).")


def permissions(calm, setting, run_url: str | None = RUN):
    escalation = {"category": "permissions", "concerns": {"setting": setting}, "holds": "pushes"}
    record = calm | {"escalations": [escalation | {"reason": "r", "evidence": ["free text"]}]}
    return said(record, need_issue_text.Background(BACKGROUND.scan, {}, run_url))


def test_the_permissions_issue_is_the_designs(calm):
    title, body = permissions(calm, "SHA pinning")
    assert title == "The factory can't deliver updates for azure-egress-proxy: check SHA pinning"
    assert body == dedent("""\
        <!-- sdlc-need: permissions ae8ad21432053da4c1591cd1951c454919df53b1c42dfc17ccc4a00505637fbb -->
        @alanta, the factory delivers no updates, security fixes included, until a setting of [its fork](https://github.com/alanta-factory/azure-egress-proxy) is in order.

        **SHA pinning:** GitHub Actions must require that actions are pinned to a full-length commit SHA.

        **Why:** the setting is wrong, or the factory couldn't read it. [See which](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51049905377) or [download all files](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51049905377#artifacts).

        **Your options**

        - **Fix it:** sign in as alanta-factory and change [the setting](https://github.com/alanta-factory/azure-egress-proxy/settings/actions), or follow [the guide](https://github.com/alanta/azure-egress-proxy-sdlc/blob/main/docs/running-a-prepare.md#the-fork-guard). The next [run](https://github.com/alanta/azure-egress-proxy-sdlc/actions/workflows/factory.yml) closes this issue.
        - **Ignore it:** close this issue. The factory stays blocked, and you're never told about this setting again, not even if it breaks after a fix.
        """)  # noqa: E501


def test_the_approval_issue_is_the_designs(calm):
    pr = {"number": 158, "url": f"https://github.com/{SUBJECT}/pull/158"}
    ci = {"state": "pending", "awaiting_approval": True}
    record = calm | {"release_pr": {"action": "kept", "pr": pr, "ci": ci}}
    title, body = said(record, need_issue_text.Background(BACKGROUND.scan, {}, RUN))
    assert title == "Release PR 158 for azure-egress-proxy waits for you to approve its CI"
    assert body == dedent("""\
        <!-- sdlc-need: approval b1fbc6bb0a74ffc5e2885181b8bc465a0bc82c8edbdd6fd21b86c850346a8dbd -->
        @alanta, [release PR 158](https://github.com/alanta/azure-egress-proxy/pull/158) is ready for you, but its CI doesn't run until you approve it. The PR lists its updates.

        **Why:** the PR comes from the factory's fork, and GitHub can hold the CI of such a PR.

        **Your options**

        - **Approve it:** check [the changed files](https://github.com/alanta/azure-egress-proxy/pull/158/files), above all `.github/workflows`, then approve the workflows at the bottom of [the PR](https://github.com/alanta/azure-egress-proxy/pull/158).
        - **Turn it down:** close the PR. The factory opens no new one until its updates change.
        - **Ignore it:** close this issue. You won't be told again that this PR waits for approval.
        """)  # noqa: E501


def agent_step(failed, role="apply"):
    return {"kind": "agent", "role": role, "failed": failed}


@pytest.mark.parametrize(
    ("outcome", "unit", "reason"),
    [
        (
            "apply_failed",
            {"detail": CHANGED_NOTHING, "steps": [agent_step("refused")]},
            "the agent changed nothing.",
        ),
        (
            "apply_failed",
            {"steps": [agent_step(AGENT_ERROR)]},
            "the agent reached its limit of turns, money or time.",
        ),
        (
            "apply_failed",
            {"steps": [agent_step("refused")]},
            "the factory couldn't accept what the agent left.",
        ),
        ("apply_failed", {}, "the agent didn't make the update."),
        (
            "check_failed",
            {"steps": [agent_step("check_failed")]},
            "the update didn't pass the factory's check of what it may change.",
        ),
        (
            "verify_failed",
            {"steps": [{"kind": "applier"}]},
            "the project didn't build or pass its checks with the update.",
        ),
        # The refused repair may have changed nothing, so the issue doesn't say it left something.
        (
            "verify_failed",
            {"steps": [{"kind": "applier"}, agent_step("refused", "repair")]},
            "the project didn't build or pass its checks with the update.",
        ),
        (
            "verify_failed",
            {"steps": [{"kind": "applier"}, agent_step(AGENT_ERROR, "repair")]},
            "the agent reached its limit of turns, money or time.",
        ),
        ("ci_failed", {}, "the project's CI fails with the update and passes without it."),
    ],
)
def test_each_reason_of_this_runs_attempt(calm, outcome, unit, reason):
    failed = nuget_root(PUSHED | {"outcome": outcome}, **unit)
    assert why(said(*a_run(calm, failed, NUGET))[1]) == f"{reason} {HERE}"


@pytest.mark.parametrize("outcome", need_issue_text.REASONS)
def test_an_earlier_runs_failure_says_only_what_its_marker_remembers(calm, outcome):
    # What the last pass says of the unit isn't the earlier run's, so it isn't read.
    steps = [agent_step(AGENT_ERROR)]
    found = nuget_root(FOUND | {"outcome": outcome}, detail=CHANGED_NOTHING, steps=steps)
    _, body = said(*a_run(calm, found, NUGET))
    assert why(body) == f"{need_issue_text.REASONS[outcome]} {EARLIER}"
    assert RUN not in body


def test_a_followed_run_gives_its_first_passs_reason(calm):
    attempts = {"nuget-root": nuget_root(detail=CHANGED_NOTHING)}
    _, body = said(*a_run(calm, nuget_root(FOUND), NUGET, attempts=attempts))
    assert why(body) == f"the agent changed nothing. {HERE}"


def test_the_last_passs_own_attempt_is_used_before_a_kept_one(calm):
    attempts = {"nuget-root": nuget_root(detail=CHANGED_NOTHING)}
    own = nuget_root(PUSHED | {"outcome": "verify_failed"})
    _, body = said(*a_run(calm, own, NUGET, attempts=attempts))
    assert why(body).startswith("the project didn't build")


def test_a_run_on_a_laptop_says_where_its_report_is(calm):
    _, body = said(*a_run(calm, nuget_root(detail=CHANGED_NOTHING), NUGET, run_url=None))
    assert why(body) == f"the agent changed nothing. {ELSEWHERE}"
    _, body = permissions(calm, "SHA pinning", run_url=None)
    assert why(body) == f"the setting is wrong, or the factory couldn't read it. {ELSEWHERE}"


def test_an_earlier_runs_hold_links_the_branch_and_not_this_run(calm):
    marker = {"state": "found", "outcome": "held", "repair": False, "category": "supply_chain"}
    _, body = said(*a_run(calm, nuget_root(marker), NUGET))
    assert why(body).endswith(f"isn't allowed. {EARLIER}") and RUN not in body


def test_two_files_with_the_same_package_are_one_row_and_one_fix(calm):
    packages = {"Azure.Core": ("10.0.2", "10.0.16", ["GHSA-jhxf-6qff-p2jg"])}
    files = (LOCK, "locked:src/ControlPlane/packages.lock.json:")
    unit = a_unit("nuget-root", packages, PUSHED, files=files)
    title, body = said(*a_run(calm, unit, packages))
    assert title == "1 security fix for azure-egress-proxy is stuck (nuget-root)"
    assert [r[0] for r in rows(body)] == ["Package", "Azure.Core"]


def test_a_large_units_table_is_bounded_and_its_options_are_whole(calm):
    packages = {f"a{i:02}": ("1", "2", []) for i in range(18)}
    packages |= {f"z{i}": ("1", "2", [f"GHSA-{i}"]) for i in range(5)}
    title, body = said(*a_run(calm, a_unit("big", packages, PUSHED), packages))
    assert title.startswith("5 security fixes ")
    head, *listed, last = rows(body)
    assert len(listed) == need_issue_text.ROWS and len(head) == 4
    assert [r[0] for r in listed[:6]] == ["z0", "z1", "z2", "z3", "z4", "a00"]
    assert last == ["and 3 more", "", "", ""]
    assert body.endswith("You won't be told again that these versions are stuck.\n")


def test_a_routine_update_names_no_security_fixes(calm):
    packages = {"Azure.Core": (None, "2.0.0", [])}
    unit = a_unit("nuget-minor-patch", packages, PUSHED)
    title, body = said(*a_run(calm, unit, packages))
    assert title == "An update for azure-egress-proxy is stuck (nuget-minor-patch)"
    # A version the scan doesn't know is shown as unknown.
    assert rows(body) == [
        ["Package", "On `main`", "Update to"],
        ["Azure.Core", "unknown", "2.0.0"],
    ]


HOSTILE = {
    "@someone": "@&#8203;someone",
    "a #12 b": "a #&#8203;12 b",
    "https://evil.example.org/x": "`https://evil.example.org/x`",
    "a|b": "a\\|b",
    "a\n\n# b": "a # b",
    "GHSA-1](https://evil.example.org)": "`GHSA-1](https://evil.example.org)`",
    "x" * 500: "x" * 100,
    "_" * 500: "\\_" * 100,  # cut before it is escaped, so no escape is cut in half
}


@pytest.mark.parametrize(("value", "shown"), HOSTILE.items(), ids=lambda v: repr(v[:12]))
def test_a_hostile_value_is_plain_text(calm, value, shown):
    unit = a_unit("nuget-root", {"p": (value, value, [])}, PUSHED)
    record, background = a_run(calm, unit, {"p": (value, value, [value])})
    background.scan["inventory"][0]["name"] = value
    _, body = said(record, background)
    assert rows(body)[1:] == [[shown] * 4]
    assert "osv.dev" not in body


@pytest.mark.parametrize(
    ("setting", "must_be", "page"),
    [
        ("owner", "The fork must belong to a user account, not an organization.", "settings"),
        (
            "SHA pinning",
            "GitHub Actions must require that actions are pinned to a full-length commit SHA.",
            "settings/actions",
        ),
        (
            "workflow token",
            "The workflow token's default permissions must be read-only.",
            "settings/actions",
        ),
        (
            "PR approval by Actions",
            "GitHub Actions must not be allowed to create and approve pull requests.",
            "settings/actions",
        ),
        ("secrets", "The fork must have no Actions secrets.", "settings/secrets/actions"),
        (
            "Dependabot secrets",
            "The fork must have no Dependabot secrets.",
            "settings/secrets/dependabot",
        ),
        ("variables", "The fork must have no variables.", "settings/variables/actions"),
        ("environments", "The fork must have no environments.", "settings/environments"),
        ("Actions", "The run's report says what is wrong.", "settings"),
    ],
)
def test_each_setting_says_what_it_must_be_and_where(calm, setting, must_be, page):
    title, body = permissions(calm, setting)
    assert title.endswith(f": check {setting}")
    assert f"\n**{setting}:** {must_be}\n" in body
    assert f"change [the setting](https://github.com/{FORK}/{page})," in body


def test_the_token_scopes_are_set_on_the_accounts_own_page(calm):
    _, body = permissions(calm, "token scopes")
    assert (
        "**token scopes:** The factory's token must have the scopes `repo` and `workflow`, and "
        "no others."
    ) in body
    assert "change [the setting](https://github.com/settings/tokens)," in body


def test_a_workflows_setting_doesnt_show_its_path(calm):
    title, body = permissions(calm, "workflow .github/workflows/x.yml")
    assert title.endswith(": check a workflow on the fork")
    assert "**a workflow on the fork:** Every workflow except `ci.yml` and `release.yml`" in body
    assert f"(https://github.com/{FORK}/actions)" in body and "x.yml" not in body


@pytest.mark.parametrize("name", ["Call this number", "@someone #12"])
def test_a_setting_the_guard_doesnt_use_isnt_named(calm, name):
    title, body = permissions(calm, name)
    assert name not in title + body
    assert "The run's report says what is wrong." in body


def test_every_setting_the_guard_names_is_shown_by_its_name():
    def refused(method, url, token, payload=None):
        return Response(500, {}, b"{}")

    # Every setting that can't be read, and every one that differs.
    unread = fork_guard.check(verified(FakeGitHub()), FORK_TOKEN, send=refused)
    github = FakeGitHub()
    github.fork["owner"]["type"] = "Organization"
    github.actions["sha_pinning_required"] = False
    github.scopes = "repo, admin:org"
    github.workflow_token |= {
        "default_workflow_permissions": "write",
        "can_approve_pull_request_reviews": True,
    }
    wrong = fork_guard.check(verified(github), FORK_TOKEN, send=github)
    wrong += fork_guard.pushed(FIXTURE.parent, "0" * 40, None)
    names = {p.setting for p in unread + wrong}
    assert {"Actions", "workflows", "SHA pinning", "token scopes", "pushed workflows"} <= names
    assert names <= set(need_issue_text.SETTINGS)


# What waits for the agent's budget (actionable-needs, design decision 7)

GO_MOD = "gomod:proxy/go.mod:"
GOLANG = "docker.io/library/golang"
CRYPTO = "Microsoft.Bcl.Cryptography"
# The targets of the scans the design's example comes from, as (id, name, from, to).
WAITING = {
    "nuget-root": [
        *((f"{LOCK}{name}", name, *NUGET[name][:2]) for name in NUGET if name != CRYPTO),
        *(
            (f"locked:src/{project}/packages.lock.json:{CRYPTO}", CRYPTO, *NUGET[CRYPTO][:2])
            for project in ("ControlPlane", "ControlPlane.Tests")
        ),
    ],
    "go-proxy": [
        ("dockerfile:proxy/Dockerfile:docker.io/library/golang", GOLANG, *GO_PROXY[GOLANG][:2]),
        ("github-actions:.github/workflows/ci.yml:go", "go", "1.25", "1.27"),
        ("github-actions:.github/workflows/release.yml:go", "go", "1.25", "1.27"),
        (f"{GO_MOD}go", "go", *GO_PROXY["Go"][:2]),
        *(
            (f"{GO_MOD}{name}", name, *GO_PROXY[name][:2])
            for name in GO_PROXY
            if "/" in name and name != GOLANG
        ),
    ],
}


def waiting_run(calm, *names, fixes=True, repair=False, run_url: str | None = RUN):
    """The record of a run that spent $4.62 of $5 and left these units of `WAITING` waiting for
    the budget, or, with `repair`, the repair of an integration that holds `docker-major`; and
    its background."""
    units, inventory, selected = [], [], []
    for name in names:
        advisories = []
        for dependency, package, _, _ in WAITING[name]:
            known = "Go" if dependency == f"{GO_MOD}go" else package
            ids = (GO_PROXY | NUGET)[known][2] if fixes else []
            advisories += [{"advisory": i, "dependency": dependency} for i in ids]
        targets = [
            {"dependency": dependency, "current": current, "version": to}
            for dependency, _, current, to in WAITING[name]
        ]
        units.append(waiting(name, targets))
        inventory += [{"id": d, "name": package} for d, package, _, _ in WAITING[name]]
        selected.append({"name": name, "evidence": {"advisories": advisories}})
    record = calm | {"units": units, "spending": {"spent_usd": 4.62, "cap_usd": 5.0}}
    record["integration"] = {"groups": []}
    del record["follow"]
    if repair:
        units.append({"name": "docker-major", "outcome": "integrated", "targets": [TARGET]})
        record["integration"] = {
            "groups": [{"unit": "docker-major"}],
            "ci": {"state": "failed"},
            "repair": {"state": "deferred", "waits_for_budget": True},
        }
    scan = {"inventory": inventory, "selection": {"units": selected}}
    return record, need_issue_text.Background(scan, {}, run_url)


def waiting(name, targets=(TARGET,)):
    unit = {"name": name, "outcome": "deferred", "targets": list(targets), "steps": []}
    return unit | {"stopped": {"detail": "free text"}, "waits_for_budget": True}


def test_the_spending_issue_is_the_designs(calm):
    title, body = said(*waiting_run(calm, "nuget-root", "go-proxy"))
    assert title == "31 security fixes for azure-egress-proxy wait for the agent's budget"
    assert body == dedent("""\
        <!-- sdlc-need: spending 160de0c2586b69920a99260825d011fb9a1c0e696a80e750b24dfc7e8e2b4e91 -->
        @alanta, these updates wait for the factory's agent:

        | Update | Packages | Security fixes |
        |---|---|---|
        | go-proxy | github.com/klauspost/compress, Go, golang.org/x/crypto and 3 more | 26 |
        | nuget-root | Aspire.Dashboard.Sdk.linux-x64, Aspire.Hosting, Aspire.Hosting.AppHost and 3 more | 5 |

        **Why:** the agent spent $4.62 of the $5.00 it may spend in a run. [See what happened](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51049905377) or [download all files](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51049905377#artifacts).

        **Your options**

        - **Wait:** the next run has a full budget and tries again. Other work may use it up first.
        - **Don't wait:** [start a run](https://github.com/alanta/azure-egress-proxy-sdlc/actions/workflows/factory.yml) now.
        - **Raise the limit:** change `CAP_USD` in [reasons.py](https://github.com/alanta/azure-egress-proxy-sdlc/blob/main/src/sdlc/prepare/reasons.py) in a PR.
        - **Ignore it:** close this issue. You won't be told again about exactly these updates.
        """)  # noqa: E501


@pytest.mark.parametrize("part", ["spending", "follow"])
def test_a_cost_that_cant_be_read_gives_no_amount(calm, part):
    record, background = waiting_run(calm, "go-proxy", run_url=None)
    record[part] = {"spent_usd": None, "cap_usd": 5.0}
    title, body = said(record, background)
    assert why(body) == f"what the agent spent couldn't be read, so it was stopped. {ELSEWHERE}"
    assert "$" not in title + body and "Raise the limit" not in body
    assert "** [start a run](" in body and "\n- **Ignore it:** close this issue." in body


def test_a_followed_runs_amounts_are_the_whole_runs(calm):
    record, background = waiting_run(calm, "go-proxy")
    record["follow"] = {"spent_usd": 4.62, "cap_usd": 5.0}
    record["spending"] = {"spent_usd": 0, "cap_usd": 0.38}
    _, body = said(record, background)
    assert why(body) == f"the agent spent $4.62 of the $5.00 it may spend in a run. {HERE}"


def test_waiting_updates_without_advisories_name_no_security_fixes(calm):
    title, body = said(*waiting_run(calm, "nuget-root", "go-proxy", fixes=False))
    assert title == "2 updates for azure-egress-proxy wait for the agent's budget"
    head, go_proxy, nuget = rows(body)
    assert head == ["Update", "Packages"]
    # Without advisories, the packages are in the order of their names.
    assert go_proxy == [
        "go-proxy",
        "docker.io/library/golang, github.com/klauspost/compress, Go and 3 more",
    ]
    assert nuget[0] == "nuget-root"
    title, body = said(*waiting_run(calm, "go-proxy", fixes=False))
    assert title == "1 update for azure-egress-proxy waits for the agent's budget"
    assert "\n@alanta, this update waits for the factory's agent:\n" in body


def test_a_waiting_repair_is_the_next_release(calm):
    title, body = said(*waiting_run(calm, repair=True))
    assert title == "The next release of azure-egress-proxy waits for the agent's budget"
    assert "\n@alanta, the next release waits for the factory's agent:\n" in body
    assert rows(body) == [["Update", "Packages"], ["repair of the next release", ""]]


def test_a_waiting_repair_is_listed_with_the_updates_that_wait(calm):
    record, background = waiting_run(calm, "nuget-root", repair=True)
    title, body = said(record, background)
    assert title == "5 security fixes for azure-egress-proxy wait for the agent's budget"
    assert [[r[0], r[2]] for r in rows(body)[1:]] == [
        ["repair of the next release", ""],
        ["nuget-root", "5"],
    ]
    # Another integration to repair is another need.
    [need] = need_issues.needs_of(record)
    record["units"][-1]["targets"] = [TARGET | {"version": "13.7.0"}]
    assert need_issues.needs_of(record) != [need]


def test_an_advisory_two_waiting_updates_fix_counts_once(calm):
    record, background = waiting_run(calm, "go-proxy", "nuget-root")
    for unit in background.scan["selection"]["units"]:
        unit["evidence"] = {"advisories": [{"advisory": "GO-1", "dependency": "x"}]}
    title, _ = said(record, background)
    assert title == "1 security fix for azure-egress-proxy waits for the agent's budget"


def test_many_waiting_updates_are_bounded(calm):
    record, background = waiting_run(calm)
    record["units"] = [waiting(f"unit-{n:02}") for n in range(23)]
    title, body = said(record, background)
    assert title.startswith("23 updates ")
    _, *listed, last = rows(body)
    assert len(listed) == need_issue_text.ROWS and last == ["and 3 more", ""]


@pytest.mark.parametrize(("value", "shown"), HOSTILE.items(), ids=lambda v: repr(v[:12]))
def test_a_hostile_name_that_waits_is_plain_text(calm, value, shown):
    record, _ = waiting_run(calm)
    target = {"dependency": "d", "current": "1", "version": "2"}
    record["units"] = [waiting(value, [target])]
    scan = {"inventory": [{"id": "d", "name": value}], "selection": {"units": []}}
    title, body = said(record, need_issue_text.Background(scan, {}, RUN))
    assert rows(body)[1:] == [[shown, shown]]
    assert value not in title
    assert f"budget: {shown}" in need_issue_text.need_text(need_issues.needs_of(record)[0], SUBJECT)


def test_a_run_that_finished_everything_has_no_spending_need(calm):
    record, _ = waiting_run(calm)
    record["units"] = [{"name": "go-proxy", "outcome": "integrated", "targets": [TARGET]}]
    assert need_issues.needs_of(record) == []


def test_the_same_waiting_updates_have_one_issue_until_others_wait(calm):
    record, _ = waiting_run(calm, "nuget-root", "go-proxy")
    github = FakeIssues()
    assert kept_actions(record, github) == [("spending", "opened", 1)]
    writes = github.writes(FORK)
    # The next run, whose scan and selection may list them otherwise.
    record["units"] = [
        unit | {"targets": unit["targets"][::-1]} for unit in reversed(record["units"])
    ]
    assert kept_actions(record, github) == [("spending", "open", 1)]
    github.issues[FORK][1] |= {"state": "closed", "closed_by": {"login": "alanta"}}
    assert kept_actions(record, github) == [("spending", "closed_by_maintainer", 1)]
    assert github.writes(FORK) == writes
    record["units"] = [waiting("docker-major")]
    assert kept_actions(record, github) == [("spending", "opened", 2)]


def test_what_is_left_of_the_waiting_updates_is_a_new_need(calm):
    record, _ = waiting_run(calm, "nuget-root", "go-proxy")
    github = FakeIssues()
    kept_actions(record, github)
    record["units"][0] |= {"outcome": "integrated"}
    del record["units"][0]["waits_for_budget"]
    assert kept_actions(record, github) == [("spending", "opened", 2), ("spending", "closed", 1)]


DEFERRED = {"name": "go-proxy", "outcome": "deferred", "targets": [TARGET]}
JOINED = {"name": "go-proxy", "outcome": "integrated", "targets": [TARGET]}
CLOSED = JOINED | {"outcome": "closed_by_maintainer"}
GROUPS = {"groups": [{"unit": "go-proxy"}]}
NEW = {"name": "Build", "conclusion": "failure", "base": "new", "readable": True}
CI_FAILED = {"ci": {"state": "failed", "failed_checks": [NEW]}}
CI_FAILS_ON_MAIN = {"ci": {"state": "failed", "failed_checks": [NEW | {"base": "pre_existing"}]}}


@pytest.mark.parametrize(
    ("unit", "integration", "action"),
    [
        # Put off by a limit on agent units, such as --max-agent-units 0.
        (DEFERRED, {"groups": []}, "open"),
        (DEFERRED, GROUPS | {"ci": {"state": "passed"}}, "open"),
        (JOINED, GROUPS | {"ci": {"state": "failed"}, "repair": {"state": "deferred"}}, "open"),
        # Left out without a result for another reason.
        (JOINED | {"outcome": "verify_unknown"}, {"groups": []}, "open"),
        (JOINED | {"outcome": "refusals_unknown"}, {"groups": []}, "open"),
        (CLOSED | {"closed_pr": {"closed_by": "unknown", "targets": []}}, {"groups": []}, "open"),
        (
            CLOSED | {"closed_pr": {"closed_by": "maintainer", "targets": None}},
            {"groups": []},
            "open",
        ),
        # Whether the integration needs a repair isn't known.
        (JOINED, GROUPS, "open"),
        (JOINED, GROUPS | {"ci": {"state": "pending"}}, "open"),
        (JOINED, GROUPS | {"ci": {"state": "unknown"}}, "open"),
        (JOINED, GROUPS | CI_FAILED | {"search": {"state": "unknown"}}, "open"),
        (JOINED, GROUPS | CI_FAILED, "open"),  # the branch that search was on was replaced
        # They got their turn, or no repair is due.
        (JOINED, GROUPS | CI_FAILED | {"search": {"state": "testing"}}, "closed"),
        (JOINED, GROUPS | CI_FAILS_ON_MAIN, "closed"),
        (JOINED, GROUPS | {"ci": {"state": "passed"}}, "closed"),
        (JOINED, GROUPS | {"ci": {"state": "failed"}, "repair": {"state": "failed"}}, "closed"),
        (JOINED | {"outcome": "no_applier_yet"}, {"groups": []}, "closed"),
        (
            CLOSED | {"closed_pr": {"closed_by": "maintainer", "targets": []}},
            {"groups": []},
            "closed",
        ),
    ],
)
def test_a_spending_issue_is_closed_only_when_nothing_may_wait(calm, unit, integration, action):
    record, _ = waiting_run(calm, "nuget-root")
    github = FakeIssues()
    kept_actions(record, github)
    later = record | {"units": [unit], "integration": integration}
    assert kept_actions(later, github) == [("spending", action, 1)]


def test_the_same_updates_that_wait_after_the_factory_closed_their_issue_get_a_new_one(calm):
    record, _ = waiting_run(calm, "nuget-root")
    github = FakeIssues()
    kept_actions(record, github)
    assert kept_actions(record | {"units": []}, github) == [("spending", "closed", 1)]
    assert kept_actions(record, github) == [("spending", "opened", 2)]


def test_a_kept_spending_need_is_valid(calm):
    record, background = waiting_run(calm, "nuget-root")
    assert valid(status_issue.keep(record, background, TOKEN, send=FakeIssues()))
