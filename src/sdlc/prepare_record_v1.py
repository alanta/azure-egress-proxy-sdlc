"""The checks a schema can't express, for version 1 of the prepare record: one PR per unit.

Version 1 is frozen: it validates the records runs wrote before the integration (version 2),
and changes only to fix how it reads them.
"""

from typing import Any

from sdlc.prepare_record import (
    FAILED,
    FAILED_ATTEMPTS,
    _another_apps,
    _ci_problems,
    _raise_problems,
    _removal_problems,
    canonical_targets,
    is_guarded,
    is_review_path,
    step_problems,
    timestamp_problems,
)

DELIVERED = ("checks_passed", "checks_failed", "checks_pending", "checks_unknown")
DELIVERY_FAILED = "delivery_failed"
# The managed PRs whose unit isn't selected, by what the run did with them.
PR_SECTIONS = ("closed_prs", "batch_prs_left_open", "prs_not_closed")
# A failed repair leaves the delivered change, whose CI failed, as the unit's change.
REPAIR_FAILED_OUTCOME = "checks_failed"

# A repair the agent ran, by its state in the record, and one it didn't.
REPAIR_RAN = ("passed", "failed", "not_remembered")
REPAIR_NOT_MADE = ("deferred", "not_run")


def consistency_problems(record: dict[str, Any]) -> list[str]:
    problems = timestamp_problems(record)

    fork = record["fork"]
    # GitHub logins are case-insensitive.
    if fork["repository"].split("/")[0].casefold() != fork["account"].casefold():
        problems.append("$.fork.repository: not owned by the machine account")

    subject = record["subject"]["repository"]
    prs = [(f"$.units[{i}].pr", u["pr"]) for i, u in enumerate(record["units"]) if "pr" in u]
    prs += [
        (f"$.units[{i}].closed_pr.pr", u["closed_pr"]["pr"])
        for i, u in enumerate(record["units"])
        if "pr" in u.get("closed_pr", {})
    ]
    for section in PR_SECTIONS:
        prs += [(f"$.{section}[{i}].pr", entry["pr"]) for i, entry in enumerate(record[section])]
    for path, pr in prs:
        if pr["url"] != f"https://github.com/{subject}/pull/{pr['number']}":
            problems.append(f"{path}.url: not PR {pr['number']} of {subject}")

    if record["closing"]["state"] == "not_done":
        for section in PR_SECTIONS:
            if record[section]:
                problems.append(f"$.{section}: PRs are listed, yet closing says it wasn't done")

    names: set[str] = set()
    for i, unit in enumerate(record["units"]):
        if unit["name"] in names:
            problems.append(f"$.units[{i}].name: duplicate unit name {unit['name']!r}")
        names.add(unit["name"])
        problems += _unit_problems(unit, f"$.units[{i}]", record["scan"]["commit"])

    for section in PR_SECTIONS:
        for i, entry in enumerate(record[section]):
            if entry["unit"] in names:
                problems.append(
                    f"$.{section}[{i}].unit: {entry['unit']!r} is a selected unit, handled there"
                )
            names.add(entry["unit"])
    return problems


