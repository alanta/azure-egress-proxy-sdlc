"""Where an agent may write: its unit's footprint, and the protected paths (design decision 15).

The copy-back compares what the agent left with the commit the change was built on, and
refuses the attempt when it added, changed or removed a path outside the footprint, or a
protected one. A refusal is a failure no repair may address.

A unit's footprint is worked out from the scan record alone:
- the files that declare the unit's targets and derived targets, as the inventory has them;
- in each of the unit's scopes, the ecosystem's lock and sum files: a Go scope's `go.sum`,
  and every `packages.lock.json` under a NuGet scope's directory;
- for a unit with a Go scope, the files that declare the Go toolchain: those the scan's "Go
  toolchain" alias compared, and those it matched but couldn't read. The check still decides
  which of their versions may move, and the workflow rule which lines;
- the source files in the unit's scopes, by the ecosystem's extension: `.go` under a Go scope,
  `.cs` under a NuGet scope.

An integration repair's footprint is the union of the footprints of the units below it. A
unit without a scope, such as a batch unit of images or actions, gets only its declarations.

Protected paths are never in a footprint:
- the verification policy, `.github/update-verify.json5`;
- each file that a declared check's `run` names, as verification takes it from the scanned
  commit: an argument, or the value after an argument's `=`, relative to the check's directory;
- a test file: a `*_test.go` file, anything under a `testdata` directory, and anything under a
  directory named `test` or `tests` or ending in `Tests`, in any case. A lock file and a file
  that declares one of the targets or derived targets may still change there.

Paths are compared as git names them. Lock files, the `.cs` extension and test directories are
compared without regard to case, as NuGet and the file systems it runs on do; anything else
exactly. A path that isn't plainly inside the repository is in no footprint.
"""

import posixpath
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sdlc import scope
from sdlc.derive import ALIAS
from sdlc.verify_policy import POLICY_PATH, VerifyPolicy

GO_SUM = "go.sum"
NUGET_LOCK = "packages.lock.json"
LOCK_FILES = (GO_SUM, NUGET_LOCK)
SOURCE = {scope.GO: ".go", scope.NUGET: ".cs"}
TEST_DIRECTORIES = ("test", "tests")


@dataclass(frozen=True)
class Footprint:
    """Where an agent may write.

    `files` are exact paths. `under` are a directory (`.` for the whole repository) with the
    endings of the file names allowed below it; `locks` a directory with the lock file names
    allowed below it, compared without regard to case. `declaring` are the files that declare a
    target or a derived target, which may change even in a test directory. `checks` are the
    paths the declared checks' commands name: protected."""

    files: frozenset[str] = frozenset()
    under: tuple[tuple[str, str], ...] = ()
    locks: tuple[tuple[str, str], ...] = ()
    declaring: frozenset[str] = frozenset()
    checks: frozenset[str] = frozenset()

    def protected(self, path: str) -> bool:
        """Whether the path is protected: the agent may never add, change or remove it."""
        if path == POLICY_PATH or path in self.checks:
            return True
        if not is_test(path):
            return False
        return not (_is_lock(path) or path in self.declaring)

    def allows(self, path: str) -> bool:
        """Whether the agent may add, change or remove the path."""
        if not _inside(path) or self.protected(path):
            return False
        if path in self.files:
            return True
        name = posixpath.basename(path)
        if any(_below(path, where) and name.casefold() == lock for where, lock in self.locks):
            return True
        return any(
            _below(path, where) and name.casefold().endswith(ending) for where, ending in self.under
        )

    def refused(self, paths: Iterable[str]) -> list[tuple[str, str]]:
        """The paths the agent may not change, each with why: "protected" or "outside"."""
        return [
            (path, "protected" if self.protected(path) else "outside")
            for path in paths
            if not self.allows(path)
        ]


