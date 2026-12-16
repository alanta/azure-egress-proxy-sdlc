"""The prepare record: its JSON Schema and the checks a schema can't express."""

import json
from datetime import datetime
from functools import cache
from importlib.resources import files
from typing import Any

from jsonschema import Draft202012Validator

from sdlc import gover

SCHEMA_VERSION = "1"

# The diff policy: a change to a file that steers CI, deployment, the build or dependency
# resolution needs review. A guarded file (a Dockerfile, .dockerignore, an MSBuild file) does
# too, unless the only change is the unit's target versions on their recorded lines.
REVIEW_PREFIXES = (".github/", "infra/", "scripts/")
# Names of NuGet and dotnet files, which those tools match without regard to case.
REVIEW_NAMES_ANY_CASE = ("nuget.config", "global.json")
MSBUILD_SUFFIXES = (
    ".csproj",
    ".fsproj",
    ".vbproj",
    ".proj",
    ".props",
    ".targets",
    ".rsp",
    ".user",
    ".sln",
    ".slnx",
)


def is_guarded(path: str) -> bool:
    """A Dockerfile or Containerfile, .dockerignore, or an MSBuild file, any case."""
    name = path.rsplit("/", 1)[-1].lower()
    return (
        name in ("dockerfile", "containerfile", ".dockerignore")
        or name.startswith(("dockerfile.", "dockerfile-"))
        or name.endswith(".dockerfile")
        or name.endswith(MSBUILD_SUFFIXES)
    )


def is_review_path(path: str) -> bool:
    """Whether a changed path needs review whatever lines of it changed."""
    name = path.rsplit("/", 1)[-1]
    return (
        path.startswith(REVIEW_PREFIXES)
        or name == "CODEOWNERS"
        or name in (".gitmodules", ".gitignore", ".gitattributes")
        or name.lower() in REVIEW_NAMES_ANY_CASE
    )


DELIVERED = ("checks_passed", "checks_failed", "checks_pending", "checks_unknown")
DELIVERY_FAILED = "delivery_failed"
# The managed PRs whose unit isn't selected, by what the run did with them.
PR_SECTIONS = ("closed_prs", "batch_prs_left_open", "prs_not_closed")
# From version 2, the unit PRs the release PR replaces.
PR_SECTIONS_V2 = ("closed_prs", "prs_not_closed")

# Check run conclusions of a completed run, and of a check suite. A run or suite that awaits
# approval is still to come; one that is stale, or concluded in a way not listed here, says
# nothing about the change.
SUCCESSFUL = ("success", "neutral", "skipped")
FAILED = ("failure", "timed_out", "cancelled", "startup_failure")
AWAITING = ("action_required",)
# The app whose check suite holds a fork PR's workflow runs until they are approved.
ACTIONS_APP = "github-actions"


TARGET_FIELDS = ("dependency", "current", "version")

# How long a unit's `stopped.detail` and a delivery's error may be.
DETAIL_LENGTH = 1000

# How an agent's attempt failed, as its step's `failed` records it, in the record and in the
# Sdlc-Step trailer of the marker commit that remembers it: a closed set, never the agent's
# words. Each says what the unit's outcome was, and how the report puts it.
AGENT_ERROR = "agent_error"
REFUSED = "refused"
CHECK_FAILED = "check_failed"
FAILED_ATTEMPTS = {
    AGENT_ERROR: ("apply_failed", "the agent stopped at its turns, its budget or its timeout"),
    REFUSED: ("apply_failed", "what the agent left was refused, or it changed nothing"),
    CHECK_FAILED: ("check_failed", "the agent's change failed its check"),
}
# A failed repair leaves the delivered change, whose CI failed, as the unit's change.
REPAIR_FAILED_OUTCOME = "checks_failed"

# A repair the agent ran, by its state in the record, and one it didn't.
REPAIR_RAN = ("passed", "failed", "not_remembered")
REPAIR_NOT_MADE = ("deferred", "not_run")


