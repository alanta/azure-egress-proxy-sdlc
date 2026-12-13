"""The module a declaration belongs to: its scope (integrated-release, design decision 1).

A scope is worked out from the scan record alone, from where each inventory entry is
declared:
- a Go module requirement or directive, declared in a `go.mod`: the directory of that file;
- a NuGet package declared in an MSBuild file, a lock file or a .NET tool file: the directory
  of the nearest `Directory.Packages.props` at or above its file, among the files the scan read
  (those the inventory names, and those it records as a gap because it couldn't read them), or
  else its own file's directory;
- anything else, such as an image, an action or a package a custom manager finds in a
  Dockerfile: no scope. So has a file outside the repository, which a scan doesn't record.

Security and lifecycle units whose targets share a scope are one unit, named after the scope,
and a scope's directory bounds where an agent may change the unit's source.
"""

import posixpath
from collections.abc import Iterable
from typing import Any

GO = "go"
# The manager of a go.mod's own entries, its requirements and its go directive, which starts
# their ids; not, say, a custom manager that finds a version in a go.mod comment.
GO_MOD_MANAGER = "gomod"
NUGET = "nuget"
# The repository root as a scope's directory, and in a unit's name.
ROOT = "."
ROOT_NAME = "root"

GO_MOD = "go.mod"
CENTRAL_PACKAGES = "directory.packages.props"
# The files NuGet reads packages from, compared without regard to case as NuGet does.
NUGET_FILES = ("packages.lock.json", "global.json", "dotnet-tools.json")
NUGET_SUFFIXES = (".csproj", ".fsproj", ".vbproj", ".proj", ".props", ".targets")

Scope = tuple[str, str]  # (ecosystem, directory)


def directory(file: str) -> str:
    """The directory of a repository path, `.` for the root."""
    return posixpath.dirname(file) or ROOT


def _repository_path(file: str) -> str | None:
    """The path normalised, or None when it isn't inside the repository."""
    path = posixpath.normpath(file)
    if path.startswith("/") or path == ".." or path.startswith("../"):
        return None
    return path


def central_files(
    inventory: Iterable[dict[str, Any]], gaps: Iterable[dict[str, Any]] = ()
) -> set[str]:
    """The directories that hold a Directory.Packages.props the scan read: one the inventory
    names, or one it couldn't read and records as a gap, which is central all the same."""
    files = [entry["location"]["file"] for entry in inventory]
    files += [gap["subject"] for gap in gaps]
    return {
        directory(path)
        for file in files
        if (path := _repository_path(file)) is not None
        and posixpath.basename(path).casefold() == CENTRAL_PACKAGES
    }


def scope_of(entry: dict[str, Any], centrals: set[str]) -> Scope | None:
    """The entry's scope, given the directories that hold a central package file."""
    file = _repository_path(entry["location"]["file"])
    if file is None:
        return None
    name = posixpath.basename(file)
    if name == GO_MOD and entry["id"].split(":", 1)[0] == GO_MOD_MANAGER:
        return GO, directory(file)
    folded = name.casefold()
    if entry["ecosystem"] == NUGET and (folded in NUGET_FILES or folded.endswith(NUGET_SUFFIXES)):
        start = directory(file)
        here = start
        while True:
            if here in centrals:
                return NUGET, here
            if here == ROOT:
                return NUGET, start
            here = directory(here)
    return None


def scopes(
    inventory: list[dict[str, Any]], gaps: Iterable[dict[str, Any]] = ()
) -> dict[str, Scope | None]:
    """Every inventory entry's scope, by its id, given the record's gaps."""
    centrals = central_files(inventory, gaps)
    return {entry["id"]: scope_of(entry, centrals) for entry in inventory}


def as_record(scope: Scope) -> dict[str, str]:
    return {"ecosystem": scope[0], "directory": scope[1]}


def name(scope: Scope) -> str:
    """The name of a unit named after the scope, before it is made safe for a branch."""
    ecosystem, where = scope
    return f"{ecosystem}-{ROOT_NAME if where == ROOT else where}"
