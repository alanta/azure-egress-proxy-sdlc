"""What a NuGet unit's change may move beyond its targets, as the check works it out
(transitive-nuget, design decisions 3 and 5): from the check's own inventories and the commit
the change was built on, read with git, and never from the applier's list.

- The raise of a project's MSBuild SDK that `nuget_transitive.plan` makes for the unit's locked
  targets: a derived target that `sets` them.
- The packages that SDK references implicitly (`SdkRaise.implicit`): each may follow the SDK to
  its new version in the project's lock file. Where the unit targets the SDK's declaration
  itself (`Moves.sdk_targets`), each must follow it there, or be gone from the lock file.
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

- The pins of the targets the plan leaves to pin, in the one shape a pin has under central
  management: per package and central file, the change adds one `PackageVersion` to that file
  at the targets' version, the one version the file gives the package, and one
  plain `PackageReference` to each of one or more of the targets' projects: the one item of
  the project that names the package, which only includes it, in an unconditional group
  (`CentralPin`). Renovate's report and msbuild's own reader must both read each so, as
  Renovate reports a version it can't parse as none. The lock entries of those projects may
  then lock the package as Direct.
- A locked target held to another version than its plan, above it in the planned version's
  major (`Raised`). *Superseded* (#37): the unit moves the declaration that governs the
  package in the target's lock file, as a target or a forced raise, and every declaration that
  governs it gives that new version: the target must reach it. *Required*: the lock file
  resolves the target at exactly the highest minimum a package of it records for it
  (`required_minimum`). Only the applier's step may move the lock entry there, and for a
  required target, what its packages record for it (`provenance`), as only restore resolves a
  package to what the others need. The lock file is read as the inventory reads it
  (`nuget_lock`).

What can't be read or decided is unknown: the plan, or which packages follow a target SDK, when
a file it needs isn't a regular file, or it is Undecidable (`Moves.undecided`); whether a moved
central version is forced, when the lock file in the change or its base version can't be read,
or its move can't be traced to a commit; and whether a package requires a locked target above
its plan, when its lock file can't be read. Lock files and project files are untrusted data.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, cast

from sdlc import msbuild, nuget_lock, nuget_transitive, provenance, semver
from sdlc.nuget_transitive import (
    CENTRAL,
    LOCKED,
    NUGET,
    Declared,
    DriftTarget,
    PinTarget,
    SdkRaise,
    Undecidable,
)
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


@dataclass(frozen=True)
class CentralPin:
    """A pin the change adds: the central declaration, its version and file, the projects that
    gain a `PackageReference` without a version, by path, sorted, those references' ids, and
    the targets it pins in those projects."""

    dependency: str
    version: str
    central: str
    projects: tuple[str, ...]
    references: tuple[str, ...]
    targets: tuple[str, ...]

    @property
    def record(self) -> dict[str, Any]:
        """The pin as the record lists it."""
        return {
            "dependency": self.dependency,
            "version": self.version,
            "projects": list(self.projects),
            "central": self.central,
        }


@dataclass(frozen=True)
class Raised:
    """A locked target the check holds to another version than its plan, and why, as the record
    gives it: `required_by` the lock-file package that records the version as its minimum, or
    `superseded_by` the declaration that governs the target, at its new version."""

    dependency: str
    planned: str
    version: str
    cause: dict[str, dict[str, str]]

    @property
    def record(self) -> dict[str, Any]:
        """The target as the record's `raised_targets` lists it."""
        return {
            "dependency": self.dependency,
            "planned": self.planned,
            "version": self.version,
        } | self.cause


