"""The module a declaration belongs to: its scope (integrated-release, design decision 1).

A scope is worked out from the scan record alone, from where each inventory entry is
declared:
- a Go module requirement or directive, declared in a `go.mod`: the directory of that file;
- a NuGet package declared in an MSBuild file, a lock file or a .NET tool file: the directory
  of the nearest `Directory.Packages.props` at or above its file, among the files the inventory
  names, or else its own file's directory;
- anything else, such as an image, an action or a package a custom manager finds in a
  Dockerfile: no scope.

Security and lifecycle units whose targets share a scope are one unit, named after the scope,
and a scope's directory bounds where an agent may change the unit's source.
"""

import posixpath
from collections.abc import Iterable
from typing import Any

GO = "go"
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


def central_files(inventory: Iterable[dict[str, Any]]) -> set[str]:
    """The directories that hold a Directory.Packages.props the inventory names."""
    return {
        directory(entry["location"]["file"])
        for entry in inventory
        if posixpath.basename(entry["location"]["file"]).casefold() == CENTRAL_PACKAGES
    }


def scope_of(entry: dict[str, Any], centrals: set[str]) -> Scope | None:
    """The entry's scope, given the directories that hold a central package file."""
    file = entry["location"]["file"]
    name = posixpath.basename(file)
    if name == GO_MOD:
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


def scopes(inventory: list[dict[str, Any]]) -> dict[str, Scope | None]:
    """Every inventory entry's scope, by its id."""
    centrals = central_files(inventory)
    return {entry["id"]: scope_of(entry, centrals) for entry in inventory}


def as_record(scope: Scope) -> dict[str, str]:
    return {"ecosystem": scope[0], "directory": scope[1]}


def name(scope: Scope) -> str:
    """The name of a unit named after the scope, before it is made safe for a branch."""
    ecosystem, where = scope
    return f"{ecosystem}-{ROOT_NAME if where == ROOT else where}"
