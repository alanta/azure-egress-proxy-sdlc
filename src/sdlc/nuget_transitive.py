"""How a routine unit reaches the NuGet packages a lock file names but nothing declares
(transitive-nuget, design decisions 1 and 2).

A target `locked:<lock file>:<package>` is a package of a project's packages.lock.json. It is
reached in one of three ways, decided here in this order, by one pure function that both the
applier and the check call, each with its own reading of the commit the change was built on:

- A declaration governs it: a `PackageVersion` or `PackageReference` of that name in the
  project's file or in a `Directory.Packages.props` in its directory or one above. Restore moves
  the lock with that declaration: the target is lock drift, never pinned.
- An MSBuild SDK of the project sets it. The lock locks it as `Direct` in every framework while
  nothing declares it (an implicit reference, such as the packages Aspire.AppHost.Sdk adds), or
  it is locked at the SDK's version and only packages the SDK sets depend on it. Pinning it
  would fight the SDK, so the SDK's declaration is raised to the targets' version instead.
- Anything else is left to be pinned in the project.

The SDK is the one versioned SDK of the project's file, which the inventory declares on a
line. What can't be decided is never guessed: a package the SDK would set in a project with no
versioned SDK, or two (an SDK that only global.json versions is none), an SDK the inventory
doesn't declare on a line, an implicit package that isn't at the SDK's version, packages of one
SDK raised to different versions, a new SDK version that isn't a raise or can't be ordered, a
lock file without exactly one project file beside it, a project file that can't be read
safely, and a lock file without the target or of the wrong shape. Each raises Undecidable,
naming the target that stopped it.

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
    """A NuGet declaration of the base inventory."""

    dependency: str
    file: str
    name: str
    current: str
    line: int | None


@dataclass(frozen=True)
class SdkRaise:
    """The raise of a project's MSBuild SDK on its declaration line, and the targets it sets."""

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
    drift: tuple[str, ...]  # targets a declaration governs, reached by restore
    pins: tuple[PinTarget, ...]


@dataclass(frozen=True)
class _Target:
    dependency: str
    package: str
    version: Any


@dataclass(frozen=True)
class _Entry:
    """A package as one framework of a lock file locks it."""

    name: str
    type: str
    resolved: str | None
    dependencies: dict[str, str]  # by the lowercased name, the version or range it records


def plan(
    targets: Iterable[Mapping[str, Any]],
    inventory: Iterable[Declared],
    locks: Mapping[str, Any],
    projects: Mapping[str, bytes],
) -> Plan:
    """How each `locked:` target of the unit is reached. `locks` holds each lock file's parsed
    JSON by its path, `projects` the text of at least every project file beside a target's lock
    file. Raises Undecidable."""
    declared = list(inventory)
    by_lock: dict[str, list[_Target]] = {}
    for target in targets:
        dependency = target.get("dependency")
        if not isinstance(dependency, str) or not dependency.startswith(LOCKED):
            continue
        lock, _, package = dependency.removeprefix(LOCKED).rpartition(":")
        if not lock or not package:
            raise Undecidable(f"{dependency} doesn't name a lock file and a package", dependency=dependency)
        by_lock.setdefault(lock, []).append(_Target(dependency, package, target.get("version")))
    raises, drift, pins = [], [], []
    for lock, wanted in sorted(by_lock.items()):
        sdk_raise, governed, pinned = _plan_lock(lock, sorted(wanted, key=lambda t: t.dependency), declared, locks, projects)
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
        raise Undecidable(f"{first}'s lock file {path} can't be read: {error}", dependency=first) from error
    project = _project_beside(path, projects, first)
    try:
        sdks = msbuild.versioned_sdks(projects[project])
    except msbuild.NotAProject as error:
        raise Undecidable(f"{first}'s project {project} can't be read safely: {error}", dependency=first) from error
    for target in wanted:
        if not lock.has(target.package):
            raise Undecidable(f"{target.dependency}: {path} doesn't lock {target.package}", dependency=target.dependency)
    governed = _governing(project, declared)
    drift = [t.dependency for t in wanted if t.package.lower() in governed]
    rest = [t for t in wanted if t.package.lower() not in governed]
    sdk_version = sdks[0][1] if len(sdks) == 1 else None
    sdk_set = lock.sdk_set(governed, sdk_version)
    setting = [t for t in rest if t.package.lower() in sdk_set]
    if setting and sdk_version is None:
        shown = ", ".join(f"{name}/{version}" for name, version in sdks) or "no versioned MSBuild SDK"
        raise Undecidable(
            f"{setting[0].dependency} is set by an MSBuild SDK, and {project} declares {shown}, "
            "so which SDK sets it can't be told",
            dependency=setting[0].dependency,
        )
    sdk_raise = _sdk_raise(project, sdks[0], setting, lock.implicit(governed), declared) if setting else None
    pins = [
        PinTarget(t.dependency, lock.name(t.package), _version(t), path, project)
        for t in rest
        if t not in setting
    ]
    return sdk_raise, drift, pins


