"""Repair a failed integration once, as a group of its own, and keep or carry that repair."""

from pathlib import Path
from typing import Any

from sdlc import (
    agent,
    check,
    footprint,
    fork_ci,
    integration_branch,
)
from sdlc import repair as repairing
from sdlc.branch import _changed, _message
from sdlc.prepare.fork import _not_started, _pushed
from sdlc.prepare.reasons import (
    INTEGRATED,
    INTEGRATION_NOT_GIVEN,
    INTEGRATION_UNITS_SPENT,
    REFUSALS_UNKNOWN_DETAIL,
    REPAIR_CHECK_FAILED,
    REPAIR_HOSTS,
    REPAIR_NOT_CARRIED,
    REPAIR_UNKNOWN,
    REPAIR_UNREAD_FAILURE,
    REPAIR_VERIFY_FAILED,
    REPAIRED,
    STEP_USD,
    TIP_NOT_ON_FORK,
    UNEXPECTED_REPAIR,
)
from sdlc.prepare.relocate import _diff, relocated
from sdlc.prepare.run import Run, _start, _State
from sdlc.prepare.unit import _check, _picked, _verify
from sdlc.subject import _git


def _groups(checkout: Path, scanned: str, tip: str) -> list[dict[str, Any]]:
    """The groups of the integration this run built, from the scanned commit up."""
    if tip == scanned:
        return []
    built = integration_branch.read_at(checkout, tip)
    if not isinstance(built, integration_branch.Integration):
        raise RuntimeError(f"the integration this run built can't be read: {built.why}")
    return [g.record() for g in built.groups]


