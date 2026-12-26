"""The generic applier, which every unit goes to first, breaking or routine (design decision 3).

For each target it replaces the exact current value at the file and line the scan recorded,
and nowhere else, then refreshes the lock files with each ecosystem's own tools in the pinned
images `native.py` uses: `dotnet restore --force-evaluate` for the solution above a changed
MSBuild file (`nuget_apply`), and `go mod tidy` in the module of a changed go.mod. `go mod tidy`
runs with the Go release the module's go.mod asks for, as `gotoolchain` sets it: the image's Go
when that is enough, else that exact release, fetched through the module proxy and verified.
The directives it reads are those of the commit the change is built on, which an earlier check
accepted, or a target's version, which selection decided.

It never guesses. Lines are numbered as the scan numbers them (`lines()`). A line that doesn't
name the dependency, or a current value that isn't on it exactly once, fails the unit. A target
it can't change by a line edit, a digest pin or a dependency with no declaration line, makes
the whole unit "no applier yet" before anything is touched, so a unit is never applied in part.
The one digest pin it changes is a GitHub action's commit SHA with its version in a comment: the
SHA on the line becomes the target's `digest`, which the scan recorded, along with the version.

A target of a NuGet lock file (`nuget_locked`) is reached as `nuget_transitive.plan` decides
(`nuget_apply.plan`): restore reaches the lock drift of a declaration, and an MSBuild SDK that
sets targets is raised on its declaration's line, as a derived target that `sets` them, before
restore. When restore then fails with NU1109, the central versions it says the raise forces are
raised as derived targets `required_by` what records the minimum, and restore runs once more
(`nuget_apply.restore`). A target the plan leaves to pin that the lock file still resolves below
its version is then pinned in its project with `dotnet add package`, and restore runs again
(`nuget_apply.pin`). A plan that can't be decided, such as a pin in a project not under central
package management, makes the unit "no applier yet" with the reason, before anything is
touched. Any other `locked:` target, such as a go.sum's, has no declaration line.

When `go mod tidy` raises a module's `go` directive to another Go line, the other declarations
of the Go toolchain on the old line move with it, in the same step: `derive` works out these
derived targets from the raise and the scan's declarations, and each is edited on its recorded
line by the same exact replacement as a target. A derived declaration pinned by digest makes
the unit "no applier yet", since its new digest would need a registry lookup; derived targets
that can't be decided, such as raises to different lines, fail it. Either way the checkout is
put back, so nothing of the unit is applied. A directive that a target moves is the target's,
and derives nothing, as the check counts it.

Everything read from the record and the checkout is data: values must look like versions,
paths must stay inside the checkout without passing a symlink, and no value reaches a shell.

Once a file is edited, any way out but a commit puts the checkout back at its commit, also on an
exception or an interrupt, which is raised again afterwards. If that reset itself fails, the
checkout can't be trusted and a BranchError says so.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from sdlc import derive, gotoolchain, gover, nuget_apply
from sdlc.branch import BranchError, commit_step
from sdlc.check import Unavailable, parse_go_mod_text
from sdlc.native import CONTAINER_TMP, GO_IMAGE, NativeError, container
from sdlc.nuget_transitive import Declared, Plan, Undecidable, nuget_locked
from sdlc.prepare_record import DETAIL_LENGTH
from sdlc.subject import SubjectError, _git

APPLY_FAILED = "apply_failed"
NO_APPLIER_YET = "no_applier_yet"

# What a version may look like, to be written into a file: no spaces, quotes, newlines or
# anything else that could end the value it replaces. Go pseudo-versions and +incompatible,
# Docker tags such as 1.25-alpine and API versions such as 2024-03-01 all fit.
VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+~-]{0,127}$")
# A value only counts as found where it isn't part of a longer version: 1.2.3 is not in 11.2.3.
VERSION_CHAR = "A-Za-z0-9._+~-"
# A reference pinned by digest: an image digest, or a commit SHA such as an action's.
DIGEST = re.compile(r"@sha256:|(?<![0-9A-Fa-f])[0-9a-f]{40}(?![0-9A-Fa-f])")
# An action pinned by commit SHA, with a comment after it, which holds its version.
ACTION_PIN = re.compile(r"@([0-9a-f]{40})\s+#")
# Characters a name is written with in one place and replaced by in another.
SEPARATORS = re.compile(r"[._/-]")
# MSBuild files whose change can change what NuGet restores.
MSBUILD_SUFFIXES = (".props", ".targets", ".csproj", ".fsproj", ".vbproj")


def lines(text: str) -> list[str]:
    """The lines of a file's text, with their endings, numbered as the scan numbers them.

    The scan finds a declaration's line with `str.splitlines()` on the file's text
    (renovate._LineFinder, native.go_require_line), so a lone carriage return or a form feed
    starts a new line here too, and joining the lines gives back the text unchanged."""
    return text.splitlines(keepends=True)


def _names(line: str, name: str) -> bool:
    """Whether the line names the dependency: its full name, or the last part of a path such
    as an image's. Case is ignored (NuGet ids are case-insensitive), and `.`, `-`, `_` and `/`
    count as one separator, so `ARG ASPIRE_CLI_VERSION=` names Aspire.Cli."""
    line = _normal(line)
    return any(n and _normal(n) in line for n in {name, name.rsplit("/", 1)[-1]})


def _normal(text: str) -> str:
    return SEPARATORS.sub("_", text.casefold())


@dataclass(frozen=True)
class Applied:
    """The change is committed; `step` is the applier step as the prepare record lists it, and
    `derived` the derived targets the step moved, each with the raise it follows."""

    step: dict[str, Any]
    derived: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class Stopped:
    """Nothing is committed and the checkout is as it was; `stopped` is the record's object."""

    outcome: str  # APPLY_FAILED or NO_APPLIER_YET
    stopped: dict[str, Any]


