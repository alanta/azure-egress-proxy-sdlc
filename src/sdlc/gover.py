"""Go's own version ordering, as the go command orders `go` and `toolchain` directives.

A Go version is a major and minor number, then either a patch number or a pre-release
(`alpha`, `beta` or `rc` with its number): 1.26 < 1.26rc1 < 1.26.0 < 1.26.1. The language
version 1.26 comes before every release of it. A toolchain is `go` followed by a version, such
as `go1.26.0`. Numbers have no leading zeros. Anything else isn't a version the check orders.

The order is stricter than Go's own. Go treats `1`, `1.0` and `1.0.0` as equal, and below
1.21, where a language version and its first release were one, `1.20` and `1.20.0` too; here
1 < 1.0 < 1.0.0 and 1.20 < 1.20.0. That is conservative: a move between versions Go holds
equal is a raise one way and a lowering the other, but a lowering in Go's order is never a
raise here.
"""

import re

# ASCII digits only, matched whole: `\d` takes other scripts' digits, and `$` a trailing newline.
# Each number has at most nine digits, so a version an agent or upstream wrote can't be too long
# for Python to read as a number.
NUMBER = r"(0|[1-9][0-9]{0,8})"
GO_VERSION = re.compile(rf"{NUMBER}(?:\.{NUMBER}(?:\.{NUMBER}|(alpha|beta|rc){NUMBER})?)?")
# A pre-release comes after the version without a patch and before its first patch release.
KINDS = {"": 0, "alpha": 1, "beta": 2, "rc": 3}

Key = tuple[int, int, int, int, int]


def key(version: str) -> Key | None:
    """The version's place in Go's order, or None when it isn't a Go version."""
    found = GO_VERSION.fullmatch(version) if isinstance(version, str) else None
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
