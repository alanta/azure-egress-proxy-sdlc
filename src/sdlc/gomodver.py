"""Go module versions, ordered as golang.org/x/mod/semver orders them.

A module version is `vMAJOR.MINOR.PATCH`, with an optional pre-release (`-rc.1`, or the
`-0.yyyymmddhhmmss-abcdef123456` of a pseudo-version) and optional build metadata (`+meta`),
which the order ignores. A pre-release comes before its release; its dot-separated identifiers
compare numerically when both are numbers, a number comes before a word, and words compare
in ASCII order. The shorthands `v1` and `v1.2`, which semver also takes, aren't versions here:
a go.mod never writes them.
"""

import re

_NUMBER = r"(0|[1-9][0-9]*)"
_IDENTIFIER = r"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
_VERSION = re.compile(
    rf"v{_NUMBER}\.{_NUMBER}\.{_NUMBER}"
    rf"(?:-({_IDENTIFIER}(?:\.{_IDENTIFIER})*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?",
    re.ASCII,
)
# A tagged release: no pre-release, which a pseudo-version always has, and no build metadata.
_RELEASE = re.compile(rf"v{_NUMBER}\.{_NUMBER}\.{_NUMBER}", re.ASCII)
# Longer than any version a module needs; Python won't read a number of thousands of digits.
LONGEST = 128


def _parts(version: object) -> tuple[tuple[int, int, int], list[str] | None] | None:
    if not isinstance(version, str) or len(version) > LONGEST:
        return None
    found = _VERSION.fullmatch(version)
    if found is None:
        return None
    major, minor, patch, pre = found.groups()
    return (int(major), int(minor), int(patch)), pre.split(".") if pre else None


def compare(a: str, b: str) -> int | None:
    """-1, 0 or 1 as `a` comes before, with or after `b`; None when either isn't a version."""
    left, right = _parts(a), _parts(b)
    if left is None or right is None:
        return None
    if left[0] != right[0]:
        return -1 if left[0] < right[0] else 1
    return _pre(left[1], right[1])


def _pre(a: list[str] | None, b: list[str] | None) -> int:
    if a is None or b is None:
        return 0 if a is b else (-1 if b is None else 1)
    for x, y in zip(a, b, strict=False):
        if x == y:
            continue
        if x.isdigit() and y.isdigit():
            return -1 if int(x) < int(y) else 1
        if x.isdigit() != y.isdigit():
            return -1 if x.isdigit() else 1
        return -1 if x < y else 1
    return 0 if len(a) == len(b) else (-1 if len(a) < len(b) else 1)


def is_release(version: object) -> bool:
    """Whether the version is a tagged release: `vMAJOR.MINOR.PATCH` and nothing else."""
    return (
        isinstance(version, str)
        and len(version) <= LONGEST
        and _RELEASE.fullmatch(version) is not None
    )


def major(version: str) -> int | None:
    """The version's major number, or None when it isn't a version."""
    parts = _parts(version)
    return None if parts is None else parts[0][0]
