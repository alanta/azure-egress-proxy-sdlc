"""The applier's .NET commands and how it reaches a unit's locked NuGet targets
(transitive-nuget, design decision 4), for `apply`.

`plan` decides how the unit's `locked:` targets are reached (`nuget_transitive.plan`), from the
commit the unit is built on, read with git as the check reads it (`nuget_check.read_tree`), and
the scan's NuGet declarations.

`restore` runs `dotnet restore --force-evaluate` in the pinned DOTNET_IMAGE for every solution
in the nearest directory at or above a changed MSBuild file, the project of an MSBuild SDK raise
or a lock file whose drift restore reaches, with `DOTNET_CLI_UI_LANGUAGE=en`, so that NuGet's
messages read the same from run to run. A failure fails the unit with restore's message.

Only when restore fails after an SDK raise does it look further: in the `obj/project.assets.json`
of each project whose SDK the unit raises, every error must be NU1109, "Detected package
downgrade: P from X to centrally defined Y", for a package P that the central file governing the
project declares on one line at Y. P is raised to X, the version the graph needs, which must be
a version above Y in its major: each is a derived target of the SDK raise, which `apply` edits
on its line (`Move`), and restore runs once more. What requires it is then the highest minimum a
package of an SDK raise's lock file records for P (`required_minimum`), as the check works it
out, and that must be X. Anything else fails the unit with restore's message: another error, no
error, a message that doesn't read so, a version that isn't a raise in its major, a package
asked at two versions, or a second failure. An error in another project fails the second
restore.

Assets files, lock files and restore's output are untrusted data: they are read narrowly and
never through a symlink, and only versions that are a raise are written.
"""

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any, cast

from sdlc import nuget_check, nuget_transitive, semver
from sdlc.check import Unavailable, read_inside
from sdlc.native import CONTAINER_TMP, DOTNET_IMAGE, NativeError, container
from sdlc.nuget_check import Forced
from sdlc.nuget_transitive import LOCKED, NUGET, Declared, Plan, SdkRaise, Undecidable

ENV = {
    "DOTNET_CLI_HOME": CONTAINER_TMP,
    "NUGET_PACKAGES": f"{CONTAINER_TMP}/nuget",
    "DOTNET_NOLOGO": "1",
    "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
    # NuGet's messages, which the applier reads, in one language whatever the host's.
    "DOTNET_CLI_UI_LANGUAGE": "en",
}
# Where restore writes a project's assets file, with its logs, below the project's directory.
ASSETS = "obj/project.assets.json"
# NU1109's message, as NuGet writes it in English: the package, the version its graph needs and
# the central version. A version may end the sentence.
DOWNGRADE = re.compile(
    r"Detected package downgrade: (\S{1,256}) from (\S{1,128}) to centrally defined "
    r"(\S{1,128}?)\.?(?=\s|$)"
)
# How a NuGet log code looks, to be named in a reason.
CODE = re.compile(r"[A-Z]{2,8}[0-9]{1,6}")

# Edits derived targets on their recorded lines; a stop is named after the cause of the second
# argument, the derived target they follow.
Move = Callable[[list[dict[str, Any]], dict[str, Any]], None]


class Failed(Exception):
    """The unit's NuGet part failed: why, and the unit's target, file and line a stop names."""

    def __init__(
        self, detail: str, dependency: str, file: str | None = None, line: int | None = None
    ) -> None:
        super().__init__(detail)
        self.dependency = dependency
        self.where: dict[str, Any] = {"file": file} if file else {}
        if line is not None:
            self.where["line"] = line


@dataclass(frozen=True)
class Place:
    """A file whose change restore must reach, with its line if it has one, and the unit's
    target a stop there names."""

    file: str
    dependency: str
    line: int | None = None


def plan(
    checkout: Path, base: str, targets: list[dict[str, Any]], inventory: list[dict[str, Any]]
) -> Plan:
    """How the unit's locked targets are reached, from the commit `base` the checkout is at and
    the scan's inventory of it. Raises Undecidable, also when a file the plan needs can't be
    read."""
    ids = [t["dependency"] for t in targets]
    locked = sorted(d for d in ids if d.startswith(LOCKED))
    locks = {d.removeprefix(LOCKED).rpartition(":")[0] for d in locked}
    try:
        read = nuget_check.read_tree(checkout, base, locks)
    except nuget_check.Unreadable as error:
        raise Undecidable(str(error), dependency=locked[0]) from error
    return nuget_transitive.plan(targets, _declared(inventory), *read)


