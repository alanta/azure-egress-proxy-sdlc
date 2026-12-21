"""The check every change must pass, whoever made it (design decision 4).

The change is treated as adversarial: the applier makes it now, the agent later. The check runs
the scan's inventory stage on the change and on the commit it was built on, each in a clean
snapshot of its commit: Renovate in extract mode, which reads every declaration and asks no
registry, and a read of every NuGet lock file, go.mod and go.sum. It passes only when:

- every target of the unit is at its version, in the declaration the scan recorded;
- every other declaration is exactly as it was, and so is every lock-file package NuGet resolves
  as Direct, hashes included. One that disappears is a change too, and so is a second
  declaration of the same name in a file; one that appears fails as added (below). A lock
  file's entry for a NuGet target or derived target may follow it to its version, and so may
  one an MSBuild SDK references implicitly follow the SDK's raise in its project's lock file,
  but not change how it is locked;
- every directive of every go.mod other than its requirements (`module`, `replace`, `exclude`,
  `retract`, `godebug`, `tool`, ...) is as it was, since they change what a build resolves.
  The `go` directive may only be raised, and `toolchain` only added or raised, in Go's own
  version order (`gover`), and only by Go's tooling: every commit of the change that moves one
  must be the applier's step, the change's first, whose only edits are its targets' recorded
  lines, so the move is what `go mod tidy` made the updated module graph need. `toolchain` may
  also go, as Go's tooling drops it, when it raises `go` in the same file to at least the
  toolchain's version. Lowering either, any other removal of `toolchain`, or a move by any
  other step fails, and a version Go's order doesn't know is unknown. A base without a `go`
  directive that gains one fails too. Each raise or removal is listed, and marks the change
  "needs review": CI, the Dockerfiles' Go images and developers' machines all need the newer
  Go;
- no lock file locks a package older than the version declared for it, where the base didn't;
- every derived target is at its derived version. When an accepted raise moves a module's `go`
  directive to another Go line, the other declarations of the Go toolchain on the old line must
  follow it (`derive`). The check works them out itself, from its own base inventory and the
  raises it accepts, and never takes the applier's list; each counts as one of the unit's own
  declarations, so it isn't "another dependency" when it moves, and its line is a target line
  for the diff policy. A raise that failed, such as the agent's, derives nothing. Likewise, a
  unit's locked NuGet targets may need their project's MSBuild SDK raised, and that raise may
  force a central version up, as restore's NU1109 makes the applier raise it: the check works
  out both (`nuget_check`), and accepts a forced raise only from the applier's step, as it
  accepts a go directive raise. Any other moved central version fails with the reason it isn't
  forced. Both mark the change "needs review".

A declaration the change adds, which the commit it was built on doesn't have, fails as added,
so that an escalation can hold it. The change is compared with the commit it was built on, not
with the scanned commit, so that only its own commits count: the units below it on the
integration branch are theirs. The integration's own repair has no targets, and passes only
when no declared dependency changed, `// indirect` requirements included, and no go.mod
directive moved.

While the derived targets can't be decided, because who raised the go directive is unknown or
the raise is one `derive` can't follow, a move of a Go toolchain declaration is unknown, not
another dependency changed.

Transitive entries, which the ecosystems' own tools move when they refresh the lock files, may
change: packages a lock file resolves as Transitive or CentralTransitive, go.sum's modules, and
the requirements go.mod marks `// indirect`, and so may such an entry the change adds or drops.
A new one isn't an added declaration: the maintainer ruled it is listed for review, not held
(the design's maintainer decision 5), from the record's transitive changes without a `from`.
The check lists each one it accepts. An entry is only transitive when it is transitive on each
side of the change it is on, and a go.mod requirement only when the file doesn't also require
the module directly, so a direct dependency can't pass as one. Even a transitive entry may only
move up, and at a version it already had, its hashes and the rest of what the lock file records
must stay as they were. Whether a module go.sum gains is one the build needs would take the go
command; the check doesn't ask it.

Declarations are identified by the ids the scan gives them (`manager:file:name`, with `#n` for
the n-th of the same name in a file), so a target's id names the same declaration in both
inventories. A lock file's packages are identified as `locked:<lock file>:<name>`, like the
scan's locked entries, go.sum's modules as `gosum:<go.sum>:<module>`, and a go.mod's directives
as `gomod:<go.mod>:<directive>`.

Whatever can't be established is unknown, and an unknown check fails: an inventory stage that
couldn't run, a lock file that can't be read, a go.mod requirement Renovate doesn't report as it
is written, a changed go.mod Renovate doesn't read, a change to a go.work or a vendor directory,
which the check doesn't read, a problem Renovate reports only on the change, a target that isn't
a dependency and a version, or one the base inventory doesn't show at its current version.

Apart from the check, the changed paths come from git, and those that steer CI, deployment, the
build or dependency resolution mark the change "needs review", whatever the check says: see
`review_paths`. A Go directive raise marks it too.
"""

import json
import re
import subprocess
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from itertools import pairwise
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple

from packaging.version import InvalidVersion, Version

from sdlc import (
    branch,
    consistency,
    derive,
    gomodver,
    gover,
    integration_branch,
    nuget_check,
    pseudo,
    renovate,
    semver,
    shown,
)
from sdlc.coverage import tracked_files
from sdlc.prepare_record import is_guarded, is_review_path, move_reasons
from sdlc.subject import SubjectError, _git

PASSED = "passed"
FAILED = "failed"
TARGET_NOT_REACHED = "target_not_reached"
DERIVED_NOT_REACHED = "derived_target_not_reached"
OTHER_CHANGED = "other_dependency_changed"
DECLARATION_ADDED = "declaration_added"
LOCK_DRIFT = "lock_drift"
UNKNOWN = "unknown"

LOCK_FILE = "packages.lock.json"
GO_MOD = "go.mod"
GO_SUM = "go.sum"
# Files the go command reads that the check doesn't: a change to them is unknown.
UNREAD_GO_FILES = ("go.work", "go.work.sum")
VENDOR = "vendor"
# The lock-file types of packages NuGet resolves for a project, rather than ones it asks for.
TRANSITIVE_TYPES = ("Transitive", "CentralTransitive")
# What a lock file records about a package besides its type and version.
LOCK_DETAILS = ("requested", "contentHash", "dependencies")
# Renovate's gomod dependency types of go.mod's version directives, by the directive's name.
DIRECTIVES = {"golang": "go", "toolchain": "toolchain"}
# go.mod's version directives, which Go's tooling raises when an updated module needs a newer Go.
VERSION_DIRECTIVES = tuple(DIRECTIVES.values())

# What Renovate reports about a declaration that says where or how it is written rather than
# what it declares: its line moves when a line is added above it, and its text holds the
# version, which is compared on its own.
WHERE = (
    "managerData",
    "replaceString",
    "autoReplaceStringTemplate",
    "fileReplacePosition",
    "depIndex",
    "commitMessageTopic",
    "updates",
    "warnings",
)
# What may change about a target: its version, and what Renovate derives from the version.
VALUE = (
    "currentValue",
    "currentDigest",
    "currentVersion",
    "lockedVersion",
    "skipReason",
    "digestOneAndOnly",
    "versioning",
)


class Unavailable(Exception):
    """The inventory stage, or a source it reads, couldn't run: what the change did is unknown."""


DECLARED = "declared"
LOCKED = "locked"
SUMMED = "summed"


class Pin(NamedTuple):
    """How a lock file locks a package for one framework."""

    framework: str
    type: str
    resolved: str
    details: str  # LOCK_DETAILS as canonical JSON