def _project_beside(lock: str, projects: Mapping[str, bytes], first: str) -> str:
    """The one project file in the lock file's directory, not in a directory below it."""
    directory = PurePosixPath(lock).parent
    beside = sorted(p for p in projects if msbuild.is_project(p) and PurePosixPath(p).parent == directory)
    if len(beside) != 1:
        found = ", ".join(beside) or "none"
        raise Undecidable(
            f"{first}'s lock file {lock} has no single project file beside it (found {found})",
            dependency=first,
        )
    return beside[0]


def _governing(project: str, declared: list[Declared]) -> set[str]:
    """The lowercased names of the packages a declaration governs in the project: in its own
    file, or in a Directory.Packages.props in its directory or one above."""
    centrals = {str(directory / CENTRAL) for directory in PurePosixPath(project).parents}
    return {d.name.lower() for d in declared if d.file == project or d.file in centrals}


def _sdk_raise(
    project: str,
    sdk: tuple[str, str],
    setting: list[_Target],
    implicit: set[str],
    declared: list[Declared],
) -> SdkRaise:
    """The SDK raised to the version of the targets it sets, which must agree and be a raise."""
    first = setting[0].dependency
    name, current = sdk
    lines = [d for d in declared if d.file == project and d.name.lower() == name.lower() and d.line is not None]
    if len(lines) != 1:
        raise Undecidable(
            f"{first} is set by {name}, which the inventory doesn't declare on one line of {project}",
            dependency=first,
        )
    declaration = lines[0]
    if declaration.current != current:
        raise Undecidable(
            f"{first} is set by {name}, which {project} declares at {current} "
            f"and the inventory at {declaration.current}",
            dependency=first,
        )
    for target in setting:
        if target.package.lower() in implicit and target.version is not None:
            pass
    versions = sorted({_version(t) for t in setting})
    if len(versions) > 1:
        raise Undecidable(
            f"{first} is set by {name} with other targets, which are raised to different versions "
            f"({', '.join(versions)})",
            dependency=first,
        )
    new = versions[0]
    old_key, new_key = semver.key(current), semver.key(new)
    if old_key is None or new_key is None:
        raise Undecidable(f"{first} would raise {name} from {current} to {new}, which can't be ordered", dependency=first)
    if new_key <= old_key:
        raise Undecidable(f"{first} would move {name} from {current} to {new}, which isn't a raise", dependency=first)
    return SdkRaise(
        declaration.dependency,
        project,
        declaration.line or 0,
        current,
        new,
        tuple(t.dependency for t in setting),
    )


def _version(target: _Target) -> str:
    if not isinstance(target.version, str) or not target.version:
        raise Undecidable(f"{target.dependency} has no version to move to", dependency=target.dependency)
    return target.version


class _Lock:
    """A packages.lock.json, read by framework. Raises ValueError when its shape is wrong."""

    def __init__(self, data: Any) -> None:
        self.frameworks = _frameworks(data)

    def has(self, name: str) -> bool:
        return any(name.lower() in packages for packages in self.frameworks)

    def name(self, name: str) -> str:
        """The package's name as the lock writes it."""
        return next(p[name.lower()].name for p in self.frameworks if name.lower() in p)

    def implicit(self, governed: set[str]) -> set[str]:
        """The packages locked as Direct in every framework that no declaration governs."""
        names = set.intersection(*({n for n, e in p.items() if e.type == "Direct"} for p in self.frameworks))
        return names - governed

    def sdk_set(self, governed: set[str], version: str | None) -> set[str]:
        """The packages an SDK at `version` sets: the implicit ones, then each locked at that
        version in every framework that only packages it sets depend on. Without a version,
        any version counts, so that a package an SDK might set isn't taken for one to pin."""
        dependents: dict[str, set[str]] = {}
        for packages in self.frameworks:
            for entry in packages.values():
                for needed in entry.dependencies:
                    dependents.setdefault(needed, set()).add(entry.name.lower())
        found = self.implicit(governed)
        while True:
            more = {
                name
                for name in self.names() - found - governed
                if dependents.get(name)
                and dependents[name] <= found
                and (version is None or self.versions(name) == {version})
            }
            if not more:
                return found
            found |= more

    def names(self) -> set[str]:
        return {name for packages in self.frameworks for name in packages}

    def versions(self, name: str) -> set[str | None]:
        return {p[name].resolved for p in self.frameworks if name in p}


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
            entries[name.lower()] = _Entry(name, entry["type"], resolved, {k.lower(): v for k, v in needs.items()})
        read.append(entries)
    return read


def required_minimum(lock: Any, package: str) -> tuple[str, str] | None:
    """The highest minimum version the lock file's packages record for `package`, and the
    package that records it: on a tie, one the lock locks as Direct, then the first by name.
    None when nothing records one, or when one can't be read or ordered: unknown, not a guess."""
    try:
        frameworks = _frameworks(lock)
    except ValueError:
        return None
    found = []
    for packages in frameworks:
        for entry in packages.values():
            recorded = entry.dependencies.get(package.lower())
            if recorded is None:
                continue
            ranged = RANGE.fullmatch(recorded.strip())
            minimum = ranged[1] if ranged else recorded.strip()
            key = semver.key(minimum)
            if key is None:
                return None
            found.append((key, entry.type != "Direct", entry.name, minimum))
    if not found:
        return None
    highest = max(key for key, *_ in found)
    _, _, by, minimum = min(f for f in found if f[0] == highest)
    return minimum, by
