"""The check every change must pass, whoever made it (design decision 4).

The change is treated as adversarial: the applier makes it now, the agent later. The check runs
the scan's inventory stage on the change and on the commit it was built on, each in a clean
snapshot of its commit: Renovate in extract mode, which reads every declaration and asks no
registry, and a read of every NuGet lock file and go.sum. It passes only when:

- every target of the unit is at its version, in the declaration the scan recorded;
- every other declaration is exactly as it was, and so is every lock-file package NuGet resolves
  as Direct. One that appears or disappears is a change too. A lock file's entry for a NuGet
  target may follow it, but only to its version;
- no `go` or `toolchain` directive of a go.mod changed: needing a newer language version makes
  the update a lifecycle move, not a routine one;
- no lock file locks a package older than the version declared for it, where the base didn't.

Transitive entries, which the ecosystems' own tools move when they refresh the lock files, may
change: packages a lock file resolves as Transitive or CentralTransitive, go.sum's modules, and
the requirements go.mod marks `// indirect`. The check lists each one it accepts. An entry is
only transitive when it is on both sides of the change, so a direct requirement can't pass as
an indirect one.

Declarations are identified by the ids the scan gives them (`manager:file:name`, with `#n` for
the n-th of the same name in a file), so a target's id names the same declaration in both
inventories. A lock file's packages are identified as `locked:<lock file>:<name>`, like the
scan's locked entries, and go.sum's modules as `gosum:<go.sum>:<module>`.

Whatever can't be established is unknown, and an unknown check fails: an inventory stage that
couldn't run, a lock file that can't be read, a go.mod requirement Renovate doesn't report as it
is written, a problem Renovate reports only on the change, or a target the base inventory
doesn't show at its current version.

Apart from the check, the changed paths come from git, and any under `.github/workflows/` or
`infra/` mark the change "needs review", whatever the check says.
"""

import json
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple

from packaging.version import InvalidVersion, Version

from sdlc import renovate
from sdlc.coverage import tracked_files
from sdlc.prepare_record import REVIEW_PREFIXES
from sdlc.subject import SubjectError, _git

PASSED = "passed"
FAILED = "failed"
TARGET_NOT_REACHED = "target_not_reached"
OTHER_CHANGED = "other_dependency_changed"
LOCK_DRIFT = "lock_drift"
UNKNOWN = "unknown"

LOCK_FILE = "packages.lock.json"
GO_SUM = "go.sum"
# The lock-file types of packages NuGet resolves for a project, rather than ones it asks for.
TRANSITIVE_TYPES = ("Transitive", "CentralTransitive")
# Renovate's gomod dependency types of go.mod's version directives, by the directive's name.
DIRECTIVES = {"golang": "go", "toolchain": "toolchain"}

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


@dataclass(frozen=True)
class Entry:
    """A declaration, a package of a lock file or a module of go.sum, with everything the check
    compares."""

    ecosystem: str
    name: str
    file: str
    origin: str  # DECLARED, LOCKED (a NuGet lock file) or SUMMED (go.sum)
    # A declaration's facts are Renovate's entry without WHERE; a locked package's are its
    # (framework, type, resolved version) in every framework of the lock file, as `packages`;
    # a go.sum module's are its `versions`.
    facts: dict[str, Any]
    transitive: bool = False  # the tools move it when they refresh the lock files
    directive: str | None = None  # `go` or `toolchain` for go.mod's version directives

    @property
    def locked(self) -> bool:
        return self.origin == LOCKED

    @property
    def versions(self) -> set[str]:
        """The versions it is at: a declaration's value and digest, a locked package's
        resolved versions, a go.sum module's versions."""
        if self.locked:
            return {resolved for _, _, resolved in self.facts["packages"]}
        if self.origin == SUMMED:
            return set(self.facts["versions"])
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
class Inventory:
    entries: dict[str, Entry]
    drift: frozenset[Drift]
    # Renovate's problems with the repository, as "file: message".
    problems: frozenset[str]