@dataclass(frozen=True)
class Entry:
    """A declaration, a package of a lock file or a module of go.sum, with everything the check
    compares."""

    ecosystem: str
    name: str
    file: str
    origin: str  # DECLARED, LOCKED (a NuGet lock file) or SUMMED (go.sum)
    # A declaration's facts are Renovate's entry without WHERE; a locked package's are its Pin
    # in every framework of the lock file, as `packages`; a go.sum module's are its `hashes`,
    # by version, and by version with /go.mod for the hash of its go.mod.
    facts: dict[str, Any]
    transitive: bool = False  # the tools move it when they refresh the lock files
    directive: str | None = None  # `go` or `toolchain` for go.mod's version directives
    # The line a guarded file declares it on, when known. Not compared: lines above move it.
    line: int | None = field(default=None, compare=False)

    @property
    def locked(self) -> bool:
        return self.origin == LOCKED

    @property
    def pins(self) -> list[Pin]:
        return [Pin(*pin) for pin in self.facts["packages"]]

    @property
    def versions(self) -> set[str]:
        """The versions it is at: a declaration's value and digest, a locked package's
        resolved versions, a go.sum module's versions."""
        if self.locked:
            return {pin.resolved for pin in self.pins}
        if self.origin == SUMMED:
            return {key.removesuffix("/go.mod") for key in self.facts["hashes"]}
        return {v for v in (self.facts.get("currentValue"), self.facts.get("currentDigest")) if v}

    @property
    def shown(self) -> str:
        if self.origin != DECLARED:
            return ", ".join(sorted(self.versions))
        value, digest = self.facts.get("currentValue"), self.facts.get("currentDigest")
        if digest and not self.facts.get("digestOneAndOnly"):
            return f"{value}@{digest}" if value else str(digest)
        return value or "no version"


class Drift(NamedTuple):
    """A lock file locking a package older than the newest version declared for it."""

    file: str
    name: str
    framework: str
    locked: str
    declared: str


@dataclass(frozen=True)
class GoMod:
    """A go.mod as the check reads it itself."""

    # (module, version, indirect) for each requirement, sorted, duplicates kept.
    requirements: tuple[tuple[str, str, bool], ...]
    # (directive, its words) for every other line, sorted.
    directives: tuple[tuple[str, str], ...]


class Fix(NamedTuple):
    """An advisory's fix, as a unit's evidence gives it: its fixed version, else the last
    version it affects."""

    fixed: str | None
    last_affected: str | None = None


@dataclass(frozen=True)
class GoSelection:
    """What the check needs to accept a Go module target that Go's version selection raised
    past its planned version (#78): the fixes of the advisories each target was selected for,
    by its id, and a module's go.mod at a version, as Go's own tooling reads it, verified
    against the checksum database (`verify.go_mod_at`). The reader raises Unavailable when it
    can't."""

    fixes: dict[str, tuple[Fix, ...]]
    go_mod: Callable[[str, str], str]


@dataclass(frozen=True)
class Inventory:
    entries: dict[str, Entry]
    drift: frozenset[Drift]
    # Renovate's problems with the repository, as "file: message".
    problems: frozenset[str]
    # Every tracked go.mod, and those Renovate read.
    go_mods: dict[str, GoMod] = field(default_factory=dict)
    go_reported: frozenset[str] = frozenset()


def check(
    checkout: Path,
    base: str,
    targets: list[dict[str, Any]],
    policy: str | None,
    *,
    head: str = "HEAD",
    base_inventory: Inventory | None = None,
    integration: bool = False,
    go_selection: GoSelection | None = None,
) -> dict[str, Any]:
    """Check the change at `head` in the checkout against `base`, the commit it was built on,
    for a unit with these targets. Returns the prepare record's `check`.

    `policy` is the policy text the scan's inventory was made with (`Policy.baseline`), since
    it decides what Renovate reads. `base_inventory`, when given, is `inventory_at(checkout,
    base, policy)`, made once for every change built on that commit. `integration` checks the
    integration's repair, which has no targets: it passes only when no declared dependency
    changed, `// indirect` requirements included, and no go.mod directive moved. Raises
    SubjectError when git can't read the two commits, since then not even the changed paths are
    known, and ValueError for an integration repair given targets. `go_selection`, when given,
    lets a Go module target end above its planned version as `raised_targets` says.
    """
    if integration and targets:
        raise ValueError("the integration's repair has no targets, yet some were given")
    base_commit, head_commit = (_commit(checkout, ref) for ref in (base, head))
    paths = changed_paths(checkout, base_commit, head_commit)
    compared: list[str] = []
    raises: list[dict[str, Any]] = []
    derived: list[dict[str, Any]] = []
    raised: list[dict[str, Any]] = []
    try:
        if not targets and not integration:
            raise Unavailable("the unit has no targets to check")
        if not _ancestor(checkout, base_commit, head_commit):
            raise Unavailable(f"the change at {head_commit} isn't built on {base_commit}")
        before = (
            base_inventory
            if base_inventory is not None
            else inventory_at(checkout, base_commit, policy)
        )
        after = inventory_at(checkout, head_commit, policy)
        moving = directive_raises(before, after, targets)
        if integration:
            tooling = [_repair_raise(r) for r in moving]
        else:
            tooling = raised_by_tooling(checkout, base_commit, head_commit, moving)
        derived, undecided = derived_targets(before, after, targets, tooling)
        nuget = nuget_moves(checkout, base_commit, head_commit, before, after, targets)
        derived += nuget.derived
        compared, failures, moved, raises = compare(
            before, after, targets, derived, integration=integration, nuget=nuget
        )
        if go_selection is not None and not integration:
            failures, raised = raised_targets(before, after, targets, failures, go_selection)
        if undecided is not None:
            failures = _toolchain_unknown(failures, before, targets) + undecided
        failures += tooling
        target_lines = _target_lines(before, [*targets, *derived])
    except Unavailable as error:
        failures, moved = [{"kind": UNKNOWN, "detail": str(error)}], []
        raised = []
        target_lines = {}
    review = review_paths(checkout, base_commit, head_commit, paths, target_lines)
    failures += [_unknown(f"{p} changed, and the check doesn't read it") for p in unread(paths)]
    failures = _described(checkout, base_commit, paths, failures)
    checked = {
        "result": FAILED if failures else PASSED,
        "compared": compared,
        "failures": failures,
        "changed_paths": paths,
        "transitive_changes": moved,
        "needs_review": bool(
            review or raises or move_reasons({"derived_targets": derived, "raised_targets": raised})
        ),
        "review_paths": review,
        "directive_raises": raises,
        "derived_targets": derived,
    }
    return checked | ({"raised_targets": raised} if raised else {})


def _described(
    checkout: Path, base: str, paths: list[str], failures: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The failures, with each path the change added described in their details, dependency
    ids and files as the copy-back describes one (`shown.name`): by the base's directory it is
    in, never by its own name, which may be the agent's text, such as a lock file or a vendored
    `.go` file the agent added under a scope. A path the base has stays as the diff names it."""
    if not failures:
        return failures
    try:
        known: shown.Known | None = shown.Known.of(
            _git_z(checkout, "ls-tree", "-r", "-z", "--name-only", base)
        )
    except UnicodeDecodeError:
        known = None  # a base path that isn't UTF-8: no changed path is named
    added = sorted(
        (p for p in paths if known is None or p not in known.files), key=len, reverse=True
    )
    if not added:
        return failures
    # One pass, the longest path first, so that no description is read again as a path. A
    # path may be written inside a longer one, such as an absolute path in an OSError or
    # `./` in a tool's message: the leading directories go with it.
    pattern = re.compile(
        rf"(?<![A-Za-z0-9._-])(?:[^\s'\":]*/)?({'|'.join(map(re.escape, added))})"
        rf"(?![A-Za-z0-9._/-])"
    )

    def describe(text: str) -> str:
        return pattern.sub(lambda found: shown.name(found.group(1), known, "the change"), text)

    return [
        {
            key: describe(value) if key in ("detail", "dependency", "file") else value
            for key, value in failure.items()
        }
        for failure in failures
    ]


def _git_z(checkout: Path, *args: str) -> list[str]:
    return [p for p in _git(*args, cwd=checkout).split("\0") if p]


def directive_raises(
    base: Inventory, branch: Inventory, targets: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The raises of go.mod's version directives in the change, as `compare` lists them."""
    return _go_mods(base, branch, _moving(base, targets))[1]


def derived_targets(
    base: Inventory,
    branch: Inventory,
    targets: list[dict[str, Any]],
    tooling: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]] | None]:
    """The derived targets of the change, worked out from the base inventory and the go
    raises the check accepts, and None, or, when they can't be decided, the failures that say
    why.

    A raise is accepted when `raised_by_tooling` found nothing wrong with it (`tooling`, its
    failures): a raise by the agent derives nothing. When who raised what is unknown, so are
    the derived targets; `tooling` says why already, so that adds no failure."""
    if any(f["kind"] == UNKNOWN for f in tooling):
        return [], []
    refused = {f.get("dependency") for f in tooling}
    accepted = [
        r
        for r in directive_raises(base, branch, targets)
        if f"gomod:{r['file']}:{r['directive']}" not in refused
    ]
    try:
        derived = derive.derived_targets(
            accepted,
            toolchain_declarations(base),
            targets=[t.get("dependency") for t in targets if isinstance(t, dict)],
        )
    except derive.Undecidable as error:
        return [], [_unknown(f"the derived targets can't be decided: {error}")]
    return derived, None


