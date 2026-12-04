"""The prepare record: its JSON Schema and the checks a schema can't express."""

import json
from datetime import datetime
from functools import cache
from importlib.resources import files
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA_VERSION = "1"

# The diff policy: a change under one of these needs review.
REVIEW_PREFIXES = (".github/workflows/", "infra/")


@cache
def schema(version: str = SCHEMA_VERSION) -> dict[str, Any]:
    text = files("sdlc").joinpath(f"schemas/prepare-record.v{version}.json").read_text()
    return json.loads(text)


def validate_prepare_record(record: Any, version: str = SCHEMA_VERSION) -> list[str]:
    """Return every problem with a prepare record; an empty list means it is valid."""
    validator = Draft202012Validator(
        schema(version), format_checker=Draft202012Validator.FORMAT_CHECKER
    )
    problems = [
        f"{error.json_path}: {error.message}"
        for error in sorted(validator.iter_errors(record), key=lambda e: e.json_path)
    ]
    if problems:
        return problems
    return _consistency_problems(record)


def _consistency_problems(record: dict[str, Any]) -> list[str]:
    problems = []

    # jsonschema only checks date-time when an optional package is installed; check here.
    value = record["prepared_at"]
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        problems.append(f"$.prepared_at: {value!r} is not an ISO 8601 timestamp")
    else:
        if parsed.tzinfo is None:
            problems.append(f"$.prepared_at: {value!r} has no time zone")

    fork = record["fork"]
    if fork["repository"].split("/")[0] != fork["account"]:
        problems.append("$.fork.repository: not owned by the machine account")

    subject = record["subject"]["repository"]
    prs = [(f"$.units[{i}].pr", u["pr"]) for i, u in enumerate(record["units"]) if "pr" in u]
    for section in ("closed_prs", "batch_prs_left_open"):
        prs += [(f"$.{section}[{i}].pr", entry["pr"]) for i, entry in enumerate(record[section])]
    for path, pr in prs:
        if pr["url"] != f"https://github.com/{subject}/pull/{pr['number']}":
            problems.append(f"{path}.url: not PR {pr['number']} of {subject}")

    names: set[str] = set()
    for i, unit in enumerate(record["units"]):
        if unit["name"] in names:
            problems.append(f"$.units[{i}].name: duplicate unit name {unit['name']!r}")
        names.add(unit["name"])
        problems += _unit_problems(unit, f"$.units[{i}]", record["scan"]["commit"])

    for section in ("closed_prs", "batch_prs_left_open"):
        for i, entry in enumerate(record[section]):
            if entry["unit"] in names:
                problems.append(
                    f"$.{section}[{i}].unit: {entry['unit']!r} is a selected unit, handled there"
                )
            names.add(entry["unit"])
    return problems


def _unit_problems(unit: dict[str, Any], path: str, scanned: str) -> list[str]:
    problems = []
    branch = unit.get("branch")
    check = unit.get("check")
    if branch is not None:
        if branch["name"] != f"sdlc/{unit['name']}":
            problems.append(f"{path}.branch.name: not sdlc/{unit['name']}")
        if branch["base"] != scanned:
            problems.append(f"{path}.branch.base: not the scanned commit")
        if branch["targets"] != unit["targets"]:
            problems.append(f"{path}.branch.targets: not the unit's targets")
        if branch["state"] == "pushed" and check is None:
            problems.append(f"{path}: its branch was pushed without a check")
        if branch["state"] == "unchanged" and (unit["steps"] or check is not None):
            problems.append(f"{path}: its branch is unchanged, yet the run made a change")

    if check is not None:
        problems += _check_problems(unit, check, f"{path}.check")
    return problems


def _check_problems(unit: dict[str, Any], check: dict[str, Any], path: str) -> list[str]:
    """The check compared every target, blames failures on the right dependencies, and marks
    exactly the changed paths that the diff policy names."""
    problems = []
    targets = {t["dependency"] for t in unit["targets"]}
    for dep_id in sorted(targets - set(check["compared"])):
        problems.append(f"{path}.compared: the target {dep_id!r} wasn't compared")
    for j, failure in enumerate(check["failures"]):
        dep_id = failure.get("dependency")
        if failure["kind"] == "target_not_reached" and dep_id not in targets:
            problems.append(f"{path}.failures[{j}]: {dep_id!r} isn't a target of the unit")
        if failure["kind"] == "other_dependency_changed" and dep_id in targets:
            problems.append(f"{path}.failures[{j}]: {dep_id!r} is a target of the unit")

    flagged = [p for p in check["changed_paths"] if p.startswith(REVIEW_PREFIXES)]
    if sorted(check["review_paths"]) != sorted(flagged):
        problems.append(
            f"{path}.review_paths: not the changed paths under " + " or ".join(REVIEW_PREFIXES)
        )
    if check["needs_review"] != bool(check["review_paths"]):
        problems.append(f"{path}.needs_review: disagrees with review_paths")
    return problems
