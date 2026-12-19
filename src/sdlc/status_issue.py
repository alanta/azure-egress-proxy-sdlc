"""The status issue on the subject, which the machine account keeps current (factory-visibility,
design decision 7).

The status issue is the issue on the subject that the machine account opened and whose body
starts with `MARKER`. Author and marker together can only be made by the machine account:
anyone can copy the marker or a title, and labels need triage rights the account hasn't got.
Every page of the account's issues is read before anything is written; a page that can't be
read leaves the issue as it is (`not_done`), since "none found" might not be true and would make
a duplicate. The highest-numbered status issue decides: open, its body is replaced when it
differs; closed, it is left closed and none is opened, as the maintainer closed it; none, one is
opened.

The body is public. It is rendered from enumerated fields of a prepare record that passed
validation, each value as fixed text from the tables below; names go through `report.text`,
which neutralises mentions and issue references, and PR links are built from the subject and
the number. No free text of the record (a detail, reason, evidence or error), no cost, host or
path, and nothing of the scan record beyond the scanned commit reaches it.
"""

import re
import urllib.parse
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sdlc import ci, deliver
from sdlc.dependabot import API, Unavailable
from sdlc.prepare_record import DETAIL_LENGTH
from sdlc.report import count, text

MARKER = "<!-- sdlc-status-issue -->"
TITLE = "Factory status"
# GitHub refuses an issue body over 65536 characters; a PR body's limit leaves room to spare.
BODY_LIMIT = deliver.BODY_LIMIT
PAGE = 100
# Room under the limit for the units' table head and the note of how many units were cut.
ROOM = 200

# The record's `status_issue` until the issue is kept. It stays only in a record that fails its
# schema, for which no issue is read or written.
NOT_YET = {
    "status_issue": {
        "state": "not_done",
        "reason": "The prepare record failed its schema, so no issue was read or written.",
    }
}
SKIPPED = {"status_issue": {"state": "skipped"}}

INTRO = (
    "This issue is kept by the SDLC system's machine account. Its body is replaced on every "
    "prepare run. Close it to stop the updates; reopen it to resume."
)
CATEGORIES = {
    "supply_chain": "Supply chain: the sandbox's proxy refused a host the work on {name} asked for",
    "permissions": "Permissions: a setting of the fork's guard isn't met: {name}",
    "review": "Review: {name} needs review before it is released",
    "spending": "Spending: the agent's work on {name} is held for spending",
}
OUTCOMES = {
    "integrated": "on the integration",
    "apply_failed": "left out: applying it failed",
    "check_failed": "left out: its check failed",
    "verify_failed": "left out: its verification failed",
    "verify_unknown": "left out this run: its verification couldn't establish a result",
    "refusals_unknown": "left out this run: whether the agent kept to the allowlist isn't known",
    "ci_failed": "left out: it breaks CI",
    "no_applier_yet": "not prepared: no applier yet",
    "already_attempted": "not prepared: already attempted for this commit",
    "deferred": "not prepared: not given to the agent this run",
    "held": "held: it needs the maintainer",
    "closed_by_maintainer": "not prepared: the maintainer closed its PR",
}
RELEASE_ACTIONS = {
    "opened": "opened this run",
    "updated": "updated this run",
    "kept": "open, kept as it is",
    "closed": "closed this run: no unit it holds is still selected",
}
CI_STATES = {
    "passed": "passed",
    "failed": "failed",
    "pending": "is still running",
    "unknown": "couldn't be read",
}
STAGES = {
    "unit": "a unit to release",
    "push": "the push to the fork",
    "ci": "the fork's CI",
    "dry_run": "the release dry run",
    "release_ci": "the release PR's CI",
}
STAGE_STATES = {
    "pending": "the integration waits for {stage}",
    "not_started": "the integration waits for {stage}, which hasn't started",
    "failed": "{stage} failed",
    "unknown": "{stage} couldn't be read",
}
# A guard setting is shown by its name when that is only words, as the guard's own names are;
# a workflow's setting names its file, a path, so it is shown as this.
WORD_NAME = re.compile(r"[A-Za-z][A-Za-z ]{0,60}")
WORKFLOW = "workflow "
A_WORKFLOW = "a workflow on the fork"
A_SETTING = "a setting the prepare record names"
RESULTS = {
    "opened": "opened",
    "updated": "updated",
    "unchanged": "unchanged",
    "left_closed": "closed by the maintainer, so it was left closed; reopen it to resume the "
    "updates",
}

