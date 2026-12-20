"""Build the integration: each unit the scan selected, in its order, applied, checked and
verified on the integration's state so far (integrated-release, design decisions 3, 4 and 6).

In a disposable checkout of the scanned commit, `sdlc/integration` starts at the scanned
commit. For each selected unit, in the selection's order:

- a unit whose last PR the maintainer closed, for the same targets, is left alone
  (`closed.respected`);
- a unit whose marker on `sdlc/<unit>` is for the same scanned commit, targets and reasons
  isn't attempted: it is already attempted, or held (`marker`);
- a unit whose group is at the bottom of the branch the run found on the fork, for the same
  scanned commit, targets and reasons, keeps it without checking or verifying it again; on a
  branch found for an earlier scanned commit, its group is carried: picked onto the state so
  far, its agent steps judged again by the copy-back's rules on the commit each is now built
  on (`agent.judge_commit`), then checked and verified as a new change, and built from scratch
  when it can't be (decision 7, decision 15). A group whose trailers name another version of
  the gate rules (`integration_branch.RULES`) is neither kept nor carried. A branch that can't
  be read keeps nothing;
- a breaking unit the run can't give the agent is deferred, without a marker: beyond
  `--max-agent-units`, not among the units the run names, or with less of the run's agent cap
  left than a step needs (decision 11);
- otherwise its change is made on the state so far, the commit it is built on: by the
  deterministic applier, or by the agent for a breaking unit. The scan's inventory is given
  with each line moved as the earlier units' changes moved it (`relocated`), and the applier
  the Go toolchain's declarations of that commit, with what the earlier units moved;
- the change is checked against the commit it was built on, then verified by the system's own
  commands (`verify`), whatever the agent ran or said. Each commit is stamped with the
  integration branch's trailers (`integration_branch.stamp`) right after its check;
- a check that failed on a reason a repair can address, or a verification that definitely
  failed, gets the unit's one repair by the agent, which is checked and verified in turn;
- a change that passes joins the branch, and the next unit builds on it. One that doesn't is
  left out, and the next unit builds on the state without it. A definite failure is
  remembered by a marker on `sdlc/<unit>` (decision 4); a result that may be transient, an
  unknown verification and an unknown proxy log leave none, so the next run tries again. A
  host the sandbox's proxy refused during the unit's agent steps or verification holds the
  unit for the maintainer, with a marker (decision 11).

The branch is then pushed to the fork when it differs from the fork's, with `sdlc/base` moved
to the scanned commit first. When the fork has the tip, the PR inside the fork from
`sdlc/integration` into `sdlc/base` runs the subject's CI on it; the tip's CI is read with the
read-only token, and once it passed, the release dry run is read, or dispatched when none exists
for the tip (decision 8). When the tip's CI definitely failed on a readable check that isn't
pre-existing, and the branch carries no integration repair, the agent gets one repair of the
whole integration (decision 9): checked against the tip, so that no dependency changes, and
verified, it joins the branch as a group of its own, named `integration`, and is pushed, so that
CI runs again. A repair that fails leaves nothing on the branch. A repair found on the fork is
kept when every unit below it was kept, carried, then checked and verified, when every unit
below it was carried, and dropped otherwise (decision 7).

When CI on the branch found for the same scanned commit still fails after its repair, or no
repair could run, on checks that aren't pre-existing, the search (`search`) reads each prefix's
CI and either tests the prefix halfway between the highest passing and the lowest failing one,
moving `sdlc/trial` to it with its PR inside the fork into `sdlc/base`, or blames the group at
the top of the first failing prefix: a unit is then left out as `ci_failed`, with a marker
naming the checks, and the branch is built without it; the integration repair is dropped. No
repair is made while a search is under way, which `sdlc/trial` at one of the branch's prefixes
says.
Nothing is pushed until the fork's guard is met (`Run.guard`). Every unit ends with an outcome,
and an error nothing here expected is recorded for its unit, by its type only, and the run goes
on with the next unit, on the state without it.

"Decision N" in this package and in `sdlc.search` is design decision N of
`openspec/changes/archive/2026-12-18-integrated-release/design.md`, and "the maintainer's
decision N" item N of its "Decisions the maintainer took". The stages live in their own
modules: `unit` (one unit), `carry` (keep or carry a found group), `fork` (push, CI, dry run,
releasable), `integration_repair`, `sdlc.search` (the search) and `records` (the record);
`run` holds what a run works with, `reasons` its outcomes and reasons, and `relocate` where an
inventory line moved to. docs/code-map.md maps the rest.
"""