class _Stop(Exception):
    """Stops applying a unit, carrying what stopped it."""

    def __init__(self, outcome: str, detail: str, target: dict[str, Any], **where: Any) -> None:
        detail = detail[:DETAIL_LENGTH]
        super().__init__(detail)
        self.dependency = target["dependency"]
        self.result = Stopped(
            outcome, {"detail": detail, "dependency": target["dependency"], **where}
        )


@dataclass
class _Edit:
    target: dict[str, Any]
    file: str
    line: int
    # Each value to replace on the line, found on it exactly once, with its new one.
    replacements: list[tuple[str, str]]


def apply_unit(
    checkout: Path,
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    base: str,
    *,
    toolchains: list[derive.Declaration] | None,
) -> Applied | Stopped:
    """Apply a unit of the scan's selection to the checkout, already on the unit's
    branch at `base`, the commit it is built on, and commit it as an applier step.

    `toolchains` are the Go toolchain's declarations in the commit the change is built on,
    which a go directive raise may move as derived targets; None when they couldn't be read,
    which stops a unit whose tidy raises a go directive. While every unit is built on the
    scanned commit, they are the scan's (`derive.record_declarations`). Once units are built
    on one another, they must be the built-on commit's, with what earlier units moved.

    Any other exception, an interrupt included, resets the checkout and is raised again; a
    reset that fails raises BranchError."""
    targets = unit["targets"]
    nuget = nuget_apply.declared(inventory)
    try:
        edits, planned = _plan(checkout, targets, inventory, base, nuget)
    except _Stop as stop:
        return stop.result

    derived: list[dict[str, Any]] = []
    try:
        modules = _go_mods(checkout, edits)
        _edit(checkout, edits)
        derived = [r.target for r in planned.sdk_raises]
        _move(checkout, derived, inventory, edits)
        derived += _refresh(checkout, edits, planned, inventory, nuget)
        derived += _derive(checkout, edits, modules, inventory, toolchains)
        step = commit_step(
            checkout,
            f"Apply {unit['name']}",
            {"kind": "applier"},
            base,
            targets,
            False,
            reasons=unit["reasons"],
        )
    except _Stop as stop:
        _reset(checkout)
        return stop.result
    except BranchError as error:
        _reset(checkout)
        stopped = {"detail": str(error)[:DETAIL_LENGTH], "dependency": targets[0]["dependency"]}
        if edits:
            stopped |= {"dependency": edits[0].target["dependency"], "file": edits[0].file}
        return Stopped(APPLY_FAILED, stopped)
    except BaseException:
        _reset(checkout)
        raise
    return Applied(step, derived)