def _unit_problems(unit: dict[str, Any], path: str, scanned: str) -> list[str]:
    problems = []
    delivered = unit["outcome"] in DELIVERED
    branch = unit.get("branch")
    check = unit.get("check")
    steps = unit["steps"]
    this_run = [s for s in steps if s["this_run"]]

    stopped = unit.get("stopped", {})
    if "dependency" in stopped and stopped["dependency"] not in {
        t["dependency"] for t in unit["targets"]
    }:
        problems.append(f"{path}.stopped.dependency: not a target of the unit")

    problems += step_problems(steps, f"{path}.steps")
    problems += _repair_problems(unit, path)
    for j, step in enumerate(steps):
        # What the proxy refused is known for this run's agent steps only.
        if step["kind"] == "agent" and step["this_run"] != ("refused_hosts" in step):
            problems.append(
                f"{path}.steps[{j}].refused_hosts: only and always on an agent step of this run"
            )
    # A check that failed is of this run's change, or of the fork's branch checked again as
    # it is, which is then kept: built on the scanned commit for the unit's targets.
    if (
        unit["outcome"] == "check_failed"
        and not this_run
        and not (
            branch is not None
            and branch["state"] == "unchanged"
            and steps
            and branch["base"] == scanned
            and canonical_targets(branch["targets"]) == canonical_targets(unit["targets"])
        )
    ):
        problems.append(f"{path}: its check failed, yet this run made no change and kept no branch")
    if unit["outcome"] in ("no_applier_yet", "deferred", "already_attempted") and this_run:
        problems.append(f"{path}: it is {unit['outcome']}, yet this run took a step")
    problems += _attempt_problems(unit, path, scanned)
    if "closed_pr" in unit:
        problems += _closed_problems(unit, f"{path}.closed_pr")

    if branch is not None:
        if branch["name"] != f"sdlc/{unit['name']}":
            problems.append(f"{path}.branch.name: not sdlc/{unit['name']}")
        pushed = branch["state"] == "pushed"
        # A branch the run left alone after a failed change may still be an older one.
        if pushed or delivered:
            if branch["base"] != scanned:
                problems.append(f"{path}.branch.base: not the scanned commit")
            if canonical_targets(branch["targets"]) != canonical_targets(unit["targets"]):
                problems.append(f"{path}.branch.targets: not the unit's targets")
        if branch["state"] == "marked" and (
            branch["base"] != scanned
            or canonical_targets(branch["targets"]) != canonical_targets(unit["targets"])
        ):
            problems.append(f"{path}.branch: a marker is pushed on the scanned commit and targets")
        if pushed and not delivered and unit["outcome"] != DELIVERY_FAILED:
            problems.append(f"{path}: its branch was pushed, yet it wasn't delivered")
        if pushed and not this_run:
            problems.append(f"{path}: its branch was pushed, yet this run made no change")
        if not pushed and delivered and this_run and not _repair_kept_out(unit):
            problems.append(f"{path}: its branch is unchanged, yet this run's change passed")
        on_branch = [s for s in steps if not s["this_run"] or branch["state"] != "unchanged"]
        if delivered and branch["repair"] != any(s.get("role") == "repair" for s in on_branch):
            problems.append(f"{path}.branch.repair: disagrees with the steps")

    if "delivery" in unit:
        problems += _delivery_problems(unit, f"{path}.delivery")
    if check is not None:
        problems += _check_problems(unit, check, f"{path}.check")
    if "ci" in unit:
        problems += _ci_problems(unit["ci"], f"{path}.ci")
    return problems


def _attempt_problems(unit: dict[str, Any], path: str, scanned: str) -> list[str]:
    """A failed agent attempt of this run has the outcome its step says, and says whether
    its marker was pushed; a unit already attempted keeps the fork's marker, on the scanned
    commit and the unit's targets."""
    problems = []
    steps = unit["steps"]
    last = steps[-1] if steps else None
    failed_now = last is not None and last["this_run"] and "failed" in last
    branch = unit.get("branch")
    if failed_now:
        said = (
            REPAIR_FAILED_OUTCOME
            if last.get("role") == "repair"
            else FAILED_ATTEMPTS[last["failed"]][0]
        )
        if unit["outcome"] != said:
            problems.append(f"{path}.outcome: not what its failed attempt says")
    if failed_now != ("marker" in unit):
        problems.append(f"{path}.marker: only and always for a failed attempt of this run")
    marked = branch is not None and branch["state"] == "marked"
    if marked != (unit.get("marker", {}).get("state") == "pushed"):
        problems.append(f"{path}.branch.state: marked only and always when its marker is pushed")
    if unit["outcome"] == "already_attempted" and not (
        last is not None
        and not last["this_run"]
        and "failed" in last
        and last.get("role") == "apply"
        and branch is not None
        and branch["state"] == "unchanged"
        and branch["base"] == scanned
        and canonical_targets(branch["targets"]) == canonical_targets(unit["targets"])
    ):
        problems.append(
            f"{path}: already attempted, yet it keeps no marker of a failed attempt on the "
            "scanned commit for its targets"
        )
    return problems


