"""Keep a found group that still holds, or carry it onto a new scanned commit."""

from pathlib import Path
from typing import Any

from sdlc import (
    agent,
    check,
    footprint,
    integration_branch,
)
from sdlc.branch import _changed, _message
from sdlc.prepare.reasons import (
    CHECK_FAILED,
    CHECK_UNKNOWN,
    INTEGRATED,
    VERIFY_UNKNOWN,
    VERIFY_UNKNOWN_DETAIL,
)
from sdlc.prepare.relocate import relocated
from sdlc.prepare.run import Run, _start, _State, _targets
from sdlc.prepare.unit import _check, _hold, _picked, _stamp, _unread_failure, _verify, review
from sdlc.subject import _git


def _keep(entry: dict[str, Any], group: integration_branch.Group, state: _State) -> dict[str, Any]:
    """The unit keeps its group from the branch found for the same scanned commit, without
    checking or verifying it again: its steps, derived targets and review reasons are those
    its trailers hold, which the host wrote from its own check (decision 7)."""
    state.kept += 1
    kept = entry | {
        "outcome": INTEGRATED,
        "joined": "kept",
        "built_on": state.built_on,
        "steps": group.steps,
    }
    # The reasons this run knows of itself (breaking, the agent's steps, pseudo-versions) are
    # always given, whatever the trailers say; the check's come from the trailers.
    kept["review"] = integration_branch.canonical_review([*group.review, *review(kept)])
    if group.derived:
        kept["derived_targets"] = group.derived
    state.built_on = group.top
    return kept


def _carry(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    group: integration_branch.Group,
    lease: str | None,
    state: _State,
) -> dict[str, Any] | None:
    """Carry the unit's group from a branch found for an earlier scanned commit onto the state
    so far: its commits picked in order, each stamped for the new scanned commit, then the
    change checked and verified as a new one, keeping its repair and getting no other
    (decision 7). Every commit but the top keeps the derived targets and review reasons its
    trailers held; the top's come from this run's check. None when it can't be carried: a
    commit doesn't apply cleanly or comes out empty, or the change fails its check or
    verification; the unit is then built from scratch. An unknown verification leaves the
    unit out, and a host the proxy refused holds it, as for a change built this run."""
    built_on = state.built_on
    targets = _targets(unit)
    run.progress("carrying its group onto the state so far", unit["name"])
    _start(checkout, built_on)
    olds = [integration_branch.parse(_message(checkout, c)) for c in group.commits]
    steps: list[dict[str, Any]] = []
    picked: list[tuple[str, str]] = []  # each agent step's commit, with the one it is on
    below = built_on
    for i, (commit, old) in enumerate(zip(group.commits, olds, strict=True)):
        if i:
            below = _git("rev-parse", "HEAD", cwd=checkout).strip()
        if not _picked(checkout, commit, run.identity):
            _start(checkout, built_on)
            return None
        head = _git("rev-parse", "HEAD", cwd=checkout).strip()
        steps.append(old["step"] | {"this_run": False, "changed_files": _changed(checkout, head)})
        if old["step"]["kind"] == "agent":
            picked.append((below, head))
        if i < len(olds) - 1:
            integration_branch.stamp(
                checkout,
                entry["name"],
                old["step"],
                below,
                state.scanned,
                targets,
                unit["reasons"],
                old["derived"],
                old["review"],
                identity=run.identity,
            )
    entry = entry | {"built_on": built_on, "steps": steps}
    # Judged by the copy-back's rules before the check, with the derived targets its trailers
    # hold, so that the inventory stage never runs on a step the rules refuse.
    if _refused_again(checkout, run, unit, group.derived, picked, state.scanned, built_on):
        _start(checkout, built_on)
        return None
    checked = _check(checkout, run, built_on, targets, unit=unit)
    if checked["result"] != check.PASSED:
        if not any(f["kind"] != check.UNKNOWN for f in checked["failures"]):
            # Unknown isn't a failure: the unit is left out of this run, and nothing of the
            # group is built again.
            detail = CHECK_UNKNOWN.format(failures=len(checked["failures"]))
            return entry | {
                "outcome": CHECK_FAILED,
                "check": checked,
                "stopped": {"detail": detail},
            }
        _start(checkout, built_on)
        return None
    # The check works the derived targets out on the new commit: judged again by those when
    # they differ, since they widen the footprint and the lines held files may change on.
    if not _same_derived(checked["derived_targets"], group.derived) and _refused_again(
        checkout, run, unit, checked["derived_targets"], picked, state.scanned, built_on
    ):
        _start(checkout, built_on)
        return None
    entry["check"] = checked
    _stamp(checkout, entry, steps[-1], below, checked, state.scanned, run.identity)
    inventory, _ = relocated(checkout, state.scanned, built_on, run.scan["inventory"])
    entry["verification"] = _verify(checkout, run, built_on, checked, unit, inventory)
    verified = entry["verification"]
    if verified["refused_hosts"]:
        return _hold(checkout, run, entry, unit, lease, "verification")
    if verified["result"] == "unknown":
        return entry | {"outcome": VERIFY_UNKNOWN, "stopped": {"detail": VERIFY_UNKNOWN_DETAIL}}
    if verified["refused_hosts"] is None:
        return _unread_failure(entry)
    if verified["result"] != "passed":
        _start(checkout, built_on)
        return None
    carried = entry | {"outcome": INTEGRATED, "joined": "carried", "review": review(entry)}
    state.built_on = _git("rev-parse", "HEAD", cwd=checkout).strip()
    return carried


def _same_derived(derived: list[dict[str, Any]], held: list[dict[str, Any]]) -> bool:
    """Whether the check's derived targets are those a group's trailers hold (canonical)."""
    try:
        return integration_branch.canonical_derived(derived) == held
    except ValueError:
        return False


def _refused_again(
    checkout: Path,
    run: Run,
    unit: dict[str, Any],
    derived: list[dict[str, Any]],
    picked: list[tuple[str, str]],
    scanned: str,
    built_on: str,
) -> bool:
    """Whether a carried agent step breaks a rule the copy-back judges what the agent leaves
    by, judged again on the commit it is now built on (decision 15, `agent.judge_commit`): its
    footprint, with its derived targets' files, and the protected paths; the files held to its
    targets' lines, which on the new commit may be more, such as a project that has become a
    test project; ordinary project files; an import of `testing`; the workflow rule; the files
    that steer git; and the modes. The applier's steps are held by the check."""
    if not picked:
        return False
    allowed = footprint.of_units([unit], run.scan, run.verification_policy)
    # As the copy-back judged it: with the lines where they are below the unit's change.
    inventory, _ = relocated(checkout, scanned, built_on, run.scan["inventory"])
    for parent, commit in picked:
        why = agent.judge_commit(
            checkout,
            parent,
            commit,
            _targets(unit),
            derived,
            inventory,
            allowed,
        )
        if why is not None:
            return True
    return False
