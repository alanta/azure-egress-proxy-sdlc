"""The search for the unit that breaks the integration's CI (integrated-release, design
decision 9), as pure functions of CI results on fixed commits.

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
"""

from dataclasses import dataclass
from typing import Any

from sdlc import ci
from sdlc.prepare_record import FAILED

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
