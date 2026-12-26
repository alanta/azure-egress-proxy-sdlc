"""Prepare one unit on the integration: apply, check, verify, repair once, stamp, and mark a unit
left out."""

from pathlib import Path
from typing import Any

from sdlc import (
    agent,
    check,
    deliver,
    footprint,
    integration_branch,
    marker,
    progress,
)
from sdlc.branch import _ok, branch_name
from sdlc.prepare.reasons import (
    AGENT_NOT_GIVEN,
    AGENT_UNITS_SPENT,
    APPLY_FAILED,
    CHECK_FAILED,
    CHECK_UNKNOWN,
    DEFERRED,
    HELD,
    INTEGRATED,
    MARKER_NOT_PUSHED,
    REFUSALS_UNKNOWN,
    REFUSALS_UNKNOWN_DETAIL,
    REFUSED_HOSTS,
    REPAIR_NOT_GIVEN,
    REPAIR_UNITS_SPENT,
    REPAIRABLE,
    STEP_USD,
    VERIFY_FAILED,
    VERIFY_FAILED_UNREAD,
    VERIFY_UNKNOWN,
    VERIFY_UNKNOWN_DETAIL,
)
from sdlc.prepare.relocate import _diff
from sdlc.prepare.run import Run, Withheld, _detail, _entry, _start, _State, _targets
from sdlc.prepare_record import (
    FAILED_ATTEMPTS,
    added_modules,
    move_reasons,
)
from sdlc.subject import SubjectError, _git, commit_as


def stopped_by(unit: dict[str, Any], error: BaseException) -> dict[str, Any]:
    """The entry of a unit an unexpected error stopped: left out, its change not made, and
    nothing pushed for it."""
    # Only its type: its text may quote git's output, or names the agent chose.
    detail = f"an unexpected error stopped the unit: {type(error).__name__}"
    return _entry(unit) | {"outcome": APPLY_FAILED, "stopped": {"detail": detail}}


def _picked(checkout: Path, commit: str, identity: tuple[str, str]) -> bool:
    """Pick a commit onto the checkout's HEAD, committed as `identity`; False when it doesn't
    apply cleanly or comes out empty, with the pick abandoned. The pick keeps the commit's
    author until it is stamped (`integration_branch.stamp`)."""
    try:
        commit_as(
            checkout,
            identity,
            "cherry-pick",
            "--no-rerere-autoupdate",
            commit,
        )
    except SubjectError:
        _ok(checkout, "cherry-pick", "--abort")
        return False
    return True


def _verified(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    unit_footprint: footprint.Footprint,
    lease: str | None,
    state: _State,
) -> dict[str, Any]:
    """Hold a change whose verification the sandbox's proxy refused a host for, whatever its
    result; otherwise join one whose verification passed, repair one whose verification failed,
    and leave out one whose verification is unknown."""
    verified = entry["verification"]
    if verified["refused_hosts"]:
        return _hold(checkout, run, entry, unit, lease, "verification")
    if verified["result"] == "passed":
        return _join(checkout, entry, state)
    if verified["result"] == "unknown":
        return entry | {"outcome": VERIFY_UNKNOWN, "stopped": {"detail": VERIFY_UNKNOWN_DETAIL}}
    if verified["refused_hosts"] is None:
        return _unread_failure(entry)
    entry["outcome"] = VERIFY_FAILED
    failed = [c["name"] for c in verified["commands"] if c["state"] == "failed"]
    entry["stopped"] = {"detail": f"the change failed its verification: {', '.join(failed)}"}
    if any(s.get("role") == "repair" for s in entry["steps"]):
        return _mark(checkout, run, entry, unit, lease)
    return _repair(checkout, run, entry, unit, inventory, unit_footprint, lease, state)


def _unread_failure(entry: dict[str, Any]) -> dict[str, Any]:
    """A change whose verification failed while the proxy's log couldn't be read: the failure
    may come from a host the proxy refused, which holds a unit (decision 11), so it is left out
    of this run as failed, without a repair or a marker, as an unknown refusal is."""
    return entry | {"outcome": VERIFY_FAILED, "stopped": {"detail": VERIFY_FAILED_UNREAD}}