from pathlib import Path
from typing import Any

from sdlc import (
    agent,
    check,
    closed,
    deliver,
    footprint,
    integration_branch,
    marker,
    progress,
    release,
    # sdlc.search imports from this package, so its stages are only looked up when called
    # (`search._searched`): importing them by name breaks when sdlc.search is imported first.
    search,
)
from sdlc.apply import Stopped, apply_unit
from sdlc.prepare.carry import _carry, _keep
from sdlc.prepare.fork import (
    _found,
    _held_back,
    _on_fork,
    _push,
    _release_ci,
    _with_release_ci,
    releasable,
)
from sdlc.prepare.integration_repair import _found_repair, _groups, _repair_integration
from sdlc.prepare.reasons import (
    AGENT_NOT_GIVEN,
    AGENT_UNITS_SPENT,
    ALREADY_ATTEMPTED,
    APPLY_FAILED,
    ATTEMPTED,
    BASE_NOT_KEPT,
    CAP_SPENT,
    CI_FAILED,
    CLOSED_BY_MAINTAINER,
    COST_UNKNOWN,
    DEFERRED,
    HELD,
    HELD_MARKER,
    INTEGRATION_NOT_GIVEN,
    LINE_MOVED,
    MARKERS_UNREAD,
    MAX_AGENT_UNITS,
    MINIMUM_USD,
    NOTHING_JOINED,
    RECORD_VERSION,
    REFUSALS_UNKNOWN_DETAIL,
    REPAIR_NOT_GIVEN,
    REPAIRED,
    SCAN_UNREAD,
    STEP_USD,
    UNEXPECTED_REPAIR,
    VERIFY_FAILED_UNREAD,
    WAITS_RELEASE_CI,
)
from sdlc.prepare.records import _evidence, escalations, record
from sdlc.prepare.relocate import _moved_line, _toolchains, relocated
from sdlc.prepare.run import Run, _bounded, _detail, _entry, _start, _State, _targets
from sdlc.prepare.unit import (
    _check,
    _check_failed,
    _hold,
    _mark,
    _refusals_unknown,
    _stamp,
    _verified,
    _verify,
    review,
    stopped_by,
)

# What the CLI and the tests use from here.
__all__ = [
    "AGENT_NOT_GIVEN",
    "BASE_NOT_KEPT",
    "CAP_SPENT",
    "CI_FAILED",
    "COST_UNKNOWN",
    "INTEGRATION_NOT_GIVEN",
    "MAX_AGENT_UNITS",
    "MINIMUM_USD",
    "NOTHING_JOINED",
    "RECORD_VERSION",
    "REFUSALS_UNKNOWN_DETAIL",
    "REPAIRED",
    "REPAIR_NOT_GIVEN",
    "SCAN_UNREAD",
    "VERIFY_FAILED_UNREAD",
    "WAITS_RELEASE_CI",
    "Run",
    "_State",
    "_check",
    "_evidence",
    "_moved_line",
    "apply_unit",
    "escalations",
    "prepare_unit",
    "prepare_units",
    "record",
    "releasable",
    "relocated",
    "review",
]


