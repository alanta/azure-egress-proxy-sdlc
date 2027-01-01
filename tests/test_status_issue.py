"""The status issue on the subject (factory-visibility, design decision 7), on a fake of
GitHub's issues API."""

import json
import urllib.parse
from pathlib import Path

import pytest

from sdlc import need_issue_text, need_issues, prepare_report, status_issue
from sdlc.dependabot import API, Response
from sdlc.prepare_record import validate_prepare_record

FIXTURE = Path(__file__).parent / "fixtures" / "records" / "prepare.valid.json"
SUBJECT = "alanta/azure-egress-proxy"
FORK = "alanta-factory/azure-egress-proxy"
ACCOUNT = "alanta-factory"
TOKEN = "machine-token-value"  # noqa: S105 - a fake
# A run outside GitHub Actions that attempted no unit, for a scan that knows no advisory.
BACKGROUND = need_issue_text.Background(
    scan={"inventory": [], "selection": {"units": []}}, attempts={}, run_url=None
)


@pytest.fixture
def record():
    return a_record()


def a_record():
    """The valid fixture, with the machine token's account confirmed and no issue kept yet."""
    found = json.loads(FIXTURE.read_text())
    for part in ("status_issue", "needs"):
        del found[part]
    found["fork"]["commit_identity"] = {
        "name": ACCOUNT,
        "email": f"4242+{ACCOUNT}@users.noreply.github.com",
    }
    return found | status_issue.NOT_YET


def without_needs(record):
    """The record without escalations and without the units that are stuck or held."""
    units = [u for u in record["units"] if "marker" not in u]
    return record | {"escalations": [], "units": units}


@pytest.fixture
def calm(record):
    """A record without needs: only the status issue is written."""
    return without_needs(record)


class FakeIssues:
    """GitHub's issues of the repositories, as the API lists, opens and edits them."""

    def __init__(self, page_size=100):
        self.issues: dict[str, dict[int, dict]] = {}
        self.calls: list[tuple[str, str, dict | None]] = []
        self.page_size = page_size
        self.fail: dict[tuple[str, str], Response] = {}  # (method, path) -> answer

    def add(
        self, repository, *, body, state="open", login=ACCOUNT, pr=False, number=None, closer=None
    ):
        issues = self.issues.setdefault(repository, {})
        number = number or max(issues, default=0) + 1
        issues[number] = {
            "number": number,
            "state": state,
            "body": body,
            "user": {"login": login},
            **({"pull_request": {"url": "x"}} if pr else {}),
            "closed_by": {"login": closer} if closer else None,
        }
        return number

    def __call__(self, method, url, token, payload=None):
        assert token == TOKEN
        self.calls.append((method, url, payload))
        parsed = urllib.parse.urlparse(url)
        path = parsed.path
        if (method, path) in self.fail:
            return self.fail[method, path]
        owner, name, *rest = path.removeprefix("/repos/").split("/")
        issues = self.issues.setdefault(f"{owner}/{name}", {})
        if method == "GET" and len(rest) > 1:
            return Response(200, {}, json.dumps(issues[int(rest[1])]).encode())
        if method == "GET":
            query = dict(urllib.parse.parse_qsl(parsed.query))
            assert query["creator"] == ACCOUNT and query["state"] == "all"
            page = int(query.get("page", 1))
            listed = sorted(issues.values(), key=lambda i: -i["number"])
            chunk = listed[(page - 1) * self.page_size : page * self.page_size]
            headers = {}
            if page * self.page_size < len(listed):
                query["page"] = str(page + 1)
                headers["link"] = f'<{API}{path}?{urllib.parse.urlencode(query)}>; rel="next"'
            return Response(200, headers, json.dumps(chunk).encode())
        assert payload is not None, "a write carries its payload"
        if method == "POST":
            number = self.add(f"{owner}/{name}", body=payload["body"])
            issues[number]["title"] = payload["title"]
            return Response(201, {}, json.dumps(issues[number]).encode())
        if payload.get("state") == "closed":
            payload = payload | {"closed_by": {"login": ACCOUNT}}
        issues[int(rest[1])].update(payload)
        return Response(200, {}, json.dumps(issues[int(rest[1])]).encode())

    def writes(self, repository=SUBJECT):
        return [c for c in self.calls if c[0] != "GET" and f"/repos/{repository}/" in c[1]]


