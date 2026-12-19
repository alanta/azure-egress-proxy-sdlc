"""The status issue on the subject (factory-visibility, design decision 7), on a fake of
GitHub's issues API."""

import json
import urllib.parse
from pathlib import Path

import pytest

from sdlc import status_issue
from sdlc.dependabot import API, Response
from sdlc.prepare_record import validate_prepare_record

FIXTURE = Path(__file__).parent / "fixtures" / "records" / "prepare.v3.valid.json"
SUBJECT = "alanta/azure-egress-proxy"
ACCOUNT = "alanta-factory"
TOKEN = "machine-token-value"  # noqa: S105 - a fake


@pytest.fixture
def record():
    found = json.loads(FIXTURE.read_text())
    for part in ("status_issue", "needs"):
        del found[part]
    found["fork"]["commit_identity"] = {
        "name": ACCOUNT,
        "email": f"4242+{ACCOUNT}@users.noreply.github.com",
    }
    return found | status_issue.NOT_YET


class FakeIssues:
    """GitHub's issues of the repositories, as the API lists, opens and edits them."""

    def __init__(self, page_size=100):
        self.issues: dict[str, dict[int, dict]] = {}
        self.calls: list[tuple[str, str, dict | None]] = []
        self.page_size = page_size
        self.fail: dict[tuple[str, str], Response] = {}  # (method, path) -> answer

    def add(self, repository, *, body, state="open", login=ACCOUNT, pr=False, number=None):
        issues = self.issues.setdefault(repository, {})
        number = number or max(issues, default=0) + 1
        issues[number] = {
            "number": number,
            "state": state,
            "body": body,
            "user": {"login": login},
            **({"pull_request": {"url": "x"}} if pr else {}),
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
        if method == "POST":
            number = self.add(f"{owner}/{name}", body=payload["body"])
            issues[number]["title"] = payload["title"]
            return Response(201, {}, json.dumps(issues[number]).encode())
        issues[int(rest[1])].update(payload)
        return Response(200, {}, json.dumps(issues[int(rest[1])]).encode())

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]


def keep(record, github):
    return status_issue.keep(record, TOKEN, tokens=(TOKEN,), send=github)["status_issue"]


def test_none_found_opens_it(record):
    github = FakeIssues()
    github.add(SUBJECT, body="an issue of the account without the marker")
    assert keep(record, github) == {"state": "opened", "issue": 2}
    [(method, url, payload)] = github.writes()
    assert (method, url) == ("POST", f"{API}/repos/{SUBJECT}/issues")
    assert payload == {"title": "Factory status", "body": status_issue.render(record)}


def test_an_open_one_is_updated(record):
    github = FakeIssues()
    number = github.add(SUBJECT, body=status_issue.MARKER + "\nan earlier run's body")
    assert keep(record, github) == {"state": "updated", "issue": number}
    [(method, url, payload)] = github.writes()
    assert (method, url) == ("PATCH", f"{API}/repos/{SUBJECT}/issues/{number}")
    assert payload == {"body": status_issue.render(record)}


def test_the_same_body_with_crlf_line_ends_is_unchanged(record):
    github = FakeIssues()
    number = github.add(SUBJECT, body=status_issue.render(record).replace("\n", "\r\n"))
    assert keep(record, github) == {"state": "unchanged", "issue": number}
    assert github.writes() == []


def test_the_highest_closed_one_is_left_closed(record):
    github = FakeIssues()
    github.add(SUBJECT, body=status_issue.MARKER + "\nan older one, open")
    number = github.add(SUBJECT, body=status_issue.MARKER + "\nclosed", state="closed")
    assert keep(record, github) == {"state": "left_closed", "issue": number}
    assert github.writes() == []
    said = status_issue.said({"state": "left_closed", "issue": number}, SUBJECT)
    assert "reopen it to resume the updates" in said


def test_another_authors_issue_a_pr_and_a_marker_not_at_the_start_are_ignored(record):
    github = FakeIssues()
    copied = github.add(SUBJECT, body=status_issue.MARKER + "\ncopied", login="someone")
    pr = github.add(SUBJECT, body=status_issue.MARKER + "\na PR", pr=True)
    quoted = github.add(SUBJECT, body="> " + status_issue.MARKER)
    assert keep(record, github) == {"state": "opened", "issue": 4}
    assert [c[0] for c in github.writes()] == ["POST"]
    assert {copied, pr, quoted} == {1, 2, 3}


def test_every_page_is_read(record):
    github = FakeIssues(page_size=2)
    number = github.add(SUBJECT, body=status_issue.MARKER + "\nthe oldest")
    for _ in range(4):
        github.add(SUBJECT, body="another issue of the account")
    assert keep(record, github) == {"state": "updated", "issue": number}


def test_a_page_that_cant_be_read_writes_nothing(record):
    github = FakeIssues(page_size=1)
    github.add(SUBJECT, body=status_issue.MARKER + "\nthe oldest")
    github.add(SUBJECT, body="another issue of the account")
    real = github.__call__

    def second_page_fails(method, url, token, payload=None):
        if "page=2" in url:
            return Response(502, {}, json.dumps({"message": f"bad gateway {TOKEN}"}).encode())
        return real(method, url, token, payload)

    result = keep(record, second_page_fails)
    assert result["state"] == "not_done"
    assert "GitHub answered 502" in result["reason"] and TOKEN not in result["reason"]
    assert github.writes() == []


