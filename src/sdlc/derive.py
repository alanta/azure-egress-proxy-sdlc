"""Derived toolchain targets (integrated-release, design decision 5).

When the applier's `go mod tidy` raises a module's `go` directive from one Go line to another,
the other declarations of the Go toolchain on the old line, the `golang` build image and
`go-version` in the workflows, have to move with it, or the Dockerfile builds with a Go the
module no longer accepts. Which declarations move, and to what, is decided here, by one pure
function that both the applier and the check call: the applier to make the edits, the check to
require them, each from its own reading of the commit the change was built on. Neither takes
the other's list.

For each raise of a `go` directive from A to B, every declaration of the Go toolchain outside a
go.mod whose line (major.minor) is A's, and isn't B's, gets a derived target: its version
becomes B at the declaration's own precision, with whatever came before and after the version
kept. `1.25` becomes `1.26`, `1.25.3` becomes `1.26.0`, `1.25-alpine` becomes `1.26-alpine` and
`1.25.x` becomes `1.26.x`. A declaration on another line is left alone: the scan already reports
it as inconsistent. Which declarations are the Go toolchain's is what the scan's "Go toolchain"
alias matches (`consistency.ALIASES`).

What can't be decided is never guessed: raises to different lines (even when one of them stays
within its line, or nothing would follow either), a raise to a version that isn't a release (a
pre-release, or a language version such as `1.26` where a declaration names a patch), two raises
that would move one declaration to different versions, or a declaration whose value this can't
read, which might be on the old line. Each raises Undecidable, and the unit stops.

Everything read is data. Versions are matched with ASCII digits only. A declaration whose value
floats to the newest release, such as setup-go's `1.x`, isn't given: no line pins it down. Any
other value that isn't a version of two or more numbers, such as `${GO_VERSION}-alpine`, a range
or a digest alone, is undecidable.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from sdlc import gover
from sdlc.consistency import FLOATS

# The alias of the consistency check whose declarations follow a go directive raise.
ALIAS = "Go toolchain"
GO_MOD = "go.mod"
# A declaration's value: a `v` or nothing, a version of two or more numbers, then nothing,
# `.x` (setup-go's "any patch of this line") or a tag suffix such as `-alpine3.22`. A suffix
# that starts like a pre-release (`-rc.1`, `-beta2`) isn't a tag's: the value isn't a release.
VALUE = re.compile(
    r"(v?)((?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*))+)"
    r"(\.x|-(?!(?:alpha|beta|rc|pre)(?:[0-9.]|$))[A-Za-z0-9._-]+)?"
)
# Go names a toolchain by at most three numbers: 1.26.0.
PRECISIONS = (2, 3)


class Undecidable(Exception):
    """The derived targets can't be decided; the message says why, in the system's words."""


@dataclass(frozen=True)
class Declaration:
    """A declaration of the Go toolchain: its id, its file and its declared value."""

    dependency: str
    file: str
    value: str


def derived_targets(
    raises: Iterable[dict[str, Any]],
    declarations: Iterable[Declaration],
    *,
    targets: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """The derived targets of these go.mod directive raises, sorted by dependency.

    `raises` are the raises as the check lists them (`file`, `directive`, `from`, `to`); only
    a `go` directive raised from a version to a version counts. `declarations` are the Go
    toolchain's declarations in the commit the change was built on. A declaration that is one
    of the unit's `targets` (ids) is the target's, never derived. Each derived target is the
    declaration's id, its current value, its derived value and the raise it follows. Raises
    Undecidable when they can't be decided."""
    go = sorted(
        (r for r in raises if r.get("directive") == "go" and r.get("from") and r.get("to")),
        key=lambda r: r["file"],
    )
    if not go:
        return []
    lines = {}
    for raised in go:
        lines[raised["file"]] = (_line(raised["from"], raised), _line(raised["to"], raised))
    new_lines = {new for _, new in lines.values()}
    if len(new_lines) > 1:
        shown = ", ".join(f"{r['file']} to {r['to']}" for r in go)
        raise Undecidable(f"the go directives are raised to different Go lines: {shown}")

    own = set(targets)
    found: dict[str, dict[str, Any]] = {}
    for declaration in sorted(declarations, key=lambda d: d.dependency):
        if PurePosixPath(declaration.file).name == GO_MOD or declaration.dependency in own:
            continue
        parsed = VALUE.fullmatch(declaration.value) if isinstance(declaration.value, str) else None
        if parsed is None:
            # It is the Go toolchain's, and might be on the old line: never left behind unseen.
            raise Undecidable(
                f"{declaration.dependency} declares {declaration.value!r}, which isn't a Go "
                "version it can follow"
            )
        prefix, version, suffix = parsed.groups()
        numbers = tuple(int(n) for n in version.split("."))
        for raised in go:
            old, new = lines[raised["file"]]
            if numbers[:2] != old or numbers[:2] == new:
                continue
            derived = prefix + _at_precision(raised, len(numbers), declaration) + (suffix or "")
            earlier = found.get(declaration.dependency)
            if earlier is not None and earlier["version"] != derived:
                raise Undecidable(
                    f"{declaration.dependency} would follow {earlier['raise']['file']} to "
                    f"{earlier['version']} and {raised['file']} to {derived}"
                )
            if earlier is None:
                found[declaration.dependency] = {
                    "dependency": declaration.dependency,
                    "current": declaration.value,
                    "version": derived,
                    "raise": {"file": raised["file"], "from": raised["from"], "to": raised["to"]},
                }
    return [found[d] for d in sorted(found)]


