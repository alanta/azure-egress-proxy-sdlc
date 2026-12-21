"""The order of a version as SemVer gives it, for NuGet's and Go's versions.

Numbers come first, with NuGet's fourth (a missing one counts as 0), then a release above its
pre-releases, whose identifiers compare one by one: a numeric one by its value, below any other,
which compares as text. Build metadata doesn't count. PEP 440's order isn't used: it reads
NuGet's `-preview` as a release candidate.
"""

import re
from typing import Any

# A version as NuGet and Go write them: numbers, a pre-release and build metadata.
SEMVER = re.compile(r"^v?(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


def key(value: Any) -> tuple | None:
    """The version's place in the order, or None when it isn't a version."""
    found = SEMVER.match(value) if isinstance(value, str) else None
    if not found:
        return None
    numbers = tuple(int(n) for n in found[1].split("."))
    numbers += (0,) * (4 - len(numbers))
    if found[2] is None:
        return (numbers, 1, ())
    identifiers = tuple((0, int(i), "") if i.isdigit() else (1, 0, i) for i in found[2].split("."))
    return (numbers, 0, identifiers)


def above_in_major(old: Any, new: Any) -> bool:
    """Whether `new` is a version above `old`, in the same major."""
    old_key, new_key = key(old), key(new)
    return (
        old_key is not None
        and new_key is not None
        and new_key > old_key
        and new_key[0][0] == old_key[0][0]
    )
