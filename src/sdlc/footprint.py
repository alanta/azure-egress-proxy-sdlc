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
- each path that a declared check's `run` names, as verification takes it from the scanned
  commit: an argument, or the value after an argument's `=`, relative to the check's directory,
  with everything below it when it is a directory;
- a test file: a `*_test.go` file, anything under a `testdata` directory, and anything under a
  directory named `test` or `tests` or ending in `Tests`, in any case. A lock file and a file
  that declares one of the targets or derived targets may still change there.

Some files the footprint allows are held to the recorded lines of the targets and derived
targets they declare (`held`): a file in a test directory but a lock file, an MSBuild file that
projects import, a Dockerfile, `global.json`, and a test project by its content. The copy-back
refuses any other change to them. Another project file may change beyond them only by its
references and plain properties (`msbuild`).

Within a scope, another module's directory, a nested central package file's, and a Go scope's
`vendor` directory are apart: none of their files is the scope's source or lock file.

Paths are compared as git names them. The `.cs` extension and `packages.lock.json` are compared
without regard to ASCII case, as NuGet does; anything else that allows a path, exactly. What
protects a path is compared without regard to case: a test file's name and test directories, so
that it fails closed. A path that isn't plainly inside the repository is in no footprint.
"""

import posixpath
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

from sdlc import scope
from sdlc.derive import ALIAS
from sdlc.verify_policy import POLICY_PATH, VerifyPolicy

GO_SUM = "go.sum"
NUGET_LOCK = "packages.lock.json"
SOURCE = {scope.GO: ".go", scope.NUGET: ".cs"}
# The names compared without regard to ASCII case, as NuGet compares them.
ASCII_CASE = (".cs", NUGET_LOCK)
TEST_DIRECTORIES = ("test", "tests")


@dataclass(frozen=True)
class Footprint:
    """Where an agent may write.

    `files` are exact paths. `under` are a directory (`.` for the whole repository), the ending
    of the file names allowed below it, and the directories below it that are apart, such as
    another module's or `vendor`; `locks` the same for a lock file's name. An ending or a lock
    file's name is compared exactly, but for `ASCII_CASE`'s, whose ASCII case doesn't count.
    `declaring` are the files that declare a target or a derived target, which may change even
    in a test directory. `checks` are the paths the declared checks' commands name: protected,
    with everything below them."""

    files: frozenset[str] = frozenset()
    under: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
    locks: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
    declaring: frozenset[str] = frozenset()
    checks: frozenset[str] = frozenset()

    def protected(self, path: str) -> bool:
        """Whether the path is protected: the agent may never add, change or remove it."""
        if path == POLICY_PATH or any(_below(path, c) or path == c for c in self.checks):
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
        return any(
            _within(path, where, apart) and _folded(name, lock) == lock
            for where, lock, apart in self.locks
        ) or any(
            _within(path, where, apart) and _folded(name, ending).endswith(ending)
            for where, ending, apart in self.under
        )

    def widened(self, files: Iterable[str]) -> "Footprint":
        """The footprint with more declaring files: a repair's derived targets'."""
        more = frozenset(f for f in files if _inside(f))
        return replace(self, files=self.files | more, declaring=self.declaring | more)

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
    # Another module below a scope's directory is a scope of its own, and so is vendored code.
    modules = {
        scope.directory(file)
        for file in [*locations.values(), *(g.get("subject") for g in scan.get("gaps") or [])]
        if isinstance(file, str) and _inside(file) and posixpath.basename(file) == scope.GO_MOD
    }
    centrals = scope.central_files(scan.get("inventory") or [], scan.get("gaps") or [])
    for ecosystem, where in sorted(scopes):
        others = modules if ecosystem == scope.GO else centrals
        apart = tuple(sorted(d for d in others if d != where and _below(d, where)))
        if ecosystem == scope.GO:
            apart = (*apart, "vendor" if where == scope.ROOT else f"{where}/vendor")
        under.append((where, SOURCE[ecosystem], apart))
        if ecosystem == scope.GO:
            files.add(GO_SUM if where == scope.ROOT else f"{where}/{GO_SUM}")
        else:
            locks.append((where, NUGET_LOCK, apart))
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


def held(path: str) -> bool:
    """Whether a file the footprint allows may change only on its targets' and derived targets'
    recorded lines, by their versions (`check.beyond_targets`): a file in a test directory but
    a lock file, an MSBuild file that other projects import (`.props`, `.targets`, `.rsp`, such
    as `Directory.Packages.props`, which MSBuild imports by convention into every project below
    it), a Dockerfile or Containerfile by any of the names the scan reads as one, and
    `global.json`, which picks the .NET SDK and its MSBuild SDKs for every project. Through
    any other change to them, a project's tests or a build stage could be switched off without
    a protected path changed (the coordinator's decision on Q2, design decision 15). A test
    project outside a test directory is held too, by its content (`agent`)."""
    name = posixpath.basename(path).lower()
    return (
        (is_test(path) and not _is_lock(path))
        or name.endswith(IMPORTED_MSBUILD)
        or name.startswith(("dockerfile", "containerfile"))
        or name.endswith((".dockerfile", ".containerfile"))
        or name == GLOBAL_JSON
    )


GLOBAL_JSON = "global.json"
# MSBuild files that projects import, rather than build: the convention's and any other.
IMPORTED_MSBUILD = (".props", ".targets", ".rsp")
# What marks a project file as a test project, in any case: the test SDK, a test framework, or
# the property itself.
TEST_PROJECT_MARKS = ("microsoft.net.test.sdk", "istestproject", "xunit", "nunit", "mstest")
PROJECT_FILES = (".csproj", ".fsproj", ".vbproj")


def is_test_project(path: str, content: bytes) -> bool:
    """Whether a project file is a test project by its content, wherever it is."""
    if not posixpath.basename(path).lower().endswith(PROJECT_FILES):
        return False
    text = content.decode("utf-8", errors="replace").lower()
    return any(mark in text for mark in TEST_PROJECT_MARKS)


def is_test(path: str) -> bool:
    """Whether the path is a test file: a Go test, or anything under `testdata` or a test
    directory."""
    parts = path.split("/")
    if parts[-1].casefold().endswith("_test.go"):
        return True
    return any(
        part.casefold() == "testdata"
        or part.casefold() in TEST_DIRECTORIES
        or part.casefold().endswith("tests")  # failing closed: `e2e-tests` too
        for part in parts[:-1]
    )


def _is_lock(path: str) -> bool:
    name = posixpath.basename(path)
    return name == GO_SUM or _folded(name, NUGET_LOCK) == NUGET_LOCK


def _below(path: str, where: str) -> bool:
    return where == scope.ROOT or path.startswith(f"{where}/")


def _within(path: str, where: str, apart: tuple[str, ...]) -> bool:
    return _below(path, where) and not any(_below(path, other) for other in apart)


def _folded(name: str, compared: str) -> str:
    """The name as it is compared with an ending or a lock file's name: in lower case when
    that is one of ASCII_CASE and the name is ASCII, else as it is."""
    return name.lower() if compared in ASCII_CASE and name.isascii() else name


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