def nuget_moves(
    checkout: Path, base: str, head: str, before: Inventory, after: Inventory, targets: list[dict]
) -> nuget_check.Moves:
    """What the change may move beyond the unit's NuGet targets (`nuget_check`): the MSBuild
    SDK raises, worked out from the base, and the central raises they force, each only when the
    applier's step made it (`moved_by_tooling`), as restore's NU1109 makes the applier raise
    it. Raises SubjectError when git can't read the commits."""
    moves = nuget_check.moves(checkout, base, head, before, after, targets)
    for forced in moves.forced:
        where = f"{forced.package} in {forced.file}"
        move = Move(forced.dependency, where, "restore", partial(forced.versions_at, checkout))
        for failure in moved_by_tooling(checkout, base, head, [move])[:1]:
            refusal = nuget_check.Refusal(failure["detail"], failure["kind"] == UNKNOWN)
            moves = moves.refusing(forced.dependency, refusal)
    return moves


def _toolchain_unknown(
    failures: list[dict[str, Any]], base: Inventory, targets: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The failures, with those of the Go toolchain's declarations as unknown: while the
    derived targets can't be decided, whether a move of one follows a raise isn't known."""
    own = {t.get("dependency") for t in targets if isinstance(t, dict)}
    toolchain = {d.dependency for d in toolchain_declarations(base)} - own
    return [
        _unknown(
            f"{f['detail']}; whether it follows the go directive isn't known",
            dependency=f["dependency"],
        )
        if f["kind"] == OTHER_CHANGED and f.get("dependency") in toolchain
        else f
        for f in failures
    ]


def _repair_raise(raised: dict[str, Any]) -> dict[str, Any]:
    """The failure of a go.mod directive the integration's repair moves: with no targets, no
    raise is Go's tooling following one."""
    directive, file = raised["directive"], raised["file"]
    return _other(
        f"gomod:{file}:{directive}",
        f"the integration's repair moves the {directive} directive in {file}",
    )


def toolchain_declarations(inventory: Inventory) -> list[derive.Declaration]:
    """The declarations of the consistency check's "Go toolchain" alias in an inventory of the
    check: those it compares, as the scan's record lists them in its consistency section, and
    those whose value it can't read, which derive finds undecidable. One whose value floats to
    the newest release is left out."""
    alias = next(a for a in consistency.ALIASES if a.name == derive.ALIAS)
    found = []
    for dep_id, entry in sorted(inventory.entries.items()):
        if entry.origin != DECLARED:
            continue
        manager = dep_id.split(":", 1)[0]
        value = consistency.declared_value(alias, manager, entry.facts)
        if value is not None:
            found.append(derive.Declaration(dep_id, entry.file, value))
    return found


def changed_paths(checkout: Path, base: str, head: str) -> list[str]:
    """Every path that differs between the commits, as git reports it. A moved file lists its
    old path and its new one."""
    out = _git(
        "diff", "--name-only", "--no-renames", "--no-ext-diff", "-z", base, head, "--", cwd=checkout
    )
    return sorted(path for path in out.split("\0") if path)


Replacements = dict[int, list[tuple[str, str]]]


def review_paths(
    checkout: Path,
    base: str,
    head: str,
    paths: list[str],
    target_lines: dict[str, Replacements],
) -> list[str]:
    """The paths that make a change need review: those that steer CI, deployment, the build or
    dependency resolution, and a guarded file (a Dockerfile, .dockerignore, an MSBuild file)
    changed in any way but the unit's target versions replaced on their recorded lines
    (`target_lines`: the base's line numbers by file, each with its targets' old and new
    version). An added, removed or moved file has no such lines, so it always counts."""
    return [
        path
        for path in paths
        if is_review_path(path)
        or (is_guarded(path) and _beyond(checkout, base, head, path, target_lines.get(path)))
    ]


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@")


def _beyond(checkout: Path, base: str, head: str, path: str, allowed: Replacements | None) -> bool:
    """Whether the file changed in any way but the targets' versions replaced on `allowed`
    lines (base line numbers): see `beyond_targets`."""
    try:
        out = _git(
            "--literal-pathspecs",
            "diff",
            *DIFF_OPTIONS,
            base,
            head,
            "--",
            path,
            cwd=checkout,
        )
    except UnicodeDecodeError:
        return True
    return beyond_targets(out, allowed)


# How a diff of one file is asked for when its lines are compared with the targets' lines.
DIFF_OPTIONS = ("-U0", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color")
# Lines of a diff's header that say the file changed in a way no hunk shows.
NOT_A_LINE_CHANGE = (
    "old mode ",
    "new mode ",
    "new file mode ",
    "deleted file mode ",
    "Binary files ",
    "GIT binary patch",
    "similarity index ",
    "rename ",
    "copy ",
)


def beyond_targets(
    diff: str,
    allowed: Replacements | None,
    comments: Iterable[tuple[str, str]] = (),
    blocks: set[int] | None = None,
) -> bool:
    """Whether a `git diff` of one file (with DIFF_OPTIONS) changes it in any way but the
    targets' versions replaced on `allowed` lines (base line numbers). Every changed line
    must equal its base line with, for each target on that line, its old version, found
    exactly once, replaced by the new; or, given `comments` (old and new versions), be a
    comment line before and after that `comment_replaced` allows, outside the `blocks` lines
    (base line numbers, `block_lines`). Lines are never added or removed. A change of mode, an
    added or removed file, a binary change, or anything else git shows no hunk for counts as
    beyond."""
    comments = list(comments)
    allowed = allowed or {}
    if not allowed and not comments:
        return True
    lines = diff.split("\n")
    seen = False
    at = 0
    while at < len(lines):
        if not seen and lines[at].startswith(NOT_A_LINE_CHANGE):
            return True
        hunk = HUNK.match(lines[at])
        at += 1
        if not hunk:
            continue
        seen = True
        start = int(hunk[1])
        old_count = 1 if hunk[2] is None else int(hunk[2])
        new_count = 1 if hunk[3] is None else int(hunk[3])
        removed, added = [], []
        while at < len(lines) and lines[at][:1] in ("-", "+", "\\"):
            if lines[at][:1] == "-":
                removed.append(lines[at][1:])
            elif lines[at][:1] == "+":
                added.append(lines[at][1:])
            at += 1
        if old_count == 0 or old_count != new_count or len(removed) != len(added):
            return True
        for offset, (was, now) in enumerate(zip(removed, added, strict=True)):
            line = start + offset
            if _replaced(was, allowed.get(line)) != now and not comment_replaced(
                was, now, comments, blocks is None or line in blocks
            ):
                return True
    return not seen


DIGITS = "0123456789"


def comment_replaced(
    was: str, now: str, versions: Iterable[tuple[str, str]], block: bool = False
) -> bool:
    """Whether a comment line (its first character after spaces and tabs `#`, before and
    after) changed only by versions replaced: `now` differs from `was` and is `was` with any of
    the whole occurrences of an old version replaced by its new one (decision 12). A whole
    occurrence isn't preceded or followed by a digit, or by a `.` and a digit, so `1.25` isn't
    in `11.25` or `1.250`. At each place the longest old version that occurs whole counts. An
    old version given with two different new ones, occurring in the line, allows nothing. A
    line `block` says is inside a multi-line scalar is content, not a comment: never."""
    if block or was == now:
        return False
    if not (was.lstrip(" \t").startswith("#") and now.lstrip(" \t").startswith("#")):
        return False
    news: dict[str, set[str]] = {}
    for old, new in versions:
        if isinstance(old, str) and isinstance(new, str) and old and new and old != new:
            news.setdefault(old, set()).add(new)
    olds = sorted(news, key=lambda old: (-len(old), old))
    # The line as literal pieces with a choice of old or new between each two.
    pieces: list[str] = []
    choices: list[tuple[str, str]] = []
    at = i = 0
    while i < len(was):
        old = next((o for o in olds if was.startswith(o, i) and _whole(was, i, len(o))), None)
        if old is None:
            i += 1
            continue
        if len(news[old]) > 1:
            return False
        [new] = news[old]
        pieces.append(was[at:i])
        choices.append((old, new))
        i = at = i + len(old)
    pieces.append(was[at:])
    # Every place in `now` the walk can have reached: at most one per character, so the walk
    # takes time in proportion to the line's length and its versions, never more.
    reached = {0}
    for piece, choice in zip(pieces, [*choices, None], strict=True):
        reached = {p + len(piece) for p in reached if now.startswith(piece, p)}
        if choice is not None:
            reached = {p + len(c) for p in reached for c in choice if now.startswith(c, p)}
    return len(now) in reached


def block_lines(text: str) -> set[int]:
    """The line numbers (from 1) of a YAML file's lines that may be inside a multi-line
    scalar: a block scalar's (`|` or `>`), or a quoted scalar's that runs on past its line.
    A `#` there is content, such as a shell's or a script's, not a YAML comment. Worked out
    from the text alone, failing closed: when in doubt, a line counts as inside."""
    inside: set[int] = set()
    lines = text.split("\n")
    block: int | None = None  # the indentation a block scalar's lines are deeper than
    quote: str | None = None  # the quote of a scalar still open
    for number, line in enumerate(lines, start=1):
        indent = len(line) - len(line.lstrip(" "))
        if quote is not None:
            inside.add(number)
            if _closes(line, quote):
                quote = None
            continue
        if block is not None:
            # A tab before its text is no indentation YAML knows: taken as inside.
            if not line.strip() or indent > block or line[indent : indent + 1] == "\t":
                inside.add(number)
                continue
            block = None
        content = line.strip()
        if content.startswith("#"):
            continue
        value = _value(content)
        if value is None:
            continue
        if BLOCK_INDICATOR.fullmatch(value):
            block = indent
        elif value[:1] in ("'", '"') and not _closes(value[1:], value[0]):
            quote = value[0]
    return inside


# A block scalar's header, with its indicators and an optional comment.
BLOCK_INDICATOR = re.compile(r"[|>][0-9+-]{0,2}(?:\s+#.*)?")


def _value(content: str) -> str | None:
    """The value a line gives, after `- ` items and a `key:`, or None when there is none."""
    while content.startswith("- ") or content == "-":
        content = content[2:].lstrip(" ")
    key = re.match(r"""(?:"[^"]*"|'[^']*'|[^\s'"#][^:#]*?)\s*:(?:\s+|$)""", content)
    value = content[key.end() :] if key else content
    return value or None


def _closes(text: str, quote: str) -> bool:
    """Whether a quoted scalar opened before `text` closes in it, judged as YAML quotes: `''`
    inside single quotes, a backslash before anything inside double quotes."""
    i = 0
    while i < len(text):
        if quote == '"' and text[i] == "\\":
            i += 2
            continue
        if text[i] == quote:
            if quote == "'" and text[i + 1 : i + 2] == "'":
                i += 2
                continue
            return True
        i += 1
    return False


def _whole(line: str, start: int, length: int) -> bool:
    """Whether the text at `start` is a whole version: no digit, nor a digit and a `.`, before
    it, and no digit, nor a `.` and a digit, after it."""
    end = start + length
    before = line[max(0, start - 2) : start]
    after = line[end : end + 2]
    return not (
        before[-1:] in tuple(DIGITS)
        or (before[-1:] == "." and before[:1] in tuple(DIGITS))
        or after[:1] in tuple(DIGITS)
        or (after[:1] == "." and after[1:2] in tuple(DIGITS))
    )


def _replaced(line: str, replacements: list[tuple[str, str]] | None) -> str | None:
    """The line with each old version replaced by its new one, or None when a version isn't on
    the line exactly once or two of them overlap."""
    if not replacements:
        return None
    spans = []
    for old, new in replacements:
        if not old or line.count(old) != 1:
            return None
        spans.append((line.index(old), line.index(old) + len(old), new))
    spans.sort()
    if any(a[1] > b[0] for a, b in pairwise(spans)):
        return None
    out, at = [], 0
    for begin, end, new in spans:
        out += [line[at:begin], new]
        at = end
    return "".join(out) + line[at:]


def _target_lines(base: Inventory, targets: list[dict[str, Any]]) -> dict[str, Replacements]:
    """The lines of the base the unit's targets are declared on, by file, with each target's
    old and new version."""
    found: dict[str, Replacements] = {}
    for target in targets:
        entry = base.entries.get(target.get("dependency"))
        old, new = target.get("current"), target.get("version")
        if entry is None or entry.line is None or not old or not new:
            continue
        found.setdefault(entry.file, {}).setdefault(entry.line, []).append((old, new))
    return found


def unread(paths: list[str]) -> list[str]:
    """The changed paths the go command reads and the check doesn't: a go.work, its go.work.sum,
    and anything in a vendor directory."""
    return [
        path
        for path in paths
        if PurePosixPath(path).name in UNREAD_GO_FILES or VENDOR in PurePosixPath(path).parts[:-1]
    ]


def inventory_at(checkout: Path, commit: str, policy: str | None) -> Inventory:
    """The inventory of a commit of the checkout, read from a clean snapshot of it, so nothing
    uncommitted or untracked in the checkout counts."""
    with _snapshot(checkout, commit) as path:
        return inventory(path, policy)


def inventory(checkout: Path, policy: str | None) -> Inventory:
    """The scan's inventory stage without lookups: Renovate's extract, and the lock files."""
    try:
        report = renovate.run(checkout, policy=policy, mode="extract")
        entries = declarations(report, checkout)
    except (renovate.RenovateError, OSError, ValueError, subprocess.SubprocessError) as error:
        raise Unavailable(f"Renovate's extract couldn't run: {error}") from error
    files = _tracked(checkout)
    go_mods = {f: parse_go_mod(checkout, f) for f in files if PurePosixPath(f).name == GO_MOD}
    reported = check_go_requirements(entries, go_mods)
    entries |= lock_entries(checkout, files)
    entries |= sum_entries(checkout, files)
    return Inventory(entries, drift(entries), renovate_problems(report), go_mods, reported)


def declarations(report: dict[str, Any], checkout: Path | None = None) -> dict[str, Entry]:
    """Every declaration in Renovate's report, by the id the scan gives it. Renovate's gomod
    manager reports a requirement go.mod marks `// indirect` with the type `indirect`; it is
    transitive unless the same go.mod also requires the module directly."""
    found = list(renovate._dependencies(report))
    direct = {
        (file, renovate._name(dep))
        for manager, file, dep, _ in found
        if manager == "gomod" and dep.get("depType") == "require"
    }
    entries = {}
    lines = renovate._LineFinder(checkout)
    for manager, file, dep, dep_id in found:
        line = _declaration_line(lines, manager, file, dep) if is_guarded(file) else None
        facts = {k: v for k, v in dep.items() if k not in WHERE}
        name = renovate._name(dep)
        gomod = manager == "gomod"
        entries[dep_id] = Entry(
            dep.get("datasource") or manager,
            name,
            file,
            DECLARED,
            facts,
            transitive=gomod and dep.get("depType") == "indirect" and (file, name) not in direct,
            directive=DIRECTIVES.get(dep.get("depType", "")) if gomod else None,
            line=line,
        )
    return entries


def _declaration_line(
    lines: "renovate._LineFinder", manager: str, file: str, dep: dict[str, Any]
) -> int | None:
    """The line a declaration in a guarded file is on, as the scan records it."""
    pattern = renovate.declaration_line(manager, dep)
    return lines.find(file, dep.get("replaceString")) or (
        lines.find_pattern(file, pattern)
        if pattern
        else lines.find_unique(file, renovate._name(dep))
    )


def check_go_requirements(entries: dict[str, Entry], go_mods: dict[str, GoMod]) -> frozenset[str]:
    """Make sure Renovate reported every requirement of each go.mod it read, as often as it is
    written, at its version and as direct or indirect as go.mod marks it, since that decides
    whether it may change. Renovate leaves out a line it can't parse, such as `// indirect; a
    comment`, without a word; then which requirements changed is unknown. Returns the go.mod
    files Renovate read."""
    reported: dict[str, Counter[tuple[str, str, bool]]] = {}
    for dep_id, entry in entries.items():
        if not dep_id.startswith("gomod:"):
            continue
        requirements = reported.setdefault(entry.file, Counter())
        if entry.facts.get("depType") in ("require", "indirect"):
            indirect = entry.facts.get("depType") == "indirect"
            requirements[(entry.name, str(entry.facts.get("currentValue")), indirect)] += 1
    for file, requirements in sorted(reported.items()):
        if file not in go_mods:
            raise Unavailable(f"Renovate reports {file}, which isn't a tracked go.mod")
        written = Counter(go_mods[file].requirements)
        if written != requirements:
            name, version, indirect = sorted((written - requirements) + (requirements - written))[0]
            how = "indirect" if indirect else "direct"
            raise Unavailable(
                f"{file}: go.mod and Renovate don't agree on the {how} requirement {name} {version}"
            )
    return frozenset(reported)


def _split_comment(line: str) -> tuple[str, str]:
    """A go.mod line's code and its `//` comment: a `//` in a quoted string isn't one."""
    quote = None
    at = 0
    while at < len(line):
        char = line[at]
        if quote:
            if char == "\\" and quote == '"':
                at += 1
            elif char == quote:
                quote = None
        elif char in '"`':
            quote = char
        elif line.startswith("//", at):
            return line[:at], line[at + 2 :]
        at += 1
    return line, ""


def parse_go_mod(checkout: Path, file: str) -> GoMod:
    """A go.mod's requirements and its other directives, read from the file.

    A requirement is marked indirect by `// indirect` (or `// indirect; ...`, as the go command
    reads it). Every other line, in a block or not, is a directive with its words, comments
    left out."""
    return parse_go_mod_text(_read(checkout, file), file)


def parse_go_mod_text(text: str, file: str) -> GoMod:
    """parse_go_mod on a go.mod's text."""
    requirements = []
    directives = []
    block = None
    for line in text.splitlines():
        code, comment = _split_comment(line)
        words = [w.strip('"`') for w in code.split()]
        if not words:
            continue
        if block is not None:
            if words == [")"]:
                block = None
                continue
            keyword, rest = block, words
        elif words[-1] == "(" or words[0].endswith("("):
            block = words[0].removesuffix("(")
            continue
        else:
            keyword, rest = words[0], words[1:]
        if keyword != "require":
            directives.append((keyword, " ".join(rest)))
            continue
        if len(rest) != 2:
            raise Unavailable(f"{file}: a requirement isn't a module and a version: {line!r}")
        marker = comment.strip()
        indirect = marker == "indirect" or marker.startswith("indirect;")
        requirements.append((rest[0], rest[1], indirect))
    return GoMod(tuple(sorted(requirements)), tuple(sorted(directives)))


def renovate_problems(report: dict[str, Any]) -> frozenset[str]:
    problems = set()
    for repository in (report.get("repositories") or {}).values():
        for problem in repository.get("problems") or []:
            if not isinstance(problem, dict):
                continue
            message = problem.get("message") or problem.get("msg") or "a problem"
            problems.add(f"{problem.get('file') or 'the repository'}: {message}")
    return frozenset(problems)


def _tracked(checkout: Path) -> list[str]:
    try:
        return tracked_files(checkout)
    except (OSError, subprocess.SubprocessError) as error:
        raise Unavailable(f"the lock files can't be listed: {error}") from error


def lock_entries(checkout: Path, files: list[str]) -> dict[str, Entry]:
    """Every package of every NuGet lock file among the tracked files, as
    `locked:<lock file>:<name>`.

    Read as JSON, without restoring anything. A lock file that can't be read, or isn't shaped
    as NuGet writes it, makes the inventory unavailable rather than empty.
    """
    found = {}
    for file in (f for f in files if PurePosixPath(f).name == LOCK_FILE):
        packages: dict[str, tuple[str, list[Pin]]] = {}
        for framework, name, package in _lock_packages(checkout, file):
            kind = package.get("type")
            if kind == "Project":
                continue  # one of the subject's own projects, which has no version
            resolved = package.get("resolved")
            if not isinstance(kind, str) or not isinstance(resolved, str) or not resolved:
                raise Unavailable(f"{file}: {name} for {framework} has no type or version")
            details = json.dumps({k: package.get(k) for k in LOCK_DETAILS}, sort_keys=True)
            # NuGet ids aren't case-sensitive.
            pins = packages.setdefault(name.casefold(), (name, []))[1]
            if any(pin.framework == framework for pin in pins):
                raise Unavailable(f"{file}: {name} is locked twice for {framework}")
            pins.append(Pin(framework, kind, resolved, details))
        for name, pins in packages.values():
            found[f"locked:{file}:{name}"] = Entry(
                "nuget",
                name,
                file,
                LOCKED,
                {"packages": sorted(pins)},
                transitive=all(pin.type in TRANSITIVE_TYPES for pin in pins),
            )
    return found


def sum_entries(checkout: Path, files: list[str]) -> dict[str, Entry]:
    """Every module of every go.sum among the tracked files, as `gosum:<go.sum>:<module>`, with
    its hashes by version. go.sum only records what the go command resolved, so every entry is
    transitive."""
    found = {}
    for file in (f for f in files if PurePosixPath(f).name == GO_SUM):
        modules: dict[str, dict[str, str]] = {}
        for number, line in enumerate(_read(checkout, file).splitlines(), 1):
            words = line.split()
            if not words:
                continue
            if len(words) != 3:
                raise Unavailable(f"{file}: line {number} isn't a module, a version and a hash")
            module, version, digest = words
            hashes = modules.setdefault(module, {})
            if hashes.setdefault(version, digest) != digest:
                raise Unavailable(f"{file}: line {number} gives {module} {version} another hash")
        for module, hashes in modules.items():
            found[f"gosum:{file}:{module}"] = Entry(
                "go", module, file, SUMMED, {"hashes": hashes}, transitive=True
            )
    return found


def _read(checkout: Path, file: str) -> str:
    """A file of the checkout as text; never through a symlink, which could lead outside it."""
    path = checkout
    for part in PurePosixPath(file).parts:
        path = path / part
        if path.is_symlink():
            raise Unavailable(f"{file} passes through a symlink, so it isn't read")
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, ValueError) as error:
        raise Unavailable(f"{file} can't be read: {error}") from error


def _lock_packages(checkout: Path, file: str) -> Iterator[tuple[str, str, dict[str, Any]]]:
    try:
        lock = json.loads(_read(checkout, file))
    except ValueError as error:
        raise Unavailable(f"{file} can't be read: {error}") from error
    frameworks = lock.get("dependencies") if isinstance(lock, dict) else None
    if not isinstance(frameworks, dict):
        raise Unavailable(f"{file} has no dependencies by framework")
    for framework, packages in frameworks.items():
        if not isinstance(packages, dict):
            raise Unavailable(f"{file}: {framework} isn't a list of packages")
        for name, package in packages.items():
            if not isinstance(package, dict):
                raise Unavailable(f"{file}: {name} for {framework} isn't a package")
            yield framework, name, package


def drift(entries: dict[str, Entry]) -> frozenset[Drift]:
    """Locked packages older than the newest version declared for them, as the scan finds lock
    drift (native.lock_drift), read from the lock files instead of from `dotnet list`."""
    declared: dict[str, Version] = {}
    for entry in entries.values():
        if entry.origin != DECLARED or entry.ecosystem != "nuget":
            continue
        try:
            version = Version(str(entry.facts.get("currentValue")))
        except InvalidVersion:
            continue
        key = entry.name.casefold()
        declared[key] = max(version, declared.get(key, version))

    found = set()
    for entry in entries.values():
        target = declared.get(entry.name.casefold())
        if not entry.locked or target is None:
            continue
        for pin in entry.pins:
            try:
                if Version(pin.resolved) < target:
                    found.add(
                        Drift(entry.file, entry.name, pin.framework, pin.resolved, str(target))
                    )
            except InvalidVersion:
                continue
    return frozenset(found)


def _moving(base: Inventory, targets: list[dict[str, Any]]) -> set[tuple[str, str]]:
    """The go.mod directives a target moves: its file and name."""
    moving = set()
    for target in targets:
        entry = base.entries.get(target.get("dependency")) if isinstance(target, dict) else None
        if entry is not None and entry.directive:
            moving.add((entry.file, entry.directive))
    return moving


def compare(
    base: Inventory,
    branch: Inventory,
    targets: list[dict[str, Any]],
    derived: list[dict[str, Any]] = (),
    *,
    integration: bool = False,
    nuget: nuget_check.Moves | None = None,
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """The ids compared, every failure of the change against its base, the transitive changes
    it accepted, and the raises of go.mod's version directives, which only Go's tooling may
    make (raised_by_tooling). Each `derived` target must be at its derived version, and a lock
    file's entries follow a NuGet one as they follow a target. `nuget` lets the packages an
    MSBuild SDK references implicitly follow its raise, and says why a moved central version
    isn't a raise the SDK forces. For the integration's repair, which has no targets, a go.mod
    requirement `// indirect` is a declared dependency like any other: none may change."""
    nuget = nuget or nuget_check.Moves()
    failures: list[dict[str, Any]] = []
    moved: list[dict[str, Any]] = []
    for problem in sorted(branch.problems - base.problems):
        failures.append(_unknown(f"Renovate reports a problem on the change only: {problem}"))
    if nuget.undecided is not None:
        failures.append(_unknown(f"the MSBuild SDK raise can't be decided: {nuget.undecided}"))

    by_target: dict[str, dict[str, Any]] = {}
    for target in targets:
        if not isinstance(target, dict) or not all(
            isinstance(target.get(k), str) and target[k] for k in ("dependency", "version")
        ):
            failures.append(_unknown(f"a target isn't a dependency and a version: {target!r}"))
            continue
        by_target[target["dependency"]] = target
    # A go.mod directive a target moves: its file and name.
    moving: set[tuple[str, str]] = set()
    for dep_id, target in by_target.items():
        before = base.entries.get(dep_id)
        if before is None:
            failures.append(
                _unknown(
                    f"the target {dep_id} isn't in the base's inventory, so the scan's ids "
                    "don't name what the check reads"
                )
            )
            continue
        if target.get("current") not in before.versions:
            failures.append(
                _unknown(
                    f"the base's inventory has the target {dep_id} at {before.shown}, "
                    f"not at {target.get('current')}"
                )
            )
        if before.directive:
            moving.add((before.file, before.directive))

    directive_failures, raises = _go_mods(base, branch, moving)
    failures += directive_failures
    by_derived = {d["dependency"]: d for d in derived if d["dependency"] not in by_target}
    follows = _lock_follows(base, [*by_target.values(), *by_derived.values()])

    compared = sorted(set(base.entries) | set(branch.entries))
    for dep_id in compared:
        before, after = base.entries.get(dep_id), branch.entries.get(dep_id)
        sides = [e for e in (before, after) if e is not None]
        if dep_id in by_target:
            if before is not None:
                failures += _target(dep_id, by_target[dep_id]["version"], before, after)
        elif dep_id in by_derived and before is not None:
            failures += [
                f | {"kind": DERIVED_NOT_REACHED}
                for f in _target(dep_id, by_derived[dep_id]["version"], before, after)
            ]
        elif before is not None and after is not None and before.facts == after.facts:
            continue
        elif any(e.directive for e in sides):
            continue  # go.mod's directives are compared as go.mod writes them (_go_mods)
        elif (
            before is not None
            and after is not None
            and after.locked
            and (
                versions := follows.get(after.name.casefold(), {})
                | nuget.following(after.file, after.name)
            )
        ):
            failures += [
                f | {"kind": DERIVED_NOT_REACHED} if f.get("dependency") in by_derived else f
                for f in _follow(dep_id, versions, before, after)
            ]
        elif before is None and after is not None and after.origin == DECLARED and "#" in dep_id:
            # The file already declares the package: a change, not a new dependency.
            failures.append(
                _other(dep_id, f"{after.file} declares {after.name} once more, at {after.shown}")
            )
        elif all(e.transitive for e in sides) and not (
            integration and any(e.origin == DECLARED for e in sides)
        ):
            problem = _transitive_problem(before, after)
            if problem:
                failures.append(_other(dep_id, problem))
            else:
                moved.append(_moved(dep_id, before, after))
        elif before is None and after is not None and after.origin == DECLARED:
            failures.append(_added(dep_id, f"{after.file} declares {after.name}, at {after.shown}"))
        elif before is None and after is not None:
            failures.append(
                _other(dep_id, f"{after.name} appears in {after.file}, at {after.shown}")
            )
        elif after is None and before is not None:
            failures.append(
                _other(
                    dep_id, f"{before.name} is gone from {before.file}; it was at {before.shown}"
                )
            )
        elif before is not None and after is not None and dep_id in nuget.refused:
            detail, unknown = nuget.refused[dep_id]
            failures.append(
                _unknown(detail, dependency=dep_id) if unknown else _other(dep_id, detail)
            )
        elif before is not None and after is not None:
            failures.append(_other(dep_id, _changed(before, after)))

    for found in sorted(branch.drift - base.drift):
        failures.append(
            {
                "kind": LOCK_DRIFT,
                "dependency": f"locked:{found.file}:{found.name}",
                "file": found.file,
                "detail": f"{found.file} locks {found.name} at {found.locked} for "
                f"{found.framework}, older than the {found.declared} declared for it",
            }
        )
    return compared, failures, moved, raises


def _lock_follows(base: Inventory, targets: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """What lock files' entries may follow: by a NuGet declaration's name, the version each
    target or derived target moves it to, and its id."""
    follows: dict[str, dict[str, str]] = {}
    for target in targets:
        entry = base.entries.get(target["dependency"])
        if entry is not None and entry.origin == DECLARED and entry.ecosystem == "nuget":
            follows.setdefault(entry.name.casefold(), {})[target["version"]] = target["dependency"]
    return follows


def raised_targets(
    base: Inventory,
    branch: Inventory,
    targets: list[dict[str, Any]],
    failures: list[dict[str, Any]],
    selection: GoSelection,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The failures, with a Go module target that ended above its planned version accepted
    when Go's version selection put it there (#78), and the targets accepted so.

    Such a target is accepted only when its go.mod requirement changed its version alone, to a
    tagged release (not a pseudo-version) in the planned version's major, at or above the
    fixed version (or above the last affected version) of every advisory the target was
    selected for, and exactly the version that the go.mod of another Go module target in the
    same go.mod requires at that target's version, a target the change did reach. An agent
    picking a version itself can't meet that. Neither module may be replaced in the subject's
    go.mod, since Go then selects from another go.mod than the one read here. A go.mod that
    can't be read, or a fix that can't be ordered, leaves the target unknown, unless another
    target's go.mod accepts it.

    "Reaches the fix" is an ordering here, while the scan compares a candidate with the
    advisory's affected ranges: a later range that affects the raised version again, or an
    advisory the planned version wasn't affected by, isn't seen by the check. The subject's
    own vulnerability scan in CI and the next scan see them."""
    by_target = {
        t["dependency"]: t
        for t in targets
        if isinstance(t, dict) and isinstance(t.get("dependency"), str)
    }
    failing = Counter(f.get("dependency") for f in failures)
    kept: list[dict[str, Any]] = []
    raised: list[dict[str, Any]] = []
    for failure in failures:
        dep_id = failure.get("dependency")
        target = by_target.get(dep_id) if failure["kind"] == TARGET_NOT_REACHED else None
        if target is None or failing[dep_id] != 1:
            kept.append(failure)
            continue
        accepted, unknown = _raised(dep_id, target, base, branch, by_target, failing, selection)
        if accepted is not None:
            raised.append(accepted)
        else:
            kept.append(unknown or failure)
    return kept, sorted(raised, key=lambda r: r["dependency"])


def _go_replaced(base: Inventory, file: str, module: str) -> bool:
    """Whether the go.mod replaces the module, at any version, or can't be read to tell."""
    go_mod = base.go_mods.get(file)
    if go_mod is None:
        return True
    return any(
        name == "replace" and words.split()[:1] == [module] for name, words in go_mod.directives
    )


def _go_requirement(entry: Entry | None) -> bool:
    """Whether the entry is a module a go.mod requires, rather than a version directive."""
    return (
        entry is not None
        and entry.origin == DECLARED
        and entry.ecosystem == pseudo.GO_MODULE
        and entry.directive is None
        and PurePosixPath(entry.file).name == GO_MOD
    )


def _raised(
    dep_id: str,
    target: dict[str, Any],
    base: Inventory,
    branch: Inventory,
    by_target: dict[str, dict[str, Any]],
    failing: Counter,
    selection: GoSelection,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The record of a target Go's version selection raised, else the unknown failure when a
    go.mod that would tell couldn't be read; neither when it isn't one."""
    before, after = base.entries.get(dep_id), branch.entries.get(dep_id)
    planned = target.get("version")
    if not _go_requirement(before) or not _go_requirement(after):
        return None, None
    end = after.facts.get("currentValue")
    if (
        after.facts.get("currentDigest")
        or not gomodver.is_release(end)
        or _target(dep_id, end, before, after)
        or gomodver.major(end) != gomodver.major(planned)
        or gomodver.compare(end, planned) != 1
    ):
        return None, None
    if _go_replaced(base, before.file, before.name):
        return None, None
    unread: list[str] = []
    for fix in selection.fixes.get(dep_id, ()):
        if fix.fixed is not None:
            reached = gomodver.compare(end, fix.fixed)
            if reached == -1:
                return None, None
        else:
            reached = gomodver.compare(end, fix.last_affected) if fix.last_affected else None
            if reached in (-1, 0):
                return None, None
        if reached is None:
            unread.append(f"its fix {fix.fixed or fix.last_affected} can't be ordered")
    if unread:
        return None, _unknown(
            f"{before.name} in {before.file} is at {end}, above its target {planned}; whether "
            f"it reaches every fix is unknown: {'; '.join(unread)}",
            dependency=dep_id,
        )
    for other_id, other in sorted(by_target.items()):
        required = base.entries.get(other_id)
        if (
            other_id == dep_id
            or failing[other_id]
            or not _go_requirement(required)
            or required.file != before.file
            or not isinstance(other.get("version"), str)
            or _go_replaced(base, required.file, required.name)
        ):
            continue
        try:
            text = selection.go_mod(required.name, other["version"])
            requirements = parse_go_mod_text(text, f"{required.name}@{other['version']}")
        except Unavailable as error:
            unread.append(str(error))
            continue
        if any(m == before.name and v == end for m, v, _ in requirements.requirements):
            return {
                "dependency": dep_id,
                "planned": planned,
                "version": end,
                "required_by": {"dependency": other_id, "version": other["version"]},
            }, None
    if unread:
        return None, _unknown(
            f"{before.name} in {before.file} is at {end}, above its target {planned}; whether "
            f"another target requires it is unknown: {'; '.join(unread)}",
            dependency=dep_id,
        )
    return None, None


def _go_mods(
    base: Inventory, branch: Inventory, moving: set[tuple[str, str]]
) -> tuple[list[dict], list[dict]]:
    """Every directive of every go.mod that changed, except one a target moves and a raise of a
    version directive, which is returned apart; and unknown for a changed go.mod Renovate read
    on neither side, whose requirements nobody compared."""
    failures = []
    raises = []
    for file in sorted(set(base.go_mods) | set(branch.go_mods)):
        before, after = base.go_mods.get(file), branch.go_mods.get(file)
        if before == after:
            continue
        if file not in base.go_reported | branch.go_reported and (
            before is None or after is None or before.requirements != after.requirements
        ):
            failures.append(_unknown(f"{file} changed, and Renovate doesn't read it"))
        old = before.directives if before else ()
        new = after.directives if after else ()
        for name in sorted({d for d, _ in old} | {d for d, _ in new}):
            was = [words for d, words in old if d == name]
            now = [words for d, words in new if d == name]
            if was == now or (file, name) in moving:
                continue
            if name not in VERSION_DIRECTIVES:
                failures.append(_other(f"gomod:{file}:{name}", _directive(name, file, was, now)))
                continue
            if name == "toolchain" and len(was) == 1 and not now:
                failure, raised = _toolchain_removal(file, was[0], raises)
            else:
                failure, raised = _version_move(file, name, was, now)
            failures += [failure] if failure else []
            raises += [raised] if raised else []
    return failures, raises


def _version_move(
    file: str, name: str, was: list[str], now: list[str]
) -> tuple[dict | None, dict | None]:
    """A `go` or `toolchain` directive that changed: a raise, as the record lists it, or the
    failure. Only a raise in Go's version order passes, or a `toolchain` line that appears."""
    dep_id = f"gomod:{file}:{name}"
    detail = _directive(name, file, was, now)
    if len(was) > 1 or len(now) > 1 or not now or (not was and name != "toolchain"):
        return _other(dep_id, detail), None
    old, new = (was[0] if was else None), now[0]
    keys = {}
    for value in (old, new):
        if value is not None:
            keys[value] = gover.directive_key(name, value)
            if keys[value] is None:
                return _unknown(
                    f"{detail}, and {value} isn't a Go version the check can order"
                ), None
    if old is not None and keys[new] < keys[old]:
        return _other(
            dep_id, f"the {name} directive in {file} is lowered from {old} to {new}"
        ), None
    if old is not None and keys[new] == keys[old]:
        return _other(dep_id, detail), None
    return None, {"file": file, "directive": name, "from": old, "to": new}


def _toolchain_removal(
    file: str, removed: str, raises: list[dict[str, Any]]
) -> tuple[dict | None, dict | None]:
    """A `toolchain` line that is gone. Go's tooling drops it when it is redundant: when the
    go directive it raises in the same file is at or past the toolchain. Only then does the
    removal pass, listed with no `to`; any other removal fails."""
    dep_id = f"gomod:{file}:toolchain"
    detail = _directive("toolchain", file, [removed], [])
    old = gover.toolchain_key(removed)
    if old is None:
        return _unknown(f"{detail}, and {removed} isn't a Go version the check can order"), None
    go = next((r for r in raises if r["file"] == file and r["directive"] == "go"), None)
    if go is None or gover.key(go["to"]) < old:
        return _other(dep_id, detail), None
    return None, {"file": file, "directive": "toolchain", "from": removed, "to": None}


class Move(NamedTuple):
    """A value of a file that only the applier's tooling may move: the id a failure names, how
    it names the value, the tooling, and the value at a commit."""

    dependency: str
    where: str
    tooling: str
    at: Callable[[str], object]


def raised_by_tooling(
    checkout: Path, base: str, head: str, raises: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The failures of raises, and toolchain removals, Go's tooling didn't make
    (`moved_by_tooling`). The applier edits only its targets' recorded lines, which a version
    directive isn't unless a target moves it, and leaves the rest to `go mod tidy`, which raises
    a directive only to what the updated module graph needs. Were the applier's step not the
    first, another step could have changed the requirements its tidy follows. Raises
    SubjectError when git can't read the commits."""
    moves = [
        Move(
            f"gomod:{r['file']}:{r['directive']}",
            f"the {r['directive']} directive in {r['file']}",
            "Go tooling",
            partial(_directive_at, checkout, file=r["file"], name=r["directive"]),
        )
        for r in raises
    ]
    return moved_by_tooling(checkout, base, head, moves)


def moved_by_tooling(
    checkout: Path, base: str, head: str, moves: list[Move]
) -> list[dict[str, Any]]:
    """The failures of moves the applier's tooling didn't make. Every commit between the base
    and the change that moves a value must be the applier's step, and the change's first. The
    step rules allow no other branch, and the check doesn't rely on them. The agent's step
    fails; a commit that isn't a step says nothing about who made it, so it is unknown, and so
    is a merge. Raises SubjectError when git can't read the commits."""
    if not moves:
        return []
    if _git("rev-list", "--merges", f"{base}..{head}", cwd=checkout).strip():
        where = ", ".join(move.where for move in moves)
        return [_unknown(f"the change has a merge commit, so who moved {where} is unknown")]
    commits = _git("rev-list", "--reverse", f"{base}..{head}", cwd=checkout).split()
    failures = []
    for move in moves:
        before = move.at(base)
        for commit in commits:
            now = move.at(commit)
            if now == before:
                continue
            before = now
            kind = _step_kind(_git("log", "-1", "--format=%B", commit, cwd=checkout))
            if kind == "applier" and commit == commits[0]:
                continue
            if kind == "applier":
                # The applier's step is the change's first; one after another step would
                # attribute to the applier's tooling a move that follows another step's.
                failures.append(
                    _other(
                        move.dependency,
                        f"{move.where} is moved by the applier step of commit {commit[:12]}, "
                        "which isn't the change's first step",
                    )
                )
            elif kind == "agent":
                failures.append(
                    _other(
                        move.dependency,
                        f"{move.where} is moved by the agent step of commit {commit[:12]}, "
                        f"not by the applier's {move.tooling}",
                    )
                )
            else:
                failures.append(
                    _unknown(
                        f"commit {commit[:12]} moves {move.where} and isn't a step of the change"
                    )
                )
            break
    return failures


def _directive_at(checkout: Path, commit: str, *, file: str, name: str) -> list[str] | None:
    """A go.mod directive's values at a commit, or None when the file isn't there."""
    try:
        text = _git("show", f"{commit}:{file}", cwd=checkout)
    except SubjectError:
        return None
    return [words for d, words in parse_go_mod_text(text, file).directives if d == name]


def _directive(name: str, file: str, was: list[str], now: list[str]) -> str:
    where = f"the {name} directive in {file}"
    if not was:
        return f"{where} appears, as {'; '.join(now)}"
    if not now:
        return f"{where} is gone; it was {'; '.join(was)}"
    return f"{where} changed from {'; '.join(was)} to {'; '.join(now)}"


def _follow(dep_id: str, versions: dict[str, str], before: Entry, after: Entry) -> list[dict]:
    """A lock file's entry for a NuGet target may move to the target's version, locked the same
    way for the same frameworks."""
    where = f"{after.name} in {after.file}"
    old = {pin.framework: pin for pin in before.pins}
    new = {pin.framework: pin for pin in after.pins}
    if {f: p.type for f, p in old.items()} != {f: p.type for f, p in new.items()}:
        return [
            _other(dep_id, f"{where} is locked differently: {_pins(before)} became {_pins(after)}")
        ]
    for framework, pin in new.items():
        if pin.resolved == old[framework].resolved and pin != old[framework]:
            return [_other(dep_id, _details(where, framework, old[framework], pin))]
    if not after.versions <= set(versions):
        return [
            {
                "kind": TARGET_NOT_REACHED,
                "dependency": sorted(versions.values())[0],
                "file": after.file,
                "detail": f"{after.file} locks {after.name} at {after.shown}, not at "
                + " or ".join(sorted(versions)),
            }
        ]
    return []


def _transitive_problem(before: Entry | None, after: Entry | None) -> str | None:
    """Why a transitive entry's change isn't one the tools make: something else than its
    version changed, it moved down, or what it records at a version it already had changed."""
    if before is None or after is None:
        return None
    where = f"{after.name} in {after.file}"
    if before.origin == DECLARED:
        fields = sorted(
            k
            for k in set(before.facts) | set(after.facts)
            if k not in VALUE and before.facts.get(k) != after.facts.get(k)
        )
        if fields:
            return f"{where} changed its {', '.join(fields)}"
        return _downward(where, before.facts.get("currentValue"), after.facts.get("currentValue"))
    if before.locked:
        old = {pin.framework: pin for pin in before.pins}
        for pin in after.pins:
            was = old.get(pin.framework)
            if was is None:
                continue
            if pin.resolved == was.resolved:
                if pin != was:
                    return _details(where, pin.framework, was, pin)
            elif problem := _downward(f"{where} for {pin.framework}", was.resolved, pin.resolved):
                return problem
        return None
    old_hashes, new_hashes = before.facts["hashes"], after.facts["hashes"]
    for version in sorted(set(old_hashes) & set(new_hashes)):
        if old_hashes[version] != new_hashes[version]:
            return f"{where} has another hash for {version}"
    return None


def _downward(where: str, old: Any, new: Any) -> str | None:
    if old == new:
        return None
    keys = semver.key(old), semver.key(new)
    if keys[0] is None or keys[1] is None:
        return f"{where} moved from {old} to {new}, which can't be told apart as up or down"
    if keys[1] < keys[0]:
        return f"{where} moved down from {old} to {new}"
    return None


def _details(where: str, framework: str, was: Pin, now: Pin) -> str:
    old, new = json.loads(was.details), json.loads(now.details)
    fields = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
    if was.type != now.type:
        fields = ["type", *fields]
    return f"{where} changed its {', '.join(fields)} for {framework} at {now.resolved}"


def _moved(dep_id: str, before: Entry | None, after: Entry | None) -> dict[str, Any]:
    """A transitive change as the record lists it. When the versions read the same, as when a
    package gains a framework at a version it had, the whole reading of it is shown instead."""
    entry = after or before
    shown = [e.shown if e is not None else None for e in (before, after)]
    if shown[0] == shown[1]:
        shown = [_pins(e) for e in (before, after)]
    return {
        "dependency": dep_id,
        "name": entry.name,
        "file": entry.file,
        "from": shown[0],
        "to": shown[1],
    }


def _pins(entry: Entry) -> str:
    if entry.locked:
        return "; ".join(f"{pin.framework} {pin.type} {pin.resolved}" for pin in entry.pins)
    if entry.origin == SUMMED:
        return ", ".join(sorted(entry.facts["hashes"]))
    return json.dumps(entry.facts, sort_keys=True)


def _target(dep_id: str, version: str, before: Entry, after: Entry | None) -> list[dict]:
    where = f"{before.name} in {before.file}"
    if after is None:
        return [_missed(dep_id, f"{where} is gone")]
    if before.locked:
        if after.versions != {version}:
            return [_missed(dep_id, f"{where} is locked at {after.shown}, not at {version}")]
        return []
    changed = sorted(
        k
        for k in set(before.facts) | set(after.facts)
        if k not in VALUE and before.facts.get(k) != after.facts.get(k)
    )
    if changed:
        return [_missed(dep_id, f"{where} changed its {', '.join(changed)}, not only its version")]
    value, digest = after.facts.get("currentValue"), after.facts.get("currentDigest")
    old_value, old_digest = before.facts.get("currentValue"), before.facts.get("currentDigest")
    if version not in (value, digest):
        return [_missed(dep_id, f"{where} is at {after.shown}, not at {version}")]
    if version == value and old_digest and digest == old_digest:
        # A version written next to a digest pin, with the pin left as it was.
        return [_missed(dep_id, f"{where} names {version} but is still pinned to {old_digest}")]
    if version == digest and version != value and value != old_value:
        return [_missed(dep_id, f"{where} moved from {old_value} to {value} with its digest")]
    return []


def _changed(before: Entry, after: Entry) -> str:
    where = f"{before.name} in {before.file}"
    if before.shown != after.shown:
        return f"{where} changed from {before.shown} to {after.shown}"
    if before.origin != DECLARED:
        return f"{where} is recorded differently, still at {after.shown}"
    fields = sorted(
        k for k in set(before.facts) | set(after.facts) if before.facts.get(k) != after.facts.get(k)
    )
    return f"{where} changed its {', '.join(fields)}"


def _missed(dep_id: str, detail: str) -> dict[str, Any]:
    return {"kind": TARGET_NOT_REACHED, "dependency": dep_id, "detail": detail}


def _other(dep_id: str, detail: str) -> dict[str, Any]:
    return {"kind": OTHER_CHANGED, "dependency": dep_id, "detail": detail}


def _added(dep_id: str, detail: str) -> dict[str, Any]:
    """A declaration the commit the change was built on doesn't have (decision 11 holds it)."""
    return {"kind": DECLARATION_ADDED, "dependency": dep_id, "detail": f"added: {detail}"}


def _unknown(detail: str, *, dependency: str | None = None) -> dict[str, Any]:
    failure = {"kind": UNKNOWN, "detail": detail}
    return failure if dependency is None else failure | {"dependency": dependency}


def _commit(checkout: Path, ref: str) -> str:
    return _git(
        "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}", cwd=checkout
    ).strip()


def _ancestor(checkout: Path, base: str, head: str) -> bool:
    try:
        _git("merge-base", "--is-ancestor", base, head, cwd=checkout)
    except SubjectError:
        return False
    return True


@contextmanager
def _snapshot(checkout: Path, commit: str) -> Iterator[Path]:
    """A clone of the checkout at the commit, deleted afterwards."""
    with tempfile.TemporaryDirectory(prefix="sdlc-check-") as tmp:
        path = Path(tmp) / "subject"
        try:
            _git("clone", "--quiet", "--no-checkout", "--", str(checkout), str(path))
            _git("checkout", "--quiet", "--detach", commit, cwd=path)
        except SubjectError as error:
            raise Unavailable(f"can't take a snapshot of {commit}: {error}") from error
        yield path


def _step_kind(message: str) -> str | None:
    """Who made a commit's step, as its trailers say: the integration branch's, or a unit
    branch's before the host stamps it. None when the commit isn't a step."""
    for parse in (integration_branch.parse, branch.parse):
        try:
            return parse(message)["step"].get("kind")
        except ValueError:
            continue
    return None
