"""An issue on the machine account's fork for each need that blocks until the maintainer
acts, which mentions the maintainer (factory-visibility, design decision 8).

Editing the status issue notifies no one, so each blocking need (`BLOCKING`: a unit held for
supply chain or spending, a guard setting that stops every push, or the release PR's CI awaiting
approval) has its own issue on the fork, which mentions the maintainer (`MAINTAINER`, a fixed
string), so GitHub notifies them. A review escalation blocks nothing: the release PR lists it
under "Needs review" and the status issue lists it, and it gets no need issue. A need is known
by a key hashed from its category and what it concerns, in the hidden marker its issue's body
starts with. One is opened when no issue has the need's key, or when the last one was closed by
the machine account; nothing is written while one is open; and none is opened again once someone
else closed it, as the maintainer did. The factory closes its open need issues whose need is
gone or doesn't block, but not one whose need this run couldn't establish (a unit left out
without a result, or the release PR's CI not read): unknown is not gone. When the fork's issues,
or who closed one, can't be read, no need issue is opened or closed (`not_done`).

A title and body are public. They are rendered from enumerated fields with fixed text: names
through `report.text`, a guard setting by its name only when that is words, and nothing of an
escalation's reason or evidence, nor any upstream text.
"""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from sdlc import issues
from sdlc.report import text

# The start of a need issue's body: its category and key.
MARKER = "<!-- sdlc-need: {category} {key} -->"
_MARKER = re.compile(r"<!-- sdlc-need: ([a-z_]+) ([0-9a-f]{64}) -->")
# Who a need issue mentions, the only one it notifies.
MAINTAINER = "@alanta"
CATEGORIES = {
    "supply_chain": "Supply chain: the sandbox's proxy refused a host the work on {name} asked for",
    "permissions": "Permissions: a setting of the fork's guard isn't met: {name}",
    "review": "Review: {name} needs review before it is released",
    "spending": "Spending: the agent's work on {name} is held for spending",
    "approval": "Approval: the release PR's CI awaits the maintainer's approval: {name}",
}
# The categories of a need that blocks until the maintainer acts, the only ones that get a need
# issue. A review issue an earlier run opened is still recognised, so it is closed as gone.
BLOCKING = ("supply_chain", "permissions", "spending", "approval")
# A need issue's title, `Needs you: <category>, <what it concerns>`.
TITLE_CATEGORIES = {c: c.replace("_", " ") for c in CATEGORIES} | {
    "approval": "approval of CI on the release PR"
}
_TITLE_UNSAFE = re.compile(r"[^A-Za-z0-9._/ -]")
TO_DO = {
    "supply_chain": "The unit is held out of the release until the host is allowed or the unit "
    "changes; the prepare record has what the proxy refused.",
    "permissions": "Nothing is pushed until the fork's guard is met; the prepare record says "
    "what was found.",
    "review": "The unit stays in the release PR, whose body says why it needs review.",
    "spending": "The unit is held until the agent's spending allows it.",
    "approval": 'GitHub holds the release PR\'s CI until you approve it ("Approve and run" on '
    "the PR); the next run reads it.",
}
CLOSING = (
    "The factory closes this issue when the need is gone. If you close it, it isn't opened "
    "again for this need."
)
ACTIONS = ("opened", "open", "closed_by_maintainer", "closed")
# A unit left out this run without a result: whether its needs are gone isn't known.
UNSETTLED = ("deferred", "verify_unknown", "refusals_unknown")
# A guard setting is shown by its name when that is only words, as the guard's own names are;
# a workflow's setting names its file, a path, so it is shown as this.
WORD_NAME = re.compile(r"[A-Za-z][A-Za-z ]{0,60}")
WORKFLOW = "workflow "
A_WORKFLOW = "a workflow on the fork"
A_SETTING = "a setting the prepare record names"


