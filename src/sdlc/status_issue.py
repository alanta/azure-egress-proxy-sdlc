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

Each need in it links its issue on the fork (`need_issues`). The status issue is found, or
opened, first; then the need issues are kept, and the status issue's body is written with their
links.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sdlc import deliver, issues, need_issue_text, need_issues
from sdlc.dependabot import Unavailable
from sdlc.need_issue_text import CATEGORIES, need_text
from sdlc.need_issues import awaits_approval, needs_of
from sdlc.prepare_record import holds_tip
from sdlc.report import count, text

MARKER = "<!-- sdlc-status-issue -->"
TITLE = "Factory status"
# GitHub refuses an issue body over 65536 characters; a PR body's limit leaves room to spare.
BODY_LIMIT = deliver.BODY_LIMIT
# Room under the limit for the units' table head and the note of how many units were cut.
ROOM = 200

# The record's `status_issue` until the issue is kept. It stays only in a record that fails its
# schema, for which no issue is read or written.
_INVALID = "The prepare record failed its schema, so no issue was read or written."
NOT_YET = {
    "status_issue": {"state": "not_done", "reason": _INVALID},
    "needs": {"state": "not_done", "needs": [], "reason": _INVALID},
}
SKIPPED = {"status_issue": {"state": "skipped"}, "needs": {"state": "skipped", "needs": []}}

INTRO = (
    "This issue is kept by the SDLC system's machine account. Its body is replaced on every "
    "prepare run. Close it to stop the updates; reopen it to resume."
)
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
RESULTS = {
    "opened": "opened",
    "updated": "updated",
    "unchanged": "unchanged",
    "left_closed": "closed by the maintainer, so it was left closed; reopen it to resume the "
    "updates",
}

Send = issues.Send


def keep(
    record: dict[str, Any],
    background: need_issue_text.Background,
    token: str,
    *,
    tokens: tuple[str, ...] = (),
    send: Send = deliver.send,
) -> dict[str, Any]:
    """The record's `status_issue` and `needs`, after keeping the status issue on the subject
    and the need issues on the fork current for `record`, a prepare record that passed
    validation, the need issues with the run's `background`. Never raises: a failure is recorded,
    with `token` and `tokens` redacted."""
    hide = (token, *tokens)
    try:
        issues.confirm(record)
    except Unavailable as error:
        unconfirmed = issues.not_kept(error, hide)
        return {"status_issue": unconfirmed, "needs": unconfirmed | {"needs": []}}
    status: _Status | dict[str, Any]
    try:
        status = _find(record, token, send)
    except Exception as error:
        status = issues.not_kept(error, hide)
    needs = need_issues.keep(record, background, token, send, hide)
    if isinstance(status, _Status):
        try:
            status = _write(record, status, needs["needs"], token, send)
        except Exception as error:
            status = issues.not_kept(error, hide) | {"issue": status.number}
    return {"status_issue": status, "needs": needs}


@dataclass(frozen=True)
class _Status:
    """The status issue as found, or as this run opened it: its body as GitHub holds it, or
    None when it is closed."""

    number: int
    body: str | None
    opened: bool = False


def _find(record: dict[str, Any], token: str, send: Send) -> _Status:
    """The status issue, opened with the body that has no need's link when there is none."""
    subject, account = record["subject"]["repository"], record["fork"]["account"]
    body = render(record)
    found = _newest_marked(issues.listed(subject, account, token, send))
    if found is not None:
        return _Status(found.number, found.body if found.open else None)
    return _Status(issues.open_issue(subject, TITLE, body, token, send), body, opened=True)


def _write(
    record: dict[str, Any], status: _Status, needs: list[dict[str, Any]], token: str, send: Send
) -> dict[str, Any]:
    """Replace the status issue's body when it differs from this run's, with the needs' links,
    and say what was done; a closed one is left closed."""
    if status.body is None:
        return {"state": "left_closed", "issue": status.number}
    body = render(record, {n["key"]: n["issue"] for n in needs if n["action"] != "closed"})
    same = deliver.same(status.body, body)
    if not same:
        issues.edit(record["subject"]["repository"], status.number, {"body": body}, token, send)
    state = "opened" if status.opened else "unchanged" if same else "updated"
    return {"state": state, "issue": status.number}


def _newest_marked(found: list[issues.Issue]) -> issues.Issue | None:
    """The status issue among the account's issues: the highest-numbered whose body starts
    with the marker."""
    marked = [i for i in found if i.body.startswith(MARKER)]
    return max(marked, key=lambda i: i.number, default=None)


def render(record: dict[str, Any], links: dict[str, int] | None = None) -> str:
    """The status issue's body for a prepare record that passed validation, each need linked to
    its issue on the fork by `links`, by need key, under GitHub's limit: "Needs the maintainer"
    is kept whole, and unit rows are cut from the end with how many were left out."""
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
        *(_need_lines(record, links or {}) or ["Nothing."]),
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
    if awaits_approval(ci_record):
        return f"{line}; its CI awaits the maintainer's approval."
    return f"{line}; its CI {CI_STATES[ci_record['state']]}."


def _waits(stages: list[dict[str, Any]]) -> str:
    for stage in stages:
        if stage["state"] in STAGE_STATES:
            return STAGE_STATES[stage["state"]].format(stage=STAGES[stage["stage"]])
    if stages and stages[0]["state"] == "not_needed":
        return "there is nothing to release"
    return "the integration is releasable, and the release PR comes with the next run"


def _need_lines(record: dict[str, Any], links: dict[str, int]) -> list[str]:
    """A line for each need, then one for all units to review, as those hold nothing."""
    subject, fork = record["subject"]["repository"], record["fork"]["repository"]
    lines, reviews = [], 0
    for need in needs_of(record):
        if need.category == "review":
            reviews += 1
            continue
        line = f"- {need_text(need, subject)}"
        if need.key in links:
            number = links[need.key]
            line += f", [{fork}&#8203;#{number}](https://github.com/{fork}/issues/{number})"
        lines.append(line)
    if reviews:
        lines.append(_review_line(record, subject, reviews))
    return lines


def _review_line(record: dict[str, Any], subject: str, units: int) -> str:
    """All units to review as one line. It points at the release PR only when that holds this
    integration, as an older one lists other units."""
    review = f"- {CATEGORIES['review'].format(name=count(units, 'update'))}"
    release = record["release_pr"]
    if not holds_tip(release, record["integration"]["tip"]):
        return f"{review}; no release PR holds them yet"
    number = release["pr"]["number"]
    link = f"[#{number}](https://github.com/{subject}/pull/{number})"
    return f'{review}, listed under "Needs review" in {link}'


def said(record: dict[str, Any]) -> list[str]:
    """What came of the status issue and the need issues, as the terminal shows it."""
    status, needs = record["status_issue"], record["needs"]
    if status["state"] in RESULTS:
        link = f"https://github.com/{record['subject']['repository']}/issues/{status['issue']}"
        lines = [f"status issue: {RESULTS[status['state']]}: {link}"]
    else:
        lines = [_unkept("status issue", status)]
    if needs["state"] != "done":
        return [*lines, _unkept("need issues", needs)]
    actions = [n["action"] for n in needs["needs"]]
    done = [
        f"{actions.count(a)} {a.replace('_', ' ')}" for a in need_issues.ACTIONS if a in actions
    ]
    return [*lines, f"need issues: {', '.join(done) or 'none'}"]


def _unkept(what: str, part: dict[str, Any]) -> str:
    if part["state"] == "skipped":
        return f"{what}: skipped (--no-status-issue)"
    return f"{what}: {part['state'].replace('_', ' ')}: {part['reason']}"