def keep(record, github):
    kept = status_issue.keep(record, BACKGROUND, TOKEN, tokens=(TOKEN,), send=github)
    return kept["status_issue"]


def test_none_found_opens_it(calm):
    github = FakeIssues()
    github.add(SUBJECT, body="an issue of the account without the marker")
    assert keep(calm, github) == {"state": "opened", "issue": 2}
    [(method, url, payload)] = github.writes()
    assert (method, url) == ("POST", f"{API}/repos/{SUBJECT}/issues")
    assert payload == {"title": "Factory status", "body": status_issue.render(calm)}


def test_an_open_one_is_updated(calm):
    github = FakeIssues()
    number = github.add(SUBJECT, body=status_issue.MARKER + "\nan earlier run's body")
    assert keep(calm, github) == {"state": "updated", "issue": number}
    [(method, url, payload)] = github.writes()
    assert (method, url) == ("PATCH", f"{API}/repos/{SUBJECT}/issues/{number}")
    assert payload == {"body": status_issue.render(calm)}


def test_the_same_body_with_crlf_line_ends_is_unchanged(calm):
    github = FakeIssues()
    number = github.add(SUBJECT, body=status_issue.render(calm).replace("\n", "\r\n"))
    assert keep(calm, github) == {"state": "unchanged", "issue": number}
    assert github.writes() == []


def test_the_highest_closed_one_is_left_closed(calm):
    github = FakeIssues()
    github.add(SUBJECT, body=status_issue.MARKER + "\nan older one, open")
    number = github.add(SUBJECT, body=status_issue.MARKER + "\nclosed", state="closed")
    assert keep(calm, github) == {"state": "left_closed", "issue": number}
    assert github.writes() == []
    [said, _] = status_issue.said(calm | status_issue.keep(calm, BACKGROUND, TOKEN, send=github))
    assert "reopen it to resume the updates" in said


def test_another_authors_issue_a_pr_and_a_marker_not_at_the_start_are_ignored(calm):
    github = FakeIssues()
    copied = github.add(SUBJECT, body=status_issue.MARKER + "\ncopied", login="someone")
    pr = github.add(SUBJECT, body=status_issue.MARKER + "\na PR", pr=True)
    quoted = github.add(SUBJECT, body="> " + status_issue.MARKER)
    assert keep(calm, github) == {"state": "opened", "issue": 4}
    assert [c[0] for c in github.writes()] == ["POST"]
    assert {copied, pr, quoted} == {1, 2, 3}


def test_every_page_is_read(calm):
    github = FakeIssues(page_size=2)
    number = github.add(SUBJECT, body=status_issue.MARKER + "\nthe oldest")
    for _ in range(4):
        github.add(SUBJECT, body="another issue of the account")
    assert keep(calm, github) == {"state": "updated", "issue": number}


def test_a_page_that_cant_be_read_writes_nothing(calm):
    github = FakeIssues(page_size=1)
    github.add(SUBJECT, body=status_issue.MARKER + "\nthe oldest")
    github.add(SUBJECT, body="another issue of the account")
    real = github.__call__

    def second_page_fails(method, url, token, payload=None):
        if "page=2" in url:
            return Response(502, {}, json.dumps({"message": f"bad gateway {TOKEN}"}).encode())
        return real(method, url, token, payload)

    result = keep(calm, second_page_fails)
    assert result["state"] == "not_done"
    assert "GitHub answered 502" in result["reason"] and TOKEN not in result["reason"]
    assert github.writes() == []


