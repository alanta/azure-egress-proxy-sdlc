"""The prepare record: its JSON Schema and the checks a schema can't express.

The record has one schema, which changes with the code; `schema_version` only marks it. The
checks hold the record to what the design says follows from what: a held unit has its
escalation, a unit that failed verification has the verification, a unit left out for CI has the
search that found it, and a releasable integration has a passed CI and dry run on its tip.
"""

import hashlib
import json
import re
from datetime import datetime
from functools import cache
from importlib.resources import files
from pathlib import PurePosixPath
from typing import Any

from jsonschema import Draft202012Validator

from sdlc import gover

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


# The unit PRs the release PR replaces.
PR_SECTIONS = ("closed_prs", "prs_not_closed")

# Check run conclusions of a completed run, and of a check suite. A run or suite that awaits
# approval is still to come; one that is stale, or concluded in a way not listed here, says
# nothing about the change.
SUCCESSFUL = ("success", "neutral", "skipped")
FAILED = ("failure", "timed_out", "cancelled", "startup_failure")
AWAITING = ("action_required",)
# The app whose check suite holds a fork PR's workflow runs until they are approved.
ACTIONS_APP = "github-actions"


# What identifies a target. Only an action pinned by commit SHA has a `digest`.
TARGET_FIELDS = ("dependency", "current", "version", "digest")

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
# The `stopped.detail` of a refused attempt that left nothing to refuse.
CHANGED_NOTHING = "the agent changed nothing"


def target_identity(target: dict[str, Any]) -> dict[str, Any]:
    """The fields that say which target it is, without those it lacks. A target is written in a
    trailer as exactly these."""
    return {field: target[field] for field in TARGET_FIELDS if field in target}