def _line(version: str, raised: dict[str, Any]) -> tuple[int, int]:
    """A go directive's Go line, major.minor. Raises Undecidable for a version without one."""
    key = gover.key(version)
    if key is None or key[1] < 0:
        raise Undecidable(f"the go directive in {raised['file']} is at {version}, not on a Go line")
    return key[0], key[1]


def _at_precision(raised: dict[str, Any], precision: int, declaration: Declaration) -> str:
    """The raise's new version written with as many numbers as the declaration has."""
    major, minor, patch, kind, _ = gover.key(raised["to"])  # a line, so a version
    where = f"{declaration.dependency} ({declaration.value})"
    if kind:
        raise Undecidable(
            f"the go directive in {raised['file']} is raised to {raised['to']}, a pre-release, "
            f"which {where} can't follow"
        )
    if precision not in PRECISIONS or (precision == 3 and patch < 0):
        raise Undecidable(
            f"the go directive in {raised['file']} is raised to {raised['to']}, which can't be "
            f"written with the {precision} numbers of {where}"
        )
    return f"{major}.{minor}" if precision == 2 else f"{major}.{minor}.{patch}"


def record_declarations(scan: dict[str, Any]) -> list[Declaration] | None:
    """The Go toolchain's declarations in a scan record: the ids its "Go toolchain" alias
    compared, as its inventory declares them, in the alias's order. Its consistency section
    lists what the alias matched with a version it could read; the others are coverage gaps.

    None when that can't be read: the record has no "Go toolchain" alias, an id it compared
    isn't a declaration of its inventory with a file and a value, or the scan skipped a
    declaration of the alias whose value it couldn't read, which might be on the old line (one
    that floats to the newest release, or a go.mod's own, needn't move). Nothing is then known
    about the toolchain, never that it has no declarations."""
    aliases = [a for a in scan.get("consistency") or [] if a.get("dependency") == ALIAS]
    if len(aliases) != 1 or not isinstance(aliases[0].get("compared"), list):
        return None
    for gap in scan.get("gaps") or []:
        if not isinstance(gap, dict):
            return None
        reason, subject = gap.get("reason"), gap.get("subject")
        if (
            gap.get("kind") == "unparseable_source"
            and isinstance(reason, str)
            and reason.startswith(f"{ALIAS}: ")
            and FLOATS not in reason
            # A go.mod's own declaration never follows a raise.
            and not (isinstance(subject, str) and PurePosixPath(subject).name == GO_MOD)
        ):
            return None
    by_id = {entry.get("id"): entry for entry in scan.get("inventory") or []}
    found = []
    for dep_id in aliases[0]["compared"]:
        entry = by_id.get(dep_id) or {}
        file = (entry.get("location") or {}).get("file")
        if (
            entry.get("origin") != "declared"
            or not isinstance(file, str)
            or not isinstance(entry.get("current"), str)
        ):
            return None
        found.append(Declaration(dep_id, file, entry["current"]))
    return found
