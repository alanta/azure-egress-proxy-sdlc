"""The prepare record: its JSON Schema and the checks a schema can't express."""

import hashlib
import importlib
import json
import re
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
    # Each version's module builds on this one's shared checks, so it is imported here.
    module = importlib.import_module(f"sdlc.prepare_record_v{version}")
    return module.consistency_problems(record)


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
    the integration's repair."""
    steps = [
        s for u in record["units"] for s in u["steps"] if s["this_run"] and s["kind"] == "agent"
    ]
    step = record["integration"].get("repair", {}).get("step")
    if step is not None and step["this_run"]:
        steps.append(step)
    return steps