def canonical_targets(targets: list[dict[str, Any]]) -> str:
    """Targets as one line of ASCII JSON, the same for the same targets whatever their order
    or extra fields, so that comparing two of them is exact. The branch's Sdlc-Targets
    trailer holds this line."""
    kept = [target_identity(t) for t in targets]
    kept.sort(key=lambda t: (t["dependency"], t["current"] or "", t["version"]))
    return json.dumps(kept, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


@cache
def schema() -> dict[str, Any]:
    return json.loads(files("sdlc").joinpath("schemas/prepare-record.json").read_text())


def validate_prepare_record(record: Any) -> list[str]:
    """Return every problem with a prepare record; an empty list means it is valid."""
    validator = Draft202012Validator(schema(), format_checker=Draft202012Validator.FORMAT_CHECKER)
    problems = [
        f"{error.json_path}: {error.message}"
        for error in sorted(validator.iter_errors(record), key=lambda e: e.json_path)
    ]
    return problems or consistency_problems(record)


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


def _another_apps(run: dict[str, Any]) -> bool:
    """Whether a check run is known to be another app's than GitHub Actions."""
    app = run.get("app")
    return isinstance(app, str) and app != ACTIONS_APP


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
    keys = [gover.directive_key(directive, v) for v in (old, new) if v is not None]
    known = [k for k in keys if k is not None]
    if len(known) < len(keys):
        problems.append(f"{where}: not a {directive} directive's version in Go's order")
    elif old is not None and new is not None and not known[0] < known[1]:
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


# The ecosystem of a transitive entry, by its id's prefix: a lock file's package, a go.sum
# module, or a go.mod requirement.
TRANSITIVE_ECOSYSTEMS = {"locked": "nuget", "gosum": "go", "gomod": "go"}


# A module's name as the record may show it; any other is described by a digest of it, since
# a lock file's package names may be the agent's text.
SHOWN_MODULE = re.compile(r"[A-Za-z0-9._/@+~-]{1,200}")


def added_modules(check: dict[str, Any]) -> list[str]:
    """The modules a change adds transitively (the maintainer's decision 5): each transitive
    entry the check accepts without a `from`, once per ecosystem and name, so a module in
    go.mod and go.sum counts once, and a NuGet package once whatever its case; as
    `ecosystem:name`, sorted. A name that isn't plainly one is described by a digest."""
    found = set()
    for moved in check.get("transitive_changes", []):
        if moved["from"] is not None:
            continue
        prefix = moved["dependency"].split(":", 1)[0]
        ecosystem = TRANSITIVE_ECOSYSTEMS.get(prefix, "other")
        name = moved["name"].casefold() if ecosystem == "nuget" else moved["name"]
        if not SHOWN_MODULE.fullmatch(name):
            digest = hashlib.sha256(name.encode("utf-8", "surrogatepass")).hexdigest()[:12]
            name = f"(a name that isn't shown, {digest})"
        found.add(f"{ecosystem}:{name}")
    return sorted(found)


def agent_steps(record: dict[str, Any]) -> list[dict[str, Any]]:
    """This run's agent steps, in the order the run took them: the units' by position, then
    the integration's repair, then the release PR's comment's."""
    steps = [
        s for u in record["units"] for s in u["steps"] if s["this_run"] and s["kind"] == "agent"
    ]
    step = record["integration"].get("repair", {}).get("step")
    if step is not None and step["this_run"]:
        steps.append(step)
    return steps + record["release_pr"].get("comment", {}).get("steps", [])


def holds_tip(release_pr: dict[str, Any], tip: str) -> bool:
    """Whether an open release PR holds the integration's tip: opened or updated this pass, or
    kept with its head at it."""
    action = release_pr["action"]
    return action in ("opened", "updated") or (
        action == "kept" and release_pr.get("ci", {}).get("head") == tip
    )


# A verification excerpt's bound in all, per change (design decision 6).
EXCERPTS_LENGTH = 32000
# The stages of releasability, in the order they are checked (`prepare.fork.releasable`).
STAGES = ("unit", "push", "ci", "dry_run", "release_ci")
# Spending compares sums of reported costs, which floating point doesn't add exactly.
CENTS = 0.005

# The outcomes a marker pushed this run remembers, and the outcome the unit then has.
MARKED = ("apply_failed", "check_failed", "verify_failed", "ci_failed", "held")
# The outcomes that always leave a unit without a result (`without_result`).
UNSETTLED = ("deferred", "verify_unknown", "refusals_unknown")
# Outcomes of a unit that took no step this run.
# What the tools name for an image this run used.
AGENT_TOOLS = ("claude-code",)
VERIFICATION_TOOLS = ("go", "python3", "python3.12")
NO_STEP = ("no_applier_yet", "already_attempted", "closed_by_maintainer")
INTEGRATION = "integration"


def without_result(unit: dict[str, Any]) -> bool:
    """Whether a run left the unit out without knowing whether its needs are gone: its outcome is
    unsettled, or who closed its PR, or that PR's targets, couldn't be read."""
    closed = unit.get("closed_pr")
    if closed is not None:
        return closed["closed_by"] == "unknown" or closed["targets"] is None
    return unit["outcome"] in UNSETTLED


def consistency_problems(record: dict[str, Any]) -> list[str]:
    problems = timestamp_problems(record)

    fork = record["fork"]
    # GitHub logins are case-insensitive.
    if fork["repository"].split("/")[0].casefold() != fork["account"].casefold():
        problems.append("$.fork.repository: not owned by the machine account")
    problems += _pr_problems(record)

    if record.get("closing", {}).get("state") == "not_done":
        for section in PR_SECTIONS:
            if record.get(section):
                problems.append(f"$.{section}: PRs are listed, yet closing says it wasn't done")

    units = record["units"]
    names: set[str] = set()
    for i, unit in enumerate(units):
        path = f"$.units[{i}]"
        if unit["name"] in names:
            problems.append(f"{path}.name: duplicate unit name {unit['name']!r}")
        names.add(unit["name"])
        if unit["position"] != i + 1:
            problems.append(f"{path}.position: {unit['position']}, but it is unit {i + 1} in order")
        problems += _unit_problems(unit, path, record)
    for section in PR_SECTIONS:
        for i, entry in enumerate(record.get(section, [])):
            if entry["unit"] in names:
                problems.append(
                    f"$.{section}[{i}].unit: {entry['unit']!r} is a selected unit, handled there"
                )

    problems += _integration_problems(record)
    problems += _escalation_problems(record)
    problems += _release_problems(record)
    problems += _spending_problems(record)
    problems += _tools_problems(record)
    problems += _stage_problems(record["integration"]["releasable"]["stages"])
    problems += _need_problems(record.get("needs"))
    problems += _pass_spending_problems(record)
    return problems


def _tools_problems(record: dict[str, Any]) -> list[str]:
    """Each tool is named once per image, and each image this run used is named with what it
    holds: Claude Code for an agent step; Go, python3 and its interpreter for a verification.
    A kept change was verified by an earlier run, so its verification doesn't count."""
    problems = []
    named: set[tuple[str, str]] = set()
    for i, tool in enumerate(record["tools"]):
        if (tool["name"], tool["image"]) in named:
            problems.append(f"$.tools[{i}]: {tool['name']} is named twice for its image")
        named.add((tool["name"], tool["image"]))
    needs = {(name, s["image"]) for s in agent_steps(record) for name in AGENT_TOOLS}
    repair = record["integration"].get("repair", {})
    for holder in [*record["units"], repair]:
        if holder.get("joined") == "kept":
            continue
        verifications = [holder.get("verification"), holder.get("before", {}).get("verification")]
        verifications.append(holder.get("repair", {}).get("before", {}).get("verification"))
        for verification in verifications:
            if verification is not None and verification["image"] is not None:
                needs.update((name, verification["image"]) for name in VERIFICATION_TOOLS)
    problems += [
        f"$.tools: no {name} named for the image {image}"
        for name, image in sorted(needs - named, key=lambda need: (need[1], need[0]))
    ]
    return problems


def _pr_problems(record: dict[str, Any]) -> list[str]:
    """PRs on the subject are the subject's, PRs inside the fork are the fork's."""
    subject, fork = record["subject"]["repository"], record["fork"]["repository"]
    prs = [
        (f"$.units[{i}].closed_pr.pr", u["closed_pr"]["pr"], subject)
        for i, u in enumerate(record["units"])
        if "pr" in u.get("closed_pr", {})
    ]
    for section in PR_SECTIONS:
        prs += [
            (f"$.{section}[{i}].pr", entry["pr"], subject)
            for i, entry in enumerate(record.get(section, []))
        ]
    if "pr" in record["release_pr"]:
        prs.append(("$.release_pr.pr", record["release_pr"]["pr"], subject))
    integration = record["integration"]
    if "pr" in integration.get("fork_pr", {}):
        prs.append(("$.integration.fork_pr.pr", integration["fork_pr"]["pr"], fork))
    if "pr" in integration.get("search", {}).get("trial_pr", {}):
        prs.append(
            ("$.integration.search.trial_pr.pr", integration["search"]["trial_pr"]["pr"], fork)
        )
    return [
        f"{path}.url: not PR {pr['number']} of {repository}"
        for path, pr, repository in prs
        if pr["url"] != f"https://github.com/{repository}/pull/{pr['number']}"
    ]


def _unit_problems(unit: dict[str, Any], path: str, record: dict[str, Any]) -> list[str]:
    problems = step_problems(unit["steps"], f"{path}.steps")
    outcome = unit["outcome"]
    this_run = [s for s in unit["steps"] if s["this_run"]]
    for j, step in enumerate(unit["steps"]):
        # What the proxy refused is known for this run's agent steps only.
        if step["kind"] == "agent" and step["this_run"] != ("refused_hosts" in step):
            problems.append(
                f"{path}.steps[{j}].refused_hosts: only and always on an agent step of this run"
            )

    stopped = unit.get("stopped", {})
    if "dependency" in stopped and stopped["dependency"] not in {
        t["dependency"] for t in unit["targets"]
    }:
        problems.append(f"{path}.stopped.dependency: not a target of the unit")

    if outcome in NO_STEP and this_run:
        problems.append(f"{path}: it is {outcome}, yet this run took a step")
    joined = unit.get("joined")
    if joined in ("kept", "carried") and this_run:
        problems.append(f"{path}: it was {joined}, yet this run took a step")
    if joined == "built" and not this_run:
        problems.append(f"{path}: it was built, yet this run took no step")
    if joined in ("carried", "built") and unit["built_on"] == record["integration"]["tip"]:
        problems.append(f"{path}.built_on: the integration's tip, yet its change is on it")

    if outcome == "integrated":
        # An empty list says the proxy refused nothing; null says its log couldn't be read,
        # which is unknown, never nothing.
        lists = [s["refused_hosts"] for s in this_run if s["kind"] == "agent"]
        if "verification" in unit:
            lists.append(unit["verification"]["refused_hosts"])
        # A host refused while verifying the change before its repair holds it too. A log
        # that couldn't be read then is the failed verification's, which the repair replaced.
        before = unit.get("repair", {}).get("before", {})
        if "verification" in before:
            lists.append(before["verification"]["refused_hosts"] or [])
        refused = [h for hosts in lists for h in hosts or []]
        if refused:
            problems.append(f"{path}: integrated, yet the sandbox's proxy refused {refused[0]!r}")
        if None in lists:
            problems.append(f"{path}: integrated, yet what the sandbox's proxy refused is unknown")

    # An agent step whose proxy log couldn't be read ends the unit's run as refusals_unknown,
    # without a marker, whatever else failed: nothing shows the agent stayed within the
    # allowlist, and a marker would stop the next run from finding out.
    for j, step in enumerate(unit["steps"]):
        if not (step["this_run"] and step["kind"] == "agent" and step["refused_hosts"] is None):
            continue
        if step is not this_run[-1]:
            problems.append(
                f"{path}.steps[{j}]: what the sandbox's proxy refused is unknown, yet the unit "
                "took another step"
            )
        if outcome not in ("integrated", "refusals_unknown"):
            problems.append(
                f"{path}.steps[{j}]: what the sandbox's proxy refused is unknown, yet the unit "
                f"is {outcome}"
            )
    if outcome == "refusals_unknown":
        last = this_run[-1] if this_run else {}
        if last.get("kind") != "agent" or last.get("refused_hosts", []) is not None:
            problems.append(
                f"{path}: what the sandbox's proxy refused is unknown, yet the last step of this "
                "run isn't an agent step that says so"
            )
        for s in this_run:
            if s["kind"] == "agent" and s["refused_hosts"]:
                problems.append(
                    f"{path}: the sandbox's proxy refused {s['refused_hosts'][0]!r}, so it is "
                    "held, not refusals_unknown"
                )

    if "check" in unit:
        problems += check_problems(unit, unit["check"], f"{path}.check")
    if "verification" in unit:
        problems += verification_problems(unit["verification"], f"{path}.verification")
    problems += _repair_problems(unit, path)
    problems += _marker_problems(unit, path, record)
    problems += _review_problems(unit, path)
    return problems


def check_problems(unit: dict[str, Any], check: dict[str, Any], path: str) -> list[str]:
    """With derived targets counted as the unit's own: compared, never
    blamed as another dependency or listed as transitive; and a derived target that wasn't
    reached is one the check derived."""
    problems = []
    targets = {t["dependency"] for t in unit["targets"]}
    derived = {t["dependency"] for t in check["derived_targets"]}
    own = targets | derived
    if targets & derived:
        problems.append(f"{path}.derived_targets: a target of the unit is also derived")
    unknown = any(f["kind"] == "unknown" for f in check["failures"])
    for dep_id in sorted(own - set(check["compared"])) if not unknown else []:
        problems.append(f"{path}.compared: the target {dep_id!r} wasn't compared")
    for j, failure in enumerate(check["failures"]):
        dep_id = failure.get("dependency")
        kind = failure["kind"]
        if kind == "target_not_reached" and dep_id not in targets:
            problems.append(f"{path}.failures[{j}]: {dep_id!r} isn't a target of the unit")
        if kind == "derived_target_not_reached" and dep_id not in derived:
            problems.append(f"{path}.failures[{j}]: {dep_id!r} isn't a derived target")
        if kind in ("other_dependency_changed", "declaration_added") and dep_id in own:
            problems.append(f"{path}.failures[{j}]: {dep_id!r} is a target of the unit")

    problems += _cause_problems(check, targets, path)
    problems += _pin_problems(unit, check, path)

    listed: set[str] = set()
    for j, moved in enumerate(check["transitive_changes"]):
        where = f"{path}.transitive_changes[{j}]"
        if moved["dependency"] in own:
            problems.append(f"{where}: {moved['dependency']!r} is a target of the unit")
        if moved["dependency"] in listed:
            problems.append(f"{where}: {moved['dependency']!r} is listed twice")
        listed.add(moved["dependency"])
        if moved["from"] == moved["to"]:
            problems.append(f"{where}: it didn't move")
        if moved["file"] not in check["changed_paths"]:
            problems.append(f"{where}.file: {moved['file']!r} isn't a changed path")

    built = {f for s in unit["steps"] for f in s["changed_files"]}
    for changed in sorted(set(check["changed_paths"]) - built):
        problems.append(f"{path}.changed_paths: no step changed {changed!r}")

    changed = set(check["changed_paths"])
    review = set(check["review_paths"])
    flagged = {p for p in changed if is_review_path(p)}
    if not flagged <= review or not all(
        p in changed and (p in flagged or is_guarded(p)) for p in review
    ):
        problems.append(f"{path}.review_paths: not the changed paths that need review")
    raises = check["directive_raises"]
    if check["needs_review"] != bool(check["review_paths"] or raises or move_reasons(check)):
        problems.append(
            f"{path}.needs_review: disagrees with review_paths, directive_raises, the required "
            "raised_targets, the SDK and forced raises, and pins"
        )
    seen: set[tuple[str, str]] = set()
    for j, raised_one in enumerate(raises):
        problems += _raise_problems(raised_one, check, seen, f"{path}.directive_raises[{j}]")
        if raised_one["to"] is None:
            problems += _removal_problems(raised_one, raises, f"{path}.directive_raises[{j}]")
    return problems


# The review reasons `move_reasons` gives.
MOVE_KINDS = ("sdk_raise", "forced_raise", "raised_target", "pin")


def move_reasons(check: dict[str, Any]) -> list[dict[str, Any]]:
    """The review reasons the declarations a change moves beyond its plan give: each MSBuild
    SDK raise, each central version that raise forces, each target raised past its planned
    version because another package requires it, and each pin. A target superseded by its
    declaration's move gives none of its own: the declaration's move is what is reviewed."""
    reasons: list[dict[str, Any]] = []
    for d in check["derived_targets"]:
        moved = {"dependency": d["dependency"], "version": d["version"]}
        if "sets" in d:
            reasons.append({"kind": "sdk_raise", **moved})
        if "required_by" in d:
            reasons.append({"kind": "forced_raise", **moved, "required_by": d["required_by"]})
    reasons += [
        {"kind": "raised_target", "dependency": r["dependency"], "version": r["version"]}
        for r in check.get("raised_targets", [])
        if "required_by" in r
    ]
    reasons += [
        {
            "kind": "pin",
            "dependency": p["dependency"],
            "version": p["version"],
            "projects": p["projects"],
        }
        for p in check.get("pins", [])
    ]
    return reasons


def _cause_problems(check: dict[str, Any], targets: set[str], path: str) -> list[str]:
    """Each derived target follows a cause the change shows, of its own ecosystem: a go raise
    the check lists, for a declaration of the Go toolchain, which is never NuGet's; for a NuGet
    declaration, an SDK raise that reaches locked targets of the unit, listed sorted, or a
    minimum it was raised to exactly, which a lock file records where an SDK raise of the
    change reaches a target."""
    problems = []
    raised = {(r["file"], r["to"]) for r in check["directive_raises"] if r["directive"] == "go"}
    locked = {t for t in targets if t.startswith("locked:")}
    sdk_locks = {_locked(s)[0] for d in check["derived_targets"] for s in d.get("sets", [])}
    for j, target in enumerate(check["derived_targets"]):
        where = f"{path}.derived_targets[{j}]"
        nuget = target["dependency"].startswith("nuget:")
        cause = target.get("raise")
        if cause is not None and (nuget or (cause["file"], cause["to"]) not in raised):
            problems.append(f"{where}.raise: not a go raise the check lists of a Go declaration")
        sets = target.get("sets")
        if sets is not None and (not nuget or not set(sets) <= locked):
            problems.append(f"{where}.sets: not a NuGet SDK's raise of locked targets of the unit")
        if sets is not None and sets != sorted(sets):
            problems.append(f"{where}.sets: not sorted")
        minimum = target.get("required_by")
        if minimum is not None and (not nuget or minimum["version"] != target["version"]):
            problems.append(f"{where}.required_by: not the minimum a NuGet declaration rose to")
        if minimum is not None and minimum["file"] not in sdk_locks:
            problems.append(f"{where}.required_by: not in a lock file an SDK raise reaches")
    return problems


def _pin_problems(unit: dict[str, Any], check: dict[str, Any], path: str) -> list[str]:
    """Each pin adds a declaration to its central file, and each of its projects locks the
    package as a target of the unit at the pin's version, in the lock file beside it. The
    change changes that file and each of its projects, which are listed sorted."""
    problems = []
    changed = set(check["changed_paths"])
    locked = set()  # each locked target's directory, package and version
    for t in unit["targets"]:
        if t["dependency"].startswith("locked:"):
            lock, package = _locked(t["dependency"])
            locked.add((str(PurePosixPath(lock).parent), package, t["version"]))
    for j, pin in enumerate(check.get("pins", [])):
        where = f"{path}.pins[{j}]"
        if not pin["dependency"].startswith(f"nuget:{pin['central']}:"):
            problems.append(f"{where}.dependency: not a declaration in its central file")
        package = _package(pin["dependency"])
        for k, project in enumerate(pin["projects"]):
            if (str(PurePosixPath(project).parent), package, pin["version"]) not in locked:
                problems.append(
                    f"{where}.projects[{k}]: its lock file has no target of the unit at the pin"
                )
        if pin["projects"] != sorted(pin["projects"]):
            problems.append(f"{where}.projects: not sorted")
        if not {pin["central"], *pin["projects"]} <= changed:
            problems.append(f"{where}: its central file and projects aren't all changed paths")
    return problems


def _package(dep_id: str) -> str:
    """The NuGet package a `nuget:` or `locked:` id names, which compares without case."""
    return dep_id.rpartition(":")[2].casefold()


def _locked(dep_id: str) -> tuple[str, str]:
    """The lock file and the package, as `_package` gives it, of a `locked:` id."""
    lock, _, _ = dep_id.removeprefix("locked:").rpartition(":")
    return lock, _package(dep_id)


def verification_problems(verification: dict[str, Any], path: str) -> list[str]:
    """The result is what its commands say, and their excerpts stay within the bound."""
    problems = []
    states = {c["state"] for c in verification["commands"]}
    if "failed" in states:
        shown = "failed"
    elif (
        "unknown" in states
        or "reason" in verification
        or verification["refused_hosts"] is None
        or any("refused" in go for go in verification["go"])
    ):
        # A verification that couldn't run at all has no command to show it, only its reason;
        # one whose proxy log couldn't be read can't say it needed nothing the proxy refused.
        shown = "unknown"
    else:
        shown = "passed"
    if verification["result"] != shown:
        problems.append(
            f"{path}.result: {verification['result']!r}, but its commands show {shown!r}"
        )
    if "reason" in verification and verification["result"] != "unknown":
        problems.append(f"{path}.reason: only an unknown verification gives a reason")
    if verification["image"] is None and (
        "reason" not in verification
        or verification["refused_hosts"] is not None
        or any(c["exit_code"] is not None for c in verification["commands"])
        or verification["go"]
    ):
        problems.append(
            f"{path}.image: null only when the sandbox didn't start: no command ran, nothing "
            "was read, and a reason says why"
        )
    total = sum(len(c.get("excerpt", "")) for c in verification["commands"])
    if total > EXCERPTS_LENGTH:
        problems.append(f"{path}.commands: {total} characters of excerpts, over {EXCERPTS_LENGTH}")
    return problems


def _repair_problems(unit: dict[str, Any], path: str) -> list[str]:
    """A unit's one repair agrees with its steps, what triggered it and the unit's outcome."""
    problems = []
    repairs = [s for s in unit["steps"] if s.get("role") == "repair"]
    repair = unit.get("repair")
    if repair is None:
        if any(s["this_run"] for s in repairs):
            problems.append(f"{path}.repair: this run repaired the change, yet says nothing of it")
        return problems
    path = f"{path}.repair"
    state, outcome = repair["state"], unit["outcome"]
    ran = state in ("passed", "failed", "not_remembered")
    if ran != any(s["this_run"] for s in repairs):
        problems.append(f"{path}.state: {state!r}, but this run's steps say otherwise")
    if not ran and repairs:
        problems.append(f"{path}: no repair was made, yet the steps list one")
    expected = {
        "passed": ("integrated",),
        # A repair the sandbox's proxy refused a host for holds the unit (supply chain).
        "failed": ("apply_failed", "check_failed", "verify_failed", "held"),
        "not_remembered": (
            "apply_failed",
            "check_failed",
            "verify_failed",
            "verify_unknown",
            "refusals_unknown",
        ),
        "deferred": ("deferred",),
        "not_run": ("apply_failed", "check_failed", "verify_failed"),
    }[state]
    if outcome not in expected:
        problems.append(f"{path}.state: {state!r}, yet the unit is {outcome}")
    before = repair.get("before")
    if before is None:
        if ran:
            problems.append(f"{path}.before: the change it repaired isn't recorded")
        return problems
    if repair["trigger"] == "check" and (
        before["check"]["result"] != "failed" or "verification" in before
    ):
        problems.append(f"{path}.before: a repair for its check follows a check that failed")
    if repair["trigger"] == "verification" and (
        before["check"]["result"] != "passed"
        or before.get("verification", {}).get("result") != "failed"
    ):
        problems.append(
            f"{path}.before: a repair for its verification follows a passed check and a "
            "verification that failed"
        )
    if "verification" in before:
        if repair["trigger"] == "verification" and before["verification"]["refused_hosts"] is None:
            problems.append(
                f"{path}.before: what the sandbox's proxy refused is unknown, so the failed "
                "verification isn't repaired"
            )
        problems += verification_problems(before["verification"], f"{path}.before.verification")
    return problems


def _marker_problems(unit: dict[str, Any], path: str, record: dict[str, Any]) -> list[str]:
    """A marker pushed this run remembers the unit's own outcome; one found from an earlier
    run keeps the unit out; a unit left out for CI is the search's culprit."""
    problems = []
    outcome = unit["outcome"]
    marker = unit.get("marker")
    if marker is None:
        if outcome == "held":
            problems.append(f"{path}.marker: a held unit keeps a marker")
        return problems
    path = f"{path}.marker"
    if marker["state"] == "found":
        if outcome not in ("already_attempted", "held"):
            problems.append(f"{path}.state: an earlier marker, yet the unit is {outcome}")
        if outcome == "held" and marker["outcome"] != "held":
            problems.append(f"{path}.outcome: a held unit's marker says it is held")
        if outcome == "already_attempted" and marker["outcome"] == "held":
            problems.append(f"{path}.outcome: a held marker keeps the unit held")
        return problems
    if outcome not in MARKED:
        problems.append(f"{path}: this run's marker, yet the unit is {outcome}")
    elif marker["outcome"] != outcome:
        problems.append(f"{path}.outcome: {marker['outcome']!r}, but the unit is {outcome}")
    if outcome == "verify_failed" and unit.get("verification", {}).get("refused_hosts", []) is None:
        # A host the proxy refused may have failed it: it would hold the unit, not mark it.
        problems.append(f"{path}: what the sandbox's proxy refused is unknown, yet it is marked")
    if (
        marker["state"] == "pushed"
        and not _may_push(record)
        and not record["integration"]["guard"].get("rechecked")
    ):
        problems.append(f"{path}.state: pushed, yet nothing may be pushed this run")
    repaired = any(s.get("role") == "repair" for s in unit["steps"])
    if marker["repair"] != repaired:
        problems.append(f"{path}.repair: disagrees with the steps")
    if outcome == "ci_failed":
        search = record["integration"].get("search", {})
        failing = set(search.get("failing_checks", []))
        if not set(marker["checks"]) <= failing:
            problems.append(f"{path}.checks: not among the checks the search looked for")
    return problems


def _review_problems(unit: dict[str, Any], path: str) -> list[str]:
    """Each reason the unit needs review is one the record shows, and each it shows is
    listed: a breaking unit, an agent step, a pseudo-version target, and, where its check is
    recorded, a Go directive raise, the raises and pins it found (`move_reasons`), and each path
    the diff policy flags."""
    if "review" not in unit:
        return []
    kinds = [r["kind"] for r in unit["review"]]
    problems = []
    if len(set(map(_review_key, unit["review"]))) != len(kinds):
        problems.append(f"{path}.review: a reason is listed twice")
    expected = {
        "breaking": unit["breaking"],
        "agent": any(s["kind"] == "agent" for s in unit["steps"]),
    }
    for kind, holds in expected.items():
        if (kind in kinds) != holds:
            problems.append(f"{path}.review: {kind} is listed exactly when it holds")
    pseudo = {t["dependency"] for t in unit["targets"] if t.get("pseudo_version")}
    listed = {r["dependency"] for r in unit["review"] if r["kind"] == "pseudo_version"}
    if listed != pseudo:
        problems.append(f"{path}.review: not the unit's pseudo-version targets")
    check = unit.get("check")
    if check is not None:
        moves = {json.dumps(r, sort_keys=True) for r in move_reasons(check)}
        listed_moves = {
            json.dumps(r, sort_keys=True) for r in unit["review"] if r["kind"] in MOVE_KINDS
        }
        if moves != listed_moves:
            problems.append(f"{path}.review: not the raises and pins its check found")
        problems += _raised_problems(unit, check, path)
        if ("directive_raise" in kinds) != bool(check["directive_raises"]):
            problems.append(f"{path}.review: directive_raise is listed exactly when it holds")
        paths = {r["path"] for r in unit["review"] if r["kind"] == "path"}
        if paths != set(check["review_paths"]):
            problems.append(f"{path}.review: not the paths its check flags")
        modules = [r["modules"] for r in unit["review"] if r["kind"] == "transitive_modules"]
        if modules != ([added_modules(check)] if added_modules(check) else []):
            problems.append(f"{path}.review: not the modules its check adds transitively")
    return problems


def _raised_problems(unit: dict[str, Any], check: dict[str, Any], path: str) -> list[str]:
    """Each target the check found raised is a target of the unit, at its planned version and
    without a failure, raised for its cause: a Go module required by another of its targets at
    that target's version, a locked package at exactly the minimum another package of its lock
    file records, or a locked package superseded by a NuGet declaration of that package, which
    the unit moves to the version it ended at."""
    planned = {t["dependency"]: t["version"] for t in unit["targets"]}
    moved = planned | {d["dependency"]: d["version"] for d in check["derived_targets"]}
    failed = {f.get("dependency") for f in check["failures"]}
    problems = []
    for i, raised in enumerate(check.get("raised_targets", [])):
        dependency = raised["dependency"]
        by = raised.get("required_by")
        if by is None:
            new = raised["superseded_by"]
            holds = (
                dependency.startswith("locked:")
                and new["dependency"].startswith("nuget:")
                and _package(new["dependency"]) == _package(dependency)
                and moved.get(new["dependency"]) == new["version"] == raised["version"]
            )
        elif "package" in by:
            lock = f"locked:{by['file']}:"
            holds = (
                dependency.startswith(lock)
                and _package(dependency) != by["package"].casefold()
                and by["version"] == raised["version"]
            )
        else:
            holds = (
                dependency.startswith("gomod:")
                and by["dependency"] != dependency
                and planned.get(by["dependency"]) == by["version"]
                and by["dependency"] not in failed
            )
        if not holds or planned.get(dependency) != raised["planned"] or dependency in failed:
            problems.append(
                f"{path}.check.raised_targets[{i}]: not a target raised for the cause it names"
            )
    return problems


def _review_key(reason: dict[str, Any]) -> tuple[str, str]:
    detail = reason.get("path") or reason.get("dependency") or ",".join(reason.get("modules", []))
    return reason["kind"], detail


def _integration_problems(record: dict[str, Any]) -> list[str]:
    problems = []
    integration = record["integration"]
    path = "$.integration"
    if integration["scanned"] != record["scan"]["commit"]:
        problems.append(f"{path}.scanned: not the scanned commit")

    units = record["units"]
    integrated = [u["name"] for u in units if u["outcome"] == "integrated"]
    groups = integration["groups"]
    names = [g["unit"] for g in groups]
    repaired = names[-1:] == [INTEGRATION]
    if names[: len(names) - repaired] != integrated:
        problems.append(f"{path}.groups: not the integrated units in order")
    if INTEGRATION in names[: len(names) - 1]:
        problems.append(f"{path}.groups: the integration's repair is the top group only")
    repair = integration.get("repair")
    if repaired != (repair is not None and repair["state"] == "passed"):
        problems.append(
            f"{path}.groups: the integration's group is there exactly when its repair passed"
        )
    top = groups[-1]["top"] if groups else integration["scanned"]
    if integration["tip"] != top:
        problems.append(f"{path}.tip: not the top of its last group, or the scanned commit")
    problems += _joined_problems(record)
    tops = {g["unit"]: g["top"] for g in groups}
    base = integration["scanned"]
    for i, unit in enumerate(units):
        # Each change is built on the integration's state so far: the top of the last unit
        # below it that joined. A unit left out for CI was built on an earlier branch.
        if "built_on" in unit and unit["outcome"] != "ci_failed" and unit["built_on"] != base:
            problems.append(f"$.units[{i}].built_on: not the integration's state below it")
        if unit["outcome"] == "integrated" and unit["name"] in tops:
            base = tops[unit["name"]]
            group = groups[names.index(unit["name"])]
            if group["repair"] != any(s.get("role") == "repair" for s in unit["steps"]):
                problems.append(
                    f"{path}.groups: {unit['name']!r}'s repair disagrees with its steps"
                )
    if repaired and not groups[-1]["repair"]:
        problems.append(f"{path}.groups: the integration's group is its repair")

    guard = integration["guard"]
    if guard["state"] != "passed":
        settings = {p["setting"] for p in guard["problems"]}
        escalated = {
            e["concerns"]["setting"]
            for e in record["escalations"]
            if e["category"] == "permissions"
        }
        for setting in sorted(settings - escalated):
            problems.append(f"{path}.guard: {setting!r} isn't escalated as permissions")

    ci = integration.get("ci")
    if ci is not None:
        problems += _ci_problems(ci, f"{path}.ci")
        problems += failed_check_problems(ci, f"{path}.ci")
    if repair is not None:
        problems += _integration_repair_problems(
            repair, ci, _below_repair(integration), f"{path}.repair"
        )
    problems += _search_problems(record)
    problems += _releasable_problems(record)
    problems += _no_push_problems(record)
    return problems


def _joined_problems(record: dict[str, Any]) -> list[str]:
    """Kept groups are the bottom of a branch found for the same scanned commit, carried ones
    come from a branch of an earlier one, and everything above the first change is built or
    carried: once a group is rebuilt, nothing above it is kept."""
    found = record["integration"]["found"]["state"]
    problems = []
    rebuilt = False
    for i, unit in enumerate(record["units"]):
        joined = unit.get("joined")
        if joined is None:
            continue
        path = f"$.units[{i}].joined"
        if joined == "kept" and (rebuilt or found != "same_scan"):
            problems.append(f"{path}: kept, yet it isn't in the bottom of the branch as found")
        if joined == "carried" and found != "moved":
            problems.append(f"{path}: carried, yet the branch wasn't found on an earlier commit")
        rebuilt = rebuilt or joined != "kept"
    repair = record["integration"].get("repair", {})
    if repair.get("joined") == "kept" and (rebuilt or found != "same_scan"):
        problems.append("$.integration.repair.joined: kept, yet a group below it was rebuilt")
    if repair.get("joined") == "carried" and (
        found != "moved" or any(u.get("joined") == "built" for u in record["units"])
    ):
        problems.append(
            "$.integration.repair.joined: carried, yet not every unit below it was kept or carried"
        )
    return problems


def _may_push(record: dict[str, Any]) -> bool:
    """Whether the run may push: the guard is met and no escalation stops every push."""
    return record["integration"]["guard"]["state"] == "passed" and not any(
        e["holds"] == "pushes" for e in record["escalations"]
    )


def _no_push_problems(record: dict[str, Any]) -> list[str]:
    """When nothing may be pushed, nothing was: no branch, marker, trial, dispatch or
    release."""
    if _may_push(record):
        return []
    integration = record["integration"]
    problems = []
    # A guard found failing when read again, right before the integration or sdlc/release is
    # pushed, says nothing of what was pushed before then, with the guard met.
    earlier = () if integration["guard"].get("rechecked") else ("push", "base_branch")
    for branch in earlier:
        if integration.get(branch, {}).get("state", "not_attempted") != "not_attempted":
            problems.append(f"$.integration.{branch}: pushed or tried, yet nothing may be pushed")
    if integration.get("search", {}).get("state") == "testing":
        problems.append("$.integration.search.state: sdlc/trial moved, yet nothing may be pushed")
    if integration["dry_run"]["dispatched"]:
        problems.append("$.integration.dry_run.dispatched: yet nothing may be pushed")
    if record["release_pr"]["action"] in ("opened", "updated"):
        problems.append("$.release_pr.action: pushed, yet nothing may be pushed")
    return problems


def failed_check_problems(ci: dict[str, Any], path: str) -> list[str]:
    """The failed checks are the failed runs, each classified once; without the base's CI,
    each is base unknown; only a GitHub Actions run is readable."""
    problems = []
    failed = {r["name"]: r for r in ci["check_runs"] if r["conclusion"] in FAILED}
    listed = [c["name"] for c in ci["failed_checks"]]
    if sorted(listed) != sorted(failed):
        problems.append(f"{path}.failed_checks: not the failed check runs")
    for j, check in enumerate(ci["failed_checks"]):
        where = f"{path}.failed_checks[{j}]"
        run = failed.get(check["name"])
        if run is not None and run["conclusion"] != check["conclusion"]:
            problems.append(f"{where}.conclusion: not the run's")
        if run is not None and check["readable"] != (run.get("app") == "github-actions"):
            problems.append(f"{where}.readable: only a GitHub Actions check run is readable")
        if ci.get("base", {}).get("state") == "unknown" and check["base"] != "base_unknown":
            problems.append(f"{where}.base: the base's CI wasn't read, so it is base_unknown")
    return problems


def _below_repair(integration: dict[str, Any]) -> str | None:
    """The commit the integration's repair on the branch was made on: the top of the units'
    groups. None when there is none."""
    groups = [g for g in integration["groups"] if g["unit"] != "integration"]
    return groups[-1]["top"] if groups else None


def _integration_repair_problems(
    repair: dict[str, Any], ci: dict[str, Any] | None, below: str | None, path: str
) -> list[str]:
    """The integration's repair follows a failed CI, and gets only readable checks that
    aren't pre-existing."""
    problems = []
    step = repair.get("step")
    if step is not None and (step["kind"] != "agent" or step.get("role") != "repair"):
        problems.append(f"{path}.step: the agent's repair step")
    if "verification" in repair:
        problems += verification_problems(repair["verification"], f"{path}.verification")
    if repair["state"] == "passed" and "check" in repair:
        if repair["check"]["result"] != "passed" or repair["verification"]["result"] != "passed":
            problems.append(f"{path}: it passed, yet its check or verification didn't")
        if repair["check"]["directive_raises"] or repair["check"]["derived_targets"]:
            problems.append(f"{path}.check: the integration's repair changes no dependency")
    if step is not None and not step["this_run"]:
        # Kept or carried from an earlier run, whose CI it answered.
        if repair["state"] == "passed" and repair["joined"] == "built":
            problems.append(f"{path}.joined: built, yet its step is an earlier run's")
        return problems
    if repair.get("joined", "built") != "built":
        problems.append(f"{path}.joined: kept or carried, yet its step is this run's")
    if ci is None or ci["state"] != "failed":
        return [*problems, f"{path}: an integration repair follows a CI that failed"]
    if repair["state"] == "passed" and ci["head"] != below:
        problems.append(f"{path}: the repair on the branch follows the CI of the commit below it")
    if not set(repair["failed_checks"]) <= set(_repairable(ci)):
        problems.append(
            f"{path}.failed_checks: not readable failed checks that are new or base unknown"
        )
    return problems


def _repairable(ci: dict[str, Any]) -> list[str]:
    """The failed checks an integration repair may read: readable, and new or base unknown."""
    return [c["name"] for c in ci["failed_checks"] if c["readable"] and c["base"] != "pre_existing"]


def _search_problems(record: dict[str, Any]) -> list[str]:
    """A search looks for checks that aren't pre-existing, among the branch's prefixes; its
    culprit is the unit left out for CI, and only it."""
    integration = record["integration"]
    search = integration.get("search")
    culprits = [u["name"] for u in record["units"] if u["outcome"] == "ci_failed"]
    if search is None:
        return [
            f"$.units: {name!r} is left out for CI, yet no search found it" for name in culprits
        ]
    path = "$.integration.search"
    problems = []
    ci = integration.get("ci")
    pre_existing = {
        c["name"] for c in (ci or {}).get("failed_checks", []) if c["base"] == "pre_existing"
    }
    if set(search["failing_checks"]) & pre_existing:
        problems.append(f"{path}.failing_checks: a pre-existing failure starts no search")
    culprit = search.get("culprit")
    expected = [culprit] if culprit not in (None, INTEGRATION) else []
    if culprits != expected:
        problems.append(f"{path}.culprit: the units left out for CI are {culprits}, not {expected}")
    if culprit == INTEGRATION and any(g["unit"] == INTEGRATION for g in integration["groups"]):
        problems.append(f"{path}.culprit: the integration's repair was blamed, yet it is kept")
    tested = [p["unit"] for p in search["prefixes"]]
    if len(set(tested)) != len(tested):
        problems.append(f"{path}.prefixes: a prefix is listed twice")
    if culprit is not None and culprit not in tested:
        problems.append(f"{path}.culprit: not one of its prefixes")
    if culprit is not None and culprit in tested:
        index = tested.index(culprit)
        results = [p["result"] for p in search["prefixes"]]
        if (
            results[index] != "fails"
            or (index and results[index - 1] != "passes")
            or "fails" in results[:index]
        ):
            problems.append(f"{path}.culprit: not the top of the first failing prefix")
    return problems


def _releasable_problems(record: dict[str, Any]) -> list[str]:
    """Releasable: a unit on the branch, CI passed on its tip, and the dry run too; a
    readable failure on the release PR's CI for the same commit counts against the tip."""
    integration = record["integration"]
    if not integration["releasable"]["value"]:
        return []
    path = "$.integration.releasable"
    problems = []
    tip = integration["tip"]
    if not any(g["unit"] != INTEGRATION for g in integration["groups"]):
        problems.append(f"{path}: releasable, yet no unit is on the branch")
    ci = integration.get("ci")
    if ci is None or ci["state"] != "passed" or ci["head"] != tip:
        problems.append(f"{path}: releasable, yet CI didn't pass on the tip")
    dry_run = integration["dry_run"]
    if dry_run["state"] != "passed" or dry_run.get("head") != tip:
        problems.append(f"{path}: releasable, yet the dry run didn't pass on the tip")
    if integration["push"]["state"] not in ("pushed", "not_needed"):
        problems.append(f"{path}: releasable, yet the tip isn't on the fork")
    release_ci = record["release_pr"].get("ci")
    if (
        release_ci is not None
        and release_ci["head"] == tip
        and any(c["readable"] for c in release_ci["failed_checks"])
    ):
        problems.append(f"{path}: releasable, yet the release PR's CI failed on the tip")
    if dry_run["state"] == "passed" and not dry_run["outputs"]:
        problems.append(f"{path}: the dry run passed, yet it names nothing it built")
    return problems


def _escalation_problems(record: dict[str, Any]) -> list[str]:
    """A held unit has the escalation that holds it, and an escalation that holds a unit is
    of a held unit; a review escalation is of an integrated unit that needs review; a
    permissions escalation stops every push."""
    problems = []
    units = {u["name"]: u for u in record["units"]}
    held = {e["concerns"]["unit"] for e in record["escalations"] if e["holds"] == "unit"}
    for i, unit in enumerate(record["units"]):
        if unit["outcome"] == "held" and unit["name"] not in held:
            problems.append(f"$.units[{i}]: it is held, yet no escalation holds it")
        if unit.get("review") and not any(
            e["category"] == "review" and e["concerns"].get("unit") == unit["name"]
            for e in record["escalations"]
        ):
            problems.append(f"$.units[{i}].review: needs review, yet no review escalation lists it")
    seen = set()
    for j, escalation in enumerate(record["escalations"]):
        path = f"$.escalations[{j}]"
        key = (escalation["category"], tuple(sorted(escalation["concerns"].items())))
        if key in seen:
            problems.append(f"{path}: listed twice")
        seen.add(key)
        name = escalation["concerns"].get("unit")
        if name is not None and name not in units:
            problems.append(f"{path}.concerns.unit: {name!r} isn't a selected unit")
            continue
        if escalation["holds"] == "unit" and units[name]["outcome"] != "held":
            problems.append(f"{path}: it holds {name!r}, which is {units[name]['outcome']}")
        if escalation["category"] == "review" and not units[name].get("review"):
            problems.append(f"{path}: {name!r} isn't integrated with a reason for review")
    return problems


def _release_problems(record: dict[str, Any]) -> list[str]:
    """Only a releasable tip is put on sdlc/release."""
    release = record["release_pr"]
    integration = record["integration"]
    problems = []
    if release["action"] in ("opened", "updated"):
        if not integration["releasable"]["value"]:
            problems.append("$.release_pr.action: the integration isn't releasable")
        if release["head"] != integration["tip"]:
            problems.append("$.release_pr.head: not the integration's tip")
    if "ci" in release:
        if release["action"] not in ("kept", "opened", "updated") or "pr" not in release:
            problems.append("$.release_pr.ci: only an open release PR has CI on the subject")
        elif "head" in release and release["ci"]["head"] != release["head"]:
            problems.append("$.release_pr.ci.head: not the release PR's head")
        problems += _ci_problems(release["ci"], "$.release_pr.ci")
        problems += failed_check_problems(release["ci"], "$.release_pr.ci")
    if "comment" in release:
        url = release["comment"].get("url")
        if not holds_tip(release, integration["tip"]):
            problems.append("$.release_pr.comment: the release PR doesn't hold the tip")
        elif url is not None and url.partition("#")[0] != release["pr"]["url"]:
            problems.append("$.release_pr.comment.url: not on the release PR")
    return problems


def _spending_problems(record: dict[str, Any]) -> list[str]:
    """What was spent is the sum of this run's agent steps' costs, or unknown when one
    couldn't be read; each step's budget is within the step budget and the cap; and work waits
    for the budget only without a result, and once too little is left for a step."""
    spending = record["spending"]
    problems = []
    steps = agent_steps(record)
    costs = [s["result"].get("cost_usd") for s in steps]
    if spending["spent_usd"] is None:
        if None not in costs:
            problems.append("$.spending.spent_usd: unknown, yet every step's cost was read")
    elif None in costs:
        problems.append("$.spending.spent_usd: known, yet a step's cost couldn't be read")
    elif abs(sum(costs) - spending["spent_usd"]) > CENTS:
        problems.append(
            f"$.spending.spent_usd: {spending['spent_usd']}, but this run's steps cost {sum(costs)}"
        )
    left: float | None = spending["cap_usd"]
    for j, step in enumerate(steps):
        where = f"$.spending: this run's agent step {j + 1}"
        if left is None:
            problems.append(f"{where} started after a step whose cost couldn't be read")
            continue
        if left < spending["minimum_usd"] - CENTS:
            problems.append(f"{where} started with {left:.2f} left, under the minimum")
        budget = min(spending["step_usd"], left)
        if abs(step["budget_usd"] - budget) > CENTS:
            problems.append(f"{where} had a budget of {step['budget_usd']}, not {budget:.2f}")
        cost = step["result"].get("cost_usd")
        left = None if cost is None else left - cost
    problems += [
        f"$.units[{i}].waits_for_budget: yet the unit has a result"
        for i, unit in enumerate(record["units"])
        if "waits_for_budget" in unit and not without_result(unit)
    ]
    # Work waits for a later run once less than the minimum less CENTS is left (`Run.budget`).
    # Without CENTS here, sums that differ in their last digits never refuse such a record.
    if left is not None and left >= spending["minimum_usd"]:
        holders = [(f"$.units[{i}]", unit) for i, unit in enumerate(record["units"])]
        holders.append(("$.integration.repair", record["integration"].get("repair", {})))
        problems += [
            f"{path}.waits_for_budget: yet enough was left for a step"
            for path, holder in holders
            if "waits_for_budget" in holder
        ]
    return problems


def _stage_problems(stages: list[dict[str, Any]]) -> list[str]:
    """The stages checked, in order, none skipped: the status issue reads them in order."""
    names = [s["stage"] for s in stages]
    if names != list(STAGES[: len(names)]):
        return ["$.integration.releasable.stages: not the stages in the order they are checked"]
    return []


def _pass_spending_problems(record: dict[str, Any]) -> list[str]:
    """A pass of a followed run spends within the run: its cap is what the run's cap left, and
    what it spent is in the run's spending so far; the first pass's are the run's."""
    follow, spending = record.get("follow"), record["spending"]
    if follow is None:
        return []
    problems = []
    if spending["cap_usd"] > follow["cap_usd"] + CENTS:
        problems.append("$.spending.cap_usd: more than the run's cap")
    spent, so_far = spending["spent_usd"], follow["spent_usd"]
    if spent is not None and so_far is not None and spent > so_far + CENTS:
        problems.append("$.spending.spent_usd: more than the run spent so far")
    if follow["pass"] == 1 and (
        abs(spending["cap_usd"] - follow["cap_usd"]) > CENTS
        or (spent is None) != (so_far is None)
        or (spent is not None and abs(spent - so_far) > CENTS)
    ):
        problems.append("$.follow: the first pass's spending isn't the run's so far")
    return problems


def _need_problems(needs: dict[str, Any] | None) -> list[str]:
    """One entry per need, and per issue: each need has its one issue on the fork."""
    if needs is None:
        return []
    problems = []
    keys = [n["key"] for n in needs["needs"]]
    if len(set(keys)) != len(keys):
        problems.append("$.needs.needs: a need is listed twice")
    issues = [n["issue"] for n in needs["needs"]]
    if len(set(issues)) != len(issues):
        problems.append("$.needs.needs: two needs name the same issue")
    return problems
