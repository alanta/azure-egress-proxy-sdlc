"""How a routine unit reaches the NuGet packages a lock file names but nothing declares
(transitive-nuget, design decisions 1 and 2).

A target `locked:<lock file>:<package>` is a package of a project's packages.lock.json. It is
reached in one of three ways, decided here by one pure function that both the applier and the
check call, each with its own reading of the commit the change was built on:

- A declaration governs it: a NuGet declaration of that name in the project's file or in a
  `Directory.Packages.props` in its directory or one above. Restore moves the lock with that
  declaration: the target is lock drift, never pinned.
- An MSBuild SDK of the project sets it. The lock locks it as `Direct` in every framework
  while nothing declares it (an implicit reference, such as the packages Aspire.AppHost.Sdk
  adds), or locks it at the SDK's current version and every package that depends on it is set
  by the SDK. Pinning it would fight the SDK, so the SDK's declaration is raised instead, to
  the targets' version.
- Anything else is left to be pinned in the project.

The SDK is the one versioned SDK of the project's file, which the inventory declares on a
line. What can't be decided is never guessed, and raises Undecidable naming the target that
stopped it: a package an SDK sets in a project with no versioned SDK or several (an SDK that
only global.json versions is none), an SDK the inventory doesn't declare on a line of the
project, a package the SDK sets that isn't locked at the SDK's version, packages it sets moved
to different versions, a new SDK version that isn't a raise, a lock file without exactly one
project file beside it, and a lock file or project file that can't be read safely.

Lock files and project files are untrusted data. NuGet's package names compare without case.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from sdlc import msbuild, semver

LOCKED = "locked:"
CENTRAL = "Directory.Packages.props"
# A version range's minimum, inclusive: `[1.2.3, )`, `[1.2.3, 2.0.0]` or `[1.2.3]`.
RANGE = re.compile(r"\[\s*([^\s,\[\]()]+)\s*(?:,[^\[\]()]*)?[\])]")


class Undecidable(Exception):
    """How a target is reached can't be decided; the message says why, in the system's words."""

    def __init__(self, reason: str, *, dependency: str) -> None:
        super().__init__(reason)
        self.dependency = dependency


@dataclass(frozen=True)
class Declared:
    """A NuGet declaration of the base inventory: its id, file, package, version and line."""

    dependency: str
    file: str
    name: str
    current: str
    line: int | None


@dataclass(frozen=True)
class SdkRaise:
    """The raise of a project's MSBuild SDK on its declaration's line, and the targets it sets."""

    dependency: str
    file: str
    line: int
    current: str
    version: str
    sets: tuple[str, ...]

    @property
    def target(self) -> dict[str, Any]:
        """The derived target the record carries for the raise."""
        return {
            "dependency": self.dependency,
            "current": self.current,
            "version": self.version,
            "sets": list(self.sets),
        }


@dataclass(frozen=True)
class PinTarget:
    """A target left to be pinned in its project."""

    dependency: str
    package: str
    version: str
    lock: str
    project: str


@dataclass(frozen=True)
class Plan:
    sdk_raises: tuple[SdkRaise, ...]
    drift: tuple[str, ...]  # the targets a declaration governs, which restore reaches
    pins: tuple[PinTarget, ...]


@dataclass(frozen=True)
class _Target:
    dependency: str
    package: str
    version: str


def plan(
    targets: Iterable[Mapping[str, Any]],
    inventory: Iterable[Declared],
    locks: Mapping[str, Any],
    projects: Mapping[str, bytes],
) -> Plan:
    """How each `locked:` target of the unit is reached. `inventory` holds the base's NuGet
    declarations, `locks` each lock file's parsed JSON by its path, and `projects` the text of
    at least every project file beside a target's lock file. Raises Undecidable."""
    declared = list(inventory)
    by_lock: dict[str, list[_Target]] = {}
    for target in targets:
        dependency = target.get("dependency")
        if not isinstance(dependency, str) or not dependency.startswith(LOCKED):
            continue
        lock, _, package = dependency.removeprefix(LOCKED).rpartition(":")
        version = target.get("version")
        if not lock or not package or not isinstance(version, str) or not version:
            raise Undecidable(
                f"{dependency} doesn't name a lock file, a package and a version to move to",
                dependency=dependency,
            )
        by_lock.setdefault(lock, []).append(_Target(dependency, package, version))
    raises, drift, pins = [], [], []
    for path, wanted in sorted(by_lock.items()):
        wanted.sort(key=lambda t: t.dependency)
        sdk_raise, governed, pinned = _plan_lock(path, wanted, declared, locks, projects)
        raises += [sdk_raise] if sdk_raise else []
        drift += governed
        pins += pinned
    return Plan(tuple(raises), tuple(sorted(drift)), tuple(pins))