@dataclass(frozen=True)
class Moves:
    """What the change may move beyond the unit's targets: the SDK raises and the central raises
    they force; the unit's targets that are themselves an MSBuild SDK, with the packages that
    follow each; the pins it adds; the locked targets held to another version than their plan,
    by id; by a declaration's or a target's id, why its move isn't accepted; and why the SDK
    raises or what follows a target SDK can't be decided, if they can't."""

    sdk_raises: tuple[SdkRaise, ...] = ()
    forced: tuple[Forced, ...] = ()
    refused: Mapping[str, Refusal] = field(default_factory=dict)
    undecided: str | None = None
    pins: tuple[CentralPin, ...] = ()
    raised: Mapping[str, Raised] = field(default_factory=dict)
    sdk_targets: tuple[SdkRaise, ...] = ()

    @property
    def added(self) -> frozenset[str]:
        """The ids of the declarations the pins add, which aren't added dependencies."""
        return frozenset(d for p in self.pins for d in (p.dependency, *p.references))

    @property
    def direct(self) -> frozenset[str]:
        """The targets a pin's reference may make their lock file lock as Direct."""
        return frozenset(t for p in self.pins for t in p.targets)

    def reached(self, failures: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The held targets the change reached, without a failure, as the record lists them."""
        failing = {f.get("dependency") for f in failures}
        return [r.record for d, r in sorted(self.raised.items()) if d not in failing]

    @property
    def derived(self) -> list[dict[str, Any]]:
        """The derived targets, as the record lists them."""
        return [r.target for r in self.sdk_raises] + [f.target for f in self.forced]

    def following(self, lock: str, package: str) -> dict[str, str]:
        """The version a lock file's entry for a package may follow an SDK raise to, with the
        SDK's id: a package the SDK references implicitly, in its project's lock file."""
        return {r.version: r.dependency for r in self.sdk_raises if r.references(lock, package)}

    def sdk_target(self, lock: str, package: str) -> SdkRaise | None:
        """The target SDK that references the lock file's package implicitly, if one does."""
        return next((r for r in self.sdk_targets if r.references(lock, package)), None)


@dataclass(frozen=True)
class _Change:
    """The change the check reads: its checkout, the commit it was built on, its head, and the
    check's inventories of the two commits."""

    checkout: Path
    base: str
    head: str
    before: "Inventory"
    after: "Inventory"


def moves(
    checkout: Path,
    base: str,
    head: str,
    before: "Inventory",
    after: "Inventory",
    targets: list[dict[str, Any]],
) -> Moves:
    """What the change from `base` to `head` may move beyond the unit's targets, from the
    check's inventories of the two commits. Nothing, for a unit without a locked target or a
    target SDK. Raises SubjectError when git can't read the commits between them."""
    targets = [t for t in targets if isinstance(t, dict)]
    ids = {d for t in targets if isinstance(d := t.get("dependency"), str)}
    locked = [d for d in ids if nuget_transitive.nuget_locked(d)]
    locks = {d.removeprefix(LOCKED).rpartition(":")[0] for d in locked}
    sdks = _target_sdks(before, after, targets)
    if not locks and not sdks:
        return Moves()
    declared = [
        Declared(dep_id, entry.file, entry.name, _value(entry) or "", entry.line)
        for dep_id, entry in sorted(before.entries.items())
        if dep_id.startswith(NUGET)
    ]
    try:
        tree = read_tree(checkout, base, locks | {lock for _, _, lock in sdks})
        planned = nuget_transitive.plan(targets, declared, *tree)
        followed = [nuget_transitive.sdk_target(*sdk, declared, *tree) for sdk in sdks]
    except (Undecidable, Unreadable) as error:
        return Moves(undecided=str(error))
    change = _Change(checkout, base, head, before, after)
    forced, refused = _forced(change, ids, planned.sdk_raises) if planned.sdk_raises else ([], {})
    # The versions the unit moves its targets and the forced raises to.
    moved = {t["dependency"]: t.get("version") for t in targets if t.get("dependency") in ids}
    moved |= {f.dependency: f.version for f in forced}
    raised, refusals = _held(change, targets, planned.drift, moved)
    return Moves(
        planned.sdk_raises,
        tuple(forced),
        refused | refusals,
        pins=_pins(change, planned.pins),
        raised=raised,
        sdk_targets=tuple(sdk for sdk in followed if sdk is not None),
    )


def _target_sdks(
    before: "Inventory", after: "Inventory", targets: list[dict[str, Any]]
) -> list[tuple[str, str, str]]:
    """The targets that are an MSBuild SDK a project declares: each one's id, its version, and the
    lock file beside its project. Only where both commits have that lock file: without one in the
    base nothing follows the SDK, and a package isn't gone from one the change deletes."""
    locks = {e.file for e in before.entries.values() if e.locked}
    locks &= {e.file for e in after.entries.values() if e.locked}
    found = []
    for target in targets:
        dep_id, version = target.get("dependency"), target.get("version")
        entry = before.entries.get(dep_id) if isinstance(dep_id, str) else None
        if (
            entry is None
            or not isinstance(version, str)
            or entry.facts.get("depType") != "msbuild-sdk"
            or not msbuild.is_project(entry.file)
        ):
            continue
        lock = str(PurePosixPath(entry.file).with_name(nuget_transitive.LOCK_FILE))
        if lock in locks:
            found.append((dep_id, version, lock))
    return found


def _forced(
    change: _Change, ids: set[str], sdk_raises: tuple[SdkRaise, ...]
) -> tuple[list[Forced], dict[str, Refusal]]:
    """The central raises the SDK raises force, and by its declaration's id, why each other
    central version the change moves isn't one."""
    after = change.after.entries
    reached = [r for r in sdk_raises if _value(after.get(r.dependency)) == r.version]
    forced, refused = [], {}
    for dep_id, entry in sorted(change.before.entries.items()):
        now = after.get(dep_id)
        if (
            not dep_id.startswith(NUGET)
            or dep_id in ids
            or PurePosixPath(entry.file).name != CENTRAL
            or now is None
            or _value(now) == _value(entry)
        ):
            continue
        governing = [r for r in reached if r.central == entry.file]
        found = _requirement(change, governing, (dep_id, entry, now))
        if isinstance(found, Refusal):
            refused[dep_id] = found
            continue
        old = entry.facts["currentValue"]
        raised = Forced(dep_id, entry.file, entry.name, old, found["version"], found)
        refusal = _by_the_applier(change, raised)
        if refusal is not None:
            refused[dep_id] = refusal
        else:
            forced.append(raised)
    return forced, refused


def _held(
    change: _Change,
    targets: list[dict[str, Any]],
    drift: tuple[DriftTarget, ...],
    moved: dict[str, Any],
) -> tuple[dict[str, Raised], dict[str, Refusal]]:
    """The locked targets held to another version than their plan, by id, given the versions
    the unit moves declarations to (`moved`); and by id, why a target the change moved there
    isn't accepted: its move, or for a required target what requires it, can't be traced to the
    applier's restore, or what requires it can't be read."""
    governed = {d.dependency: d for d in drift}
    raised: dict[str, Raised] = {}
    refused: dict[str, Refusal] = {}
    for target in targets:
        dep_id, planned = target.get("dependency"), target.get("version")
        if not isinstance(dep_id, str) or not isinstance(planned, str):
            continue
        after = change.after.entries.get(dep_id)
        if after is None or not after.locked:
            continue
        found = (
            _superseded(change, governed[dep_id], moved, planned) if dep_id in governed else None
        )
        found = found or _required(change, dep_id, planned)
        if isinstance(found, Refusal):
            refused[dep_id] = found
            continue
        if found is None:
            continue
        raised[dep_id] = found
        if after.versions == {found.version}:
            # A later step may not rewrite what a required target's lock file records either.
            required = "required_by" in found.cause
            where = f"{after.name} in {after.file}"
            where += " and the minimum its packages record for it" if required else ""
            read = partial(_locked_at, change.checkout, after.file, after.name, required)
            move = provenance.Move(dep_id, where, "restore", read)
            traced = provenance.moved_by_tooling(change.checkout, change.base, change.head, [move])
            refused |= {dep_id: traced[0]} if traced else {}
    return raised, refused


def _superseded(
    change: _Change, drift: DriftTarget, moved: dict[str, Any], planned: str
) -> Raised | None:
    """The lock-drift target held to the version the unit moves the declaration that governs it
    to, above its plan in the same major, when every declaration that governs it gives that
    version in the change."""
    after = change.after.entries
    versions = {v for g in drift.governing if (v := _value(after.get(g)))}
    movers = sorted(g for g in drift.governing if g in moved and _value(after.get(g)) == moved[g])
    if len(versions) != 1 or not movers or not semver.above_in_major(planned, next(iter(versions))):
        return None
    (version,) = versions
    by = {"dependency": movers[0], "version": version}
    return Raised(drift.dependency, planned, version, {"superseded_by": by})


def _required(change: _Change, dep_id: str, planned: str) -> Raised | Refusal | None:
    """The target held to the version its lock file in the change resolves it at, above its plan
    in the same major, when that is the highest minimum a package of the lock file records for
    it; or why whether it is can't be told."""
    entry = change.after.entries[dep_id]
    if len(entry.versions) != 1 or not semver.above_in_major(planned, next(iter(entry.versions))):
        return None
    (version,) = entry.versions
    read = _locked_at(change.checkout, entry.file, entry.name, True, change.head)
    if not isinstance(read, tuple):
        detail = (
            f"{entry.name} in {entry.file} is locked at {version}, above its target {planned}; "
            "whether a package of it requires that is unknown, as the lock file can't be read"
        )
        return Refusal(dep_id, detail, unknown=True)
    found = read[1]
    if found is None or found[0] != version:
        return None
    by = {"file": entry.file, "package": found[1], "version": version}
    return Raised(dep_id, planned, version, {"required_by": by})


def _pins(change: _Change, planned: tuple[PinTarget, ...]) -> tuple[CentralPin, ...]:
    """The pins the change adds for the targets the plan leaves to pin, by package and the
    central file that governs them: the one `PackageVersion` it adds there, at the targets' one
    version, which the file then gives the package alone (`msbuild.package_versions`); and the
    plain `PackageReference` it adds to each of one or more of their projects, which Renovate
    reads without a version and msbuild's own reader as the one item of the project that names
    the package, which only includes it (`msbuild.pin_reference`): Renovate reports a version
    it can't parse, such as a range or a property, as none. Nothing else is a pin; a target
    without a central file is never pinned."""
    groups: dict[tuple[str, str], list[PinTarget]] = {}
    for pin in planned:
        if pin.central is not None:
            groups.setdefault((pin.central, pin.package.casefold()), []).append(pin)
    added = {
        dep_id: entry
        for dep_id, entry in change.after.entries.items()
        if dep_id.startswith(NUGET) and dep_id not in change.before.entries
    }
    found = []
    for (central, package), group in sorted(groups.items()):
        versions = sorted({p.version for p in group})
        named = {d: e for d, e in added.items() if e.name.casefold() == package}
        declared = [d for d, e in named.items() if e.file == central and [_value(e)] == versions]
        # Renovate and MSBuild's own reader must both read a reference without a version.
        references = sorted(
            (e.file, d)
            for d, e in named.items()
            if e.file in {p.project for p in group}
            and _value(e) is None
            and not e.facts.get("currentDigest")
            and _pin_reference(change, e.file, package)
        )
        projects = tuple(file for file, _ in references)
        if (
            len(versions) != 1
            or len(declared) != 1
            or not projects
            or _versions_at(change.checkout, central, package, change.head) != versions
        ):
            continue
        pinned = tuple(p.dependency for p in group if p.project in projects)
        ids = tuple(d for _, d in references)
        found.append(CentralPin(declared[0], versions[0], central, projects, ids, pinned))
    return tuple(found)


def _requirement(
    change: _Change, governing: list[SdkRaise], moved: tuple[str, "Entry", "Entry"]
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
    locks = {}
    for sdk_raise in governing:
        try:
            locks[sdk_raise.lock] = json.loads(
                git_blob(change.checkout, f"{change.head}:{sdk_raise.lock}")
            )
        except (SubjectError, ValueError) as error:
            return _unknown_minimum(dep_id, where, f"{sdk_raise.lock} can't be read: {error}")
    try:
        found = nuget_transitive.highest_minimum(locks, entry.name)
    except ValueError as error:
        return _unknown_minimum(dep_id, where, str(error))
    if found is None:
        return Refusal(
            dep_id, f"{where}, which no package of {', '.join(sorted(locks))} records a minimum for"
        )
    minimum, lock, by = found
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
    minimum_key = cast(tuple, semver.key(minimum))  # highest_minimum orders every minimum
    if minimum_key <= old_key:
        return Refusal(dep_id, f"{where}, which isn't a raise")
    if minimum_key[0][0] != old_key[0][0]:
        return Refusal(dep_id, f"{where}, a new major, which a forced raise never is")
    return {"file": lock, "package": by, "version": minimum}


def _unknown_minimum(dep_id: str, where: str, why: str) -> Refusal:
    """Whether the move is forced is unknown, as a lock file it needs can't be read."""
    detail = f"{where}; whether the MSBuild SDK raise forces it is unknown, as {why}"
    return Refusal(dep_id, detail, unknown=True)


def _by_the_applier(change: _Change, raised: Forced) -> Refusal | None:
    """Why the forced raise isn't the applier's step's, if it isn't: the central file must give
    the package its base version on one `PackageVersion` in the base, and its new version in the
    change, so that each commit that moves it can be told. A version given by a property, or a
    file that can't be read safely, can't be traced."""
    where = f"{raised.package} in {raised.file}"
    read = partial(_versions_at, change.checkout, raised.file, raised.package)
    if read(change.base) != [raised.current] or read(change.head) != [raised.version]:
        detail = (
            f"{where} is raised from {raised.current} to {raised.version}, and the move can't be "
            f"traced to a commit: {raised.file} doesn't give it those versions on one "
            "PackageVersion"
        )
        return Refusal(raised.dependency, detail, unknown=True)
    move = provenance.Move(raised.dependency, where, "restore", read)
    refusals = provenance.moved_by_tooling(change.checkout, change.base, change.head, [move])
    return refusals[0] if refusals else None


def _versions_at(checkout: Path, file: str, package: str, commit: str) -> object:
    """The versions a central file gives a package at a commit (`msbuild.package_versions`):
    None when the file isn't there, and "unreadable" when it can't be read safely."""
    try:
        return msbuild.package_versions(git_blob(checkout, f"{commit}:{file}"), package)
    except SubjectError:
        return None
    except msbuild.NotAProject:
        return "unreadable"


def _pin_reference(change: _Change, project: str, package: str) -> bool:
    """Whether the project references the package once at the change's head, as a pin does
    (`msbuild.pin_reference`). Not when it can't be read safely."""
    try:
        text = git_blob(change.checkout, f"{change.head}:{project}")
        return msbuild.pin_reference(text, package)
    except (SubjectError, msbuild.NotAProject):
        return False


def _locked_at(checkout: Path, lock: str, package: str, required: bool, commit: str) -> object:
    """What a lock file says of a package at a commit: the versions it resolves it at, read as
    the check's inventory reads them (`nuget_lock`), and where `required`, the highest minimum
    its packages record for it and the package that records it (`required_minimum`). None when
    the file isn't there, and "unreadable" when it can't be read."""
    try:
        text = git_blob(checkout, f"{commit}:{lock}").decode("utf-8")
        _, pins = nuget_lock.packages(lock, text).get(package.casefold(), (package, []))
        resolved = frozenset(pin.resolved for pin in pins)
        if not required:
            return resolved
        return resolved, nuget_transitive.required_minimum(json.loads(text), package)
    except SubjectError:
        return None
    except ValueError:
        return "unreadable"


def _value(entry: "Entry | None") -> str | None:
    """A declaration's version, as Renovate reads it."""
    value = entry.facts.get("currentValue") if entry is not None else None
    return value if isinstance(value, str) else None


def read_tree(
    checkout: Path, commit: str, locks: set[str]
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """What the plan reads of a commit, with git, as the check and the applier both give it:
    the lock files named, parsed, and every project file and central file, by path. Only
    regular files are read. Raises Unreadable."""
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
        try:
            if path in locks:
                parsed[path] = json.loads(git_blob(checkout, oid))
            else:
                files[path] = git_blob(checkout, oid)
        except (SubjectError, ValueError) as error:
            raise Unreadable(f"{path} can't be read: {error}") from error
    return parsed, files
