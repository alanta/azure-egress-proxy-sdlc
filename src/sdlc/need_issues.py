"""An issue on the machine account's fork for each need that blocks until the maintainer
acts, which mentions the maintainer (factory-visibility, design decision 8).

Editing the status issue notifies no one, so each blocking need (an escalation that holds a unit
or the pushes, the release PR's CI awaiting approval, or a stuck unit) has its own issue on the
fork, which mentions the maintainer (`MAINTAINER`, a fixed string), so GitHub notifies them. A
unit is stuck when it was left out by a failure and its marker stops later runs from trying it
again (applier-first, design decision 6). All that waits for the agent's budget has one issue
together: it holds nothing, as the next run tries again, but the maintainer wants to know
(actionable-needs, design decision 7). A review escalation holds nothing: the release PR lists it
under "Needs review" and the status issue lists it, and it gets no need issue. A need is known by
a key hashed from its category and what it concerns, in the hidden marker its issue's body starts
with. One is opened when no issue has the need's key, or when the last one was closed by the
machine account; nothing is written while one is open; and none is opened again once someone else
closed it, as the maintainer did. The factory closes its open need issues whose need is gone or
doesn't block, but not one whose need this run couldn't establish (a unit left out without a
result, a stuck unit that failed again without a marker or whose closed PR couldn't be read, the
release PR's CI not read, or work that may still wait for the budget): unknown is not gone. When
the fork's issues, or who closed one, can't be read, no need issue is opened or closed
(`not_done`).

What an issue says is in `need_issue_text`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from sdlc import fork_ci, issues
from sdlc.need_issue_text import CATEGORIES, MARKED, Background, Need, body, title
from sdlc.prepare_record import INTEGRATION, UNSETTLED, canonical_targets

# The categories whose need concerns a unit by its name alone.
UNIT_CATEGORIES = ("supply_chain",)
# The categories of the needs no escalation raises, which always get an issue.
WITHOUT_ESCALATION = ("approval", "spending", "stuck")

ACTIONS = ("opened", "open", "closed_by_maintainer", "closed")
# A unit left out by a failure: stuck when its marker was pushed, and tried again when not.
FAILED = ("apply_failed", "check_failed", "verify_failed", "ci_failed")


def _identified(unit: dict[str, Any]) -> dict[str, str]:
    """A unit as a need concerns it: with other targets it is another one."""
    return {"unit": unit["name"], "targets": canonical_targets(unit["targets"])}


def _stuck(unit: dict[str, Any]) -> Need:
    """The need a unit of the record is when it is stuck."""
    return Need("stuck", _identified(unit))


def _waiting(record: dict[str, Any]) -> list[Need]:
    """The one need of all that waits for the agent's budget, by name: the units, and the
    integration's repair, identified by the units on the integration. None when nothing waits."""
    units = sorted(record["units"], key=lambda u: u["name"])
    waiting: list[dict[str, Any]] = [_identified(u) for u in units if "waits_for_budget" in u]
    if "waits_for_budget" in record["integration"].get("repair", {}):
        joined = [_identified(u) for u in units if u["outcome"] == "integrated"]
        waiting.append({"unit": INTEGRATION, "targets": joined})
        waiting.sort(key=lambda w: w["unit"])
    return [Need("spending", {"waiting": waiting})] if waiting else []


def needs_of(record: dict[str, Any]) -> list[Need]:
    """The record's needs, once each, in the order of its escalations, then the release PR's
    CI awaiting approval, then the stuck units, then what waits for the agent's budget. A held
    unit's marker stops later runs too, but its escalation is its need."""
    found = [Need(e["category"], e["concerns"]) for e in record["escalations"]]
    release = record["release_pr"]
    if "pr" in release and awaits_approval(release.get("ci")):
        found.append(Need("approval", {"pr": release["pr"]["number"]}))
    found += [
        _stuck(u)
        for u in record["units"]
        if u["outcome"] != "held" and u.get("marker", {}).get("state") in ("pushed", "found")
    ]
    found += _waiting(record)
    once: dict[str, Need] = {}
    for need in found:
        once.setdefault(need.key, need)
    return list(once.values())


