"""The search for the unit that breaks the integration's CI (integrated-release, design
decision 9): pure functions of CI results on fixed commits, and the stages that act on them.

The failing set is the tip's failed checks that aren't pre-existing on the scanned commit. Each
prefix of the branch, the top of a group, is judged against it from its own commit's CI: it
fails when one of the set failed there, passes when each passed, was skipped or didn't run in a
CI that completed, is pending while CI runs, untested when its commit has no check runs, and
unknown when its CI couldn't be read. The scanned commit passes the set, since none of it is
pre-existing.

The search takes the lowest failing prefix and the highest passing one below it. When they are
adjacent, the group at the top of the failing one is the culprit. Otherwise the prefix halfway
between them is tested, by moving `sdlc/trial` to it, unless a prefix between them is still
pending, or its CI couldn't be read. The search keeps no state of its own: GitHub keeps each
commit's check runs, so the same CI results always give the same next step.

The search's stages of a prepare run are here too: planning it from the branch's prefixes
(`_search_plan`), leaving out the culprit (`_blamed`), and moving `sdlc/trial` with its PR
inside the fork (`_searched`).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sdlc import (
    branch,
    ci,
    deliver,
    fork_ci,
    integration_branch,
)
from sdlc.prepare.fork import _classified, _fork_pr_of
from sdlc.prepare.reasons import (
    CI_BLAMED,
    CI_FAILED,
    PREFIX_UNREAD,
    REPAIR_SEARCH,
    SCAN_UNREAD,
    TRIAL,
    TRIAL_NOT_MOVED,
    TRIAL_UNREAD,
)
from sdlc.prepare.run import Run, _detail, _State
from sdlc.prepare.unit import _mark
from sdlc.prepare_record import (
    ACTIONS_APP,
    DETAIL_LENGTH,
    FAILED,
)
from sdlc.subject import SubjectError

PASSES = "passes"
FAILS = "fails"
PENDING = "pending"
UNKNOWN = "unknown"
UNTESTED = "untested"

FOUND = "found"
TESTING = "testing"


def failing_set(ci_record: dict[str, Any]) -> list[str]:
    """The tip's failed checks that aren't pre-existing, in the record's order."""
    return [c["name"] for c in ci_record.get("failed_checks", []) if c["base"] != "pre_existing"]


def result(
    read: dict[str, Any], failing: list[str], actions: set[str] | frozenset = frozenset()
) -> str:
    """A prefix's result against the failing set, from its commit's CI as `ci.read` gives it
    (the latest run of each name). `actions` are the failing checks the tip ran as GitHub
    Actions jobs: one of those absent from a CI that completed didn't run, as a path-gated job,
    and passes; another app's check may report later, so its absence leaves the prefix
    untested."""
    runs = read["check_runs"]
    if read["state"] == "unknown" and not runs and ci.NO_RUNS not in read.get("reason", ""):
        return UNKNOWN  # its CI couldn't be read
    named = {r["name"]: r for r in runs if r["name"] in failing}
    if any(r["conclusion"] in FAILED for r in named.values()):
        return FAILS
    if (
        read.get("workflows_running")
        or read.get("awaiting_approval")
        or any(r["status"] != "completed" for r in named.values())
    ):
        return PENDING
    if not runs or any(n not in named and n not in actions for n in failing):
        return UNTESTED
    return PASSES


@dataclass(frozen=True)
class Step:
    """What the search does next: `found` with the culprit's index among the prefixes,
    `testing` with the index of the prefix to test, `pending` with the index of the one still
    running, or `unknown`."""

    state: str
    index: int | None = None


def next_step(results: list[str], trial: int | None) -> Step:
    """The search's next step from the prefixes' results, from the bottom, the last the tip's,
    which fails; `trial` is the index of the prefix `sdlc/trial` is at, None when it is at
    none of them."""
    failing = results.index(FAILS)
    passing = max((i for i in range(failing) if results[i] == PASSES), default=-1)
    if failing == passing + 1:
        return Step(FOUND, failing)
    between = range(passing + 1, failing)
    running = [i for i in between if results[i] == PENDING]
    if running:
        return Step(PENDING, running[0])
    if any(results[i] == UNKNOWN for i in between):
        return Step(UNKNOWN)
    # Halfway, counting the scanned commit as the prefix below the first group.
    middle = (passing + 1 + failing + 1) // 2 - 1
    if trial == middle and results[middle] == UNTESTED:
        return Step(PENDING, middle)  # moved there, and CI hasn't reported yet
    return Step(TESTING, middle)


