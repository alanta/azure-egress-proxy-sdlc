"""Go pseudo-versions, recognised by Go's own syntax (integrated-release, design decision 2).

A pseudo-version names a commit rather than a tag, in one of three forms, each with optional
build metadata such as `+incompatible`:

    vX.0.0-yyyymmddhhmmss-abcdef123456            no tag before the commit
    vX.Y.Z-pre.0.yyyymmddhhmmss-abcdef123456      after the pre-release vX.Y.Z-pre
    vX.Y.(Z+1)-0.yyyymmddhhmmss-abcdef123456      after the release vX.Y.Z

This is `module.IsPseudoVersion` from golang.org/x/mod: at least two hyphens, a valid semantic
version as golang.org/x/mod/semver reads one, and its pseudo-version pattern. Only a Go
module's version can be one; a version that only looks like one in another ecosystem isn't.
"""

import re
from typing import Any

# The datasource of a Go module, which the inventory records as its ecosystem.
GO_MODULE = "go"

_NUMBER = r"(?:0|[1-9][0-9]*)"
_PRERELEASE_ID = r"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
_BUILD_ID = r"[0-9A-Za-z-]+"
# golang.org/x/mod/semver's IsValid, for a full vMAJOR.MINOR.PATCH: the pattern below needs
# all three numbers, so the shorthand v1 and v1.2 that IsValid also takes never matters.
_SEMVER = re.compile(
    rf"v{_NUMBER}\.{_NUMBER}\.{_NUMBER}"
    rf"(?:-{_PRERELEASE_ID}(?:\.{_PRERELEASE_ID})*)?"
    rf"(?:\+{_BUILD_ID}(?:\.{_BUILD_ID})*)?",
    re.ASCII,
)
# golang.org/x/mod/module's pseudoVersionRE, with \d as the ASCII digits RE2 means by it.
_PSEUDO = re.compile(
    r"v[0-9]+\.(?:0\.0-|[0-9]+\.[0-9]+-(?:[^+]*\.)?0\.)[0-9]{14}-[A-Za-z0-9]+"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?",
    re.ASCII,
)


def is_pseudo_version(version: str) -> bool:
    """Whether the version is a Go pseudo-version, by Go's own syntax."""
    return (
        version.count("-") >= 2
        and _SEMVER.fullmatch(version) is not None
        and _PSEUDO.fullmatch(version) is not None
    )


def of_go_module(entry: dict[str, Any], version: str) -> bool:
    """Whether the version, for the inventory entry, is a Go module's pseudo-version."""
    return entry["ecosystem"] == GO_MODULE and is_pseudo_version(version)
