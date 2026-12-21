"""What a NuGet unit's change may move beyond its targets, as the check works it out
(transitive-nuget, design decisions 3 and 5): from the check's own inventories and the commit
the change was built on, read with git, and never from the applier's list.

- The raise of a project's MSBuild SDK that `nuget_transitive.plan` makes for the unit's locked
  targets: a derived target that `sets` them.
- The packages that SDK references implicitly (`SdkRaise.implicit`): each may follow the SDK to
  its new version in the project's lock file.
- The raise of a central version that the SDK raise forces, as restore's NU1109 makes the
  applier raise it. A moved `PackageVersion` of a package, with no target behind it, in the
  central file that governs an SDK raise's project, is one when the change reaches that SDK
  raise, its new version is exactly the highest minimum that a package of the project's lock
  file in the change records for it (`required_minimum`), and that minimum is above its version
  in the base. It is a derived target `required_by` that package. Only the applier's step may
  make it: the check judges who moved it (`Forced.versions_at`), as it judges a Go directive
  raise. Any other moved central version stays a change the check fails, with the reason it
  isn't a forced raise (`Moves.refused`).

What can't be read or decided is unknown: the plan, when a file it needs can't be read or it is
Undecidable (`Moves.undecided`), and whether a moved central version is forced, when the lock
file or its base version can't be read. Lock files and project files are untrusted data.
"""

import json
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, NamedTuple

from sdlc import msbuild, nuget_transitive, semver
from sdlc.nuget_transitive import CENTRAL, LOCKED, NUGET, Declared, SdkRaise, Undecidable
from sdlc.subject import SAFE, SubjectError, _git, git_env

if TYPE_CHECKING:
    from sdlc.check import Entry, Inventory

# The modes git lists a regular file with; the check reads no other entry of the tree.
REGULAR = ("100644", "100755")


class Unreadable(Exception):
    """A file the plan needs can't be read."""


class Refusal(NamedTuple):
    """Why a moved central version isn't a forced raise, and whether that is unknown."""

    detail: str
    unknown: bool = False


@dataclass(frozen=True)
class Forced:
    """A central version an SDK raise forces: its declaration, file and package, its version in
    the base and its new one, and the lock-file package that requires it."""

    dependency: str
    file: str
    package: str
    current: str
    version: str
    required_by: dict[str, str]

    @property
    def target(self) -> dict[str, Any]:
        """The derived target the record carries for the raise."""
        return {
            "dependency": self.dependency,
            "current": self.current,
            "version": self.version,
            "required_by": dict(self.required_by),
        }

    def versions_at(self, checkout: Path, commit: str) -> object:
        """The versions the central file gives the package at a commit: None when the file
        isn't there, and "unreadable" when it can't be read safely."""
        try:
            return msbuild.package_versions(_blob(checkout, f"{commit}:{self.file}"), self.package)
        except SubjectError:
            return None
        except msbuild.NotAProject:
            return "unreadable"


@dataclass(frozen=True)
class Moves:
    """What the change may move beyond the unit's targets: the SDK raises and the central raises
    they force; by its declaration's id, why each other moved central version isn't forced; and
    why the SDK raises can't be decided, if they can't."""

    sdk_raises: tuple[SdkRaise, ...] = ()
    forced: tuple[Forced, ...] = ()
    refused: Mapping[str, Refusal] = field(default_factory=dict)
    undecided: str | None = None

    @property
    def derived(self) -> list[dict[str, Any]]:
        """The derived targets, as the record lists them."""
        return [r.target for r in self.sdk_raises] + [f.target for f in self.forced]

    def following(self, lock: str, package: str) -> dict[str, str]:
        """The version a lock file's entry for a package may follow an SDK raise to, with the
        SDK's id: a package the SDK references implicitly, in its project's lock file."""
        return {
            r.version: r.dependency
            for r in self.sdk_raises
            if r.lock == lock and package.casefold() in {n.casefold() for n in r.implicit}
        }

    def refusing(self, dependency: str, refusal: Refusal) -> "Moves":
        """The moves, with a central raise they force refused after all."""
        return replace(
            self,
            forced=tuple(f for f in self.forced if f.dependency != dependency),
            refused={**self.refused, dependency: refusal},
        )