@dataclass
class _Plan:
    """Where the search stands at the start of the run, on the branch found on the fork for
    the same scanned commit: the failing set, each prefix with its result, the next step, and
    sdlc/trial's head as read."""

    tip: str
    failing: list[str]
    prefixes: list[dict[str, Any]]
    step: Step
    trial: str | None
    reason: str | None = None


def _search_plan(
    checkout: Path, run: Run, found: integration_branch.Integration | None
) -> _Plan | None:
    """The search on the branch found on the fork (decision 9), or None when there is none:
    the found tip's CI must have failed on checks that aren't pre-existing, and the branch
    carry the integration repair, or a search be under way (sdlc/trial at one of its
    prefixes), or no repair be possible (no readable failure that isn't pre-existing). The
    repair goes first otherwise. A branch found for an earlier scanned commit is built again,
    and its CI says nothing of the new one."""
    if found is None or found.base != run.scan["subject"]["commit"]:
        return None
    read, _, _ = fork_ci.read_ci(run.fork.repository, found.tip, run.read_token, get=run.get)
    if read["state"] != "failed":
        return None
    ci_record = _classified(run, read)
    failing = failing_set(ci_record)
    if not failing:
        return None  # only pre-existing failures: they block, and start nothing
    tops = found.prefixes
    units = [g.unit for g in found.groups]

    def prefixes(results: list[str]) -> list[dict[str, Any]]:
        return [
            {"unit": u, "commit": c, "result": r}
            for u, c, r in zip(units, tops, results, strict=True)
        ]

    repaired = units[-1] == integration_branch.NAME
    due = repaired or not fork_ci.repairable(ci_record)
    unread = [UNKNOWN] * (len(tops) - 1) + [FAILS]
    try:
        trial = branch.fork_head(checkout, run.fork.url, TRIAL)
    except SubjectError as error:
        if due:
            trial = None
        else:  # whether a search is under way, which stops the repair, isn't known
            reason = _detail(TRIAL_UNREAD.format(error=error), run)
            unknown = Step(UNKNOWN)
            return _Plan(found.tip, failing, prefixes(unread), unknown, None, reason)
    if not (due or trial in tops):
        return None
    if ci_record.get("base", {}).get("state") == "unknown":
        # The scanned commit counts as passing the failing checks only as far as its CI says
        # they aren't pre-existing: unread, nothing below the first prefix is known.
        unknown = Step(UNKNOWN)
        return _Plan(found.tip, failing, prefixes(unread), unknown, trial, SCAN_UNREAD)
    actions = {r["name"] for r in ci_record["check_runs"] if r.get("app") == ACTIONS_APP}
    results = []
    for top in tops[:-1]:
        prefix, _, _ = fork_ci.read_ci(run.fork.repository, top, run.read_token, get=run.get)
        results.append(result(prefix, failing, actions))
    results.append(FAILS)  # the tip, which failed them
    step = next_step(results, tops.index(trial) if trial in tops else None)
    reason = PREFIX_UNREAD if step.state == UNKNOWN else None
    return _Plan(found.tip, failing, prefixes(results), step, trial, reason)


def _blamed(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    lease: str | None,
    state: _State,
) -> dict[str, Any]:
    """The unit the search blamed for breaking CI: left out with a marker naming the failing
    checks, its group as the branch found on the fork holds it (decision 9). The units above it
    are built again without it."""
    groups = state.found.groups if state.found is not None else []
    index = next(i for i, g in enumerate(groups) if g.unit == entry["name"])
    failing = state.failing
    entry = entry | {
        "outcome": CI_FAILED,
        "built_on": groups[index - 1].top if index else state.scanned,
        "steps": groups[index].steps,
        "stopped": {"detail": CI_BLAMED.format(checks=", ".join(failing))},
    }
    return _mark(checkout, run, entry, unit, lease, checks=failing)


