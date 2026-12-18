"""Where a line of the scan's inventory moved to in a change, and the toolchain declarations
of the commit a change is built on."""

import re
from pathlib import Path
from typing import Any

from sdlc import (
    check,
    derive,
)
from sdlc import repair as repairing
from sdlc.prepare.run import Run
from sdlc.subject import SubjectError, _git


def _toolchains(checkout: Path, run: Run, built_on: str) -> list[derive.Declaration] | None:
    """The Go toolchain's declarations in the commit a change is built on: the scan's on the
    scanned commit, else those of the commit's inventory, with what earlier units moved."""
    if built_on == run.scan["subject"]["commit"]:
        return derive.record_declarations(run.scan)
    inventory = run.base_inventory(checkout, built_on)
    return check.toolchain_declarations(inventory) if inventory is not None else None


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def relocated(
    checkout: Path, scanned: str, built_on: str, inventory: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, tuple[str, int]]]:
    """The scan's inventory with each declaration's line where it is in `built_on`, as the
    earlier units' changes moved it, and the declarations on a line they rewrote, by id, with
    their file and scanned line: those have no line in the copy."""
    if built_on == scanned:
        return inventory, {}
    changed = set(check.changed_paths(checkout, scanned, built_on))
    maps: dict[str, list[tuple[int, int, int, int]]] = {}
    moved: dict[str, tuple[str, int]] = {}
    copied = []
    for entry in inventory:
        location = entry.get("location") or {}
        file, line = location.get("file"), location.get("line")
        if file not in changed or not isinstance(line, int) or isinstance(line, bool):
            copied.append(entry)
            continue
        if file not in maps:
            maps[file] = _hunks(checkout, scanned, built_on, file)
        now = _moved_line(maps[file], line)
        if now is None:
            moved[entry["id"]] = (file, line)
            copied.append(entry | {"location": {k: v for k, v in location.items() if k != "line"}})
        else:
            copied.append(entry | {"location": location | {"line": now}})
    return copied, moved


def _hunks(checkout: Path, old: str, new: str, file: str) -> list[tuple[int, int, int, int]]:
    out = _git(
        "diff",
        "-U0",
        "--no-renames",
        "--no-ext-diff",
        "--no-color",
        old,
        new,
        "--",
        f":(literal){file}",
        cwd=checkout,
    )
    hunks = []
    for line in out.splitlines():
        found = HUNK.match(line)
        if found:
            a, b, c, d = found.groups()
            hunks.append((int(a), int(b or 1), int(c), int(d or 1)))
    return hunks


def _moved_line(hunks: list[tuple[int, int, int, int]], line: int) -> int | None:
    """Where an old line is after the hunks, or None when a hunk rewrote it (or removed it)."""
    shift = 0
    for start, count, _new_start, new_count in hunks:
        if count == 0:
            if start < line:  # lines added after `start`
                shift += new_count
            continue
        if start + count - 1 < line:
            shift += new_count - count
        elif start <= line:
            return None
    return line + shift


def _diff(checkout: Path, built_on: str) -> str:
    """The change's diff against the commit it was built on, bounded, for the repair prompt."""
    try:
        return repairing.diff(checkout, built_on, "HEAD")
    except SubjectError:
        return ""