def canonical_targets(targets: list[dict[str, Any]]) -> str:
    """Targets as one line of ASCII JSON, the same for the same targets whatever their order
    or extra fields, so that comparing two of them is exact. The branch's Sdlc-Targets
    trailer holds this line."""
    kept = [{field: t[field] for field in TARGET_FIELDS} for t in targets]
    kept.sort(key=lambda t: (t["dependency"], t["current"] or "", t["version"]))
    return json.dumps(kept, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


@cache
def schema(version: str = SCHEMA_VERSION) -> dict[str, Any]:
    text = files("sdlc").joinpath(f"schemas/prepare-record.v{version}.json").read_text()
    return json.loads(text)


def validate_prepare_record(record: Any, version: str = SCHEMA_VERSION) -> list[str]:
    """Return every problem with a prepare record; an empty list means it is valid. Each
    version is checked against its own schema and rules, so earlier records stay readable."""
    validator = Draft202012Validator(
        schema(version), format_checker=Draft202012Validator.FORMAT_CHECKER
    )
    problems = [
        f"{error.json_path}: {error.message}"
        for error in sorted(validator.iter_errors(record), key=lambda e: e.json_path)
    ]
    if problems:
        return problems
    if version == "1":
        return _consistency_problems(record)
    from sdlc import prepare_record_v2  # it builds on this module's checks

    return prepare_record_v2.consistency_problems(record)


def timestamp_problems(record: dict[str, Any]) -> list[str]:
    """jsonschema only checks date-time when an optional package is installed; check here."""
    value = record["prepared_at"]
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return [f"$.prepared_at: {value!r} is not an ISO 8601 timestamp"]
    if parsed.tzinfo is None:
        return [f"$.prepared_at: {value!r} has no time zone"]
    return []


def _consistency_problems(record: dict[str, Any]) -> list[str]:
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


def _another_apps(run: dict[str, Any]) -> bool:
    """Whether a check run is known to be another app's than GitHub Actions."""
    app = run.get("app")
    return isinstance(app, str) and app != ACTIONS_APP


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


def step_problems(steps: list[dict[str, Any]], path: str) -> list[str]:
    """Earlier steps come before this run's; there is one apply at most, and a rebuild has no
    earlier steps; a repair follows an apply, and there is one at most."""
    problems = []
    flags = [s["this_run"] for s in steps]
    if flags != sorted(flags):
        problems.append(f"{path}: an earlier step follows a step of this run")
    roles = [s.get("role", "apply") for s in steps]
    if roles.count("apply") > 1:
        problems.append(f"{path}: more than one apply")
    if any(s["this_run"] and r == "apply" for s, r in zip(steps, roles, strict=True)) and not all(
        flags
    ):
        problems.append(f"{path}: this run rebuilt the change, yet it lists earlier steps")
    if roles.count("repair") > 1:
        problems.append(f"{path}: more than one repair")
    if roles and roles[0] == "repair":
        problems.append(f"{path}[0]: a repair with nothing before it to repair")
    if any("failed" in s for s in steps[:-1]):
        problems.append(f"{path}: a failed attempt isn't the last step")
    return problems


def _ci_state(
    runs: list[dict[str, Any]], awaiting_approval: bool = False, running: bool = False
) -> str:
    """The CI state the check runs show: failed when any failed, unless a check suite of the
    commit awaits approval (`awaiting_approval`) and each failed run is another app's; else
    unknown when any is stale or concluded otherwise; else pending while any runs or awaits
    approval, or a check suite of the commit awaits approval, whatever other apps' runs
    passed or failed; else passed when one succeeded. Unknown when there are none and nothing
    awaits approval, or every run was neutral or skipped.

    While the subject's own CI awaits approval, it hasn't run: another app's failed run (a
    code scanner's, say) doesn't make the CI failed, so it isn't repaired before the
    subject's CI has run. A failed run of GitHub Actions, or of an app not known, still
    does.

    While a workflow run of the commit is still `running`, jobs may still be to come, whose
    check runs GitHub hasn't made yet: what has run so far is pending, unless it failed."""
    if not runs and not awaiting_approval and not running:
        return "unknown"
    done = [r for r in runs if r["status"] == "completed"]
    conclusions = {r["conclusion"] for r in done}
    failed = [r for r in done if r["conclusion"] in FAILED]
    if failed and not (awaiting_approval and all(_another_apps(r) for r in failed)):
        return "failed"
    if conclusions - set(SUCCESSFUL + AWAITING + FAILED):
        return "unknown"
    if awaiting_approval or running or len(done) < len(runs) or conclusions & set(AWAITING):
        return "pending"
    if not any(r["conclusion"] == "success" for r in done):
        return "unknown"
    return "passed"


def _ci_problems(ci: dict[str, Any], path: str) -> list[str]:
    problems = []
    for j, run in enumerate(ci["check_runs"]):
        if (run["status"] == "completed") != (run["conclusion"] is not None):
            problems.append(
                f"{path}.check_runs[{j}]: a run has a conclusion exactly when it is completed"
            )
    if problems:
        return problems
    shown = _ci_state(
        ci["check_runs"], ci.get("awaiting_approval", False), ci.get("workflows_running", False)
    )
    if ci["state"] != shown:
        problems.append(f"{path}.state: {ci['state']!r}, but the check runs show {shown!r}")
    return problems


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


def _raise_problems(
    raised: dict[str, Any], check: dict[str, Any], seen: set[tuple[str, str]], where: str
) -> list[str]:
    """A raise is of a changed go.mod, listed once, and moves its directive up in Go's version
    order. A toolchain removal, with no `to`, is checked apart (_removal_problems)."""
    problems = []
    file, directive = raised["file"], raised["directive"]
    if file.rsplit("/", 1)[-1] != "go.mod" or file not in check["changed_paths"]:
        problems.append(f"{where}.file: {file!r} isn't a changed go.mod")
    if (file, directive) in seen:
        problems.append(f"{where}: the {directive} directive of {file!r} is listed twice")
    seen.add((file, directive))
    old, new = raised["from"], raised["to"]
    keys = {v: gover.directive_key(directive, v) for v in (old, new) if v is not None}
    if any(k is None for k in keys.values()):
        problems.append(f"{where}: not a {directive} directive's version in Go's order")
    elif old is not None and new is not None and not keys[old] < keys[new]:
        problems.append(f"{where}: {old!r} to {new!r} isn't a raise")
    return problems


def _removal_problems(
    removed: dict[str, Any], raises: list[dict[str, Any]], where: str
) -> list[str]:
    """A toolchain line is only removed as Go's tooling removes it: when the go directive of
    the same file is raised to at least the toolchain's version."""
    if removed["directive"] != "toolchain" or removed["from"] is None:
        return [f"{where}: only a toolchain line may be removed"]
    old = gover.toolchain_key(removed["from"])
    go = [r for r in raises if r["file"] == removed["file"] and r["directive"] == "go"]
    new = gover.key(go[0]["to"]) if go and isinstance(go[0]["to"], str) else None
    if old is None or new is None or new < old:
        return [
            f"{where}: a toolchain removal needs the go directive of {removed['file']!r} "
            "raised to at least the toolchain"
        ]
    return []
