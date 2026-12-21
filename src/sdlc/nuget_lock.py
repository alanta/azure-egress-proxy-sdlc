"""A NuGet packages.lock.json, read as NuGet writes it, without restoring anything: how each
framework locks each package. It is read here alone, so that what one part of the system reads
of a lock file is what another reads:

- `frameworks` parses a lock file's JSON. `nuget_transitive` decides from it how a locked
  target is reached, and the minimum a lock file requires of a package, with rules of its own
  on top, such as refusing a section for a runtime.
- `packages` reads a lock file's text by package, but the subject's own projects. The check's
  inventory (`check.lock_entries`) and its tracing of who moved a locked package
  (`nuget_check`) both read lock files through it, so that what is traced is what is compared.

Pure: no I/O. A lock file is untrusted data: one that isn't shaped as NuGet writes it raises
ValueError rather than reading as empty. NuGet's package names compare without case.
"""

import json
from dataclasses import dataclass
from typing import Any, NamedTuple

# The lock-file types of packages NuGet resolves for a project, rather than ones it asks for.
TRANSITIVE_TYPES = ("Transitive", "CentralTransitive")
# What a lock file records about a package besides its type and version.
LOCK_DETAILS = ("requested", "contentHash", "dependencies")
# The type of a project of the subject, which has no version.
PROJECT = "Project"


class Pin(NamedTuple):
    """How a lock file locks a package for one framework."""

    framework: str
    type: str
    resolved: str
    details: str  # LOCK_DETAILS as canonical JSON


@dataclass(frozen=True)
class Locked:
    """A package as one framework of a lock file locks it: its name as written, its type, the
    version it resolves (None for a project of the subject), what it records besides
    (LOCK_DETAILS as canonical JSON), and the version or range it records for each package it
    depends on, by that package's name casefolded."""

    name: str
    type: str
    resolved: str | None
    details: str
    dependencies: dict[str, str]


def frameworks(data: Any) -> dict[str, dict[str, Locked]]:
    """Each framework of a lock file's parsed JSON, with its packages by name casefolded.
    Raises ValueError."""
    found = data.get("dependencies") if isinstance(data, dict) else None
    if not isinstance(found, dict):
        raise ValueError("it has no dependencies by framework")
    read = {}
    for framework, packages in found.items():
        if not isinstance(packages, dict):
            raise ValueError(f"{framework} isn't a set of packages")
        locked: dict[str, Locked] = {}
        for name, package in packages.items():
            if name.casefold() in locked:
                raise ValueError(f"{framework} locks {name} twice")
            locked[name.casefold()] = _locked(framework, name, package)
        read[framework] = locked
    return read


def _locked(framework: str, name: str, package: Any) -> Locked:
    """How the framework locks the package. Raises ValueError."""
    if not isinstance(package, dict):
        raise ValueError(f"{name} in {framework} isn't a package")
    kind, resolved = package.get("type"), package.get("resolved")
    if not isinstance(kind, str) or (
        kind != PROJECT and (not isinstance(resolved, str) or not resolved)
    ):
        raise ValueError(f"{name} in {framework} has no type or version")
    needs = package.get("dependencies", {})
    if not isinstance(needs, dict) or not all(isinstance(v, str) for v in needs.values()):
        raise ValueError(f"{name} in {framework} has dependencies that aren't versions")
    details = json.dumps({k: package.get(k) for k in LOCK_DETAILS}, sort_keys=True)
    version = resolved if kind != PROJECT else None
    return Locked(name, kind, version, details, {k.casefold(): v for k, v in needs.items()})


def packages(file: str, text: str) -> dict[str, tuple[str, list[Pin]]]:
    """Each package the lock file's text locks, but the subject's own projects, by its name
    casefolded: its name as first written, and how each framework locks it. Raises ValueError,
    naming the file."""
    try:
        read = frameworks(json.loads(text))
    except ValueError as error:
        raise ValueError(f"{file} can't be read: {error}") from error
    found: dict[str, tuple[str, list[Pin]]] = {}
    for framework, locked in read.items():
        for key, package in locked.items():
            if package.resolved is not None:
                pin = Pin(framework, package.type, package.resolved, package.details)
                found.setdefault(key, (package.name, []))[1].append(pin)
    return found