def test_a_refused_edit_fails_with_githubs_answer_redacted(calm):
    github = FakeIssues()
    number = github.add(SUBJECT, body=status_issue.MARKER + "\nold")
    github.fail["PATCH", f"/repos/{SUBJECT}/issues/{number}"] = Response(
        403, {}, json.dumps({"message": f"Must have admin rights {TOKEN}"}).encode()
    )
    result = keep(calm, github)
    assert result["state"] == "failed"
    assert "403" in result["reason"] and "Must have admin rights" in result["reason"]
    assert TOKEN not in result["reason"]


def test_an_unexpected_error_fails_without_raising(calm):
    def broken(method, url, token, payload=None):
        raise RuntimeError(f"nothing expected this {TOKEN}")

    result = keep(calm, broken)
    assert result["state"] == "failed" and TOKEN not in result["reason"]


def test_the_result_is_a_valid_part_of_the_record(record):
    github = FakeIssues()
    for _ in range(2):
        kept = status_issue.keep(record, BACKGROUND, TOKEN, send=github)
        assert validate_prepare_record(record | kept) == []


# Rendering


def test_the_body_shows_the_run_the_release_pr_the_needs_and_the_units(record):
    body = status_issue.render(record)
    assert body.startswith(status_issue.MARKER + "\n")
    assert "Close it to stop the updates; reopen it to resume." in body
    # The time in UTC, and the scanned commit.
    assert "**Last run:** 2026-12-14 08:30 UTC, scan of e93d706." in body
    assert f"[#151](https://github.com/{SUBJECT}/pull/151) open, kept as it is." in body
    # The fixture's release PR holds an older tip, so it doesn't list these units.
    line = "- Review: 2 updates to review before release; no release PR holds them yet\n"
    # Reviews hold nothing, so their line comes after the needs that do.
    assert f"{line}\n## Units\n" in body
    assert (
        "- Supply chain: the sandbox's proxy refused a host the work on "
        "security-docker-alpine asked for"
    ) in body
    assert "| npm-minor-patch | left out: it breaks CI |" in body
    for unit in record["units"]:
        assert f"| {unit['name']} |" in body


def test_reviews_are_one_line_that_links_the_release_pr_with_this_integration(record):
    tip = record["integration"]["tip"]
    pr = record["release_pr"]["pr"]
    link = f"[#151](https://github.com/{SUBJECT}/pull/151)"
    line = f'- Review: 2 updates to review before release, listed under "Needs review" in {link}\n'
    for release in (
        {"action": "opened", "pr": pr},
        {"action": "updated", "pr": pr},
        {"action": "kept", "pr": pr, "ci": {"state": "passed", "head": tip}},
    ):
        body = status_issue.render(record | {"release_pr": release})
        assert line in body and body.count("- Review:") == 1
        # The other needs keep their own lines.
        assert "- Supply chain: " in body
    # A PR kept with an older tip lists other units, and a failed one may not exist.
    older = {"action": "kept", "pr": pr, "ci": {"state": "passed", "head": "4" * 40}}
    for release in (older, {"action": "failed", "reason": "GitHub refused it."}):
        body = status_issue.render(record | {"release_pr": release})
        assert "2 updates to review before release; no release PR holds them yet\n" in body


def test_one_update_to_review_is_counted_as_one(record):
    record["escalations"] = [e for e in record["escalations"] if e["category"] == "review"][:1]
    assert "- Review: 1 update to review before release" in status_issue.render(record)


def test_an_already_attempted_unit_is_listed_with_its_issue(record):
    attempted = [u for u in record["units"] if u["outcome"] == "already_attempted"]
    record |= {"escalations": [], "units": attempted}
    github = FakeIssues()
    status_issue.keep(record, BACKGROUND, TOKEN, send=github)
    body = github.issues[SUBJECT][1]["body"]
    assert (
        "- Stuck: the attempt at pypi-minor-patch failed, and isn't repeated until `main` or the "
        f"unit's targets change, [{FORK}&#8203;#1](https://github.com/{FORK}/issues/1)\n"
    ) in body
    assert "Nothing." not in body