def _plan_lock(
    path: str,
    wanted: list[_Target],
    declared: list[Declared],
    locks: Mapping[str, Any],
    projects: Mapping[str, bytes],
) -> tuple[SdkRaise | None, list[str], list[PinTarget]]:
    """The targets of one lock file: the raise of its project's SDK, the drift and the pins."""
    first = wanted[0].dependency
    if path not in locks:
        raise Undecidable(f"{first}'s lock file {path} wasn't read", dependency=first)
    try:
        lock = _Lock(locks[path])
    except ValueError as error:
        raise Undecidable(
            f"{first}'s lock file {path} can't be read: {error}", dependency=first
        ) from error
    directory = PurePosixPath(path).parent
    beside = sorted(
        p for p in projects if msbuild.is_project(p) and PurePosixPath(p).parent == directory
    )
    if len(beside) != 1:
        raise Undecidable(
            f"{first}'s lock file {path} has no single project file beside it "
            f"(found {', '.join(beside) or 'none'})",
            dependency=first,
        )
    project = beside[0]
    try:
        sdks = msbuild.versioned_sdks(projects[project])
    except msbuild.NotAProject as error:
        raise Undecidable(
            f"{first}'s project {project} can't be read safely: {error}", dependency=first
        ) from error
    for target in wanted:
        if not lock.resolved(target.package):
            raise Undecidable(
                f"{target.dependency}: {path} doesn't lock {target.package}",
                dependency=target.dependency,
            )
    centrals = {str(d / CENTRAL) for d in PurePosixPath(project).parents}
    governed = {d.name.lower() for d in declared if d.file == project or d.file in centrals}
    sdk_set = lock.sdk_set(governed, {version for _, version in sdks})
    drift = [t.dependency for t in wanted if t.package.lower() in governed]
    setting = [t for t in wanted if t.package.lower() in sdk_set]
    pins = [
        PinTarget(t.dependency, t.package, t.version, path, project)
        for t in wanted
        if t.package.lower() not in governed | sdk_set
    ]
    sdk_raise = _sdk_raise(project, sdks, setting, lock, declared) if setting else None
    return sdk_raise, drift, pins