def test_a_refused_edit_fails_with_githubs_answer_redacted(record):
    github = FakeIssues()
    number = github.add(SUBJECT, body=status_issue.MARKER + "\nold")
    github.fail["PATCH", f"/repos/{SUBJECT}/issues/{number}"] = Response(
        403, {}, json.dumps({"message": f"Must have admin rights {TOKEN}"}).encode()
    )
    result = keep(record, github)
    assert result["state"] == "failed"
    assert "403" in result["reason"] and "Must have admin rights" in result["reason"]
    assert TOKEN not in result["reason"]
    assert validate_prepare_record(record | {"status_issue": result}, "3") == []


def test_an_unexpected_error_fails_without_raising(record):
    def broken(method, url, token, payload=None):
        raise RuntimeError(f"nothing expected this {TOKEN}")

    result = keep(record, broken)
    assert result["state"] == "failed" and TOKEN not in result["reason"]


def test_the_result_is_a_valid_part_of_the_record(record):
    github = FakeIssues()
    for result in (keep(record, github), keep(record, github)):
        assert validate_prepare_record(record | {"status_issue": result}, "3") == []


# Rendering


def test_the_body_shows_the_run_the_release_pr_the_needs_and_the_units(record):
    body = status_issue.render(record)
    assert body.startswith(status_issue.MARKER + "\n")
    assert "Close it to stop the updates; reopen it to resume." in body
    # The time in UTC, and the scanned commit.
    assert "**Last run:** 2026-12-14 08:30 UTC, scan of e93d706." in body
    assert f"[#151](https://github.com/{SUBJECT}/pull/151) open, kept as it is." in body
    assert "- Review: go-proxy needs review before it is released" in body
    assert (
        "- Supply chain: the sandbox's proxy refused a host the work on "
        "security-docker-alpine asked for"
    ) in body
    assert "| npm-minor-patch | left out: it breaks CI |" in body
    for unit in record["units"]:
        assert f"| {unit['name']} |" in body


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
            "concerns": {"setting": "default workflow permissions"},
            "reason": "A setting isn't met.",
            "evidence": ["it is write"],
            "holds": "pushes",
        }
    ]
    body = status_issue.render(record)
    assert (
        "- Permissions: a setting of the fork's guard isn't met: default workflow permissions"
    ) in body


def test_a_name_mentions_and_references_nothing_and_doesnt_close_the_marker(record):
    record["units"][0]["name"] = "x @azure #12 --> y"
    record["escalations"][1]["concerns"] = {"unit": "x @azure #12 --> y"}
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


def test_many_units_keep_every_need_and_say_how_many_were_cut(record):
    unit = record["units"][1]
    record["units"] = [unit | {"name": f"unit-{n:04}-{'x' * 80}"} for n in range(2000)]
    body = status_issue.render(record)
    assert len(body) <= status_issue.BODY_LIMIT
    for escalation in record["escalations"]:
        assert escalation["concerns"]["unit"] in body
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
        "reason": "GitHub's answer to opening the issue has no number.",
    }


def test_a_long_answer_is_cut_to_the_records_length(record):
    github = FakeIssues()
    github.fail["POST", f"/repos/{SUBJECT}/issues"] = Response(
        422, {}, json.dumps({"message": "x", "errors": ["y" * 190] * 10}).encode()
    )
    result = keep(record, github)
    assert result["state"] == "failed" and len(result["reason"]) == 1000


def test_needs_over_the_limit_fail_before_github_is_called(record):
    github = FakeIssues()
    escalation = record["escalations"][1]
    record["escalations"] = [
        escalation | {"concerns": {"unit": f"unit-{n:04}-{'x' * 80}"}} for n in range(1000)
    ]
    result = keep(record, github)
    assert result["state"] == "failed" and "over GitHub's size limit" in result["reason"]
    assert github.calls == []


def test_said_names_each_result():
    said = status_issue.said
    link = f"https://github.com/{SUBJECT}/issues/7"
    assert said({"state": "opened", "issue": 7}, SUBJECT) == f"status issue: opened: {link}"
    assert said({"state": "updated", "issue": 7}, SUBJECT) == f"status issue: updated: {link}"
    assert said({"state": "unchanged", "issue": 7}, SUBJECT) == f"status issue: unchanged: {link}"
    assert said({"state": "skipped"}, SUBJECT) == "status issue: skipped (--no-status-issue)"


def test_every_enumerated_value_has_its_text():
    schema = json.loads(
        (Path(__file__).parents[1] / "src/sdlc/schemas/prepare-record.v3.json").read_text()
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
    assert set(status_issue.CATEGORIES) == categories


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
        ("x @azure #12 --> y", "a setting the prepare record names"),
        ("PR approval by Actions", "PR approval by Actions"),
    ],
)
def test_a_guard_setting_is_named_only_by_words(record, setting, shown):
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