def test_the_body_says_what_the_integration_waits_for_without_a_release_pr(record):
    record["release_pr"] = {"action": "none", "reason": "The integration isn't releasable."}
    record["integration"]["releasable"]["stages"] = [
        {"stage": "unit", "state": "passed"},
        {"stage": "push", "state": "passed"},
        {"stage": "ci", "state": "passed"},
        {"stage": "dry_run", "state": "pending"},
    ]
    body = status_issue.render(record)
    assert "None yet; the integration waits for the release dry run." in body


def test_the_body_shows_the_release_prs_ci_and_a_wait_for_approval(record):
    ci = {"state": "pending", "head": "4" * 40, "check_runs": [], "failed_checks": []}
    record["release_pr"]["ci"] = ci
    assert "open, kept as it is; its CI is still running." in status_issue.render(record)
    ci["awaiting_approval"] = True
    assert "its CI awaits the maintainer's approval." in status_issue.render(record)


def test_a_guard_setting_is_named_under_permissions(record):
    record["escalations"] = [
        {
            "category": "permissions",
            "concerns": {"setting": "workflow token"},
            "reason": "A setting isn't met.",
            "evidence": ["it is write"],
            "holds": "pushes",
        }
    ]
    body = status_issue.render(record)
    assert "- Permissions: a setting of the fork's guard isn't met: workflow token" in body


def test_a_name_mentions_and_references_nothing_and_doesnt_close_the_marker(record):
    record["units"][0]["name"] = "x @azure #12 --> y"
    record["escalations"][0]["concerns"] = {"unit": "x @azure #12 --> y"}
    body = status_issue.render(record)
    assert "@azure" not in body and "#12" not in body and "-->" not in body.split("\n", 1)[1]
    assert "@&#8203;azure" in body and "#&#8203;12" in body and "--&gt;" in body


def test_free_text_costs_hosts_and_paths_never_appear(record):
    for unit in record["units"]:
        if "stopped" in unit:
            unit["stopped"]["detail"] = "free text of a stopped detail"
    for escalation in record["escalations"]:
        escalation["reason"] = "free text of a reason"
        escalation["evidence"] = ["free text of evidence from dl.example.org"]
    record["release_pr"]["reason"] = "free text of the release PR's reason"
    record["spending"]["spent_usd"] = 4.321
    body = status_issue.render(record)
    assert "free text" not in body
    assert "dl.example.org" not in body and "$" not in body
    assert ".github/workflows" not in body and "record.json" not in body
    assert "logs/" not in body and record["prepared_at"] not in body
    assert record["fork"]["commit_identity"]["email"] not in body
    for tool in record["tools"]:
        assert tool["version"] not in body
    assert "4.321" not in body


def test_what_waits_for_the_budget_is_one_line_linked_to_its_one_issue(calm):
    deferred = next(u for u in calm["units"] if u["outcome"] == "deferred")
    waiting = deferred | {"waits_for_budget": True}
    calm["units"] = [waiting | {"name": n} for n in ("nuget-root", "go-proxy")]
    calm["spending"]["spent_usd"] = calm["follow"]["spent_usd"] = 4.62
    [need] = need_issues.needs_of(calm)
    body = status_issue.render(calm, {need.key: 7})
    line = "- Spending: waiting for the agent's budget: go-proxy, nuget-root"
    link = f"[{FORK}&#8203;#7](https://github.com/{FORK}/issues/7)"
    assert f"\n## Needs the maintainer\n\n{line}, {link}\n\n## Units\n" in body
    assert "$" not in body and "4.62" not in body
    # The run's report lists it too.
    assert f"\n## Needs the maintainer\n\n{line}\n" in prepare_report.render(calm)


def test_a_line_names_five_that_wait_for_the_budget_and_counts_the_rest(calm):
    waiting = {"outcome": "deferred", "targets": [], "waits_for_budget": True}
    calm["units"] = [waiting | {"name": f"unit-{n}"} for n in range(6)]
    calm["integration"]["repair"] = {"state": "deferred", "waits_for_budget": True}
    line = "budget: repair of the next release, unit-0, unit-1, unit-2, unit-3 and 2 more\n"
    assert line in status_issue.render(calm)


