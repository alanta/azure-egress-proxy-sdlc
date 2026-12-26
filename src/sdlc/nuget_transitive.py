"""How a unit reaches the NuGet packages a lock file names but nothing declares
(transitive-nuget, design decisions 1 and 2).

A target `locked:<lock file>:<package>` is a package of a project's packages.lock.json. It is
reached in one of three ways, decided here by one pure function that both the applier and the
check call, each with its own reading of the commit the change was built on:

- A declaration governs it: a NuGet declaration of that name in the project's file, in the
  nearest `Directory.Packages.props` above it, the one MSBuild imports, or in a
  `Directory.Build.props` or `Directory.Build.targets` above it, which MSBuild may import,
  while the lock locks it as `Direct` or `CentralTransitive`. Restore moves the lock with that
  declaration: the target is lock drift, never pinned. A central version governs a package
  the project only gets transitively under transitive pinning alone, which the lock shows: one
  it locks as `Transitive` while a declaration names it can't be told.
- An MSBuild SDK of the project sets it. The lock locks it as `Direct` in every framework
  while nothing declares it (an implicit reference, such as the packages Aspire.AppHost.Sdk
  adds), or locks it at the SDK's current version and every package that depends on it is set
  by the SDK. Pinning it would fight the SDK, so the SDK's declaration is raised instead, to
  the targets' version.
- Anything else is left to be pinned in the project.

A target that is an MSBuild SDK's declaration needs no plan, as the applier raises it on its line.
Which packages of its project's lock file follow it is decided here too, by the same rules
(`sdk_target`).

The SDK is the one versioned SDK of the project's file, in `Project`'s attribute or an `Sdk`
element, which the inventory declares on a line. What can't be decided is never guessed, and
raises Undecidable naming the target that stopped it:
- a package an SDK may set in a project with no such SDK, or more than one, or a versioned
  SDK `Import` (an SDK that only global.json versions is none; without the one SDK, the
  dependents rule is followed at any version, so that what an SDK may set is never pinned);
- an SDK the inventory doesn't declare on one line of the project, or whose declaration is
  itself a target of the unit;
- a package the SDK sets that isn't locked at the SDK's version, packages it sets moved to
  different versions, and a new SDK version that isn't a raise;
- a central file further up than the nearest that declares versions too, which the nearest
  may import;
- a target's package that a declaration in any other `.props` or `.targets` file names, which
  a Directory.Build file may import;
- a lock file without exactly one project file beside it, a lock file with a runtime section,
  and a lock file or project file that can't be read safely.

Lock files and project files are untrusted data. NuGet's package names compare without case.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, cast

from sdlc import msbuild, nuget_lock, semver

LOCKED = "locked:"
NUGET = "nuget:"
# The name NuGet gives a project's lock file.
LOCK_FILE = "packages.lock.json"
CENTRAL = "Directory.Packages.props"
# The files above a project that MSBuild may import into it, where a declaration may name a
# package for it.
BUILD_FILES = ("Directory.Build.props", "Directory.Build.targets")
# How a lock file locks a package that a declaration governs.
GOVERNED_TYPES = frozenset({"Direct", "CentralTransitive"})
# A version range's minimum, inclusive: `[1.2.3, )`, `[1.2.3, 2.0.0]` or `[1.2.3]`.
RANGE = re.compile(r"\[\s*([^\s,\[\]()]+)\s*(?:,[^\[\]()]*)?[\])]")


def nuget_locked(dependency: str) -> bool:
    """Whether an id is a `locked:` target of a NuGet lock file, which the plan reaches: not one
    of a go.sum, nor a second entry of a package that the scan tells apart with `#n`."""
    lock, _, package = dependency.removeprefix(LOCKED).rpartition(":")
    return (
        dependency.startswith(LOCKED)
        and PurePosixPath(lock).name == LOCK_FILE
        and bool(package)
        and "#" not in package
    )


class Undecidable(Exception):
    """How a target is reached can't be decided; the message says why, in the system's words."""

    def __init__(self, reason: str, *, dependency: str) -> None:
        super().__init__(reason)
        self.dependency = dependency


@dataclass(frozen=True)
class Declared:
    """A declaration of the base inventory: its id, file, package, version and line."""

    dependency: str
    file: str
    name: str
    current: str
    line: int | None


@dataclass(frozen=True)
class SdkRaise:
    """The raise of a project's MSBuild SDK on its declaration's line, and the targets it sets;
    the project's lock file, the central file that governs the project's versions, if any, and
    the packages the SDK references implicitly, which follow it: those the lock file locks as
    Direct in every framework, at the SDK's current version, while no declaration names them.
    It sets no targets when the SDK is itself a target of the unit (`sdk_target`)."""

    dependency: str
    file: str
    line: int
    current: str
    version: str
    sets: tuple[str, ...]
    lock: str
    central: str | None
    implicit: tuple[str, ...]

    @property
    def target(self) -> dict[str, Any]:
        """The derived target the record carries for the raise."""
        return {
            "dependency": self.dependency,
            "current": self.current,
            "version": self.version,
            "sets": list(self.sets),
        }

    def references(self, lock: str, package: str) -> bool:
        """Whether the package of the lock file is one the SDK references implicitly."""
        return lock == self.lock and package.casefold() in {n.casefold() for n in self.implicit}


@dataclass(frozen=True)
class DriftTarget:
    """A target a declaration governs, which restore reaches, with the ids of the declarations
    that name its package for its project."""

    dependency: str
    governing: tuple[str, ...]


@dataclass(frozen=True)
class PinTarget:
    """A target left to be pinned in its project, with the central file that governs the
    project's versions, if any."""

    dependency: str
    package: str
    version: str
    lock: str
    project: str
    central: str | None