def _closed_problems(unit: dict[str, Any], path: str) -> list[str]:
    """A closed PR is respected only for the unit's own targets, or for targets unknown; one
    the maintainer is known to have closed is named; without a PR, nothing about it is known."""
    problems = []
    found = unit["closed_pr"]
    targets = found["targets"]
    if targets is not None and canonical_targets(targets) != canonical_targets(unit["targets"]):
        problems.append(f"{path}.targets: not the unit's, yet the closed PR is respected")
    if "pr" not in found and (targets is not None or found["closed_by"] != "unknown"):
        problems.append(f"{path}: no PR is named, yet who closed it or its targets are known")
    return problems


def _delivery_problems(unit: dict[str, Any], path: str) -> list[str]:
    """The delivery agrees with the branch: a push is a pushed branch, and a push that wasn't
    needed keeps the fork's branch as this run found and checked it."""
    problems = []
    delivery = unit["delivery"]
    branch = unit.get("branch")
    pushed = branch is not None and branch["state"] == "pushed"
    if (delivery["push"] == "pushed") != pushed:
        problems.append(f"{path}.push: {delivery['push']!r}, but the branch says otherwise")
    if delivery["push"] == "not_needed":
        if branch is None:
            problems.append(f"{path}.push: no push was needed, yet the unit has no branch")
        if any(s["this_run"] for s in unit["steps"]) and not _repair_kept_out(unit):
            problems.append(f"{path}.push: no push was needed, yet this run made a change")
    return problems


def _repair_kept_out(unit: dict[str, Any]) -> bool:
    """Whether this run's only step is a repair that left the delivered change as it was."""
    this_run = [s for s in unit["steps"] if s["this_run"]]
    return (
        len(this_run) == 1
        and this_run[0].get("role") == "repair"
        and unit.get("repair", {}).get("state") in ("failed", "not_remembered")
    )


def _repair_problems(unit: dict[str, Any], path: str) -> list[str]:
    """A delivered unit whose CI failed was repaired this run, successful or not, or carries a
    repair or its marker from an earlier run, or says why no repair could run. A repair is
    attempted only for such a unit, once, and its state agrees with its step and delivery."""
    problems = []
    steps = unit["steps"]
    repair = unit.get("repair")
    state = repair["state"] if repair is not None else None
    repairs = [s for s in steps if s.get("role") == "repair"]
    this_run = [s for s in repairs if s["this_run"]]
    last = steps[-1] if steps else None
    if unit["outcome"] == "checks_failed" and not repairs and state not in REPAIR_NOT_MADE:
        problems.append(
            f"{path}: its CI failed, yet no repair was attempted, is on its branch, or says "
            "why it couldn't run"
        )
    kept = unit.get("delivery", {}).get("push") == "not_needed"
    if (
        unit["outcome"] == "checks_pending"
        and kept
        and not repairs
        and awaits_approval_failed(unit.get("ci"))
        and state != "deferred"
    ):
        problems.append(
            f"{path}: its CI awaits approval while another app's check failed, yet its repair "
            "isn't recorded as deferred"
        )
    if repair is None:
        if this_run:
            problems.append(f"{path}.repair: this run repaired the change, yet says nothing of it")
        return problems
    if unit["outcome"] not in (*DELIVERED, DELIVERY_FAILED):
        problems.append(f"{path}.repair: only a delivered change is repaired")
    if bool(this_run) != (state in REPAIR_RAN):
        problems.append(f"{path}.repair.state: {state!r}, but this run's steps say otherwise")
    if state in REPAIR_RAN and last is not None and last not in this_run:
        problems.append(f"{path}.repair: this run's repair isn't the last step")
    if state in REPAIR_RAN and len(repairs) != len(this_run):
        problems.append(f"{path}.repair: the branch already carried a repair")
    if state in REPAIR_NOT_MADE and repairs:
        problems.append(f"{path}.repair: no repair was made, yet the steps list one")
    if state != "passed" and unit["outcome"] != "checks_failed" and not _awaits_repair(unit):
        problems.append(f"{path}.outcome: the repair left the change whose CI failed")
    if state == "passed" and (last is None or "failed" in last):
        problems.append(f"{path}.repair: it passed, yet its step failed")
    if state == "passed" and unit.get("delivery", {}).get("push") == "not_needed":
        problems.append(f"{path}.delivery.push: the repaired change wasn't pushed or tried")
    if state == "failed" and (last is None or "failed" not in last):
        problems.append(f"{path}.repair: it failed, yet its step doesn't say so")
    if state == "not_remembered" and last is not None and "failed" in last:
        problems.append(f"{path}.repair: it isn't remembered, yet its step failed")
    # Unless the repaired change was delivered, the CI read is the one the repair was for.
    ci = unit.get("ci")
    if state in ("failed", "not_remembered") and ci is not None:
        shown = {(r["name"], r["conclusion"]) for r in ci["check_runs"]}
        if any((c["name"], c["conclusion"]) not in shown for c in repair["failed_checks"]):
            problems.append(f"{path}.repair.failed_checks: not the failed checks CI shows")
    return problems