def test_many_units_keep_every_need_and_say_how_many_were_cut(record):
    unit = record["units"][1]
    record["units"] = [unit | {"name": f"unit-{n:04}-{'x' * 80}"} for n in range(2000)]
    body = status_issue.render(record)
    assert len(body) <= status_issue.BODY_LIMIT
    assert "work on security-docker-alpine asked for" in body
    assert "- Review: 2 updates to review" in body
    shown = body.count("| unit-")
    assert 0 < shown < 2000
    assert f"{2000 - shown} more units left out to stay under GitHub's size limit" in body


def test_the_same_record_renders_the_same_body(record):
    assert status_issue.render(record) == status_issue.render(json.loads(json.dumps(record)))


def test_nothing_is_written_unless_the_machine_tokens_account_was_confirmed(record):
    github = FakeIssues()
    del record["fork"]["commit_identity"]
    result = keep(record, github)
    assert result["state"] == "not_done" and "wasn't confirmed" in result["reason"]
    record["fork"]["commit_identity"] = {"name": "someone-else", "email": "x@example.org"}
    assert keep(record, github)["state"] == "not_done"
    assert github.calls == []


@pytest.mark.parametrize(
    "item",
    [
        "not an object",
        {"number": "1", "state": "open", "body": "", "user": {"login": ACCOUNT}},
        {"number": 1, "state": "locked", "body": "", "user": {"login": ACCOUNT}},
    ],
)
def test_a_listing_that_isnt_issues_writes_nothing(record, item):
    def listing(method, url, token, payload=None):
        assert method == "GET"
        return Response(200, {}, json.dumps([item]).encode())

    assert keep(record, listing)["state"] == "not_done"


def test_an_opened_issue_without_a_number_fails(record):
    def answer(method, url, token, payload=None):
        if method == "GET":
            return Response(200, {}, b"[]")
        return Response(201, {}, b"{}")

    result = keep(record, answer)
    assert result == {
        "state": "failed",
        "reason": "GitHub's answer to opening an issue has no number.",
    }


def test_a_long_answer_is_cut_to_the_records_length(record):
    github = FakeIssues()
    github.fail["POST", f"/repos/{SUBJECT}/issues"] = Response(
        422, {}, json.dumps({"message": "x", "errors": ["y" * 190] * 10}).encode()
    )
    result = keep(record, github)
    assert result["state"] == "failed" and len(result["reason"]) == 1000


def test_needs_over_the_limit_fail_before_the_subject_is_called(calm):
    github = FakeIssues()
    escalation = {"category": "supply_chain", "reason": "r", "evidence": [], "holds": "unit"}
    calm["escalations"] = [
        escalation | {"concerns": {"unit": f"unit-{n:04}-{'x' * 80}"}} for n in range(1000)
    ]
    result = keep(calm, github)
    assert result["state"] == "failed" and "over GitHub's size limit" in result["reason"]
    assert not any(f"/repos/{SUBJECT}/" in url for _, url, _ in github.calls)


def test_said_names_each_result():
    def said(status, needs):
        return status_issue.said({"subject": {"repository": SUBJECT}} | status | needs)

    link = f"https://github.com/{SUBJECT}/issues/7"
    done = {"needs": {"state": "done", "needs": []}}
    for state in ("opened", "updated", "unchanged"):
        lines = said({"status_issue": {"state": state, "issue": 7}}, done)
        assert lines == [f"status issue: {state}: {link}", "need issues: none"]
    assert said(status_issue.SKIPPED, {}) == [
        "status issue: skipped (--no-status-issue)",
        "need issues: skipped (--no-status-issue)",
    ]
    needs = [{"action": a} for a in ("opened", "open", "open", "closed_by_maintainer", "closed")]
    lines = said(
        {"status_issue": {"state": "failed", "reason": "why"}},
        {"needs": {"state": "done", "needs": needs}},
    )
    assert lines == [
        "status issue: failed: why",
        "need issues: 1 opened, 2 open, 1 closed by maintainer, 1 closed",
    ]