@dataclass(frozen=True)
class Plan:
    """How the unit's `locked:` targets are reached: the SDK raises, by project; the targets a
    declaration governs, which restore reaches; and the targets left to pin."""

    sdk_raises: tuple[SdkRaise, ...]
    drift: tuple[DriftTarget, ...]
    pins: tuple[PinTarget, ...]


@dataclass(frozen=True)
class _Target:
    dependency: str
    package: str
    version: str


@dataclass(frozen=True)
class _Base:
    """What the plan reads of the commit the change was built on, and the unit's target ids."""

    declared: list[Declared]  # its NuGet declarations
    locks: Mapping[str, Any]
    files: Mapping[str, bytes]
    targets: frozenset[str]


def plan(
    targets: Iterable[Mapping[str, Any]],
    inventory: Iterable[Declared],
    locks: Mapping[str, Any],
    files: Mapping[str, bytes],
) -> Plan:
    """How each `locked:` target of a NuGet lock file in the unit (`nuget_locked`) is reached.
    `inventory` holds the base's declarations, of which only NuGet's count; `locks` each lock
    file's parsed JSON by its path; `files` the text of every project file and every
    Directory.Packages.props of the tree, by path. Raises Undecidable."""
    targets = list(targets)
    ids = frozenset(d for t in targets if isinstance(d := t.get("dependency"), str))
    nuget = [d for d in inventory if d.dependency.startswith(NUGET)]
    base = _Base(nuget, locks, files, ids)
    by_lock: dict[str, list[_Target]] = {}
    for target in targets:
        dependency = target.get("dependency")
        if not isinstance(dependency, str) or not nuget_locked(dependency):
            continue
        lock, _, package = dependency.removeprefix(LOCKED).rpartition(":")
        version = target.get("version")
        if not isinstance(version, str) or not version:
            raise Undecidable(
                f"{dependency} doesn't name a version to move to",
                dependency=dependency,
            )
        by_lock.setdefault(lock, []).append(_Target(dependency, package, version))
    raises, drift, pins = [], [], []
    for path, wanted in sorted(by_lock.items()):
        wanted.sort(key=lambda t: t.dependency)
        sdk_raise, governed, pinned = _plan_lock(path, wanted, base)
        raises += [sdk_raise] if sdk_raise else []
        drift += governed
        pins += pinned
    return Plan(tuple(raises), tuple(sorted(drift, key=lambda d: d.dependency)), tuple(pins))