def _go_mods(checkout: Path, edits: list[_Edit]) -> dict[str, str]:
    """The text, before any edit, of each go.mod a target is declared in: the modules that
    go mod tidy refreshes."""
    return {
        edit.file: (checkout / edit.file).read_bytes().decode("utf-8")
        for edit in edits
        if PurePosixPath(edit.file).name == "go.mod"
    }


def _derive(
    checkout: Path,
    edits: list[_Edit],
    modules: dict[str, str],
    inventory: list[dict[str, Any]],
    toolchains: list[derive.Declaration] | None,
) -> list[dict[str, Any]]:
    """Move the derived targets of the go directives tidy raised, on their recorded lines,
    and return them. Stops the unit when they can't be decided or edited."""
    raises = []
    for file, before in sorted(modules.items()):
        first = next(e for e in edits if e.file == file)
        if any(directive_on(before, e.line) == "go" for e in edits if e.file == file):
            # A target moves the directive: the target's, as the check counts it. Renovate
            # names both version directives `go`, so the line says which it is, not the id.
            continue
        try:
            was, now = (
                [w for d, w in parse_go_mod_text(text, file).directives if d == "go"]
                for text in (before, (checkout / file).read_bytes().decode("utf-8"))
            )
        except (Unavailable, UnicodeDecodeError) as error:
            raise _Stop(
                APPLY_FAILED,
                f"{file} can't be read after go mod tidy: {error}",
                first.target,
                file=file,
            ) from None
        if was == now or len(was) != 1 or len(now) != 1:
            continue  # nothing raised, or what tidy did is the check's to judge
        old, new = gover.key(was[0]), gover.key(now[0])
        if old is not None and new is not None and new > old:
            raises.append({"file": file, "directive": "go", "from": was[0], "to": now[0]})
    if not raises:
        return []

    first = next(e for e in edits if e.file == raises[0]["file"])
    if toolchains is None:
        raise _Stop(
            APPLY_FAILED,
            f"go mod tidy raised the go directive in {first.file}, and the Go toolchain's "
            "declarations it would move couldn't be read in the commit it builds on",
            first.target,
            file=first.file,
        )
    try:
        derived = derive.derived_targets(
            raises, toolchains, targets=[e.target["dependency"] for e in edits]
        )
    except derive.Undecidable as error:
        raise _Stop(
            APPLY_FAILED,
            f"the derived targets of the go directive raise can't be decided: {error}",
            first.target,
            file=raises[0]["file"],
        ) from None
    _move(checkout, derived, inventory, edits)
    return derived


def _move(
    checkout: Path,
    derived: list[dict[str, Any]],
    inventory: list[dict[str, Any]],
    edits: list[_Edit],
    behind: dict[str, Any] | None = None,
) -> None:
    """Edit derived targets on their recorded lines, by the same exact replacement as a
    target. A stop is named after each one's cause (`_derived_stop`), or after `behind`'s, the
    derived target they follow, such as the SDK raise a central raise follows."""
    by_id = {entry["id"]: entry for entry in inventory}
    moves: list[_Edit] = []
    stops: list[_Stop] = []
    for target in derived:
        try:
            moves.append(_locate(checkout, target, by_id.get(target["dependency"])))
        except _Stop as stop:
            stops.append(_derived_stop(stop, behind or target, edits))
    # As for targets: one without an applier says what the unit is, over one that fails.
    stops.sort(key=lambda s: s.result.outcome != NO_APPLIER_YET)
    if stops:
        raise stops[0]
    try:
        _edit(checkout, moves)
    except _Stop as stop:
        target = next(m.target for m in moves if m.target["dependency"] == stop.dependency)
        raise _derived_stop(stop, behind or target, edits) from None