def prepare_units(checkout: Path, run: Run, entries: list[dict] | None = None) -> dict[str, Any]:
    """Build the integration from the scan's selection and push it, adding each unit's entry
    to `entries` as soon as it is done, and reporting its outcome (`Run.progress`). Returns the
    record's `integration`, with the units in `entries`."""
    entries = [] if entries is None else entries
    scanned = run.scan["subject"]["commit"]
    # Read before anything is pushed, and recorded however the run goes on.
    run.progress("confirming the fork and its guard")
    run.guard(checkout, run.scan["subject"]["commit"])
    found = _found(checkout, run)
    # Without a guard met nothing is pushed, so nothing is built again for its identity.
    identity = run.this_pass.identity if run.may_push() else None
    state = _State(scanned, scanned, found[2], identity=identity)
    plan = search._search_plan(checkout, run, found[2])
    if plan is not None and plan.step.state == search.FOUND:
        state.culprit = plan.prefixes[plan.step.index]["unit"]
        state.failing = plan.failing
    for unit in run.scan["selection"]["units"]:
        try:
            # Each unit that makes a change starts from the state so far (`_start`).
            entry = prepare_unit(checkout, run, unit, state)
        except Exception as error:  # recorded for the unit, and the run fails
            run.unexpected.append(unit["name"])
            entry = stopped_by(unit, error)
        run.progress(entry["outcome"], entry["name"])
        entries.append(_bounded(entry))
    found_repair = _found_repair(checkout, run, state, entries)
    held_back = _held_back(entries, state)
    if found_repair is not None and found_repair["state"] == "not_remembered":
        held_back.append(integration_branch.NAME)  # its carry may pass on the next run
    tip = state.built_on
    push, base_branch = _push(checkout, run, tip, found[:2], held_back)
    integration: dict[str, Any] = {
        "branch": integration_branch.BRANCH,
        "scanned": scanned,
        "found": found[0],
        "tip": tip,
        "groups": _groups(checkout, scanned, tip),
        "guard": run.guard(),
        "push": push,
    }
    if base_branch is not None:
        integration["base_branch"] = base_branch
    if found_repair is not None:
        integration["repair"] = found_repair
    on_fork, check_runs = _on_fork(checkout, run, tip, integration["groups"], push, base_branch)
    integration |= on_fork
    if "repair" not in integration and plan is None:  # no repair while a search is under way
        attempt: dict[str, Any] = {}
        try:
            integration |= _repair_integration(
                checkout, run, entries, integration, check_runs, attempt
            )
        except Exception as error:  # recorded for the repair, and the run fails
            run.unexpected.append(integration_branch.NAME)
            _start(checkout, integration["tip"])
            if "failed_checks" in attempt:  # what the attempt got to, its agent step included
                detail = UNEXPECTED_REPAIR.format(error=type(error).__name__)
                kept = {k: v for k, v in attempt.items() if k not in ("state", "joined")}
                integration["repair"] = kept | {"state": "not_remembered", "detail": detail}
    integration |= search._searched(checkout, run, plan, integration, entries)
    integration["releasable"] = releasable(integration)
    try:
        run.progress("reading the release PR and its CI on the subject")
        try:
            found: Any = release.open_release_pr(run)
        except deliver.DeliveryError as error:
            found = error  # recorded as the release PR's failure
        read, pr_head = _release_ci(run, found, integration)
        integration["releasable"] = releasable(integration, read.get(integration["tip"]))
        delivered = release.deliver_release(
            checkout, run, entries, integration, escalations(entries, integration["guard"]), found
        )
        run.this_pass.release_pr = delivered
    except Exception as error:  # recorded for the release PR, and the run fails
        run.unexpected.append(release.NAME)
        detail = f"an unexpected error: {type(error).__name__}"
        run.this_pass.release_pr = {"action": "failed", "error": detail}
    else:
        try:
            run.this_pass.release_pr = _with_release_ci(run, delivered, pr_head, read)
        except Exception:  # what was delivered stays recorded, and the run fails
            run.unexpected.append(release.NAME)
    return integration