def check(
    checkout: Path,
    base: str,
    targets: list[dict[str, Any]],
    policy: str | None,
    *,
    head: str = "HEAD",
    base_inventory: Inventory | None = None,
) -> dict[str, Any]:
    """Check the change at `head` in the checkout against `base`, the scanned commit it was
    built on, for a unit with these targets. Returns the prepare record's `check`.

    `policy` is the policy text the scan's inventory was made with (`Policy.baseline`), since
    it decides what Renovate reads. `base_inventory`, when given, is `inventory_at(checkout,
    base, policy)` made once for every unit of a run. Raises SubjectError when git can't read
    the two commits, since then not even the changed paths are known.
    """
    base_commit, head_commit = (_commit(checkout, ref) for ref in (base, head))
    paths = changed_paths(checkout, base_commit, head_commit)
    review = review_paths(paths)
    compared: list[str] = []
    try:
        if not targets:
            raise Unavailable("the unit has no targets to check")
        if not _ancestor(checkout, base_commit, head_commit):
            raise Unavailable(f"the change at {head_commit} isn't built on {base_commit}")
        before = (
            base_inventory
            if base_inventory is not None
            else inventory_at(checkout, base_commit, policy)
        )
        after = inventory_at(checkout, head_commit, policy)
        compared, failures, moved = compare(before, after, targets)
    except Unavailable as error:
        failures, moved = [{"kind": UNKNOWN, "detail": str(error)}], []
    return {
        "result": FAILED if failures else PASSED,
        "compared": compared,
        "failures": failures,
        "changed_paths": paths,
        "transitive_changes": moved,
        "needs_review": bool(review),
        "review_paths": review,
    }


def changed_paths(checkout: Path, base: str, head: str) -> list[str]:
    """Every path that differs between the commits, as git reports it. A moved file lists its
    old path and its new one."""
    out = _git(
        "diff", "--name-only", "--no-renames", "--no-ext-diff", "-z", base, head, "--", cwd=checkout
    )
    return sorted(path for path in out.split("\0") if path)


def review_paths(paths: list[str]) -> list[str]:
    """The paths that make a change need review: those under .github/workflows/ or infra/."""
    return [path for path in paths if path.startswith(REVIEW_PREFIXES)]


def inventory_at(checkout: Path, commit: str, policy: str | None) -> Inventory:
    """The inventory of a commit of the checkout, read from a clean snapshot of it, so nothing
    uncommitted or untracked in the checkout counts."""
    with _snapshot(checkout, commit) as path:
        return inventory(path, policy)


def inventory(checkout: Path, policy: str | None) -> Inventory:
    """The scan's inventory stage without lookups: Renovate's extract, and the lock files."""
    try:
        report = renovate.run(checkout, policy=policy, mode="extract")
        entries = declarations(report)
    except (renovate.RenovateError, OSError, ValueError, subprocess.SubprocessError) as error:
        raise Unavailable(f"Renovate's extract couldn't run: {error}") from error
    check_go_requirements(checkout, entries)
    files = _tracked(checkout)
    entries |= lock_entries(checkout, files)
    entries |= sum_entries(checkout, files)
    return Inventory(entries, drift(entries), renovate_problems(report))


def declarations(report: dict[str, Any]) -> dict[str, Entry]:
    """Every declaration in Renovate's report, by the id the scan gives it. Renovate's gomod
    manager reports a requirement go.mod marks `// indirect` with the type `indirect`."""
    found = {}
    for manager, file, dep, dep_id in renovate._dependencies(report):
        facts = {k: v for k, v in dep.items() if k not in WHERE}
        ecosystem = dep.get("datasource") or manager
        gomod = manager == "gomod"
        found[dep_id] = Entry(
            ecosystem,
            renovate._name(dep),
            file,
            DECLARED,
            facts,
            transitive=gomod and dep.get("depType") == "indirect",
            directive=DIRECTIVES.get(dep.get("depType", "")) if gomod else None,
        )
    return found