def _check_failed(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    unit_footprint: footprint.Footprint,
    lease: str | None,
    state: _State | None = None,
) -> dict[str, Any]:
    """A change whose check failed: repaired once when every definite failure is one a repair
    can address, else left out, with a marker when something definitely failed."""
    checked = entry["check"]
    failures = checked["failures"]
    definite = [f for f in failures if f["kind"] != check.UNKNOWN]
    entry["outcome"] = CHECK_FAILED
    if not definite:
        detail = CHECK_UNKNOWN.format(failures=len(failures))
        return entry | {"stopped": {"detail": detail}}
    kinds = sorted({f["kind"] for f in definite})
    entry["stopped"] = {"detail": f"the change failed its check: {', '.join(kinds)}"}
    repaired = any(s.get("role") == "repair" for s in entry["steps"])
    if repaired or any(f["kind"] not in REPAIRABLE for f in definite) or state is None:
        return _mark(checkout, run, entry, unit, lease)
    return _repair(checkout, run, entry, unit, inventory, unit_footprint, lease, state)


def _apply_by_agent(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    unit_footprint: footprint.Footprint,
    lease: str | None,
    state: _State,
) -> dict[str, Any]:
    """The agent's one attempt at a breaking unit the applier didn't make, on the clean commit
    it is built on: deferred when the run can't give the agent the unit, else checked and
    verified as the applier's change is."""
    name = entry["name"]
    withheld = run.withheld(name, AGENT_NOT_GIVEN, AGENT_UNITS_SPENT)
    if withheld is not None:
        return entry | _deferred(withheld)
    budget = run.budget()
    log = run.start_agent(name, "apply", f"agent applying {progress.goal(unit['targets'])}")
    made = agent.apply_unit(
        checkout,
        unit,
        inventory,
        entry["built_on"],
        token=run.claude_token,
        footprint=unit_footprint,
        policy=run.verification_policy,
        known_tokens=run.tokens(),
        runner=run.counted_runner,
        budget_usd=budget if budget is not None else STEP_USD,
        log=log,
    )
    run.spend(made.step)
    if isinstance(made, agent.Refused):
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
    entry["steps"] = [made.step]
    if made.step["refused_hosts"] is None:
        return _refusals_unknown(entry)
    if made.step["refused_hosts"]:
        return _hold(checkout, run, entry, unit, lease, "agent step")
    return _check_and_verify(checkout, run, entry, unit, inventory, unit_footprint, lease, state)


def _deferred(withheld: Withheld) -> dict[str, Any]:
    """What the entry of a unit the run doesn't give the agent says."""
    stopped = {"detail": withheld.why}
    return {"outcome": DEFERRED, "stopped": stopped} | withheld.recorded()


def _check_and_verify(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    unit_footprint: footprint.Footprint,
    lease: str | None,
    state: _State,
) -> dict[str, Any]:
    """Judge the change the unit's one step committed, whoever made it: checked, stamped and
    verified, then joined, repaired, held or left out."""
    built_on, [step] = entry["built_on"], entry["steps"]
    checked = _check(checkout, run, built_on, _targets(unit), unit=unit)
    _stamp(checkout, entry, step, built_on, checked, state.scanned, run.identity)
    entry["check"] = checked
    if checked["result"] != check.PASSED:
        return _check_failed(checkout, run, entry, unit, inventory, unit_footprint, lease, state)
    entry["verification"] = _verify(checkout, run, built_on, checked, unit, inventory)
    return _verified(checkout, run, entry, unit, inventory, unit_footprint, lease, state)