def of_units(
    units: Iterable[dict[str, Any]],
    scan: dict[str, Any],
    policy: VerifyPolicy,
    derived: Iterable[dict[str, Any]] = (),
) -> Footprint:
    """The footprint of these units, as one: a unit's own, or an integration repair's, given
    the scan record, the verification policy in effect and the derived targets known."""
    units = list(units)
    locations = {
        entry["id"]: entry["location"]["file"]
        for entry in scan.get("inventory") or []
        if isinstance((entry.get("location") or {}).get("file"), str)
    }
    targets = [t for unit in units for t in unit.get("targets") or []]
    declaring = {
        file
        for target in [*targets, *derived]
        if (file := locations.get(target.get("dependency"))) is not None and _inside(file)
    }
    scopes = {
        (s["ecosystem"], posixpath.normpath(s["directory"]))
        for unit in units
        for s in unit.get("scopes") or []
        if s.get("ecosystem") in SOURCE and _inside(s.get("directory", ""), directory=True)
    }
    files = set(declaring)
    locks = []
    under = []
    for ecosystem, where in sorted(scopes):
        under.append((where, SOURCE[ecosystem]))
        if ecosystem == scope.GO:
            files.add(GO_SUM if where == scope.ROOT else f"{where}/{GO_SUM}")
        else:
            locks.append((where, NUGET_LOCK))
    if any(ecosystem == scope.GO for ecosystem, _ in scopes):
        files |= _toolchain_files(scan, locations)
    return Footprint(
        frozenset(f for f in files if _inside(f)),
        tuple(under),
        tuple(locks),
        frozenset(declaring),
        frozenset(check_paths(policy)),
    )


def _toolchain_files(scan: dict[str, Any], locations: dict[str, str]) -> set[str]:
    """The files of the Go toolchain's declarations: those the alias compared, and those it
    matched without reading their value, which the scan records as gaps."""
    found = set()
    for alias in scan.get("consistency") or []:
        if alias.get("dependency") == ALIAS:
            found |= {locations[d] for d in alias.get("compared") or [] if d in locations}
    for gap in scan.get("gaps") or []:
        reason, subject = gap.get("reason"), gap.get("subject")
        if (
            gap.get("kind") == "unparseable_source"
            and isinstance(reason, str)
            and reason.startswith(f"{ALIAS}: ")
            and isinstance(subject, str)
        ):
            found.add(subject)
    return found


def check_paths(policy: VerifyPolicy) -> set[str]:
    """The paths the policy's checks name: each argument, and each value after an argument's
    `=`, that can name a path, relative to the check's directory."""
    found = set()
    for check in policy.checks:
        base = check.directory or scope.ROOT
        for argument in check.run:
            for value in (argument, *argument.split("=", 1)[1:]):
                if not value or value.startswith(("-", "/")) or "\\" in value:
                    continue
                path = posixpath.normpath(posixpath.join(base, value))
                if _inside(path):
                    found.add(path)
    return found


def is_test(path: str) -> bool:
    """Whether the path is a test file: a Go test, or anything under `testdata` or a test
    directory."""
    parts = path.split("/")
    if parts[-1].endswith("_test.go"):
        return True
    return any(
        part == "testdata"
        or part.casefold() in TEST_DIRECTORIES
        or part.casefold().endswith("tests")  # failing closed: `e2e-tests` too
        for part in parts[:-1]
    )


def _is_lock(path: str) -> bool:
    return posixpath.basename(path).casefold() in LOCK_FILES


def _below(path: str, where: str) -> bool:
    return where == scope.ROOT or path.startswith(f"{where}/")


def _inside(path: str, *, directory: bool = False) -> bool:
    """Whether the path is a plain repository path: relative, `/`-separated, without `.` or
    `..` parts, or `.` itself for a directory."""
    if directory and path == scope.ROOT:
        return True
    parts = path.split("/")
    return (
        bool(path)
        and "\\" not in path
        and "\0" not in path
        and all(part not in ("", ".", "..") for part in parts)
    )