def _sdk_raise(
    project: str,
    sdks: list[tuple[str, str]],
    setting: list[_Target],
    lock: "_Lock",
    declared: list[Declared],
) -> SdkRaise:
    """The SDK that sets the targets, raised from the version they are locked at to their new
    version, which must agree and be a raise."""
    first = setting[0].dependency
    declaration, line = _setting_sdk(project, sdks, first, declared)
    name, current = declaration.name, declaration.current
    for target in setting:
        locked = lock.resolved(target.package)
        if locked != {current}:
            raise Undecidable(
                f"{target.dependency} is set by {name} at {current}, "
                f"but is locked at {', '.join(sorted(map(str, locked)))}",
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
    return SdkRaise(
        declaration.dependency, project, line, current, new, tuple(t.dependency for t in setting)
    )


def _setting_sdk(
    project: str, sdks: list[tuple[str, str]], first: str, declared: list[Declared]
) -> tuple[Declared, int]:
    """The SDK that sets packages of the project: its one versioned SDK, which the inventory
    declares on one line of it, at the same version. Its declaration and that line."""
    if len(sdks) != 1:
        shown = ", ".join(f"{name}/{version}" for name, version in sdks)
        raise Undecidable(
            f"{first} is set by an MSBuild SDK, and {project} declares "
            f"{shown or 'no versioned MSBuild SDK'}, so which SDK sets it can't be told",
            dependency=first,
        )
    ((name, current),) = sdks
    lines = [
        (d, line)
        for d in declared
        if d.file == project and d.name.lower() == name.lower() and (line := d.line) is not None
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


@dataclass(frozen=True)
class _Entry:
    """A package as one framework of a lock file locks it."""

    name: str
    type: str
    resolved: str | None
    dependencies: dict[str, str]  # by the lowercased name, the version or range it records


class _Lock:
    """A packages.lock.json, read by framework. Raises ValueError when its shape is wrong."""

    def __init__(self, data: Any) -> None:
        self.frameworks = _frameworks(data)

    def resolved(self, name: str) -> set[str | None]:
        """The versions it locks the package at, over its frameworks; empty when it doesn't."""
        return {p[name.lower()].resolved for p in self.frameworks if name.lower() in p}

    def sdk_set(self, governed: set[str], versions: set[str]) -> set[str]:
        """The lowercased names of the packages an SDK at one of `versions` sets: those locked
        as Direct in every framework that no declaration governs, then, until none is added,
        each locked at one of the versions that only packages it sets depend on."""
        dependents: dict[str, set[str]] = {}
        for packages in self.frameworks:
            for entry in packages.values():
                for needed in entry.dependencies:
                    dependents.setdefault(needed, set()).add(entry.name.lower())
        direct = ({n for n, e in p.items() if e.type == "Direct"} for p in self.frameworks)
        found = set.intersection(*direct) - governed
        names = {name for packages in self.frameworks for name in packages} - governed
        while more := {
            name
            for name in names - found
            if dependents.get(name)
            and dependents[name] <= found
            and len(locked := self.resolved(name)) == 1
            and locked <= versions
        }:
            found |= more
        return found


def _frameworks(data: Any) -> list[dict[str, _Entry]]:
    """Each framework's packages by their lowercased name. Raises ValueError."""
    frameworks = data.get("dependencies") if isinstance(data, dict) else None
    if not isinstance(frameworks, dict) or not frameworks:
        raise ValueError("it has no frameworks")
    read = []
    for framework, packages in frameworks.items():
        if not isinstance(packages, dict):
            raise ValueError(f"{framework} isn't a set of packages")
        entries: dict[str, _Entry] = {}
        for name, entry in packages.items():
            if not isinstance(entry, dict) or not isinstance(entry.get("type"), str):
                raise ValueError(f"{name} in {framework} has no type")
            resolved, needs = entry.get("resolved"), entry.get("dependencies", {})
            if resolved is not None and not isinstance(resolved, str):
                raise ValueError(f"{name} in {framework} has a version that isn't text")
            if not isinstance(needs, dict) or not all(isinstance(v, str) for v in needs.values()):
                raise ValueError(f"{name} in {framework} has dependencies that aren't versions")
            if name.lower() in entries:
                raise ValueError(f"{framework} locks {name} twice")
            lowered = {k.lower(): v for k, v in needs.items()}
            entries[name.lower()] = _Entry(name, entry["type"], resolved, lowered)
        read.append(entries)
    return read


def required_minimum(lock: Any, package: str) -> tuple[str, str] | None:
    """The highest minimum version the lock file's packages record for `package`, and the
    package that records it: on a tie, one the lock locks as Direct, then the first by name.
    None when no package records one. Raises ValueError when the lock file can't be read or a
    recorded version can't be ordered: unknown, not a guess."""
    found = []
    for packages in _frameworks(lock):
        for entry in packages.values():
            recorded = entry.dependencies.get(package.lower())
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