def test_every_enumerated_value_has_its_text():
    schema = json.loads(
        (Path(__file__).parents[1] / "src/sdlc/schemas/prepare-record.json").read_text()
    )
    defs = schema["$defs"]
    assert set(status_issue.OUTCOMES) == set(defs["unit"]["properties"]["outcome"]["enum"])
    actions = set(defs["release_pr"]["properties"]["action"]["enum"])
    assert set(status_issue.RELEASE_ACTIONS) == actions - {"none", "failed"}
    assert set(status_issue.CI_STATES) == set(defs["ci"]["properties"]["state"]["enum"])
    stage = defs["stage"]["properties"]
    assert set(status_issue.STAGES) == set(stage["stage"]["enum"])
    assert set(status_issue.STAGE_STATES) == set(stage["state"]["enum"]) - {"passed", "not_needed"}
    categories = set(defs["escalation"]["properties"]["category"]["enum"])
    assert set(need_issue_text.CATEGORIES) == categories | {"approval", "spending", "stuck"}
    need = defs["need"]["properties"]
    assert set(need_issue_text.CATEGORIES) == set(need["category"]["enum"])
    assert set(need_issues.ACTIONS) == set(need["action"]["enum"])


@pytest.mark.parametrize(
    ("action", "ci_state", "shown"),
    [
        ("kept", "passed", "open, kept as it is; its CI passed."),
        ("opened", "failed", "opened this run; its CI failed."),
        ("updated", "unknown", "updated this run; its CI couldn't be read."),
        ("closed", None, "closed this run: no unit it holds is still selected."),
    ],
)
def test_the_release_prs_line(record, action, ci_state, shown):
    record["release_pr"] = {"action": action, "pr": {"number": 151, "url": "x"}}
    if ci_state is not None:
        record["release_pr"]["ci"] = {"state": ci_state, "awaiting_approval": True}
    assert f"[#151](https://github.com/{SUBJECT}/pull/151) {shown}" in status_issue.render(record)


def test_a_failed_release_pr_says_so_without_its_error(record):
    record["release_pr"] = {"action": "failed", "error": "free text of an error"}
    body = status_issue.render(record)
    assert "This run couldn't open or update the release PR" in body
    assert "free text" not in body


@pytest.mark.parametrize(
    ("states", "shown"),
    [
        (
            ["passed", "passed", "not_started"],
            "the integration waits for the fork's CI, which hasn't started",
        ),
        (["passed", "failed"], "the push to the fork failed"),
        (["passed", "passed", "passed", "unknown"], "the release dry run couldn't be read"),
        (["not_needed"], "there is nothing to release"),
        (
            ["passed"] * 5,
            "the integration is releasable, and the release PR comes with the next run",
        ),
    ],
)
def test_what_the_integration_waits_for(record, states, shown):
    record["release_pr"] = {"action": "none", "reason": "free text"}
    names = ["unit", "push", "ci", "dry_run", "release_ci"]
    record["integration"]["releasable"]["stages"] = [
        {"stage": n, "state": s} for n, s in zip(names, states, strict=False)
    ]
    assert f"None yet; {shown}." in status_issue.render(record)


@pytest.mark.parametrize(
    ("setting", "shown"),
    [
        ("workflow .github/workflows/deploy.yml", "a workflow on the fork"),
        ("x @azure #12 --> y", "a setting the run's report names"),
        ("Call this number", "a setting the run's report names"),
        ("PR approval by Actions", "PR approval by Actions"),
    ],
)
def test_a_guard_setting_is_named_only_when_the_guard_uses_it(record, setting, shown):
    record["escalations"] = [
        {
            "category": "permissions",
            "concerns": {"setting": setting},
            "reason": "r",
            "evidence": ["e"],
            "holds": "pushes",
        }
    ]
    body = status_issue.render(record)
    assert f"- Permissions: a setting of the fork's guard isn't met: {shown}\n" in body
    assert ".github" not in body and "@azure" not in body and "#12" not in body