Send = deliver.Send


def keep(
    record: dict[str, Any],
    token: str,
    *,
    tokens: tuple[str, ...] = (),
    send: Send = deliver.send,
) -> dict[str, Any]:
    """The record's `status_issue`, after keeping the status issue on the subject current for
    `record`, a prepare record that passed validation. Never raises: a failure is recorded, with
    `token` and `tokens` redacted."""
    try:
        return {"status_issue": _keep(record, token, send)}
    except Exception as error:  # a failure changes no outcome and not the exit code
        return {"status_issue": _not(error, (token, *tokens))}


def _not(error: Exception, tokens: tuple[str, ...]) -> dict[str, Any]:
    """The result of a run that couldn't keep the issue: not done when nothing was written, as
    GitHub's issues couldn't all be read or the token's account wasn't confirmed; failed when a
    write or anything else failed."""
    state = "not_done" if isinstance(error, Unavailable) else "failed"
    known = isinstance(error, Unavailable | deliver.DeliveryError)
    reason = str(error) if known else f"unexpected: {error!r}"
    return {"state": state, "reason": deliver.redact(reason, *tokens)[:DETAIL_LENGTH]}


def _keep(record: dict[str, Any], token: str, send: Send) -> dict[str, Any]:
    subject, account = record["subject"]["repository"], record["fork"]["account"]
    body = render(record)
    _confirm(record, account)
    found = _newest_marked(_issues(subject, account, token, send))
    if found is None:
        answer = deliver._call(
            send,
            "POST",
            f"{API}/repos/{subject}/issues",
            token,
            {"title": TITLE, "body": body},
            ok=(201,),
        )
        number = _number(answer)
        if number is None:
            raise deliver.DeliveryError("GitHub's answer to opening the issue has no number.")
        return {"state": "opened", "issue": number}
    if not found.open:
        return {"state": "left_closed", "issue": found.number}
    if deliver._same(found.body, body):
        return {"state": "unchanged", "issue": found.number}
    url = f"{API}/repos/{subject}/issues/{found.number}"
    deliver._call(send, "PATCH", url, token, {"body": body})
    return {"state": "updated", "issue": found.number}


def _confirm(record: dict[str, Any], account: str) -> None:
    """Raises Unavailable unless the run confirmed that the machine token is the account's: an
    issue opened as another account wouldn't be found again, and each run would open one more.
    The record names the commit identity only once `GET /user` gave the fork's account."""
    name = deliver._at(record, "fork", "commit_identity", "name")
    if not isinstance(name, str) or name.casefold() != account.casefold():
        raise Unavailable(f"The machine token wasn't confirmed to be {account}'s this run.")


@dataclass(frozen=True)
class Issue:
    """An issue the machine account opened, as far as finding its own needs it."""

    number: int
    open: bool
    body: str


def _issues(repository: str, account: str, token: str, send: Send) -> list[Issue]:
    """Every issue `account` opened on `repository`, open or closed, read from every page;
    pull requests and issues of another author are left out. Raises Unavailable when a page
    can't be read or doesn't hold what an issue listing holds."""
    query = urllib.parse.urlencode({"creator": account, "state": "all", "per_page": PAGE})
    url = f"{API}/repos/{repository}/issues?{query}"

    def get(url: str, token: str) -> Any:
        return send("GET", url, token, None)

    found = []
    for item in ci._pages(get, url, token, "issues", "Issues: read", None):
        if not isinstance(item, dict):
            raise Unavailable("GitHub's answer for the issues has one that isn't an object.")
        if "pull_request" in item or not _by(item, account):
            continue
        number, state, body = _number(item), item.get("state"), item.get("body")
        if number is None:
            raise Unavailable("GitHub's answer for the issues has one without its number.")
        if state not in ("open", "closed"):
            raise Unavailable(f"GitHub's answer gives issue {number} no state it knows.")
        found.append(Issue(number, state == "open", body if isinstance(body, str) else ""))
    return found


def _by(item: dict[str, Any], account: str) -> bool:
    login = deliver._at(item, "user", "login")
    return isinstance(login, str) and login.casefold() == account.casefold()


def _newest_marked(found: list[Issue]) -> Issue | None:
    """The status issue among the account's issues: the highest-numbered whose body starts
    with the marker."""
    marked = [i for i in found if i.body.startswith(MARKER)]
    return max(marked, key=lambda i: i.number, default=None)