def prepare_unit(checkout: Path, run: Run, unit: dict[str, Any], state: _State) -> dict[str, Any]:
    """Integrate one unit on the state so far, and return its entry. `state.built_on` moves to
    its change when it joins."""
    name = unit["name"]
    entry = _entry(unit)
    targets = _targets(unit)
    run.progress("deciding from the branch", name)

    held = closed.respected(checkout, run.closed_reader(), name, targets)
    if held is not None:
        return entry | {
            "outcome": CLOSED_BY_MAINTAINER,
            "stopped": {"detail": held.detail},
            "closed_pr": held.record(),
        }

    try:
        found = marker.read(checkout, run.fork.url, name)
    except marker.MarkerError as error:
        detail = MARKERS_UNREAD.format(error=_detail(str(error), run))
        return entry | {"outcome": DEFERRED, "stopped": {"detail": detail}}
    earlier = found if isinstance(found, marker.Marker) else None
    lease = found.tip if found is not None else None
    if earlier is not None and earlier.matches(state.scanned, targets, unit["reasons"]):
        if earlier.outcome == HELD:
            detail = HELD_MARKER.format(category=earlier.category)
            return (
                entry
                | {"outcome": HELD, "stopped": {"detail": detail}}
                | {"marker": earlier.record()}
            )
        why = earlier.outcome.replace("_", " ")
        return entry | {
            "outcome": ALREADY_ATTEMPTED,
            "stopped": {"detail": ATTEMPTED.format(why=why)},
            "marker": earlier.record(),
        }

    if name == state.culprit and state.blamable(name, targets, unit["reasons"]):
        return search._blamed(checkout, run, entry, unit, lease, state)
    group = state.keepable(name, targets, unit["reasons"])
    if group is not None:
        return _keep(entry, group, state)
    group = state.carriable(name, targets, unit["reasons"])
    if group is not None:
        carried = _carry(checkout, run, entry, unit, group, lease, state)
        if carried is not None:
            return carried
        entry = _entry(unit)  # it can't be carried: it is built from scratch

    if unit["breaking"]:
        deferred = run.withheld(name, AGENT_NOT_GIVEN, AGENT_UNITS_SPENT)
        if deferred is not None:
            return entry | {"outcome": DEFERRED, "stopped": {"detail": deferred}}

    built_on = state.built_on
    inventory, moved = relocated(checkout, state.scanned, built_on, run.scan["inventory"])
    for target in targets:
        if target["dependency"] in moved:
            file, line = moved[target["dependency"]]
            detail = LINE_MOVED.format(line=line, file=file, dependency=target["dependency"])
            return entry | {
                "outcome": APPLY_FAILED,
                "built_on": built_on,
                "stopped": {"detail": detail, "dependency": target["dependency"]},
            }
    unit_footprint = footprint.of_units([unit], run.scan, run.verification_policy)
    entry["built_on"] = built_on
    _start(checkout, built_on)
    if unit["breaking"]:
        budget = run.budget()
        log = run.start_agent(name, "apply", f"agent applying {progress.goal(targets)}")
        made = agent.apply_unit(
            checkout,
            unit,
            inventory,
            built_on,
            token=run.claude_token,
            footprint=unit_footprint,
            policy=run.verification_policy,
            known_tokens=run.tokens(),
            runner=run.counted_runner,
            budget_usd=budget if budget is not None else STEP_USD,
            log=log,
        )
        if isinstance(made, agent.Refused):
            run.spend(made.step)
            failed = entry | {"outcome": made.stopped.outcome, "stopped": made.stopped.stopped}
            if made.step is None:  # the agent didn't run: nothing to remember
                return failed
            failed["steps"] = [made.step]
            if made.step["refused_hosts"] is None:
                return _refusals_unknown(failed)
            if made.step["refused_hosts"]:
                return _hold(checkout, run, failed, unit, lease, "agent step")
            if "failed" not in made.step:  # may be transient: not remembered
                return failed
            return _mark(checkout, run, failed, unit, lease)
        step = made.step
        run.spend(step)
    else:
        toolchains = _toolchains(checkout, run, built_on)
        run.progress(f"applying {progress.goal(targets)}", name)
        applied = apply_unit(checkout, unit, inventory, built_on, toolchains=toolchains)
        if isinstance(applied, Stopped):
            return entry | {"outcome": applied.outcome, "stopped": applied.stopped}
        step = applied.step
        if applied.derived:
            step = step | {"derived_targets": applied.derived}
    entry["steps"] = [step]
    if step.get("refused_hosts") is None and step["kind"] == "agent":
        return _refusals_unknown(entry)
    if step.get("refused_hosts"):
        return _hold(checkout, run, entry, unit, lease, "agent step")

    checked = _check(checkout, run, built_on, targets, unit=unit)
    _stamp(checkout, entry, step, built_on, checked, state.scanned, run.identity)
    entry["check"] = checked
    if checked["result"] != check.PASSED:
        return _check_failed(checkout, run, entry, unit, inventory, unit_footprint, lease, state)
    verified = _verify(checkout, run, built_on, checked, unit, inventory)
    entry["verification"] = verified
    return _verified(checkout, run, entry, unit, inventory, unit_footprint, lease, state)