def check_go_requirements(checkout: Path, entries: dict[str, Entry]) -> None:
    """Make sure Renovate reported every requirement of each go.mod it read, at its version and
    as direct or indirect as go.mod marks it, since that decides whether it may change.
    Renovate leaves out a line it can't parse, such as `// indirect; a comment`, without a
    word; then which requirements changed is unknown."""
    reported: dict[str, set[tuple[str, str, bool]]] = {}
    for dep_id, entry in entries.items():
        if dep_id.startswith("gomod:"):
            requirements = reported.setdefault(entry.file, set())
            if entry.facts.get("depType") in ("require", "indirect"):
                value = str(entry.facts.get("currentValue"))
                requirements.add((entry.name, value, entry.transitive))
    for file, requirements in sorted(reported.items()):
        written = go_requirements(checkout, file)
        if written != requirements:
            different = sorted(written ^ requirements)[0]
            how = "indirect" if different[2] else "direct"
            side = "go.mod has" if different in written else "Renovate reports"
            raise Unavailable(
                f"{file}: {side} the {how} requirement {different[0]} {different[1]}, "
                "and the other doesn't"
            )


def go_requirements(checkout: Path, file: str) -> set[tuple[str, str, bool]]:
    """Each requirement of a go.mod, read from the file: its module, version, and whether it is
    marked `// indirect` (or `// indirect; ...`, as the go command reads it). Lines of `replace`
    and `exclude` aren't requirements."""
    found = set()
    block = None
    for line in _read(checkout, file).splitlines():
        code, _, comment = line.partition("//")
        words = [w.strip('"`') for w in code.split()]
        if not words:
            continue
        if block is not None:
            if words[0] == ")":
                block = None
                continue
            if block != "require":
                continue
            requirement = words
        elif words[0].endswith("(") or words[-1] == "(":
            block = words[0].removesuffix("(")
            continue
        elif words[0] == "require":
            requirement = words[1:]
        else:
            continue
        if len(requirement) != 2:
            raise Unavailable(f"{file}: a requirement isn't a module and a version: {line!r}")
        marker = comment.strip()
        indirect = marker == "indirect" or marker.startswith("indirect;")
        found.add((requirement[0], requirement[1], indirect))
    return found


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
        packages: dict[str, tuple[str, list[tuple[str, str, str]]]] = {}
        for framework, name, package in _lock_packages(checkout, file):
            kind = package.get("type")
            if kind == "Project":
                continue  # one of the subject's own projects, which has no version
            resolved = package.get("resolved")
            if not isinstance(kind, str) or not isinstance(resolved, str) or not resolved:
                raise Unavailable(f"{file}: {name} for {framework} has no type or version")
            # NuGet ids aren't case-sensitive.
            packages.setdefault(name.casefold(), (name, []))[1].append((framework, kind, resolved))
        for name, pins in packages.values():
            found[f"locked:{file}:{name}"] = Entry(
                "nuget",
                name,
                file,
                LOCKED,
                {"packages": sorted(pins)},
                transitive=all(kind in TRANSITIVE_TYPES for _, kind, _ in pins),
            )
    return found


