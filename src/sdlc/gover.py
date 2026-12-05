"""Go's own version ordering, as the go command orders `go` and `toolchain` directives.

A Go version is a major and minor number, then either a patch number or a pre-release
(`alpha`, `beta` or `rc` with its number): 1.26 < 1.26rc1 < 1.26.0 < 1.26.1. The language
version 1.26 comes before every release of it. A toolchain is `go` followed by a version, such
as `go1.26.0`. Numbers have no leading zeros. Anything else isn't a version the check orders.
"""

import re

GO_VERSION = re.compile(
    r"^(0|[1-9]\d*)"
    r"(?:\.(0|[1-9]\d*)"
    r"(?:\.(0|[1-9]\d*)|(alpha|beta|rc)(0|[1-9]\d*))?)?$"
)
# A pre-release comes after the version without a patch and before its first patch release.
KINDS = {"": 0, "alpha": 1, "beta": 2, "rc": 3}

Key = tuple[int, int, int, int, int]


def key(version: str) -> Key | None:
    """The version's place in Go's order, or None when it isn't a Go version."""
    found = GO_VERSION.match(version) if isinstance(version, str) else None
    if not found:
        return None
    major, minor, patch, kind, pre = found.groups()
    return (
        int(major),
        -1 if minor is None else int(minor),
        -1 if patch is None else int(patch),
        KINDS[kind or ""],
        0 if pre is None else int(pre),
    )


def toolchain_key(name: str) -> Key | None:
    """A toolchain's place in Go's order (`go1.26.0`), or None when it isn't `go` and a
    version. A toolchain with a custom suffix isn't ordered."""
    if not isinstance(name, str) or not name.startswith("go"):
        return None
    return key(name[2:])


def directive_key(directive: str, value: str) -> Key | None:
    """The place in Go's order of a go.mod's `go` or `toolchain` directive's value."""
    return toolchain_key(value) if directive == "toolchain" else key(value)