def directive_on(text: str, line: int) -> str | None:
    """The go.mod directive on a line, by its first word: `go`, `toolchain` or another."""
    numbered = lines(text)
    words = numbered[line - 1].split() if 1 <= line <= len(numbered) else []
    return words[0] if words else None


def _derived_stop(stop: "_Stop", target: dict[str, Any], edits: list[_Edit]) -> "_Stop":
    """A derived target's stop, named as the unit's target behind its cause, as the record
    names what stopped a unit: the one whose go.mod raised its go directive; for an SDK raise,
    the first target it sets. Where, and the detail, name the derived declaration."""
    if "raise" in target:
        file = target["raise"]["file"]
        behind = next(e.target["dependency"] for e in edits if e.file == file)
        cause = f"the go directive raise in {file}"
    else:
        behind = target["sets"][0]
        cause = f"the MSBuild SDK raise for {behind}"
    return _Stop(
        stop.result.outcome,
        f"derived from {cause}: " + stop.result.stopped["detail"],
        {"dependency": behind},
        **{k: v for k, v in stop.result.stopped.items() if k in ("file", "line")},
    )


def _plan(
    checkout: Path,
    targets: list[dict[str, Any]],
    inventory: list[dict[str, Any]],
    base: str,
    nuget: list[Declared],
) -> tuple[list[_Edit], Plan]:
    """Where each target is edited, and how the targets of NuGet lock files are reached from
    the NuGet declarations `nuget` (`nuget_apply.plan`). Every target is looked at before
    anything changes, and a target without an applier wins over one that fails, so the outcome
    says what the unit is: a plan that can't be decided has none."""
    by_id = {entry["id"]: entry for entry in inventory}
    edits: list[_Edit] = []
    failures: list[_Stop] = []
    for target in targets:
        if nuget_locked(target["dependency"]):
            continue
        try:
            edits.append(_locate(checkout, target, by_id.get(target["dependency"])))
        except _Stop as stop:
            if stop.result.outcome == NO_APPLIER_YET:
                raise
            failures.append(stop)
    planned = Plan((), (), ())
    if any(nuget_locked(t["dependency"]) for t in targets):
        try:
            planned = nuget_apply.plan(checkout, base, targets, nuget)
        except Undecidable as error:
            raise _Stop(NO_APPLIER_YET, str(error), {"dependency": error.dependency}) from None
    if failures:
        raise failures[0]
    return edits, planned