@dataclass(frozen=True)
class Need:
    """Something that needs the maintainer: an escalation's category and what it concerns, or
    the release PR whose CI awaits approval (`{"pr": <number>}`)."""

    category: str
    concerns: dict[str, Any]

    @property
    def key(self) -> str:
        """Stable across runs, from enumerated fields only."""
        named = json.dumps([self.category, self.concerns], sort_keys=True)
        return hashlib.sha256(named.encode()).hexdigest()


def needs_of(record: dict[str, Any]) -> list[Need]:
    """The record's needs, once each, in the order of its escalations, then the release PR's
    CI awaiting approval."""
    found = [Need(e["category"], e["concerns"]) for e in record["escalations"]]
    release = record["release_pr"]
    if "pr" in release and awaits_approval(release.get("ci")):
        found.append(Need("approval", {"pr": release["pr"]["number"]}))
    once: dict[str, Need] = {}
    for need in found:
        once.setdefault(need.key, need)
    return list(once.values())


def blocking_needs(record: dict[str, Any]) -> list[Need]:
    """The record's needs that block until the maintainer acts, which get a need issue."""
    return [need for need in needs_of(record) if need.category in BLOCKING]


def awaits_approval(ci_record: dict[str, Any] | None) -> bool:
    """Whether CI is pending only because GitHub holds it for the maintainer's approval."""
    return bool(
        ci_record and ci_record["state"] == "pending" and ci_record.get("awaiting_approval")
    )


def need_text(need: Need, subject: str) -> str:
    """What the need is, in fixed text, with what it concerns neutralised."""
    concerns = need.concerns
    if "unit" in concerns:
        name = text(concerns["unit"])
    elif "setting" in concerns:
        name = setting(concerns["setting"])
    else:
        number = concerns["pr"]
        name = f"[#{number}](https://github.com/{subject}/pull/{number})"
    return CATEGORIES[need.category].format(name=name)


def setting(name: str) -> str:
    """A guard setting as it may be shown in public."""
    if WORD_NAME.fullmatch(name):
        return name
    return A_WORKFLOW if name.startswith(WORKFLOW) else A_SETTING


def title(need: Need) -> str:
    """`Needs you: <category>, <what it concerns>`, in characters that mention and reference
    nothing."""
    concerns = need.concerns
    if "unit" in concerns:
        what = _TITLE_UNSAFE.sub("_", concerns["unit"])[:100]
    elif "setting" in concerns:
        what = setting(concerns["setting"])
    else:
        what = f"PR {concerns['pr']}"
    return f"Needs you: {TITLE_CATEGORIES[need.category]}, {what}"


def body(need: Need, subject: str, status: int | None) -> str:
    """A need issue's body: its marker, the maintainer's mention, the need in fixed text, what
    happens until it is met, and the status issue's link when there is one."""
    lines = [
        MARKER.format(category=need.category, key=need.key),
        f"{MAINTAINER}, the factory needs you.",
        "",
        f"**{need_text(need, subject)}.**",
        "",
        TO_DO[need.category],
        "",
    ]
    if status is not None:
        url = f"https://github.com/{subject}/issues/{status}"
        lines += [f"The status issue lists every need: [{subject}&#8203;#{status}]({url})", ""]
    return "\n".join([*lines, CLOSING]) + "\n"


@dataclass(frozen=True)
class _Found:
    """A need issue on the fork: its number, whether it is open, and its marker's parts."""

    number: int
    open: bool
    category: str
    key: str


@dataclass(frozen=True)
class _Step:
    """What a run does about a need or a need issue: open an issue for `need`, leave one as it
    is, or close one; with the action the record names, unless `recorded` is false (an older
    duplicate of a key, closed with nothing recorded)."""

    key: str
    category: str
    action: str
    number: int | None
    need: Need | None = None
    recorded: bool = True