def restore(
    checkout: Path,
    edited: list[Place],
    planned: Plan,
    inventory: list[dict[str, Any]],
    move: Move,
) -> list[dict[str, Any]]:
    """Restore every solution the changed MSBuild files, the SDK raises and the drift targets
    belong to; when that fails after an SDK raise, raise the central versions restore says it
    forces and restore once more. The forced raises, as derived targets. Raises Failed."""
    places = [
        *edited,
        *(Place(r.file, r.sets[0], r.line) for r in planned.sdk_raises),
        *(Place(_lock(d.dependency), d.dependency) for d in planned.drift),
    ]
    solutions: dict[str, Place] = {}
    for place in places:
        for solution in _solutions(checkout, place):
            solutions.setdefault(solution, place)
    failed = _restore(checkout, solutions)
    if failed is None:
        return []
    if not planned.sdk_raises:
        raise failed.stop()
    try:
        downgrades = _downgrades(checkout, planned.sdk_raises, inventory)
    except _NotForced as why:
        raise failed.stop(f", and {why}") from None
    for sdk_raise in planned.sdk_raises:
        following = [d.target for d in downgrades if d.by == sdk_raise]
        if following:
            move(following, sdk_raise.target)
    again = _restore(checkout, solutions)
    if again is not None:
        raised = ", ".join(f"{d.declaration.name} to {d.version}" for d in downgrades)
        raise again.stop(f" again after raising {raised}")
    return [_required(checkout, d, planned.sdk_raises).target for d in downgrades]


def _declared(inventory: list[dict[str, Any]]) -> list[Declared]:
    """The scan's NuGet declarations, as the plan takes them."""
    found = []
    for entry in inventory:
        location = entry.get("location") or {}
        file, line = location.get("file"), location.get("line")
        name, current = entry.get("name"), entry.get("current")
        if str(entry.get("id")).startswith(NUGET) and isinstance(file, str) and name:
            valid = line if isinstance(line, int) and line >= 1 else None
            found.append(Declared(entry["id"], file, name, current or "", valid))
    return found


def _lock(dependency: str) -> str:
    """The lock file of a `locked:` id."""
    return dependency.removeprefix(LOCKED).rpartition(":")[0]


def _solutions(checkout: Path, place: Place) -> list[str]:
    """The solutions in the nearest directory at or above the place's file that has any.
    MSBuild applies Directory.Packages.props to every project below it, so the solution
    beside or above it is the one whose projects it versions."""
    directory = PurePosixPath(place.file).parent
    while True:
        here = checkout / directory
        found = sorted(
            p
            for p in [*here.glob("*.slnx"), *here.glob("*.sln")]
            if p.is_file() and not p.is_symlink()
        )
        if found:
            return [str(PurePosixPath(directory) / p.name) for p in found]
        if directory == PurePosixPath("."):
            raise Failed(
                f"no solution at or above {place.file} to restore",
                place.dependency,
                place.file,
                place.line,
            )
        directory = directory.parent


@dataclass(frozen=True)
class _Failure:
    """A restore that failed: of which solution, for which place, and restore's message."""

    solution: str
    place: Place
    error: str

    def stop(self, said: str = "") -> Failed:
        detail = f"dotnet restore {self.solution} failed{said}: {self.error}"
        return Failed(detail, self.place.dependency, self.place.file, self.place.line)


def _restore(checkout: Path, solutions: dict[str, Place]) -> _Failure | None:
    """Restore each solution, until one fails."""
    for solution, place in sorted(solutions.items()):
        command = ("dotnet", "restore", f"/src/{solution}", "--force-evaluate")
        try:
            container(DOTNET_IMAGE, "/src", checkout, ENV, *command)
        except NativeError as error:
            return _Failure(solution, place, str(error))
        except OSError as error:
            # The container runtime itself couldn't start, such as one that isn't installed.
            raise Failed(
                f"dotnet restore {solution} couldn't start: {error.strerror or error}",
                place.dependency,
                place.file,
                place.line,
            ) from None
    return None


class _NotForced(Exception):
    """Why restore's failure isn't one the applier resolves by raising central versions."""


@dataclass(frozen=True)
class _Downgrade:
    """A central version restore's NU1109 says the graph needs higher: its declaration, the
    version it needs, and the SDK raise in whose project restore said so."""

    declaration: Declared
    version: str
    by: SdkRaise

    @property
    def target(self) -> dict[str, Any]:
        d = self.declaration
        return {"dependency": d.dependency, "current": d.current, "version": self.version}