def _repair(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    unit_footprint: footprint.Footprint,
    lease: str | None,
    state: _State,
) -> dict[str, Any]:
    """The unit's one repair, by the agent, of a change whose check or verification
    definitely failed: checked and verified in turn, it joins the branch when both pass."""
    name = entry["name"]
    trigger = "verification" if entry["outcome"] == VERIFY_FAILED else "check"
    before = {"check": entry["check"]}
    if trigger == "verification":
        before["verification"] = entry["verification"]
    repair: dict[str, Any] = {"trigger": trigger, "before": before}
    withheld = run.withheld(name, REPAIR_NOT_GIVEN, REPAIR_UNITS_SPENT)
    if withheld is not None:
        entry["repair"] = repair | {"state": "deferred", "detail": withheld.why}
        return entry | _deferred(withheld)
    built_on = entry["built_on"]
    failure = {
        "failed_checks": _failed_checks(entry, trigger),
        "output": _failed_output(entry, trigger),
        "diff": _diff(checkout, built_on),
    }
    budget = run.budget()
    log = run.start_agent(name, "repair", f"agent repairing {progress.goal(unit['targets'])}")
    made = agent.repair_unit(
        checkout,
        unit,
        inventory,
        built_on,
        failure,
        token=run.claude_token,
        footprint=unit_footprint,
        derived=entry["check"]["derived_targets"],
        raises=[
            *entry["check"]["directive_raises"],
            *agent.directive_targets(checkout, built_on, unit["targets"], inventory),
        ],
        policy=run.verification_policy,
        known_tokens=run.tokens(),
        runner=run.counted_runner,
        budget_usd=budget if budget is not None else STEP_USD,
        log=log,
    )
    if isinstance(made, agent.Refused):
        run.spend(made.step)
        why = made.stopped.stopped["detail"]
        if made.step is None:  # the agent didn't run: nothing to remember
            return entry | {"repair": repair | {"state": "not_run", "detail": why}}
        entry["steps"] = [*entry["steps"], made.step]
        if made.step["refused_hosts"] is None:
            repair |= {"state": "not_remembered", "detail": REFUSALS_UNKNOWN_DETAIL}
            return _refusals_unknown(entry | {"repair": repair})
        if made.step["refused_hosts"]:
            repair |= {"state": "failed", "detail": f"the repair was held: {why}"}
            return _hold(checkout, run, entry | {"repair": repair}, unit, lease, "repair")
        if "failed" not in made.step:  # may be transient: not remembered
            return entry | {"repair": repair | {"state": "not_remembered", "detail": why}}
        entry["repair"] = repair | {"state": "failed", "detail": f"the repair failed: {why}"}
        return _mark(checkout, run, entry, unit, lease)

    step = made.step
    run.spend(step)
    entry["steps"] = [*entry["steps"], step]
    if step["refused_hosts"] is None:
        repair |= {"state": "not_remembered", "detail": REFUSALS_UNKNOWN_DETAIL}
        _start(checkout, built_on)
        return _refusals_unknown(entry | {"repair": repair})
    if step["refused_hosts"]:
        repair |= {"state": "failed", "detail": "the sandbox's proxy refused a host"}
        return _hold(checkout, run, entry | {"repair": repair}, unit, lease, "repair")
    below = _git("rev-parse", "HEAD^", cwd=checkout).strip()
    targets = _targets(unit)
    checked = _check(checkout, run, built_on, targets, unit=unit)
    _stamp(checkout, entry, step, below, checked, state.scanned, run.identity)
    entry["check"] = checked
    entry.pop("verification", None)
    if checked["result"] != check.PASSED:
        definite = [f for f in checked["failures"] if f["kind"] != check.UNKNOWN]
        if not definite:
            detail = CHECK_UNKNOWN.format(failures=len(checked["failures"]))
            repair |= {"state": "not_remembered", "detail": f"the repaired change: {detail}"}
            return entry | {
                "outcome": CHECK_FAILED,
                "repair": repair,
                "stopped": {"detail": detail},
            }
        repair |= {"state": "failed", "detail": "the repaired change failed its check"}
        entry["repair"] = repair
        return _check_failed(checkout, run, entry, unit, inventory, unit_footprint, lease)
    entry["verification"] = _verify(checkout, run, built_on, checked, unit, inventory)
    result = entry["verification"]["result"]
    if entry["verification"]["refused_hosts"]:
        repair |= {"state": "failed", "detail": "the sandbox's proxy refused a host"}
        return _hold(checkout, run, entry | {"repair": repair}, unit, lease, "verification")
    if result == "passed":
        return _join(checkout, entry | {"repair": repair | {"state": "passed"}}, state)
    if result == "unknown":
        repair |= {"state": "not_remembered", "detail": VERIFY_UNKNOWN_DETAIL}
        return entry | {
            "outcome": VERIFY_UNKNOWN,
            "repair": repair,
            "stopped": {"detail": VERIFY_UNKNOWN_DETAIL},
        }
    if entry["verification"]["refused_hosts"] is None:
        repair |= {"state": "not_remembered", "detail": VERIFY_FAILED_UNREAD}
        return _unread_failure(entry | {"repair": repair})
    repair |= {"state": "failed", "detail": "the repaired change failed its verification"}
    entry["repair"] = repair
    return _verified(checkout, run, entry, unit, inventory, unit_footprint, lease, state)


def _join(checkout: Path, entry: dict[str, Any], state: _State) -> dict[str, Any]:
    """The change joins the integration: the next unit builds on it."""
    entry = {k: v for k, v in entry.items() if k != "stopped"}
    joined = entry | {"outcome": INTEGRATED, "joined": "built", "review": review(entry)}
    state.built_on = _git("rev-parse", "HEAD", cwd=checkout).strip()
    return joined