def awaits_approval(ci_record: dict[str, Any] | None) -> bool:
    """Whether CI is pending only because GitHub holds it for the maintainer's approval."""
    return bool(
        ci_record and ci_record["state"] == "pending" and ci_record.get("awaiting_approval")
    )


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
    background: Background,
    token: str,
    send: issues.Send,
    hide: tuple[str, ...],
) -> dict[str, Any]:
    """The record's `needs`, after opening an issue on the fork for each new blocking need and
    closing the factory's own whose need is gone or no longer blocks, written with the run's
    `background`. Every read comes before the first write: when one fails, nothing is written
    (`not_done`). A write that fails stops the rest (`failed`), and the needs done so far are
    recorded."""
    fork, account = record["fork"]["repository"], record["fork"]["account"]
    try:
        found = _found(fork, account, token, send)
        ours = partial(issues.closed_by, fork, account=account, token=token, send=send)
        # An escalation blocks when it holds something; a review escalation holds nothing.
        escalations = record["escalations"]
        held = {
            Need(e["category"], e["concerns"]).key for e in escalations if e["holds"] != "nothing"
        }
        blocking = [
            n for n in needs_of(record) if n.category in WITHOUT_ESCALATION or n.key in held
        ]
        steps = _plan(blocking, found, ours, _unsettled(record))
    except Exception as error:
        return issues.not_kept(error, hide) | {"needs": []}
    done: list[dict[str, Any]] = []
    try:
        for step in steps:
            number = step.number
            if step.action == "opened" and step.need is not None:
                text_of = body(step.need, record, background)
                titled = title(step.need, record, background)
                number = issues.open_issue(fork, titled, text_of, token, send)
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
        marked = MARKED.match(issue.body)
        if marked and marked.group(1) in CATEGORIES:
            found.append(_Found(issue.number, issue.open, marked.group(1), marked.group(2)))
    return sorted(found, key=lambda f: f.number)


def _may_be_stuck(unit: dict[str, Any]) -> bool:
    """Whether this run can't tell that a unit it doesn't list as stuck no longer is: left out
    without a result, failed without its marker being pushed, or left alone for a closed PR
    whose closer or targets couldn't be read. That PR is looked at before the marker, so the
    next run that can read it may find the marker again."""
    closed = unit.get("closed_pr")
    if closed is not None:
        return closed["closed_by"] == "unknown" or closed["targets"] is None
    return unit["outcome"] in (*UNSETTLED, *FAILED)


def _unsettled(record: dict[str, Any]) -> Callable[[_Found], bool]:
    """Whether this run couldn't establish if an issue's need is gone: one of a unit left out
    without a result, of a unit that may still be stuck, of approval when the release PR's CI
    wasn't read, or of the agent's budget when work may still wait for it."""
    units = record["units"]
    unsettled = [u["name"] for u in units if u["outcome"] in UNSETTLED]
    keys = {Need(c, {"unit": u}).key for u in unsettled for c in UNIT_CATEGORIES}
    keys |= {_stuck(u).key for u in units if _may_be_stuck(u)}
    release = record["release_pr"]
    ci_record = release.get("ci")
    unread = release["action"] == "failed" or (
        "pr" in release and (ci_record is None or ci_record["state"] == "unknown")
    )
    unknown = {"approval"} if unread else set()
    if _may_wait_for_budget(record):
        unknown.add("spending")
    return lambda issue: issue.key in keys or issue.category in unknown


def _may_wait_for_budget(record: dict[str, Any]) -> bool:
    """Whether this run can't tell that the work of an earlier one no longer waits for the
    agent's budget: none waits for it, but some was put off for another reason, or whether the
    integration needs a repair isn't known. An issue's key is a hash, so it doesn't say which
    work it was about."""
    integration = record["integration"]
    put_off = [u["outcome"] for u in record["units"]] + [integration.get("repair", {}).get("state")]
    unknown = "deferred" in put_off or _repair_unknown(integration)
    return unknown and not _waiting(record)


def _repair_unknown(integration: dict[str, Any]) -> bool:
    """Whether a run couldn't establish if the integration, as its record has it, needs a repair:
    its CI is neither passed nor failed, or it failed on a check a repair may fix, yet no repair
    is recorded and no search is known to have taken over, as when whether one is under way
    couldn't be read."""
    if not integration["groups"] or "repair" in integration:
        return False
    ci_record = integration.get("ci", {})
    if ci_record.get("state") != "failed":
        return ci_record.get("state") != "passed"
    searching = integration.get("search", {}).get("state", "unknown") != "unknown"
    return bool(fork_ci.repairable(ci_record)) and not searching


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
