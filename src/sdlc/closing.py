"""Close the PRs of units that are no longer selected, and leave batch PRs alone outside the
batch window (the update-delivery spec, "Close PRs whose unit is gone").

Only managed PRs are touched: open PRs on the subject from `<account>:sdlc/<unit>` into the
run's base branch. Whether a unit is gone is decided from the scan alone, and only when the scan
can tell:
- the open PRs must all have been listed; otherwise nothing is closed, and the record says why;
- what the unit was, its reasons and targets, comes from its branch on the fork. A branch that
  is missing, can't be read, or isn't the PR's head leaves the PR open;
- outside the batch window no batch unit is selected, so a batch unit's PR is left as it is;
- a run that isn't the latest leaves the PR open: the branch's base must be the scanned commit
  or one of its ancestors;
- a gap that could hide the unit leaves its PR open: a reason of the unit that the scan
  couldn't evaluate, for its dependencies or for all, a failed lookup of one of them, or a
  dependency missing from a scan that couldn't parse a file or didn't read a whole file. A
  lookup the policy skipped isn't a gap: it means no in-scope update.

The closing comment gives the reason derived from the scan, with every value from upstream or
the subject escaped as the reports escape it. GitHub must confirm, with the machine account's
token, that the system opened the PR before it is commented on or closed (`deliver.close_pr`).
The fork's branch is left on the fork. A close that fails after the comment was posted says
so in the record, and a later run doesn't post the comment again.
"""

import re
from pathlib import Path
from typing import Any

from sdlc import branch, ci, deliver
from sdlc.dependabot import Unavailable
from sdlc.prepare import Run
from sdlc.report import text
from sdlc.selection import (
    BATCH,
    EARLY_WARNING,
    FIX_HELD,
    KINDS,
    LIFECYCLE,
    NO_CANDIDATE,
    NO_ROUTE,
    NOT_EVALUATED,
    RESERVED_NAME,
    SECURITY,
    WAITING,
)
from sdlc.subject import SubjectError, _git

CLOSED = "closed_prs"
LEFT_OPEN = "batch_prs_left_open"
NOT_CLOSED = "prs_not_closed"

# An unpinned install's gap names a line of a file; any other unsupported source names a file.
_LINE = re.compile(r":[0-9]+$")

# Why a dependency's update isn't selected, by the kind of report the selection made for it.
REPORTED = {
    FIX_HELD: "its fix is held by the update policy",
    NO_ROUTE: "its advisory gives no fixed version",
    NO_CANDIDATE: "no in-scope update reaches its fix",
    EARLY_WARNING: "no in-scope update leaves its ending line",
    WAITING: "its newest update is too young, so it waits for a later batch window",
    RESERVED_NAME: "its policy group takes a name reserved for the factory's own branches",
}
# Why nothing is selected for a dependency nothing else explains, by the unit's first reason.
UNSELECTED = {
    SECURITY: "no advisory against its version on {base} calls for an update",
    LIFECYCLE: "its line no longer calls for a move",
    BATCH: "it has no in-scope update to batch",
}


def close_gone(checkout: Path, run: Run) -> dict[str, Any]:
    """The record's closing state and its three lists of PRs whose unit isn't selected."""
    found: dict[str, Any] = {CLOSED: [], LEFT_OPEN: [], NOT_CLOSED: []}
    fork = run.fork
    try:
        managed = ci.managed_prs(fork.subject, fork.account, run.read_token, get=run.get)
    except Unavailable as error:
        reason = f"the open PRs couldn't all be listed: {error}"
        return {"closing": not_done(reason, run)} | found
    if not run.scan["inventory"]:
        reason = "the scan found no dependencies at all, so it can't tell which units are gone"
        return {"closing": not_done(reason, run)} | found

    selected = {unit["name"] for unit in run.scan["selection"]["units"]}
    for pr in managed:
        name = pr["branch"].removeprefix("sdlc/")
        if pr["base"] != run.base or name in selected or not _unit_name(name):
            continue  # another base branch's, still selected, or no unit's branch at all
        try:
            section, reason = _gone(checkout, run, pr, name)
        except Exception as error:  # recorded for the PR, and the run fails
            run.unexpected.append(name)
            section = NOT_CLOSED
            reason = deliver.redact(f"an unexpected error: {error!r}", *run.tokens())
        entry: dict[str, Any] = {"unit": name, "pr": deliver.pr_link(fork.subject, pr["number"])}
        found[section].append(entry | ({"reason": reason} if reason else {}))
    return {"closing": {"state": "done"}} | found


def not_done(reason: str, run: Run) -> dict[str, str]:
    return {"state": "not_done", "reason": deliver.redact(reason, *run.tokens())}


def _unit_name(name: str) -> bool:
    try:
        branch.branch_name(name)
    except ValueError:
        return False
    return True