def sdk_target(
    dependency: str,
    version: str,
    path: str,
    inventory: Iterable[Declared],
    locks: Mapping[str, Any],
    files: Mapping[str, bytes],
) -> SdkRaise | None:
    """The raise to `version` of an MSBuild SDK whose declaration is itself a target of the unit,
    with the packages it references implicitly in the lock file at `path`, beside its project.
    None when it references none there. The rest is as for `plan`. Raises Undecidable when which
    packages those are can't be told."""
    nuget = [d for d in inventory if d.dependency.startswith(NUGET)]
    base = _Base(nuget, locks, files, frozenset({dependency}))
    lock, project, sdks = _read(path, dependency, base)
    current = next(d.current for d in nuget if d.dependency == dependency)
    candidates = [
        _Target(f"{LOCKED}{path}:{name}", name, version) for name in lock.implicit(set(), current)
    ]
    if not candidates:
        return None
    central, governing = _governing(project, candidates, base)
    implicit = lock.implicit({d.name.casefold() for d in governing}, current)
    if not implicit:
        return None
    _, line = _setting_sdk(project, sdks, f"{LOCKED}{path}:{implicit[0]}", base)
    return SdkRaise(dependency, project, line, current, version, (), path, central, implicit)


def _plan_lock(
    path: str, wanted: list[_Target], base: _Base
) -> tuple[SdkRaise | None, list[DriftTarget], list[PinTarget]]:
    """The targets of one lock file: the raise of its project's SDK, the drift and the pins."""
    first = wanted[0].dependency
    lock, project, sdks = _read(path, first, base)
    for target in wanted:
        if not lock.entries(target.package):
            raise Undecidable(
                f"{target.dependency}: {path} doesn't lock {target.package}",
                dependency=target.dependency,
            )
    central, governing = _governing(project, wanted, base)
    named = {d.name.casefold() for d in governing}
    drift = [t for t in wanted if t.package.casefold() in named]
    for target in drift:
        types = {entry.type for entry in lock.entries(target.package)}
        if not types <= GOVERNED_TYPES:
            raise Undecidable(
                f"{target.dependency} is named by a declaration for {project}, but {path} locks "
                f"it as {', '.join(sorted(types))}, so whether the declaration governs it "
                "can't be told",
                dependency=target.dependency,
            )
    plain = [sdk for sdk in sdks if not sdk.imported]
    version = plain[0].version if len(plain) == len(sdks) == 1 else None
    sdk_set = lock.sdk_set(named, version)
    setting = [t for t in wanted if t.package.casefold() in sdk_set]
    pins = [
        PinTarget(t.dependency, t.package, t.version, path, project, central)
        for t in wanted
        if t.package.casefold() not in named | sdk_set
    ]
    governed = [
        DriftTarget(
            t.dependency,
            tuple(d.dependency for d in governing if d.name.casefold() == t.package.casefold()),
        )
        for t in drift
    ]
    if not setting:
        return None, governed, pins
    declaration, line, new = _sdk_raise(project, sdks, setting, lock, base)
    current = declaration.current
    sdk_raise = SdkRaise(
        declaration.dependency,
        project,
        line,
        current,
        new,
        tuple(t.dependency for t in setting),
        path,
        central,
        lock.implicit(named, current),
    )
    return sdk_raise, governed, pins


def _read(path: str, first: str, base: _Base) -> tuple["_Lock", str, list[msbuild.Sdk]]:
    """The lock file, the one project file beside it, and that project's versioned SDKs."""
    if path not in base.locks:
        raise Undecidable(f"{first}'s lock file {path} wasn't read", dependency=first)
    try:
        lock = _Lock(base.locks[path])
    except ValueError as error:
        raise Undecidable(
            f"{first}'s lock file {path} can't be read: {error}", dependency=first
        ) from error
    directory = PurePosixPath(path).parent
    beside = sorted(
        p for p in base.files if msbuild.is_project(p) and PurePosixPath(p).parent == directory
    )
    if len(beside) != 1:
        raise Undecidable(
            f"{first}'s lock file {path} has no single project file beside it "
            f"(found {', '.join(beside) or 'none'})",
            dependency=first,
        )
    (project,) = beside
    try:
        sdks = msbuild.versioned_sdks(base.files[project])
    except msbuild.NotAProject as error:
        raise Undecidable(
            f"{first}'s project {project} can't be read safely: {error}", dependency=first
        ) from error
    return lock, project, sdks