def _downgrades(
    checkout: Path, sdk_raises: Iterable[SdkRaise], inventory: list[dict[str, Any]]
) -> list[_Downgrade]:
    """The central raises the errors in the SDK raises' projects ask for, by declaration."""
    declared = _declared(inventory)
    found: dict[str, _Downgrade] = {}
    read = []
    for sdk_raise in sdk_raises:
        assets = str(PurePosixPath(sdk_raise.file).parent / ASSETS)
        read.append(assets)
        for log in _errors(checkout, assets):
            downgrade = _downgrade(log, assets, sdk_raise, declared)
            seen = found.setdefault(downgrade.declaration.dependency, downgrade)
            if seen.version != downgrade.version:
                raise _NotForced(
                    f"restore asks {seen.declaration.name} at {seen.version} and "
                    f"{downgrade.version}"
                )
    if not found:
        raise _NotForced(f"{', '.join(read)} records no error")
    return [found[d] for d in sorted(found)]


def _errors(checkout: Path, assets: str) -> list[dict[str, Any]]:
    """The logs of an assets file at the level Error."""
    try:
        data = json.loads(read_inside(checkout, assets))
    except Unavailable:
        raise _NotForced(f"{assets} can't be read") from None
    except ValueError:
        raise _NotForced(f"{assets} isn't JSON") from None
    logs = data.get("logs", []) if isinstance(data, dict) else None
    if not isinstance(logs, list) or not all(isinstance(log, dict) for log in logs):
        raise _NotForced(f"{assets} has no list of logs")
    return [log for log in logs if log.get("level") == "Error"]


def _downgrade(
    log: dict[str, Any], assets: str, sdk_raise: SdkRaise, declared: list[Declared]
) -> _Downgrade:
    """The central raise an error of the assets file asks for, or why it isn't one."""
    code, package, message = log.get("code"), log.get("libraryId"), log.get("message")
    if code != "NU1109":
        shown = code if isinstance(code, str) and CODE.fullmatch(code) else "an unknown code"
        raise _NotForced(f"{assets} records an error other than NU1109: {shown}")
    said = DOWNGRADE.match(message) if isinstance(message, str) else None
    if not isinstance(package, str) or said is None or said[1].casefold() != package.casefold():
        raise _NotForced(f"an NU1109 in {assets} doesn't read as its package's downgrade")
    central, needed, defined = sdk_raise.central, said[2], said[3]
    found = [
        d
        for d in declared
        if d.file == central and d.name.casefold() == package.casefold() and d.line is not None
    ]
    if central is None or len(found) != 1:
        where = central or f"no central file of {sdk_raise.file}"
        raise _NotForced(f"an NU1109 in {assets} names {said[1]}, which {where} doesn't declare")
    (declaration,) = found
    name, current = declaration.name, declaration.current
    if defined != current:
        raise _NotForced(f"restore says {name} is centrally defined at {defined}, not {current}")
    if not semver.above_in_major(current, needed):
        raise _NotForced(f"restore needs {name} at {needed}, which isn't a raise from {current}")
    return _Downgrade(declaration, needed, sdk_raise)


def _required(checkout: Path, downgrade: _Downgrade, sdk_raises: Iterable[SdkRaise]) -> Forced:
    """The forced raise with what requires it, after the restore that took it: the highest
    minimum a package of the lock file of an SDK raise its central file governs records for
    the package, as the check works it out, which must be the version it was raised to."""
    declaration, version = downgrade.declaration, downgrade.version
    governing = sorted(
        (r for r in sdk_raises if r.central == declaration.file), key=lambda r: r.lock
    )
    raised = f"{declaration.name} in {declaration.file} was raised to {version}, as restore asked"
    stop = partial(
        Failed, dependency=downgrade.by.sets[0], file=declaration.file, line=declaration.line
    )
    minima = []
    for sdk_raise in governing:
        try:
            lock = json.loads(read_inside(checkout, sdk_raise.lock))
            found = nuget_transitive.required_minimum(lock, declaration.name)
        except (Unavailable, ValueError):
            raise stop(f"{raised}, and {sdk_raise.lock} can't be read after restore") from None
        if found is not None:
            # required_minimum orders every minimum it gives.
            minima.append((cast(tuple, semver.key(found[0])), sdk_raise.lock, *found))
    best = max(minima, key=lambda m: m[0]) if minima else None
    if best is None or best[2] != version:
        recorded = f"{best[2]}, in {best[1]}" if best else "none"
        raise stop(f"{raised}, but the highest minimum its SDK raises' locks record is {recorded}")
    _, lock_file, minimum, package = best
    required_by = {"file": lock_file, "package": package, "version": minimum}
    return Forced(
        declaration.dependency,
        declaration.file,
        declaration.name,
        declaration.current,
        version,
        required_by,
    )