def review(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Each reason the unit's change needs review (decision 10): a breaking unit, an agent's
    step, a Go directive raise, a pseudo-version target, what its check moves beyond its plan
    (`prepare_record.move_reasons`: an MSBuild SDK raise, the central raise it forces, a target
    raised past its planned version because another package requires it, a pin), each path the
    diff policy flags, and the modules it adds transitively, listed for review rather than held
    (the maintainer's decision 5), in the integration branch's canonical order."""
    reasons: list[dict[str, Any]] = []
    if entry["breaking"]:
        reasons.append({"kind": "breaking"})
    if any(s["kind"] == "agent" for s in entry["steps"]):
        reasons.append({"kind": "agent"})
    checked = entry.get("check") or {}  # a kept unit's come from its trailers
    if checked.get("directive_raises"):
        reasons.append({"kind": "directive_raise"})
    reasons += [
        {"kind": "pseudo_version", "dependency": t["dependency"]}
        for t in entry["targets"]
        if t.get("pseudo_version")
    ]
    reasons += move_reasons(checked) if checked else []
    reasons += [{"kind": "path", "path": p} for p in checked.get("review_paths", [])]
    modules = added_modules(checked)
    if modules:
        reasons.append({"kind": "transitive_modules", "modules": modules})
    return integration_branch.canonical_review(reasons)


def _stamp(
    checkout: Path,
    entry: dict[str, Any],
    step: dict[str, Any],
    below: str,
    checked: dict[str, Any],
    scanned: str,
    identity: tuple[str, str],
) -> None:
    """Stamp the step's commit with the integration branch's trailers, from its check."""
    integration_branch.stamp(
        checkout,
        entry["name"],
        step,
        below,
        scanned,
        _targets(entry),
        entry["reasons"],
        checked["derived_targets"],
        review(entry | {"check": checked}),
        identity=identity,
    )


def _check(
    checkout: Path,
    run: Run,
    built_on: str,
    targets: list[dict[str, Any]],
    *,
    integration: bool = False,
    unit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The check of the checkout's HEAD against the commit it was built on; `integration` for
    the integration's repair, which has no targets. A unit's check may accept a Go module
    target that Go's version selection raised past its planned version, with the fixed versions
    of the unit's advisories (check.raised_targets)."""
    run.progress("checking", integration_branch.NAME if unit is None else unit["name"])
    extra: dict[str, Any] = {"integration": True} if integration else {}
    if unit is not None:
        extra["go_selection"] = go_selection(run, unit)
    try:
        return check.check(
            checkout,
            built_on,
            targets,
            run.policy,
            base_inventory=run.base_inventory(checkout, built_on),
            **extra,
        )
    except SubjectError as error:
        return _unknown_check(f"git couldn't read the change to check it: {error}")


def _verify(
    checkout: Path,
    run: Run,
    built_on: str,
    checked: dict[str, Any],
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
) -> dict[str, Any]:
    """The system's own verification of the checkout's HEAD. The Go releases it may set are
    those of the commit the change was built on, the raises the check accepted and the
    unit's targets on go.mod's `go` and `toolchain` lines."""
    run.progress("verifying", unit.get("name", integration_branch.NAME))
    raises = [
        *checked["directive_raises"],
        *agent.directive_targets(checkout, built_on, unit["targets"], inventory),
    ]
    verified = run.verifier(
        checkout,
        built_on=built_on,
        scanned=run.scan["subject"]["commit"],
        policy=run.verification_policy,
        raises=raises,
        withheld=run.tokens(),
    )
    for tool in verified.tools:
        run.tool(tool["name"], tool["version"], tool["image"])
    return verified.record


def go_selection(run: Run, unit: dict[str, Any]) -> check.GoSelection:
    """What the check needs to accept a raised Go module target of the unit: the fixes its
    advisories name, by dependency, and the run's go.mod reader."""
    fixes: dict[str, list[check.Fix]] = {}
    for advisory in unit.get("evidence", {}).get("advisories", []):
        fix = check.Fix(advisory.get("fixed_version"), advisory.get("last_affected"))
        fixes.setdefault(advisory["dependency"], []).append(fix)
    return check.GoSelection({k: tuple(v) for k, v in fixes.items()}, run.go_mod)


def _unknown_check(detail: str) -> dict[str, Any]:
    """The check of a change git couldn't even read: nothing compared, nothing known."""
    return {
        "result": check.FAILED,
        "compared": [],
        "failures": [{"kind": check.UNKNOWN, "detail": detail}],
        "changed_paths": [],
        "transitive_changes": [],
        "needs_review": False,
        "review_paths": [],
        "directive_raises": [],
        "derived_targets": [],
    }


def _failed_checks(entry: dict[str, Any], trigger: str) -> list[dict[str, str]]:
    """What failed, by name, for the repair prompt."""
    if trigger == "check":
        kinds = sorted({f["kind"] for f in entry["check"]["failures"]})
        return [{"name": f"check: {kind}", "conclusion": "failure"} for kind in kinds]
    return [
        {"name": c["name"], "conclusion": "failure"}
        for c in entry["verification"]["commands"]
        if c["state"] == "failed"
    ]


def _failed_output(entry: dict[str, Any], trigger: str) -> list[dict[str, Any]]:
    """The failures' details for the repair prompt: the check's own words, or each failed
    command with its exit code and excerpt, cleaned and bounded by verification."""
    if trigger == "check":
        return [
            {k: f[k] for k in ("kind", "dependency", "detail") if k in f}
            for f in entry["check"]["failures"]
        ]
    return [
        {
            "name": c["name"],
            "command": c["command"],
            "directory": c["directory"],
            "exit_code": c["exit_code"],
            "excerpt": c.get("excerpt", ""),
        }
        for c in entry["verification"]["commands"]
        if c["state"] == "failed"
    ]


def _refusals_unknown(entry: dict[str, Any]) -> dict[str, Any]:
    return entry | {"outcome": REFUSALS_UNKNOWN, "stopped": {"detail": REFUSALS_UNKNOWN_DETAIL}}


def _hold(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    lease: str | None,
    where: str,
) -> dict[str, Any]:
    """Hold the unit for the maintainer: a host the sandbox's proxy refused (supply chain).
    Its marker keeps it held for the same scanned commit, targets and reasons."""
    hosts = sorted(
        {h for s in entry["steps"] if s.get("this_run") for h in s.get("refused_hosts") or []}
        | {h for v in _verifications(entry) for h in v.get("refused_hosts") or []}
    )
    detail = REFUSED_HOSTS.format(hosts=", ".join(hosts[:5]) or "a host", where=where)
    entry = entry | {"outcome": HELD, "stopped": {"detail": detail}}
    return _mark(checkout, run, entry, unit, lease, category="supply_chain")


def _verifications(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """The unit's verifications this run: before its repair, and its last."""
    before = (entry.get("repair") or {}).get("before", {}).get("verification")
    return [v for v in (before, entry.get("verification")) if v is not None]


def _mark(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    lease: str | None,
    *,
    category: str | None = None,
    checks: list[str] | None = None,
) -> dict[str, Any]:
    """Remember the unit's outcome with a marker on `sdlc/<unit>`, on the scanned commit, in
    place of `lease`, what the run found there. A failed agent attempt's outcome is the one its
    step says, as the marker of a unit's branch said."""
    last = entry["steps"][-1] if entry["steps"] else {}
    if entry["outcome"] == APPLY_FAILED and "failed" in last and last.get("role") != "repair":
        entry["outcome"] = FAILED_ATTEMPTS[last["failed"]][0]
    repaired = any(s.get("role") == "repair" for s in entry["steps"])
    record: dict[str, Any] = {"outcome": entry["outcome"], "repair": repaired}
    if category is not None:
        record["category"] = category
    if checks is not None:
        record["checks"] = checks
    if not run.may_push():
        return entry | {"marker": record | {"state": "not_pushed", "detail": MARKER_NOT_PUSHED}}
    scanned = run.scan["subject"]["commit"]
    try:
        made = marker.commit(
            checkout,
            entry["name"],
            scanned,
            _targets(unit),
            unit["reasons"],
            repaired,
            entry["outcome"],
            checks=checks,
            category=category,
            identity=run.identity,
        )
        run.push(checkout, branch_name(entry["name"]), made, lease)
    except marker.MarkerError as error:
        detail = _detail(f"the marker wasn't pushed: {error}", run)
        return entry | {"marker": record | {"state": "failed", "detail": detail}}
    except deliver.PushRefused as error:
        run.unexpected.append(entry["name"])  # the guard refused the system's own push
        detail = _detail(f"the marker wasn't pushed: {error}", run)
        return entry | {"marker": record | {"state": "failed", "detail": detail}}
    except deliver.DeliveryError as error:
        detail = _detail(f"the marker wasn't pushed: {error}", run)
        return entry | {"marker": record | {"state": "failed", "detail": detail}}
    return entry | {"marker": record | {"state": "pushed"}}