def _gone(checkout: Path, run: Run, pr: dict[str, Any], name: str) -> tuple[str, str | None]:
    """Where the PR of a unit that isn't selected goes in the record, and why."""
    try:
        kept = branch.read(checkout, run.fork.url, name)
    except branch.BranchError as error:
        return NOT_CLOSED, _redacted(f"its branch on the fork couldn't be read: {error}", run)
    if kept is None:
        return NOT_CLOSED, "its branch isn't on the fork, so what its unit was isn't known"
    if isinstance(kept, branch.Unreadable):
        return NOT_CLOSED, f"its branch on the fork doesn't say what its unit was: {kept.why}"
    if kept.commit != pr["head"]:
        return NOT_CLOSED, "its head isn't the fork's branch as this run read it"
    scanned = run.scan["subject"]["commit"]
    if not _at_or_before(checkout, kept.base, scanned):
        return NOT_CLOSED, (
            f"its branch was built on {kept.base}, which isn't the scanned commit {scanned} "
            "or one of its ancestors, so this run may be older than the PR"
        )
    if BATCH in kept.reasons and not run.scan["selection"]["batch_window"]["open"]:
        return LEFT_OPEN, None

    unknown = unknowns(run.scan, kept)
    if unknown:
        return NOT_CLOSED, "whether its unit is gone isn't known: " + "; ".join(unknown)
    reason = gone_reason(run.scan, kept, run.base)
    try:
        deliver.close_pr(
            run.fork,
            run.base,
            pr["number"],
            name,
            pr["head"],
            comment(reason, run.scan),
            run.machine_token,
            send=run.send,
        )
    except deliver.CloseFailed as error:
        why = (
            "its closing comment was posted, but closing it failed, so it is still open"
            if error.commented
            else "closing it failed"
        )
        return NOT_CLOSED, _redacted(f"{why}: {error}", run)
    except deliver.DeliveryError as error:
        return NOT_CLOSED, _redacted(f"closing it failed: {error}", run)
    return CLOSED, reason


def _at_or_before(checkout: Path, commit: str, scanned: str) -> bool:
    """Whether a commit is the scanned commit or one of its ancestors."""
    if commit == scanned:
        return True
    try:
        _git("merge-base", "--is-ancestor", commit, scanned, cwd=checkout)
    except SubjectError:
        return False
    return True


def _redacted(message: str, run: Run) -> str:
    return deliver.redact(message, *run.tokens())


def unknowns(scan: dict[str, Any], kept: branch.Found) -> list[str]:
    """What the scan couldn't establish that could have kept the unit selected."""
    deps = [t["dependency"] for t in kept.targets]
    selection = scan["selection"]
    found = []
    for report in selection["not_prepared"]:
        if report["kind"] != NOT_EVALUATED or report["reason"] not in kept.reasons:
            continue
        named = _named(report)
        if not named or named & set(deps):
            found.append(
                f"the scan couldn't evaluate a {report['reason']} reason: {report['detail']}"
            )
    entries = {entry["id"]: entry for entry in scan["inventory"]}
    # A file the scan couldn't parse, or didn't read at all (Renovate may skip one it normally
    # reads), could still declare a missing dependency. An unpinned install's line can't: it
    # has no version, so it never declares a unit's dependency.
    unparsed = [gap["subject"] for gap in scan["gaps"] if gap["kind"] == "unparseable_source"]
    unread = [
        gap["subject"]
        for gap in scan["gaps"]
        if gap["kind"] == "unsupported_source" and not _LINE.search(gap["subject"])
    ]
    for dep in deps:
        entry = entries.get(dep)
        if entry is None and (unparsed or unread):
            files = [f"couldn't parse {', '.join(unparsed)}"] if unparsed else []
            files += [f"didn't read {', '.join(unread)}"] if unread else []
            found.append(f"{dep} isn't in the scan, which {' and '.join(files)}")
        # A lookup the policy skipped isn't unknown: it means the policy allows no update, so
        # there is no in-scope update, as gone_reason says.
        elif entry is not None and (entry.get("lookup") or {}).get("state") == "unknown":
            found.append(f"the lookup of {dep} failed")
        elif entry is not None and entry.get("current") is None:
            found.append(f"the version of {dep} on the scanned commit isn't known")
    return found


def _named(report: dict[str, Any]) -> set[str]:
    """The dependencies a report of the selection names, if it names any."""
    if "dependency" in report:
        return {report["dependency"]}
    return set(report.get("dependencies", []))


def gone_reason(scan: dict[str, Any], kept: branch.Found, base: str) -> str:
    """Why the unit is no longer selected, for each of its dependencies, from the scan."""
    in_units = {
        t["dependency"]: unit["name"]
        for unit in scan["selection"]["units"]
        for t in unit["targets"]
    }
    reported: dict[str, list[str]] = {}
    for report in scan["selection"]["not_prepared"]:
        if report["kind"] in REPORTED:
            for dep in _named(report):
                reported.setdefault(dep, []).append(report["kind"])
    entries = {entry["id"]: entry for entry in scan["inventory"]}
    parts = []
    for target in kept.targets:
        dep = target["dependency"]
        entry = entries.get(dep)
        if dep in in_units:
            parts.append(f"{dep} is now in the unit {in_units[dep]}")
        elif entry is None:
            parts.append(f"{dep} is no longer declared on {base}")
        elif entry["current"] == target["version"]:
            parts.append(f"{dep} is already at the target {target['version']} on {base}")
        elif entry["current"] != target["current"]:
            parts.append(f"{dep} is at {entry['current']} on {base}, no longer {target['current']}")
        elif dep in reported:
            kind = min(reported[dep], key=KINDS.index)
            parts.append(f"{dep}: {REPORTED[kind]}")
        else:
            parts.append(f"{dep}: {UNSELECTED[kept.reasons[0]].format(base=base)}")
    return "no longer selected: " + "; ".join(parts)


def comment(reason: str, scan: dict[str, Any]) -> str:
    """The closing comment, with every value from upstream or the subject escaped."""
    subject = scan["subject"]
    return (
        f"Closed by the SDLC system after a scan of {text(subject['repository'])} at "
        f"{text(subject['commit'])}. Its unit is {text(reason)}.\n\n"
        "A later run opens a new PR if the unit is selected again.\n"
    )