def sum_entries(checkout: Path, files: list[str]) -> dict[str, Entry]:
    """Every module of every go.sum among the tracked files, as `gosum:<go.sum>:<module>`, with
    the versions go.sum holds a hash for. go.sum only records what the go command resolved, so
    every entry is transitive."""
    found = {}
    for file in (f for f in files if PurePosixPath(f).name == GO_SUM):
        modules: dict[str, set[str]] = {}
        for number, line in enumerate(_read(checkout, file).splitlines(), 1):
            words = line.split()
            if not words:
                continue
            if len(words) != 3:
                raise Unavailable(f"{file}: line {number} isn't a module, a version and a hash")
            module, version, _ = words
            modules.setdefault(module, set()).add(version.removesuffix("/go.mod"))
        for module, versions in modules.items():
            found[f"gosum:{file}:{module}"] = Entry(
                "go", module, file, SUMMED, {"versions": sorted(versions)}, transitive=True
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
        if entry.locked or entry.ecosystem != "nuget":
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
        for framework, _, resolved in entry.facts["packages"]:
            try:
                if Version(resolved) < target:
                    found.add(Drift(entry.file, entry.name, framework, resolved, str(target)))
            except InvalidVersion:
                continue
    return frozenset(found)


def compare(
    base: Inventory, branch: Inventory, targets: list[dict[str, Any]]
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """The ids compared, every failure of the change against its base, and the transitive
    changes it accepted."""
    failures: list[dict[str, Any]] = []
    moved: list[dict[str, Any]] = []
    for problem in sorted(branch.problems - base.problems):
        failures.append(_unknown(f"Renovate reports a problem on the change only: {problem}"))

    by_target = {t["dependency"]: t for t in targets}
    # Lock files may follow a NuGet target: per name, its versions and the target's id.
    follows: dict[str, dict[str, str]] = {}
    for dep_id, target in by_target.items():
        before = base.entries.get(dep_id)
        if before is None:
            failures.append(
                _unknown(
                    f"the target {dep_id} isn't in the base's inventory, so the scan's ids "
                    "don't name what the check reads"
                )
            )
        elif target.get("current") not in before.versions:
            failures.append(
                _unknown(
                    f"the base's inventory has the target {dep_id} at {before.shown}, "
                    f"not at {target.get('current')}"
                )
            )
        if before is not None and not before.locked and before.ecosystem == "nuget":
            follows.setdefault(before.name.casefold(), {})[target["version"]] = dep_id

    compared = sorted(set(base.entries) | set(branch.entries))
    for dep_id in compared:
        before, after = base.entries.get(dep_id), branch.entries.get(dep_id)
        sides = [e for e in (before, after) if e is not None]
        if dep_id in by_target:
            if before is not None:
                failures += _target(dep_id, by_target[dep_id]["version"], before, after)
        elif before is not None and after is not None and before.facts == after.facts:
            continue
        elif directive := next((e.directive for e in sides if e.directive), None):
            failures.append(_other(dep_id, _directive(directive, before, after)))
        elif after is not None and after.locked and after.name.casefold() in follows:
            versions = follows[after.name.casefold()]
            if not after.versions <= set(versions):
                failures.append(
                    {
                        "kind": TARGET_NOT_REACHED,
                        "dependency": sorted(versions.values())[0],
                        "file": after.file,
                        "detail": f"{after.file} locks {after.name} at {after.shown}, not at "
                        + " or ".join(sorted(versions)),
                    }
                )
        elif all(e.transitive for e in sides) and _only_versions(before, after):
            moved.append(_moved(dep_id, before, after))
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
    return compared, failures, moved


def _directive(name: str, before: Entry | None, after: Entry | None) -> str:
    if before is None:
        return f"the {name} directive in {after.file} appears, at {after.shown}"
    where = f"the {name} directive in {before.file}"
    if after is None:
        return f"{where} is gone; it was at {before.shown}"
    return f"{where} changed from {before.shown} to {after.shown}"


def _only_versions(before: Entry | None, after: Entry | None) -> bool:
    """Whether a declaration on both sides differs in its version alone."""
    if before is None or after is None or before.origin != DECLARED:
        return True
    keys = set(before.facts) | set(after.facts)
    return all(before.facts.get(k) == after.facts.get(k) for k in keys if k not in VALUE)


def _moved(dep_id: str, before: Entry | None, after: Entry | None) -> dict[str, Any]:
    """A transitive change as the record lists it. When the versions read the same, as when a
    locked package changes type, the lock file's whole reading of it is shown instead."""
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
        return "; ".join(
            f"{framework} {kind} {v}" for framework, kind, v in entry.facts["packages"]
        )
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
    if before.locked:
        return f"{where} is locked differently, still at {after.shown}"
    fields = sorted(
        k for k in set(before.facts) | set(after.facts) if before.facts.get(k) != after.facts.get(k)
    )
    return f"{where} changed its {', '.join(fields)}"


def _missed(dep_id: str, detail: str) -> dict[str, Any]:
    return {"kind": TARGET_NOT_REACHED, "dependency": dep_id, "detail": detail}


def _other(dep_id: str, detail: str) -> dict[str, Any]:
    return {"kind": OTHER_CHANGED, "dependency": dep_id, "detail": detail}


def _unknown(detail: str) -> dict[str, Any]:
    return {"kind": UNKNOWN, "detail": detail}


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