def _governing(
    project: str, wanted: list[_Target], base: _Base
) -> tuple[str | None, list[Declared]]:
    """The nearest Directory.Packages.props above the project, which MSBuild imports, and the
    declarations of the project's file, that central file, and the Directory.Build files above
    it. What can't be told: a central file further up that declares versions
    too, which the nearest one may import; and a target's package that any other `.props` or
    `.targets` file declares, which one of those may import, such as `eng/Versions.props`."""
    first = wanted[0].dependency
    declaring = {d.file for d in base.declared}
    above = [str(directory / CENTRAL) for directory in PurePosixPath(project).parents]
    centrals = [c for c in above if c in base.files or c in declaring]
    central = centrals[0] if centrals else None
    further = [c for c in centrals[1:] if c in declaring]
    if further:
        raise Undecidable(
            f"{first}'s project {project} takes its central versions from {central}, and "
            f"{', '.join(further)} further up declares versions too, which it may import",
            dependency=first,
        )
    naming = {project, central} | {
        str(directory / name)
        for directory in PurePosixPath(project).parents
        for name in BUILD_FILES
    }
    packages = {t.package.casefold(): t.dependency for t in wanted}
    for d in base.declared:
        hidden = d.file not in naming and d.file.casefold().endswith((".props", ".targets"))
        if hidden and d.name.casefold() in packages:
            raise Undecidable(
                f"{packages[d.name.casefold()]} is named by a declaration in {d.file}, which "
                f"{project} may import, so what governs it can't be told",
                dependency=packages[d.name.casefold()],
            )
    return central, [d for d in base.declared if d.file in naming]


def _sdk_raise(
    project: str,
    sdks: list[msbuild.Sdk],
    setting: list[_Target],
    lock: "_Lock",
    base: _Base,
) -> tuple[Declared, int, str]:
    """The SDK that sets the targets, its declaration's line, and the targets' new version it is
    raised to from the version they are locked at: they must agree, it must be a raise, and the
    SDK may not be a target of the unit itself."""
    first = setting[0].dependency
    declaration, line = _setting_sdk(project, sdks, first, base)
    name, current = declaration.name, declaration.current
    if declaration.dependency in base.targets:
        raise Undecidable(
            f"{first} is set by {name}, whose declaration {declaration.dependency} is a target "
            "of the unit too",
            dependency=first,
        )
    for target in setting:
        locked = {entry.resolved for entry in lock.entries(target.package)}
        if locked != {current}:
            raise Undecidable(
                f"{target.dependency} is set by {name} at {current}, "
                f"but is locked at {', '.join(sorted(map(str, locked)))}, "
                "so which SDK sets it can't be told",
                dependency=target.dependency,
            )
    versions = sorted({t.version for t in setting})
    if len(versions) > 1:
        raise Undecidable(
            f"{first} is set by {name} with other targets, which move to different versions "
            f"({', '.join(versions)})",
            dependency=first,
        )
    (new,) = versions
    old_key, new_key = semver.key(current), semver.key(new)
    if old_key is None or new_key is None or new_key <= old_key:
        raise Undecidable(
            f"{first} would move {name} from {current} to {new}, which isn't a raise",
            dependency=first,
        )
    return declaration, line, new


def _setting_sdk(
    project: str, sdks: list[msbuild.Sdk], first: str, base: _Base
) -> tuple[Declared, int]:
    """The SDK that sets packages of the project: its one versioned SDK, not imported, which
    the inventory declares on one line of it, at the same version. Its declaration and that
    line."""
    if len(sdks) != 1 or sdks[0].imported:
        shown = ", ".join(
            f"{sdk.name}/{sdk.version}{' in an Import' if sdk.imported else ''}" for sdk in sdks
        )
        raise Undecidable(
            f"{first} may be set by an MSBuild SDK, and {project} declares "
            f"{shown or 'no versioned MSBuild SDK'}, so which SDK sets it can't be told",
            dependency=first,
        )
    ((name, current, _),) = sdks
    lines = [
        (d, line)
        for d in base.declared
        if d.file == project
        and d.name.casefold() == name.casefold()
        and (line := d.line) is not None
    ]
    if len(lines) != 1:
        raise Undecidable(
            f"{first} is set by {name}, which the inventory doesn't declare "
            f"on one line of {project}",
            dependency=first,
        )
    ((declaration, line),) = lines
    if declaration.current != current:
        raise Undecidable(
            f"{first} is set by {name}, which {project} declares at {current} "
            f"and the inventory at {declaration.current}",
            dependency=first,
        )
    return declaration, line