def _locate(checkout: Path, target: dict[str, Any], entry: dict[str, Any] | None) -> _Edit:
    dep, digest = target["dependency"], target.get("digest")
    if entry is None:
        raise _Stop(APPLY_FAILED, f"{dep} isn't in the scan's inventory", target)
    current, version = target.get("current"), target["version"]
    location = entry.get("location") or {}
    file, line = location.get("file"), location.get("line")
    where = {"file": file} if file else {}
    if isinstance(line, int) and line >= 1:
        where["line"] = line

    if (target.get("update_type") == "digest" and not digest) or any(
        DIGEST.search(v) for v in (current, version) if v
    ):
        raise _Stop(NO_APPLIER_YET, f"{dep} is pinned by digest", target, **where)
    if line is not None and (not isinstance(line, int) or line < 1):
        raise _Stop(APPLY_FAILED, f"{dep} has no valid line: {line!r}", target, file=file)
    if entry.get("origin") == "locked" or not file or line is None:
        raise _Stop(NO_APPLIER_YET, f"{dep} has no declaration line", target, **where)
    if not current:
        raise _Stop(NO_APPLIER_YET, f"{dep} has no current version to replace", target, **where)

    path = _inside(checkout, file, target)
    numbered = lines(_read(path, file, target))
    if line > len(numbered):
        raise _Stop(APPLY_FAILED, f"{file} has no line {line}", target, **where)
    pin = ACTION_PIN.search(numbered[line - 1]) if digest else None
    if digest and not pin:
        detail = f"{dep} has no commit SHA with a version comment on its line"
        raise _Stop(NO_APPLIER_YET, detail, target, **where)
    if not digest and DIGEST.search(numbered[line - 1]):
        raise _Stop(NO_APPLIER_YET, f"{dep} is pinned by digest on its line", target, **where)
    for value in (current, version):
        if not VERSION.match(value):
            raise _Stop(
                APPLY_FAILED, f"{value!r} isn't a version the applier writes", target, **where
            )
    name = entry.get("name") or ""
    if not _names(numbered[line - 1], name):
        raise _Stop(APPLY_FAILED, f"line {line} of {file} doesn't name {name}", target, **where)
    replacements = [(current, version)]
    if pin:
        replacements.append((pin[1], digest))
    return _Edit(target, file, line, replacements)


def _inside(checkout: Path, file: str, target: dict[str, Any]) -> Path:
    """The file's path in the checkout. Refuses an absolute path, `..`, a path through a
    symlink and anything but a regular file, so an edit can't land outside the checkout."""
    relative = PurePosixPath(file)
    if relative.is_absolute() or ".." in relative.parts or "\\" in file or not relative.parts:
        raise _Stop(APPLY_FAILED, f"{file!r} isn't a path inside the checkout", target, file=file)
    path = checkout
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            raise _Stop(APPLY_FAILED, f"{file!r} passes through a symlink", target, file=file)
    if not path.is_file():
        raise _Stop(APPLY_FAILED, f"{file} isn't a file in the checkout", target, file=file)
    return path


def _read(path: Path, file: str, target: dict[str, Any]) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise _Stop(APPLY_FAILED, f"{file} isn't UTF-8 text", target, file=file) from None


def _edit(checkout: Path, edits: list[_Edit]) -> None:
    """Make each target's replacements on its line, in memory first: only when every value
    was found exactly once is any file written."""
    contents: dict[str, list[str]] = {}
    for edit in edits:
        if edit.file not in contents:
            contents[edit.file] = lines((checkout / edit.file).read_bytes().decode("utf-8"))
        numbered = contents[edit.file]
        for old, new in edit.replacements:
            pattern = re.compile(rf"(?<![{VERSION_CHAR}]){re.escape(old)}(?![{VERSION_CHAR}])")
            text = numbered[edit.line - 1]
            found = list(pattern.finditer(text))
            if len(found) != 1:
                how = "isn't" if not found else f"appears {len(found)} times"
                raise _Stop(
                    APPLY_FAILED,
                    f"{old} {how} on line {edit.line} of {edit.file}",
                    edit.target,
                    file=edit.file,
                    line=edit.line,
                )
            start, end = found[0].span()
            numbered[edit.line - 1] = text[:start] + new + text[end:]
    for file, numbered in contents.items():
        (checkout / file).write_bytes("".join(numbered).encode("utf-8"))