def moves(
    checkout: Path,
    base: str,
    head: str,
    before: "Inventory",
    after: "Inventory",
    targets: list[dict[str, Any]],
) -> Moves:
    """What the change from `base` to `head` may move beyond the unit's targets, from the
    check's inventories of the two commits. Nothing, for a unit without a locked target."""
    targets = [t for t in targets if isinstance(t, dict)]
    ids = {d for t in targets if isinstance(d := t.get("dependency"), str)}
    locks = {d.removeprefix(LOCKED).rpartition(":")[0] for d in ids if d.startswith(LOCKED)}
    if not locks:
        return Moves()
    declared = [
        Declared(dep_id, entry.file, entry.name, _value(entry) or "", entry.line)
        for dep_id, entry in sorted(before.entries.items())
        if dep_id.startswith(NUGET)
    ]
    try:
        planned = nuget_transitive.plan(targets, declared, *_tree(checkout, base, locks))
    except (Undecidable, Unreadable) as error:
        return Moves(undecided=str(error))
    if not planned.sdk_raises:
        return Moves()
    reached = [
        r for r in planned.sdk_raises if _value(after.entries.get(r.dependency)) == r.version
    ]
    forced, refused = [], {}
    for dep_id, entry in sorted(before.entries.items()):
        now = after.entries.get(dep_id)
        if (
            not dep_id.startswith(NUGET)
            or dep_id in ids
            or PurePosixPath(entry.file).name != CENTRAL
            or now is None
            or _value(now) == _value(entry)
        ):
            continue
        governing = [r for r in reached if r.central == entry.file]
        found = _requirement(checkout, head, governing, entry, now)
        if isinstance(found, Refusal):
            refused[dep_id] = found
        else:
            old = entry.facts["currentValue"]
            forced.append(Forced(dep_id, entry.file, entry.name, old, found["version"], found))
    return Moves(planned.sdk_raises, tuple(forced), refused)


def _requirement(
    checkout: Path, head: str, governing: list[SdkRaise], entry: "Entry", now: "Entry"
) -> dict[str, str] | Refusal:
    """What requires the new version of a moved central version, which an SDK raise the change
    makes in a project it governs forces: the lock file in the change, the package of it that
    records the highest minimum for the package, and that minimum. Else why it isn't forced."""
    old, new = _value(entry), _value(now)
    where = f"{entry.name} in {entry.file} is raised from {old} to {new}"
    if not governing:
        return Refusal(
            f"{where}, but the change reaches no MSBuild SDK raise in a project that file governs"
        )
    minima = []
    for sdk_raise in sorted(governing, key=lambda r: r.lock):
        try:
            lock = json.loads(_blob(checkout, f"{head}:{sdk_raise.lock}"))
            found = nuget_transitive.required_minimum(lock, entry.name)
        except (SubjectError, ValueError) as error:
            return Refusal(
                f"{where}; whether the MSBuild SDK raise forces it is unknown, as "
                f"{sdk_raise.lock} can't be read: {error}",
                unknown=True,
            )
        if found is not None:
            minima.append((semver.key(found[0]) or (), sdk_raise.lock, *found))
    if not minima:
        locks = ", ".join(r.lock for r in governing)
        return Refusal(f"{where}, which no package of {locks} records a minimum for")
    _, lock, minimum, by = max(minima, key=lambda m: m[0])
    if new != minimum:
        return Refusal(
            f"{where}, not to {minimum}, the highest minimum a package of {lock} records "
            f"for it ({by})"
        )
    old_key = semver.key(old)
    if old_key is None:
        return Refusal(
            f"{where}; whether that is a raise is unknown, as {old} isn't a version the check "
            "can order",
            unknown=True,
        )
    if (semver.key(minimum) or ()) <= old_key:
        return Refusal(f"{where}, which isn't a raise")
    return {"file": lock, "package": by, "version": minimum}


def _value(entry: "Entry | None") -> str | None:
    """A declaration's version, as Renovate reads it."""
    value = entry.facts.get("currentValue") if entry is not None else None
    return value if isinstance(value, str) else None


def _tree(checkout: Path, commit: str, locks: set[str]) -> tuple[dict[str, Any], dict[str, bytes]]:
    """What the plan reads of a commit, with git: the lock files named, parsed, and every
    project file and central file, by path. Raises Unreadable."""
    try:
        listing = _git("ls-tree", "-r", "-z", "--full-tree", commit, cwd=checkout)
    except (SubjectError, UnicodeDecodeError) as error:
        raise Unreadable(f"the files of {commit} can't be listed: {error}") from error
    parsed: dict[str, Any] = {}
    files: dict[str, bytes] = {}
    for line in filter(None, listing.split("\0")):
        about, _, path = line.partition("\t")
        mode, _, oid = about.split(" ")
        if (
            path not in locks
            and not msbuild.is_project(path)
            and PurePosixPath(path).name != CENTRAL
        ):
            continue
        if mode not in REGULAR:
            raise Unreadable(f"{path} isn't a regular file, so it isn't read")
        try:
            if path in locks:
                parsed[path] = json.loads(_blob(checkout, oid))
            else:
                files[path] = _blob(checkout, oid)
        except (SubjectError, ValueError) as error:
            raise Unreadable(f"{path} can't be read: {error}") from error
    return parsed, files


def _blob(checkout: Path, spec: str) -> bytes:
    """A file of the checkout as bytes, by `commit:path` or its blob's id. Raises SubjectError."""
    result = subprocess.run(  # noqa: S603 - fixed git command, the object is data
        ["git", *SAFE, "cat-file", "blob", spec],  # noqa: S607 - git from PATH
        cwd=checkout,
        env=git_env(),
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise SubjectError(f"git cat-file failed for {spec}")
    return result.stdout