def keep(
    record: dict[str, Any],
    status: int | None,
    token: str,
    send: issues.Send,
    hide: tuple[str, ...],
) -> dict[str, Any]:
    """The record's `needs`, after opening an issue on the fork for each new blocking need and
    closing the factory's own whose need is gone or no longer blocks, each linking the status
    issue `status` when there is one. Every read comes before the first write: when one fails,
    nothing is written (`not_done`). A write that fails stops the rest (`failed`), and the
    needs done so far are recorded."""
    fork, account = record["fork"]["repository"], record["fork"]["account"]
    subject = record["subject"]["repository"]
    try:
        found = _found(fork, account, token, send)
        ours = partial(issues.closed_by, fork, account=account, token=token, send=send)
        steps = _plan(blocking_needs(record), found, ours, _unsettled(record))
    except Exception as error:
        return issues.not_kept(error, hide) | {"needs": []}
    done: list[dict[str, Any]] = []
    try:
        for step in steps:
            number = step.number
            if step.action == "opened" and step.need is not None:
                text_of = body(step.need, subject, status)
                number = issues.open_issue(fork, title(step.need), text_of, token, send)
            elif step.action == "closed" and number is not None:
                closing = {"state": "closed", "state_reason": "completed"}
                issues.edit(fork, number, closing, token, send)
            if step.recorded:
                entry = {"key": step.key, "category": step.category, "issue": number}
                done.append(entry | {"action": step.action})
    except Exception as error:
        return issues.not_kept(error, hide) | {"needs": done}
    return {"state": "done", "needs": done}


def _found(fork: str, account: str, token: str, send: issues.Send) -> list[_Found]:
    """The account's need issues on the fork, those whose body starts with a need's marker,
    oldest first."""
    found = []
    for issue in issues.listed(fork, account, token, send):
        marked = _MARKER.match(issue.body)
        if marked and marked.group(1) in CATEGORIES:
            found.append(_Found(issue.number, issue.open, marked.group(1), marked.group(2)))
    return sorted(found, key=lambda f: f.number)


def _unsettled(record: dict[str, Any]) -> Callable[[_Found], bool]:
    """Whether this run couldn't establish if an issue's need is gone: one of a unit left out
    without a result, or of approval when the release PR's CI wasn't read."""
    units = [u["name"] for u in record["units"] if u["outcome"] in UNSETTLED]
    keys = {Need(c, {"unit": u}).key for u in units for c in BLOCKING}
    release = record["release_pr"]
    ci_record = release.get("ci")
    unread = release["action"] == "failed" or (
        "pr" in release and (ci_record is None or ci_record["state"] == "unknown")
    )
    return lambda issue: issue.key in keys or (unread and issue.category == "approval")


def _plan(
    needs: list[Need],
    found: list[_Found],
    ours: Callable[[int], bool],
    unsettled: Callable[[_Found], bool],
) -> list[_Step]:
    """The steps, by the last issue of each key: for a need, none or one the account closed
    (`ours`) opens one, an open one is left as it is, and one closed by anyone else stays
    closed. An open issue whose need is gone is closed, unless that isn't known (`unsettled`),
    when it is left open. An older open issue of a key is a duplicate, closed unrecorded."""
    last = {f.key: f for f in found}  # oldest first, so the last of each key wins
    steps = [
        _Step(f.key, f.category, "closed", f.number, recorded=False)
        for f in found
        if f.open and f is not last[f.key]
    ]
    for need in needs:
        issue = last.get(need.key)
        if issue is None or (not issue.open and ours(issue.number)):
            steps.append(_Step(need.key, need.category, "opened", None, need))
        else:
            action = "open" if issue.open else "closed_by_maintainer"
            steps.append(_Step(need.key, need.category, action, issue.number, need))
    keys = {n.key for n in needs}
    for issue in last.values():
        if issue.open and issue.key not in keys:
            action = "open" if unsettled(issue) else "closed"
            steps.append(_Step(issue.key, issue.category, action, issue.number))
    return steps