class _Lock:
    """A packages.lock.json, read by framework (`nuget_lock`), as the plan takes it. Raises
    ValueError when its shape is wrong, when it has no framework, or when it has a section for a
    runtime, which "every framework" doesn't account for."""

    def __init__(self, data: Any) -> None:
        read = nuget_lock.frameworks(data)
        if not read:
            raise ValueError("it has no frameworks")
        for framework in read:
            if "/" in framework:
                raise ValueError(f"it has a section for a runtime, {framework}")
        self.frameworks = list(read.values())

    def entries(self, name: str) -> list[nuget_lock.Locked]:
        """How each framework locks the package; empty when none does."""
        return [p[name.casefold()] for p in self.frameworks if name.casefold() in p]

    def sdk_set(self, named: set[str], version: str | None) -> set[str]:
        """The casefolded names of the packages an SDK at `version` sets: those locked as
        Direct in every framework that no declaration names, then, until none is added, each
        locked at that version (at any version, without one) that only packages it sets
        depend on."""
        dependents: dict[str, set[str]] = {}
        for packages in self.frameworks:
            for entry in packages.values():
                for needed in entry.dependencies:
                    dependents.setdefault(needed, set()).add(entry.name.casefold())
        found = self._undeclared_direct(named)
        names = {name for packages in self.frameworks for name in packages} - named
        while more := {
            name
            for name in names - found
            if dependents.get(name)
            and dependents[name] <= found
            and (version is None or {e.resolved for e in self.entries(name)} == {version})
        }:
            found |= more
        return found

    def implicit(self, named: set[str], version: str) -> tuple[str, ...]:
        """The packages an SDK at `version` references implicitly, sorted: those locked as
        Direct, at that version, in every framework, that no declaration names."""
        return tuple(
            sorted(
                self.entries(name)[0].name
                for name in self._undeclared_direct(named)
                if {e.resolved for e in self.entries(name)} == {version}
            )
        )

    def _undeclared_direct(self, named: set[str]) -> set[str]:
        """The casefolded names of the packages locked as Direct in every framework that no
        declaration names."""
        direct = ({n for n, e in p.items() if e.type == "Direct"} for p in self.frameworks)
        return set.intersection(*direct) - named


def required_minimum(lock: Any, package: str) -> tuple[str, str] | None:
    """The highest minimum version the lock file's packages record for `package`, and the
    package that records it: on a tie, one the lock locks as Direct, then the first by name.
    None when no package records one. Raises ValueError when the lock file can't be read or a
    recorded version can't be ordered: unknown, not a guess."""
    found = []
    for packages in _Lock(lock).frameworks:
        for entry in packages.values():
            recorded = entry.dependencies.get(package.casefold())
            if recorded is None:
                continue
            ranged = RANGE.fullmatch(recorded.strip())
            minimum = ranged[1] if ranged else recorded.strip()
            key = semver.key(minimum)
            if key is None:
                raise ValueError(f"{entry.name} records {recorded!r} for {package}")
            found.append((key, entry.type != "Direct", entry.name, minimum))
    if not found:
        return None
    highest = max(key for key, *_ in found)
    _, _, by, minimum = min(f for f in found if f[0] == highest)
    return minimum, by


def highest_minimum(locks: Mapping[str, Any], package: str) -> tuple[str, str, str] | None:
    """The highest minimum version that a package of any of the lock files, by path, records for
    `package` (`required_minimum`), the lock file and the package that records it: on a tie, the
    first lock file by path. None when none records one. Raises ValueError naming a lock file
    that can't be read."""
    found = []
    for path, lock in sorted(locks.items()):
        try:
            minimum = required_minimum(lock, package)
        except ValueError as error:
            raise ValueError(f"{path} can't be read: {error}") from error
        if minimum is not None:
            # required_minimum orders every minimum it gives.
            found.append((cast(tuple, semver.key(minimum[0])), minimum[0], path, minimum[1]))
    if not found:
        return None
    _, minimum, path, by = max(found, key=lambda f: f[0])
    return minimum, path, by
