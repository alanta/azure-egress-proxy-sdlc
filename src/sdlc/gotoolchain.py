"""The Go toolchain a module's commands run with (design decision 6; the maintainer's decision 2).

The code sets `GOTOOLCHAIN` itself for each Go module it verifies, and for the agent's sandbox:
- `local`, when the image's Go is at or above the release the module asks for;
- else that exact release, such as `go1.27.5`, which the go command fetches as the
  `golang.org/toolchain` module through proxy.golang.org, verified against sum.golang.org.

The release a module asks for is the higher of its `toolchain` directive and its `go` directive,
as Go itself takes them, a version without a patch or pre-release read as its first release:
`go 1.27` asks for go1.27.0. Without a `go` directive, Go takes 1.16, which the image
has.

A release above the image's is set only when the directive that asks for it holds a value the
check accepted, for the change or for the commit it was built on: the base's own directives and
the raises the check accepted. Anything else isn't fetched; the result names the release.
`auto`, which would let any go.mod pick the download, is never set.
"""

from collections.abc import Collection
from dataclasses import dataclass

from sdlc import gover
from sdlc.sandbox import GO_VERSION

LOCAL = "local"
# A go.mod's `toolchain default` means no toolchain line.
DEFAULT = "default"


@dataclass(frozen=True)
class Toolchain:
    """What a module's Go commands run with: `setting`, the `GOTOOLCHAIN` value, or None when
    it isn't one the code may set, with `refused` saying why and naming the release."""

    setting: str | None
    refused: str | None = None


def toolchain(
    go: str | None,
    toolchain_line: str | None,
    accepted: Collection[tuple[str, str]],
    local: str = GO_VERSION,
) -> Toolchain:
    """The `GOTOOLCHAIN` for a module whose go.mod has these `go` and `toolchain` values, None
    for a missing line. `accepted` holds the (directive, value) pairs the check accepted for
    the change or its base, such as ("go", "1.27.5") and ("toolchain", "go1.27.5")."""
    asks: list[tuple[str, str, str]] = []  # (release, directive, value)
    for directive, value in (("go", go), ("toolchain", toolchain_line)):
        if value is None or (directive == "toolchain" and value == DEFAULT):
            continue
        version = value if directive == "go" else value.removeprefix("go")
        # gover reads at most nine digits a number, so a release here is at most ~40 characters.
        found = gover.directive_key(directive, value)
        if found is None or found[1] < 0:
            return Toolchain(None, f"the {directive} directive {_shown(value)} isn't a Go version")
        # A version without a patch or pre-release asks for its first release.
        release = version if found[2] >= 0 or found[3] > 0 else f"{version}.0"
        asks.append((release, directive, value))
    if not asks:
        return Toolchain(LOCAL)
    highest = max(gover.key(release) or () for release, _, _ in asks)
    release = next(release for release, _, _ in asks if gover.key(release) == highest)
    if highest <= (gover.key(local) or ()):
        return Toolchain(LOCAL)
    # Any directive that asks for the release may be the accepted one.
    accepted = set(accepted)
    if not any((d, v) in accepted for r, d, v in asks if gover.key(r) == highest):
        return Toolchain(
            None,
            f"go{release} isn't a release the check accepted for this change or its base",
        )
    return Toolchain(f"go{release}")


def _shown(value: str) -> str:
    """A directive's value, bounded and quoted: it is the change's text."""
    return repr(value[:40])