def _searched(
    checkout: Path,
    run: Run,
    plan: _Plan | None,
    integration: dict[str, Any],
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    """The search's record and its move of sdlc/trial, at the end of the run. A culprit is
    recorded once it was left out; a step on the found branch only while the run left that
    branch as it was. Whenever the integration's tip is replaced, sdlc/trial goes back to the
    scanned commit, so that a later failure gets the repair first; when the repair was blamed,
    it goes to the new tip instead, so that the search goes on among the units without a second
    repair. A repair that failed this run moves sdlc/trial to the tip, and the next run starts
    the search."""
    scanned = run.scan["subject"]["commit"]
    pushed = integration["push"]["state"] == "pushed"
    changed: dict[str, Any] = {}
    repair = integration.get("repair", {})
    if plan is None:
        trial = _trial_head(checkout, run)
        if repair.get("state") == "failed" and repair.get("step", {}).get("this_run"):
            moved = _move_trial(checkout, run, integration["tip"], trial, test=False)
            if moved is None:
                changed["repair"] = repair | {
                    "detail": REPAIR_SEARCH.format(detail=repair["detail"])[:DETAIL_LENGTH]
                }
        elif pushed and trial not in (None, scanned):
            _move_trial(checkout, run, scanned, trial, test=False)
        return changed
    record: dict[str, Any] = {
        "state": plan.step.state,
        "failing_checks": plan.failing,
        "prefixes": plan.prefixes,
    }
    if plan.step.state == FOUND:
        culprit = plan.prefixes[plan.step.index]["unit"]
        blamed = culprit == integration_branch.NAME or any(
            e["name"] == culprit and e["outcome"] == CI_FAILED for e in entries
        )
        if pushed:
            to = integration["tip"] if culprit == integration_branch.NAME else scanned
            _move_trial(checkout, run, to, plan.trial, test=False)
        return {"search": record | {"culprit": culprit}} if blamed else {}
    if integration["tip"] != plan.tip:
        if pushed and plan.trial not in (None, scanned):
            _move_trial(checkout, run, scanned, plan.trial, test=False)
        return {}  # the branch it searched was replaced
    if plan.step.state == UNKNOWN:
        return {"search": record | {"reason": plan.reason or PREFIX_UNREAD}}
    record["testing"] = plan.prefixes[plan.step.index]
    if plan.step.state == PENDING:
        if record["testing"]["result"] == UNTESTED:
            # Moved there, and no CI yet: its PR inside the fork may never have been opened.
            opened = _fork_pr_of(run, TRIAL)
            return {"search": record | {"trial_pr": opened}}
        return {"search": record}
    why = _move_trial(checkout, run, record["testing"]["commit"], plan.trial, test=True)
    if isinstance(why, str):
        return {"search": record | {"state": UNKNOWN, "reason": why}}
    return {"search": record | ({"trial_pr": why} if why is not None else {})}


def _trial_head(checkout: Path, run: Run) -> str | None:
    """sdlc/trial's head on the fork, None when it is absent or can't be read."""
    try:
        return branch.fork_head(checkout, run.fork.url, TRIAL)
    except SubjectError:
        return None


def _move_trial(
    checkout: Path, run: Run, to: str, lease: str | None, *, test: bool
) -> dict[str, Any] | str | None:
    """Move sdlc/trial to `to` on the fork in place of `lease`. To test a prefix, the guard is
    checked again for its workflow files, and the PR inside the fork from sdlc/trial into
    sdlc/base runs CI on it; returns that PR's state. Otherwise its PR is closed first, so that
    no CI runs. Returns why it couldn't be moved, or None."""
    if not run.may_push():
        return TRIAL_NOT_MOVED.format(error="the fork's guard isn't met")
    try:
        if not test:
            deliver.close_fork_pr(run.verified_fork(), TRIAL, run.machine_token, send=run.send)
        if to != run.scan["subject"]["commit"] and not run.recheck(checkout, to):
            return TRIAL_NOT_MOVED.format(error="the fork's guard isn't met for its workflows")
        if to != lease:
            run.push(checkout, TRIAL, to, lease)
        if not test:
            return None
        link, action = run.open_fork_pr(TRIAL)
    except deliver.PushRefused as error:
        run.unexpected.append(integration_branch.NAME)
        return _detail(TRIAL_NOT_MOVED.format(error=error), run)
    except deliver.DeliveryError as error:
        return _detail(TRIAL_NOT_MOVED.format(error=error), run)
    return {"state": action, "pr": link}
