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
  in the base, in the same major. It is a derived target `required_by` that package. Only the
  applier's step may make it (`provenance`), as only it may raise a Go directive: the central
  file must give the package the base's version on one `PackageVersion` in the base and the
  new version in the change, so that the commit that moves it can be told. Any other moved
  central version stays a change the check fails, with the reason it isn't a forced raise
  (`Moves.refused`).

What can't be read or decided is unknown: the plan, when a file it needs isn't a regular file,
or it is Undecidable (`Moves.undecided`); and whether a moved central version is forced, when
the lock file in the change or its base version can't be read, or its move can't be traced to a
commit. Lock files and project files are untrusted data.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, cast

from sdlc import msbuild, nuget_transitive, provenance, semver
from sdlc.nuget_transitive import CENTRAL, LOCKED, NUGET, Declared, SdkRaise, Undecidable
from sdlc.provenance import Refusal
from sdlc.subject import SubjectError, _git, git_blob

if TYPE_CHECKING:
    from sdlc.check import Entry, Inventory

# The modes git lists a regular file with; the check reads no other entry of the tree.
REGULAR = ("100644", "100755")


class Unreadable(Exception):
    """A file the plan needs can't be read."""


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
            return msbuild.package_versions(
                git_blob(checkout, f"{commit}:{self.file}"), self.package
            )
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


def moves(
    checkout: Path,
    base: str,
    head: str,
    before: "Inventory",
    after: "Inventory",
    targets: list[dict[str, Any]],
) -> Moves:
    """What the change from `base` to `head` may move beyond the unit's targets, from the
    check's inventories of the two commits. Nothing, for a unit without a locked target. Raises
    SubjectError when git can't read the commits between them."""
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
        found = _requirement(checkout, head, governing, (dep_id, entry, now))
        if isinstance(found, Refusal):
            refused[dep_id] = found
            continue
        old = entry.facts["currentValue"]
        raised = Forced(dep_id, entry.file, entry.name, old, found["version"], found)
        refusal = _by_the_applier(checkout, base, head, raised)
        if refusal is not None:
            refused[dep_id] = refusal
        else:
            forced.append(raised)
    return Moves(planned.sdk_raises, tuple(forced), refused)


def _requirement(
    checkout: Path, head: str, governing: list[SdkRaise], moved: tuple[str, "Entry", "Entry"]
) -> dict[str, str] | Refusal:
    """What requires the new version of a moved central version (its id, and its entry in the
    base and in the change), which an SDK raise the change makes in a project it governs forces:
    the lock file in the change, the package of it that records the highest minimum for the
    package, and that minimum. Else why it isn't forced."""
    dep_id, entry, now = moved
    old, new = _value(entry), _value(now)
    where = f"{entry.name} in {entry.file} is raised from {old} to {new}"
    if not governing:
        return Refusal(
            dep_id,
            f"{where}, but the change reaches no MSBuild SDK raise in a project that file governs",
        )
    minima = []
    for sdk_raise in sorted(governing, key=lambda r: r.lock):
        try:
            lock = json.loads(git_blob(checkout, f"{head}:{sdk_raise.lock}"))
            found = nuget_transitive.required_minimum(lock, entry.name)
        except (SubjectError, ValueError) as error:
            detail = (
                f"{where}; whether the MSBuild SDK raise forces it is unknown, as "
                f"{sdk_raise.lock} can't be read: {error}"
            )
            return Refusal(dep_id, detail, unknown=True)
        if found is not None:
            # required_minimum orders every minimum it gives.
            minima.append((cast(tuple, semver.key(found[0])), sdk_raise.lock, *found))
    if not minima:
        locks = ", ".join(r.lock for r in governing)
        return Refusal(dep_id, f"{where}, which no package of {locks} records a minimum for")
    minimum_key, lock, minimum, by = max(minima, key=lambda m: m[0])
    if new != minimum:
        detail = (
            f"{where}, not to {minimum}, the highest minimum a package of {lock} records "
            f"for it ({by})"
        )
        return Refusal(dep_id, detail)
    old_key = semver.key(old)
    if old_key is None:
        detail = (
            f"{where}; whether that is a raise is unknown, as {old} isn't a version the check "
            "can order"
        )
        return Refusal(dep_id, detail, unknown=True)
    if minimum_key <= old_key:
        return Refusal(dep_id, f"{where}, which isn't a raise")
    if minimum_key[0][0] != old_key[0][0]:
        return Refusal(dep_id, f"{where}, a new major, which a forced raise never is")
    return {"file": lock, "package": by, "version": minimum}


def _by_the_applier(checkout: Path, base: str, head: str, raised: Forced) -> Refusal | None:
    """Why the forced raise isn't the applier's step's, if it isn't: the central file must give
    the package its base version on one `PackageVersion` in the base, and its new version in the
    change, so that each commit that moves it can be told. A version given by a property, or a
    file that can't be read safely, can't be traced."""
    where = f"{raised.package} in {raised.file}"
    read = partial(raised.versions_at, checkout)
    if read(base) != [raised.current] or read(head) != [raised.version]:
        detail = (
            f"{where} is raised from {raised.current} to {raised.version}, and the move can't be "
            f"traced to a commit: {raised.file} doesn't give it those versions on one "
            "PackageVersion"
        )
        return Refusal(raised.dependency, detail, unknown=True)
    move = provenance.Move(raised.dependency, where, "restore", read)
    refusals = provenance.moved_by_tooling(checkout, base, head, [move])
    return refusals[0] if refusals else None


def _value(entry: "Entry | None") -> str | None:
    """A declaration's version, as Renovate reads it."""
    value = entry.facts.get("currentValue") if entry is not None else None
    return value if isinstance(value, str) else None


def _tree(checkout: Path, commit: str, locks: set[str]) -> tuple[dict[str, Any], dict[str, bytes]]:
    """What the plan reads of a commit, with git: the lock files named, parsed, and every
    project file and central file, by path. The check's inventory of the commit has read each
    lock file already. Raises Unreadable."""
    try:
        listing = _git("ls-tree", "-r", "-z", "--full-tree", commit, cwd=checkout)
    except SubjectError as error:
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
        if path in locks:
            parsed[path] = json.loads(git_blob(checkout, oid))
        else:
            files[path] = git_blob(checkout, oid)
    return parsed, files