def awaits_approval_failed(ci: dict[str, Any] | None) -> bool:
    """Whether the CI awaits approval while another app's check run failed: it is pending, and
    the one repair waits for the subject's own CI rather than being spent on that check."""
    return (
        ci is not None
        and ci.get("awaiting_approval", False)
        and any(r["conclusion"] in FAILED and _another_apps(r) for r in ci["check_runs"])
    )


def _awaits_repair(unit: dict[str, Any]) -> bool:
    """Whether the unit's repair is deferred because its CI awaits approval while a check of
    another app failed: the CI is pending, not failed, until the subject's own CI has run."""
    return (
        unit.get("repair", {}).get("state") == "deferred"
        and unit["outcome"] == "checks_pending"
        and awaits_approval_failed(unit.get("ci"))
    )


def _check_problems(unit: dict[str, Any], check: dict[str, Any], path: str) -> list[str]:
    """The check compared every target, blames failures on the right dependencies, lists each
    transitive change once, in a changed file, and marks exactly the changed paths that the
    diff policy names. A check that couldn't establish what
    the change did (an `unknown` failure) may have compared nothing."""
    problems = []
    targets = {t["dependency"] for t in unit["targets"]}
    unknown = any(f["kind"] == "unknown" for f in check["failures"])
    for dep_id in sorted(targets - set(check["compared"])) if not unknown else []:
        problems.append(f"{path}.compared: the target {dep_id!r} wasn't compared")
    for j, failure in enumerate(check["failures"]):
        dep_id = failure.get("dependency")
        if failure["kind"] == "target_not_reached" and dep_id not in targets:
            problems.append(f"{path}.failures[{j}]: {dep_id!r} isn't a target of the unit")
        if failure["kind"] == "other_dependency_changed" and dep_id in targets:
            problems.append(f"{path}.failures[{j}]: {dep_id!r} is a target of the unit")

    listed: set[str] = set()
    for j, moved in enumerate(check["transitive_changes"]):
        where = f"{path}.transitive_changes[{j}]"
        if moved["dependency"] in targets:
            problems.append(f"{where}: {moved['dependency']!r} is a target of the unit")
        if moved["dependency"] in listed:
            problems.append(f"{where}: {moved['dependency']!r} is listed twice")
        listed.add(moved["dependency"])
        if moved["from"] == moved["to"]:
            problems.append(f"{where}: it didn't move")
        if moved["file"] not in check["changed_paths"]:
            problems.append(f"{where}.file: {moved['file']!r} isn't a changed path")

    built = {f for s in unit["steps"] for f in s["changed_files"]}
    # A later step may undo an earlier one's change, but no path changes without a step.
    for changed in sorted(set(check["changed_paths"]) - built):
        problems.append(f"{path}.changed_paths: no step changed {changed!r}")

    # A guarded file is listed when more than its targets' versions changed, which only the check's
    # diff shows; any other path is listed by its name.
    changed = set(check["changed_paths"])
    listed = set(check["review_paths"])
    flagged = {p for p in changed if is_review_path(p)}
    if not flagged <= listed or not all(
        p in changed and (p in flagged or is_guarded(p)) for p in listed
    ):
        problems.append(f"{path}.review_paths: not the changed paths that need review")
    raises = check["directive_raises"]
    if check["needs_review"] != bool(check["review_paths"] or raises):
        problems.append(f"{path}.needs_review: disagrees with review_paths and directive_raises")
    seen: set[tuple[str, str]] = set()
    for j, raised in enumerate(raises):
        problems += _raise_problems(raised, check, seen, f"{path}.directive_raises[{j}]")
        if raised["to"] is None:
            problems += _removal_problems(raised, raises, f"{path}.directive_raises[{j}]")
    return problems