def _number(answer: Any) -> int | None:
    """An issue's number in GitHub's answer, or None when it has none."""
    number = answer.get("number") if isinstance(answer, dict) else None
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        return None
    return number


def render(record: dict[str, Any]) -> str:
    """The status issue's body for a prepare record that passed validation, under GitHub's
    limit: "Needs the maintainer" is kept whole, and unit rows are cut from the end with how
    many were left out."""
    subject = record["subject"]["repository"]
    when = datetime.fromisoformat(record["prepared_at"]).astimezone(UTC).strftime("%Y-%m-%d %H:%M")
    head = [
        MARKER,
        INTRO,
        "",
        f"**Last run:** {when} UTC, scan of {record['scan']['commit'][:7]}.",
        "",
        "## Release PR",
        "",
        _release(record, subject),
        "",
        "## Needs the maintainer",
        "",
        *(_needs(record) or ["Nothing."]),
        "",
        "## Units",
        "",
    ]
    if len("\n".join(head)) + ROOM > BODY_LIMIT:
        # The needs are kept whole, so GitHub would refuse the body.
        raise deliver.DeliveryError("The needs alone are over GitHub's size limit for the body.")
    rows = [f"| {text(u['name'])} | {OUTCOMES[u['outcome']]} |" for u in record["units"]]
    if not rows:
        return "\n".join([*head, "No unit was selected."]) + "\n"
    body = "\n".join([*head, "| Unit | Outcome |", "| --- | --- |"]) + "\n"
    return _rows(body, [f"{row}\n" for row in rows])


def _rows(body: str, rows: list[str]) -> str:
    """`body` with every unit row when they fit under GitHub's limit, else with the rows that
    fit and how many were left out."""
    if len(body) + sum(map(len, rows)) <= BODY_LIMIT:
        return body + "".join(rows)

    def note(shown: int) -> str:
        left = count(len(rows) - shown, "more unit")
        return (
            f"\n{left} left out to stay under GitHub's size limit; the prepare record has them.\n"
        )

    shown = 0
    while len(body) + len(rows[shown]) + len(note(shown + 1)) <= BODY_LIMIT:
        body += rows[shown]
        shown += 1
    return body + note(shown)


def _release(record: dict[str, Any], subject: str) -> str:
    """The release PR's line: its link, what this run did with it and its CI on the subject,
    or why there is none from the first stage that isn't passed."""
    release = record["release_pr"]
    action = release["action"]
    if action == "failed":
        return "This run couldn't open or update the release PR; the prepare record says why."
    if action == "none":
        return f"None yet; {_waits(record['integration']['releasable']['stages'])}."
    number = release["pr"]["number"]
    line = f"[#{number}](https://github.com/{subject}/pull/{number}) {RELEASE_ACTIONS[action]}"
    ci_record = release.get("ci")
    if ci_record is None:
        return f"{line}."
    if ci_record["state"] == "pending" and ci_record.get("awaiting_approval"):
        return f"{line}; its CI awaits the maintainer's approval."
    return f"{line}; its CI {CI_STATES[ci_record['state']]}."


def _waits(stages: list[dict[str, Any]]) -> str:
    for stage in stages:
        if stage["state"] in STAGE_STATES:
            return STAGE_STATES[stage["state"]].format(stage=STAGES[stage["stage"]])
    if stages and stages[0]["state"] == "not_needed":
        return "there is nothing to release"
    return "the integration is releasable, and the release PR comes with the next run"


def _needs(record: dict[str, Any]) -> list[str]:
    lines = []
    for escalation in record["escalations"]:
        concerns = escalation["concerns"]
        name = text(concerns["unit"]) if "unit" in concerns else _setting(concerns["setting"])
        lines.append(f"- {CATEGORIES[escalation['category']].format(name=name)}")
    return lines


def _setting(name: str) -> str:
    if WORD_NAME.fullmatch(name):
        return name
    return A_WORKFLOW if name.startswith(WORKFLOW) else A_SETTING


def said(result: dict[str, Any], subject: str) -> str:
    """The status issue's result, as the terminal shows it."""
    state = result["state"]
    if state == "skipped":
        return "status issue: skipped (--no-status-issue)"
    if state in ("not_done", "failed"):
        return f"status issue: {state.replace('_', ' ')}: {result['reason']}"
    link = f"https://github.com/{subject}/issues/{result['issue']}"
    return f"status issue: {RESULTS[state]}: {link}"
