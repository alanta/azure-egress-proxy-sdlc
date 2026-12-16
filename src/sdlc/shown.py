"""What the record may show of a path (design decision 15, "A name the agent chose isn't
named").

A path the commit a change was built on has is shown as it is when it is plainly a path. A path
the change added may be a name the agent chose: the agent's text. It is described by the base's
directory it is in, as far as that is plainly named, never by its own name. The copy-back's
refusals and the check's failures both show paths this way.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

# A name that may be shown in the record as it is; any other is described, not shown.
SHOWN_LENGTH = 200
SHOWN_NAME = re.compile(rf"[A-Za-z0-9._/-]{{1,{SHOWN_LENGTH}}}")
SHOWN_PART = re.compile(r"[A-Za-z0-9._-]+")


@dataclass(frozen=True)
class Known:
    """The paths of the commit a change was built on, and their directories: what a record
    may name as it is. A name the agent chose, of a file it added, is the agent's text."""

    files: frozenset[str]
    directories: frozenset[str]

    @classmethod
    def of(cls, paths: Iterable[str]) -> "Known":
        files = frozenset(paths)
        directories = {
            "/".join(parts[:i])
            for path in files
            for parts in [path.split("/")]
            for i in range(1, len(parts))
        }
        return cls(files, frozenset(directories))


def name(path: str, known: Known | None, adder: str = "the agent") -> str:
    """A path as the record may show it. One the base has, as it is when it is plainly a path,
    else described, with as many of its leading directories as are plainly names. One the
    `adder` added, or any when the base isn't `known`, described by the base's directory it is
    in, as far as that is plainly named: the name may be the agent's text."""
    if known is not None and path in known.files:
        if SHOWN_NAME.fullmatch(path):
            return path
        shown = _plain_directories(path, lambda _: True)
        if not shown:
            return "a file whose name isn't shown"
        return f"a file under {shown}/ whose name isn't shown"
    if known is None:
        return "a file whose name isn't shown"
    shown = _plain_directories(path, lambda d: d in known.directories)
    return f"a file {adder} added under {shown}/" if shown else f"a file {adder} added"


def _plain_directories(path: str, allowed: Callable[[str], bool]) -> str:
    """The longest run of the path's leading directories that are plainly names and allowed."""
    shown: list[str] = []
    for part in path.split("/")[:-1]:
        joined = "/".join([*shown, part])
        if not SHOWN_PART.fullmatch(part) or len(joined) > SHOWN_LENGTH or not allowed(joined):
            break
        shown.append(part)
    return "/".join(shown)