def _refresh(
    checkout: Path,
    edits: list[_Edit],
    planned: Plan,
    inventory: list[dict[str, Any]],
    nuget: list[Declared],
) -> list[dict[str, Any]]:
    """Refresh the lock files of every solution and module a change belongs to: restore, with
    the central raises an SDK raise forces (`nuget_apply.restore`), which it returns as derived
    targets, and the pins of the targets still short after it (`nuget_apply.pin`); then go mod
    tidy."""
    edited: list[nuget_apply.Place] = []
    modules: dict[str, _Edit] = {}
    for edit in edits:
        name = PurePosixPath(edit.file).name
        if name == "go.mod":
            modules.setdefault(str(PurePosixPath(edit.file).parent), edit)
        elif name.endswith(MSBUILD_SUFFIXES):
            edited.append(nuget_apply.Place(edit.file, edit.target["dependency"], edit.line))

    def move(derived: list[dict[str, Any]], behind: dict[str, Any]) -> None:
        _move(checkout, derived, inventory, edits, behind)

    try:
        forced = nuget_apply.restore(checkout, edited, planned, nuget, move)
        nuget_apply.pin(checkout, planned)
    except nuget_apply.Failed as failed:
        target = {"dependency": failed.dependency}
        raise _Stop(APPLY_FAILED, str(failed), target, **failed.where) from None
    for module, edit in sorted(modules.items()):
        workdir = "/src" if module == "." else f"/src/{module}"
        setting = _go_toolchain(checkout, edit)
        _run(
            edit,
            f"go mod tidy in {module}",
            GO_IMAGE,
            workdir,
            checkout,
            {
                "GOPATH": f"{CONTAINER_TMP}/go",
                "GOCACHE": f"{CONTAINER_TMP}/gocache",
                "GOTOOLCHAIN": setting,
                "GOFLAGS": "-mod=mod",
            },
            "go",
            "mod",
            "tidy",
        )
    return forced


def _go_toolchain(checkout: Path, edit: _Edit) -> str:
    """The GOTOOLCHAIN for go mod tidy in the edited go.mod's module: what its go and toolchain
    lines ask for. Those lines are the base's or a target's, so each is accepted as it is."""
    try:
        directives = parse_go_mod_text((checkout / edit.file).read_text("utf-8"), edit.file)
    except (OSError, UnicodeDecodeError, Unavailable) as error:
        raise _Stop(
            APPLY_FAILED, f"{edit.file} can't be read: {error}", edit.target, file=edit.file
        ) from None
    found = {d: [v for k, v in directives.directives if k == d] for d in ("go", "toolchain")}
    if any(len(values) > 1 for values in found.values()):
        raise _Stop(
            APPLY_FAILED, f"{edit.file} gives a directive twice", edit.target, file=edit.file
        )
    go, line = (values[0] if values else None for values in found.values())
    accepted = {(d, v) for d, values in found.items() for v in values}
    chosen = gotoolchain.toolchain(go, line, accepted)
    if chosen.setting is None:
        raise _Stop(
            APPLY_FAILED,
            f"go mod tidy in {edit.file}: {chosen.refused}",
            edit.target,
            file=edit.file,
        )
    return chosen.setting


def _run(
    edit: _Edit,
    what: str,
    image: str,
    workdir: str,
    checkout: Path,
    env: dict[str, str],
    *command: str,
) -> None:
    try:
        container(image, workdir, checkout, env, *command)
    except NativeError as error:
        raise _Stop(
            APPLY_FAILED, f"{what} failed: {error}", edit.target, file=edit.file, line=edit.line
        ) from None
    except OSError as error:
        # The container runtime itself couldn't start, such as one that isn't installed.
        raise _Stop(
            APPLY_FAILED,
            f"{what} couldn't start: {error.strerror or error}",
            edit.target,
            file=edit.file,
            line=edit.line,
        ) from None


def _reset(checkout: Path) -> None:
    """Put the checkout back to its commit, so a unit that failed leaves nothing behind.
    Raises BranchError when git can't, since the checkout's state is then unknown."""
    try:
        _git("reset", "--quiet", "--hard", cwd=checkout)
        _git("clean", "--quiet", "-ffdx", cwd=checkout)
    except SubjectError as error:
        raise BranchError(f"can't reset the checkout: {error}") from error
