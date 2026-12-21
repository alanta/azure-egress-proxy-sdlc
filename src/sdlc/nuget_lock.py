"""A NuGet packages.lock.json as the check reads it, from its text, without restoring anything:
how each framework locks each package. The check's inventory (`check.lock_entries`) and its
tracing of who moved a locked package (`nuget_check`) both read a lock file through `packages`,
so that what is traced is what is compared.

A lock file is untrusted data: one that isn't shaped as NuGet writes it raises ValueError rather
than reading as empty.
"""

import json
from typing import Any, NamedTuple

# The lock-file types of packages NuGet resolves for a project, rather than ones it asks for.
TRANSITIVE_TYPES = ("Transitive", "CentralTransitive")
# What a lock file records about a package besides its type and version.
LOCK_DETAILS = ("requested", "contentHash", "dependencies")


class Pin(NamedTuple):
    """How a lock file locks a package for one framework."""

    framework: str
    type: str
    resolved: str
    details: str  # LOCK_DETAILS as canonical JSON


def packages(file: str, text: str) -> dict[str, tuple[str, list[Pin]]]:
    """Each package the lock file locks, but the subject's own projects, by its name casefolded
    (NuGet ids aren't case-sensitive): its name as first written, and how each framework locks
    it. Raises ValueError, naming the file."""
    try:
        lock = json.loads(text)
    except ValueError as error:
        raise ValueError(f"{file} can't be read: {error}") from error
    frameworks = lock.get("dependencies") if isinstance(lock, dict) else None
    if not isinstance(frameworks, dict):
        raise ValueError(f"{file} has no dependencies by framework")
    found: dict[str, tuple[str, list[Pin]]] = {}
    for framework, locked in frameworks.items():
        if not isinstance(locked, dict):
            raise ValueError(f"{file}: {framework} isn't a list of packages")
        for name, package in locked.items():
            pin = _pin(file, framework, name, package)
            if pin is None:
                continue  # one of the subject's own projects, which has no version
            pins = found.setdefault(name.casefold(), (name, []))[1]
            if any(p.framework == framework for p in pins):
                raise ValueError(f"{file}: {name} is locked twice for {framework}")
            pins.append(pin)
    return found


def _pin(file: str, framework: str, name: str, package: Any) -> Pin | None:
    """How the framework locks the package; None for a project of the subject."""
    if not isinstance(package, dict):
        raise ValueError(f"{file}: {name} for {framework} isn't a package")
    kind, resolved = package.get("type"), package.get("resolved")
    if kind == "Project":
        return None
    if not isinstance(kind, str) or not isinstance(resolved, str) or not resolved:
        raise ValueError(f"{file}: {name} for {framework} has no type or version")
    details = json.dumps({k: package.get(k) for k in LOCK_DETAILS}, sort_keys=True)
    return Pin(framework, kind, resolved, details)