def _found_repair(
    checkout: Path, run: Run, state: _State, entries: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The integration repair at the top of the branch found on the fork, when the run keeps
    or carries it: kept when every unit below it was kept for the same scanned commit, and
    carried, then checked and verified, when every unit below it was carried onto a new one
    (decision 7). Any other unit list drops it, unrecorded. Returns its record, or None."""
    found = state.found
    if found is None or len(found.groups) < 2 or found.groups[-1].unit != integration_branch.NAME:
        return None
    if state.culprit == integration_branch.NAME:
        return None  # the search blamed it
    group, below = found.groups[-1], found.groups[:-1]
    kept = found.base == state.scanned
    if integration_branch.reusable(group, kept=kept, identity=state.identity):
        return None  # dropped, and repaired again if CI fails
    joined = [e for e in entries if e["outcome"] == INTEGRATED]
    if [e["name"] for e in joined] != [g.unit for g in below]:
        return None
    if found.base == state.scanned:
        if state.kept != len(below) or state.built_on != below[-1].top:
            return None
        state.built_on = group.top
        return {"state": "passed", "joined": "kept", "step": group.steps[0]}
    if any(e["joined"] != "carried" for e in joined):
        return None
    try:
        return _carry_repair(checkout, run, state, group, joined)
    except Exception as error:  # recorded for the repair, and the run fails
        run.unexpected.append(integration_branch.NAME)
        _start(checkout, state.built_on)
        detail = UNEXPECTED_REPAIR.format(error=type(error).__name__)
        return {"state": "not_remembered", "step": group.steps[0], "detail": detail}


def _carry_repair(
    checkout: Path,
    run: Run,
    state: _State,
    group: integration_branch.Group,
    joined: list[dict[str, Any]],
) -> dict[str, Any]:
    """Carry the integration repair onto the carried units: picked, stamped for the new scanned
    commit, checked against the commit below it and verified as a new change, without the
    agent. A repair that can't be carried leaves nothing on the branch; an unknown result
    leaves nothing either, and isn't remembered."""
    built_on = state.built_on
    step = group.steps[0]
    _start(checkout, built_on)
    old = integration_branch.parse(_message(checkout, group.commits[0]))
    if not _picked(checkout, group.commits[0], run.identity):
        _start(checkout, built_on)
        return _not_carried(step, "it doesn't apply cleanly")
    head = _git("rev-parse", "HEAD", cwd=checkout).strip()
    step = old["step"] | {"this_run": False, "changed_files": _changed(checkout, head)}
    carried: dict[str, Any] = {"step": step}
    # Judged again by the copy-back's rules, on the commit it is now built on (decision 15),
    # before the check, so that the inventory stage never runs on a step the rules refuse.
    inventory, _ = relocated(checkout, state.scanned, built_on, run.scan["inventory"])
    allowed = _repair_footprint(run, joined)
    if agent.judge_commit(checkout, built_on, head, [], [], inventory, allowed) is not None:
        _start(checkout, built_on)
        return _not_carried(step, "the copy-back's rules refuse it on the units below it")
    checked = _check(checkout, run, built_on, [], integration=True)
    carried["check"] = checked
    if checked["result"] != check.PASSED:
        _start(checkout, built_on)
        if not any(f["kind"] != check.UNKNOWN for f in checked["failures"]):
            detail = REPAIR_UNKNOWN.format(what="check")
            return carried | {"state": "not_remembered", "detail": detail}
        kinds = ", ".join(sorted({f["kind"] for f in checked["failures"]}))
        return carried | _not_carried(step, REPAIR_CHECK_FAILED.format(kinds=kinds))
    _stamp_repair(checkout, step, built_on, checked, state.scanned, run.identity)
    carried["verification"] = _verify(
        checkout, run, built_on, checked, {"targets": []}, run.scan["inventory"]
    )
    judged = _judged(carried["verification"])
    if judged is not None:
        _start(checkout, built_on)
        state_, detail = judged
        if state_ == "failed":
            detail = REPAIR_NOT_CARRIED.format(why=detail)
        return carried | {"state": state_, "detail": detail}
    state.built_on = _git("rev-parse", "HEAD", cwd=checkout).strip()
    return carried | {"state": "passed", "joined": "carried"}


def _not_carried(step: dict[str, Any], why: str) -> dict[str, Any]:
    return {"state": "failed", "step": step, "detail": REPAIR_NOT_CARRIED.format(why=why)}


def _judged(verified: dict[str, Any]) -> tuple[str, str] | None:
    """The integration repair's state and detail from its verification, or None when it
    passed. A host the proxy refused fails it; a log that couldn't be read leaves it unknown,
    as does an unknown result."""
    if verified["refused_hosts"]:
        hosts = ", ".join(verified["refused_hosts"])
        return "failed", REPAIR_HOSTS.format(hosts=hosts, where="verification")
    if verified["result"] == "unknown":
        return "not_remembered", REPAIR_UNKNOWN.format(what="verification")
    if verified["refused_hosts"] is None:
        return "not_remembered", REPAIR_UNREAD_FAILURE
    if verified["result"] != "passed":
        commands = [c["name"] for c in verified["commands"] if c["state"] == "failed"]
        return "failed", REPAIR_VERIFY_FAILED.format(commands=", ".join(commands))
    return None


def _repair_footprint(run: Run, joined: list[dict[str, Any]]) -> footprint.Footprint:
    """Where the integration repair may write: the units' below it together, with their derived
    targets' declarations (`footprint.of_units`)."""
    names = {e["name"] for e in joined}
    units = [u for u in run.scan["selection"]["units"] if u["name"] in names]
    derived = [
        d
        for e in joined
        for d in e.get("derived_targets") or (e.get("check") or {}).get("derived_targets") or []
    ]
    return footprint.of_units(units, run.scan, run.verification_policy, derived)


def _stamp_repair(
    checkout: Path,
    step: dict[str, Any],
    below: str,
    checked: dict[str, Any],
    scanned: str,
    identity: tuple[str, str],
) -> None:
    """Stamp the integration repair's commit with its group's trailers, from its check."""
    reasons = [{"kind": "agent"}, *({"kind": "path", "path": p} for p in checked["review_paths"])]
    integration_branch.stamp(
        checkout,
        integration_branch.NAME,
        step,
        below,
        scanned,
        [],
        [],
        [],
        integration_branch.canonical_review(reasons),
        identity=identity,
    )


def _repair_integration(
    checkout: Path,
    run: Run,
    entries: list[dict[str, Any]],
    integration: dict[str, Any],
    check_runs: list[dict[str, Any]],
    repair: dict[str, Any],
) -> dict[str, Any]:
    """The integration's one repair, when its CI definitely failed on a readable check that
    isn't pre-existing and the branch carries no repair (decision 9): the agent gets those
    checks' output and the others by name and group, works on the tip within the units'
    footprint together, and its change is checked (no dependency may change) and verified,
    then pushed, so that CI runs again. A repair that fails leaves nothing on the branch.
    Returns what changes in the record's integration: nothing when no repair is due. `repair`
    is filled in as the attempt goes, so that an error nothing expected leaves what it got to."""
    ci, groups = integration.get("ci"), integration["groups"]
    if ci is None or ci["state"] != "failed" or groups[-1]["unit"] == integration_branch.NAME:
        return {}
    eligible = set(fork_ci.repairable(ci))
    # The checks whose output the agent gets, as many as the prompt holds; the others go by
    # name and group.
    given = [r for r in check_runs if r["name"] in eligible and r["conclusion"] in fork_ci.FAILED][
        : repairing.MAX_CHECKS
    ]
    if not given:
        return {}
    shown = {r["name"] for r in given}
    repair["failed_checks"] = [r["name"] for r in given]
    withheld = run.withheld(integration_branch.NAME, INTEGRATION_NOT_GIVEN, INTEGRATION_UNITS_SPENT)
    if withheld is not None:
        deferred = {"state": "deferred", "detail": withheld.why}
        return {"repair": repair | deferred | withheld.recorded()}
    tip, scanned = integration["tip"], integration["scanned"]
    joined = [e for e in entries if e["outcome"] == INTEGRATED]
    inventory, _ = relocated(checkout, scanned, tip, run.scan["inventory"])
    output, read = repairing.failed_output(
        run.fork.repository,
        given,
        run.read_token,
        get=run.get,
        tokens=run.tokens(),
    )
    _start(checkout, tip)
    failure = {
        "failed_checks": output,
        "output": read,
        "other_failed_checks": [
            {"name": c["name"], "group": fork_ci.group_of(c)}
            for c in ci["failed_checks"]
            if c["name"] not in shown
        ],
        "diff": _diff(checkout, scanned),
    }
    budget = run.budget()
    log = run.start_agent(integration_branch.NAME, "integration-repair", "agent repairing its CI")
    made = agent.repair_integration(
        checkout,
        [e["name"] for e in joined],
        inventory,
        tip,
        failure,
        token=run.claude_token,
        footprint=_repair_footprint(run, joined),
        policy=run.verification_policy,
        known_tokens=run.tokens(),
        runner=run.counted_runner,
        budget_usd=budget if budget is not None else STEP_USD,
        log=log,
    )
    run.spend(made.step)
    if made.step is None:  # the agent didn't run
        return {"repair": repair | {"state": "not_run", "detail": made.stopped.stopped["detail"]}}
    step = repair["step"] = made.step
    stopped = _repair_stopped(made)
    if stopped is not None:
        _start(checkout, tip)
        return {"repair": repair | {"state": stopped[0], "detail": stopped[1]}}
    checked = repair["check"] = _check(checkout, run, tip, [], integration=True)
    if checked["result"] != check.PASSED:
        _start(checkout, tip)
        if not any(f["kind"] != check.UNKNOWN for f in checked["failures"]):
            detail = REPAIR_UNKNOWN.format(what="check")
            return {"repair": repair | {"state": "not_remembered", "detail": detail}}
        kinds = ", ".join(sorted({f["kind"] for f in checked["failures"]}))
        detail = REPAIR_CHECK_FAILED.format(kinds=kinds)
        return {"repair": repair | {"state": "failed", "detail": detail}}
    _stamp_repair(checkout, step, tip, checked, scanned, run.identity)
    repair["verification"] = _verify(checkout, run, tip, checked, {"targets": []}, inventory)
    judged = _judged(repair["verification"])
    if judged is not None:
        _start(checkout, tip)
        return {"repair": repair | {"state": judged[0], "detail": judged[1]}}
    repaired = _git("rev-parse", "HEAD", cwd=checkout).strip()
    changed: dict[str, Any] = {
        "repair": repair | {"state": "passed", "joined": "built"},
        "tip": repaired,
        "groups": _groups(checkout, scanned, repaired),
    }
    if not run.recheck(checkout, repaired):
        push = {"state": "not_attempted"}
    else:
        push = _pushed(checkout, run, integration_branch.BRANCH, repaired, tip, "integration")
    changed["push"] = push
    if push["state"] == "pushed":
        changed["dry_run"] = _not_started(REPAIRED)
    else:
        changed["dry_run"] = _not_started(
            TIP_NOT_ON_FORK.format(push=push["state"].replace("_", " "))
        )
    return changed


def _repair_stopped(made: agent.Applied | agent.Refused) -> tuple[str, str] | None:
    """The integration repair's state and detail when its agent step stops it, or None: a
    proxy log that couldn't be read leaves it unknown whatever else failed, a host the proxy
    refused fails it, and a refused attempt fails it unless it may be transient."""
    hosts = made.step["refused_hosts"]
    if hosts is None:
        return "not_remembered", REFUSALS_UNKNOWN_DETAIL
    if hosts:
        return "failed", REPAIR_HOSTS.format(hosts=", ".join(hosts), where="agent step")
    if isinstance(made, agent.Applied):
        return None
    why = made.stopped.stopped["detail"]
    if "failed" not in made.step:  # may be transient
        return "not_remembered", why
    return "failed", f"the repair failed: {why}"
