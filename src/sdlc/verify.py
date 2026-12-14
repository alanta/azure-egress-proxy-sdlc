"""Verification: the system's own build of a checked change (design decisions 6 and 15).

After a change passes its check, before it joins the integration, the code verifies it itself,
in the sandbox image, without any credential, on a disposable copy of the change's tree. What
the agent ran in its own sandbox, and anything it said or wrote about it, counts for nothing:
the result comes only from the commands here.

What runs, for the paths changed since the commit the change was built on:
- **Go:** for each module whose `go.mod`, `go.sum` or `.go` files changed, in the module's
  directory: `go version`, `go mod tidy -diff`, `go build ./...` and `go vet ./...`, with
  `GOTOOLCHAIN` as `gotoolchain` sets it. A module asking for a release the check didn't accept
  runs nothing: its commands are unknown, and the record names the release.
- **.NET:** for each solution that holds a changed NuGet declaration, lock file, MSBuild input
  or C# file, found as the applier finds it (the nearest directory at or above the file that
  has one): `dotnet restore --locked-mode`, then `dotnet build --no-restore`.
- **The subject's declared checks** whose globs match a changed path, in the policy's order.
  Before a check runs, each of its arguments that names a regular file at the scanned commit is
  written into the tree from the scanned commit, so the check runs the maintainer's copy.

Each command runs as an argument list, never through a shell, in a container of its own, with
a time limit of 10 minutes, and 30 for the whole verification. The commands of one
verification share a home volume, so each module's downloads are made once.

A command passed (exit 0), failed (another exit), or is unknown (the container didn't run, a
time limit, the runtime failed), with the reason. A failed command keeps an excerpt of its
output: escape and control characters stripped, every withheld value redacted, the last 8,000
characters, and 32,000 for the verification. The proxy's refusals are read once it stopped:
a list, or None when its log couldn't be read. The verification failed when a command failed,
is unknown when none failed but one is unknown, the refusals are unknown, or it couldn't run,
and passed otherwise.
"""

import os
import re
import shutil
import stat
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from sdlc import gotoolchain, sandbox
from sdlc.apply import MSBUILD_SUFFIXES
from sdlc.check import Unavailable, parse_go_mod_text
from sdlc.sandbox import Result, SandboxError
from sdlc.subject import SubjectError, _git
from sdlc.verify_policy import Check, VerifyPolicy, blob_at

COMMAND_SECONDS = 600
TOTAL_SECONDS = 1800
EXCERPT = 8000
EXCERPTS = 32000
REASON = 1000
GO_VERSION_LINE = re.compile(r"^go version (go[0-9][0-9A-Za-z.+-]{0,40}) ", re.MULTILINE)
# Escape sequences, then every control character but a newline and a tab.
ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-_])")
CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
NUGET_NAMES = ("packages.lock.json",)


class Box(Protocol):
    """Where verification's commands run: the sandbox, or a fake in tests."""

    image: str  # pinned by digest

    def run(
        self,
        work: Path,
        command: list[str],
        *,
        directory: str,
        settings: dict[str, str],
        timeout: float,
    ) -> Result: ...

    def refused(self) -> list[str]: ...


BoxFactory = Callable[[Sequence[str]], AbstractContextManager[Box]]


@dataclass(frozen=True)
class Planned:
    """A command verification will run."""

    name: str
    command: tuple[str, ...]
    directory: str  # relative to the tree's root; "." for the root
    module: str | None = None  # the Go module it runs in
    check: Check | None = None  # the declared check it is
    after: str | None = None  # a command of the same solution that must pass first


@dataclass
class Verified:
    """The record's verification, and the tools of the image it ran in."""

    record: dict[str, Any]
    tools: list[dict[str, str]] = field(default_factory=list)


def changed_paths(checkout: Path, built_on: str) -> list[str]:
    """The paths the checkout's HEAD added, changed or removed since the commit it was built
    on, as git names them."""
    listed = _git("diff", "--name-only", "-z", "--no-renames", built_on, "HEAD", cwd=checkout)
    return sorted(p for p in listed.split("\0") if p)


def plan(
    changed: Iterable[str], tree: Path, policy: VerifyPolicy
) -> tuple[list[Planned], list[str]]:
    """The commands for the changed paths, and the problems that leave verification unknown."""
    planned: list[Planned] = []
    problems: list[str] = []
    changed = sorted(set(changed))
    modules = sorted({m for p in changed if _go_file(p) and (m := _module(tree, p)) is not None})
    for module in modules:
        planned.append(Planned("go version", ("go", "version"), module, module=module))
        planned.append(
            Planned("go mod tidy -diff", ("go", "mod", "tidy", "-diff"), module, module=module)
        )
        planned.append(Planned("go build", ("go", "build", "./..."), module, module=module))
        planned.append(Planned("go vet", ("go", "vet", "./..."), module, module=module))
    solutions: set[str] = set()
    for path in changed:
        if not _dotnet_file(path):
            continue
        found = _solutions(tree, path)
        if not found:
            problems.append(f"no solution at or above {path} to verify it with")
        solutions.update(found)
    for solution in sorted(solutions):
        restore = Planned("dotnet restore", ("dotnet", "restore", "--locked-mode", solution), ".")
        planned.append(restore)
        planned.append(
            Planned(
                "dotnet build",
                ("dotnet", "build", "--no-restore", solution),
                ".",
                after=" ".join(restore.command),
            )
        )
    for check in policy.checks:
        if any(check.matches(p) for p in changed):
            planned.append(Planned(check.name, check.run, check.directory or ".", check=check))
    return planned, problems


def _go_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return name in ("go.mod", "go.sum") or name.endswith(".go")


def _dotnet_file(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return name.endswith((*MSBUILD_SUFFIXES, ".cs")) or name in NUGET_NAMES


def _module(tree: Path, path: str) -> str | None:
    """The directory of the nearest go.mod at or above the path in the tree, if any."""
    directory = PurePosixPath(path).parent
    while True:
        if _regular(tree / directory / "go.mod"):
            return directory.as_posix()
        if directory == PurePosixPath("."):
            return None
        directory = directory.parent


def _solutions(tree: Path, path: str) -> list[str]:
    """The solutions in the nearest directory at or above the path that has any, as the
    applier finds them."""
    directory = PurePosixPath(path).parent
    while True:
        here = tree / directory
        found = sorted(
            (directory / p.name).as_posix()
            for p in [*_listed(here, "*.slnx"), *_listed(here, "*.sln")]
            if _regular(p)
        )
        if found:
            return found
        if directory == PurePosixPath("."):
            return []
        directory = directory.parent


def _listed(here: Path, pattern: str) -> list[Path]:
    if here.is_symlink() or not here.is_dir():
        return []
    return list(here.glob(pattern))


def _regular(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


@contextmanager
def disposable_tree(checkout: Path) -> Iterator[Path]:
    """A copy of the files git tracks at the checkout's HEAD, without `.git`, removed after."""
    if _git("status", "--porcelain", "--untracked-files=no", cwd=checkout).strip():
        raise SandboxError("the checkout differs from its commit")
    entries = _git("ls-files", "-z", "--stage", cwd=checkout).split("\0")
    with tempfile.TemporaryDirectory(prefix="sdlc-verify-") as directory:
        root = Path(directory) / "tree"
        root.mkdir()
        for entry in filter(None, entries):
            info, path = entry.split("\t", 1)
            mode = info.split(" ", 1)[0]
            if mode == "160000":
                continue  # a submodule's commit: nothing of it is in the checkout
            source, target = checkout / path, root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            if mode == "120000":
                os.symlink(os.readlink(source), target)
            else:
                shutil.copyfile(source, target, follow_symlinks=False)
                target.chmod(0o755 if mode == "100755" else 0o644)
        yield root


def _take_from_scanned(checkout: Path, scanned: str, tree: Path, check: Check) -> list[str]:
    """Write each file the check's arguments name at the scanned commit into the tree, from the
    scanned commit; return the paths written. Raises SandboxError when one can't be."""
    written = []
    base = PurePosixPath(check.directory or ".")
    for argument in check.run:
        path = _inside(base, argument)
        if path is None:
            continue
        try:
            found = blob_at(checkout, scanned, path)
        except SubjectError as error:
            raise SandboxError(f"can't read {path} at the scanned commit: {error}") from error
        if found is None:
            continue
        data, executable = found
        target = tree / path
        for parent in reversed(PurePosixPath(path).parents):
            here = tree / parent
            if here.is_symlink() or (here.exists() and not here.is_dir()):
                raise SandboxError(f"{parent} isn't a directory in the change's tree")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.exists():
            shutil.rmtree(target)
        target.write_bytes(data)
        target.chmod(0o755 if executable else 0o644)
        written.append(path)
    return written


def _inside(base: PurePosixPath, argument: str) -> str | None:
    """The argument as a path inside the tree, relative to the check's directory, or None."""
    if not argument or argument.startswith(("/", "-")) or "\\" in argument or "\0" in argument:
        return None
    parts = [*base.parts, *PurePosixPath(argument).parts]
    normal: list[str] = []
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not normal:
                return None
            normal.pop()
        else:
            normal.append(part)
    return "/".join(normal) or None


def toolchains(
    checkout: Path, tree: Path, built_on: str, modules: Iterable[str], raises: Iterable[dict]
) -> dict[str, gotoolchain.Toolchain]:
    """Each module's GOTOOLCHAIN: from its go.mod in the tree, given what the check accepted:
    the base's own go and toolchain lines, and the raises the check accepted."""
    raises = list(raises)
    chosen = {}
    for module in modules:
        file = "go.mod" if module == "." else f"{module}/go.mod"
        try:
            now = _directives((tree / file).read_text(encoding="utf-8"), file)
        except (OSError, UnicodeDecodeError, Unavailable) as error:
            chosen[module] = gotoolchain.Toolchain(None, f"{file} can't be read: {error}")
            continue
        accepted: set[tuple[str, str]] = set()
        try:
            base = _git("show", f"{built_on}:{file}", cwd=checkout)
            accepted.update((d, v) for d, values in _directives(base, file).items() for v in values)
        except (SubjectError, UnicodeDecodeError, Unavailable):
            pass  # no base go.mod: only the raises were accepted
        accepted.update(
            (r["directive"], r["to"]) for r in raises if r["file"] == file and r.get("to")
        )
        go, line = now.get("go", []), now.get("toolchain", [])
        if len(go) > 1 or len(line) > 1:
            chosen[module] = gotoolchain.Toolchain(None, f"{file} gives a directive twice")
            continue
        chosen[module] = gotoolchain.toolchain(
            go[0] if go else None, line[0] if line else None, accepted
        )
    return chosen


def _directives(text: str, file: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for keyword, value in parse_go_mod_text(text, file).directives:
        if keyword in ("go", "toolchain"):
            found.setdefault(keyword, []).append(value)
    return found


def clean(output: str, withheld: Iterable[str]) -> str:
    """Output as an excerpt may show it: escapes and control characters stripped, every
    withheld value redacted."""
    text = CONTROLS.sub("", ESCAPES.sub("", output))
    return sandbox.redact(text, withheld)


def verify(
    checkout: Path,
    *,
    built_on: str,
    scanned: str,
    policy: VerifyPolicy,
    raises: Iterable[dict] = (),
    withheld: Sequence[str] = (),
    box: BoxFactory | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Verified:
    """Verify the change at the checkout's HEAD, built on `built_on`, with the policy read from
    the scanned commit. `raises` are the directive raises the check accepted for the change;
    `withheld` the values never to show. The checkout must be clean."""
    factory = box or sandbox_box
    withheld = tuple(v for v in withheld if v)
    record: dict[str, Any] = {
        "result": "unknown",
        "image": "",
        "commands": [],
        "go": [],
        "refused_hosts": None,
    }
    try:
        changed = changed_paths(checkout, built_on)
    except SubjectError as error:
        return Verified(_unknown(record, f"the changed paths can't be read: {error}", withheld))
    started = clock()
    try:
        with disposable_tree(checkout) as tree, factory(withheld) as runner:
            record["image"] = runner.image
            planned, problems = plan(changed, tree, policy)
            chosen = toolchains(
                checkout, tree, built_on, sorted({p.module for p in planned if p.module}), raises
            )
            excerpts = 0
            passed: set[str] = set()
            for step in planned:
                entry, settings = _entry(step), {}
                if step.module is not None:
                    toolchain = chosen[step.module]
                    if toolchain.setting is None:
                        record["commands"].append(entry | _not_run(toolchain.refused))
                        continue
                    settings = {"GOTOOLCHAIN": toolchain.setting}
                if step.after is not None and step.after not in passed:
                    record["commands"].append(entry | _not_run(f"{step.after} didn't pass"))
                    continue
                left = TOTAL_SECONDS - (clock() - started)
                if left <= 0:
                    record["commands"].append(entry | _not_run("the verification's time ran out"))
                    continue
                if step.check is not None:
                    try:
                        _take_from_scanned(checkout, scanned, tree, step.check)
                    except (SandboxError, OSError) as error:
                        reason = f"the scanned commit's files couldn't be put in place: {error}"
                        record["commands"].append(entry | _not_run(reason))
                        continue
                began = clock()
                try:
                    ran = runner.run(
                        tree,
                        list(step.command),
                        directory=step.directory,
                        settings=settings,
                        timeout=min(COMMAND_SECONDS, left),
                    )
                except SandboxError as error:
                    record["commands"].append(
                        entry
                        | {"duration_s": _seconds(clock() - began)}
                        | _not_run(clean(str(error), withheld))
                    )
                    continue
                entry["duration_s"] = _seconds(clock() - began)
                entry["exit_code"] = ran.returncode
                if ran.returncode == 0:
                    entry["state"] = "passed"
                    passed.add(" ".join(step.command))
                    if step.command == ("go", "version"):
                        found = GO_VERSION_LINE.search(ran.stdout)
                        if found:
                            record["go"].append({"module": step.module, "version": found[1]})
                else:
                    entry["state"] = "failed"
                    output = clean(ran.stdout + ran.stderr, withheld)[-EXCERPT:]
                    output = output[len(output) - max(0, min(len(output), EXCERPTS - excerpts)) :]
                    entry["excerpt"] = output
                    excerpts += len(output)
                record["commands"].append(entry)
            try:
                record["refused_hosts"] = runner.refused()
            except SandboxError as error:
                problems.append(f"what the proxy refused is unknown: {error}")
            tools = list(getattr(runner, "tools", lambda: [])())
    except (SandboxError, OSError, SubjectError) as error:
        reason = f"verification couldn't run: {error}"
        return Verified(_unknown(record, reason, withheld))
    for module, toolchain in sorted(chosen.items()):
        if toolchain.setting is None:
            record["go"].append({"module": module, "refused": toolchain.refused})
    states = {c["state"] for c in record["commands"]}
    if "failed" in states:
        record["result"] = "failed"
    elif "unknown" in states or record["refused_hosts"] is None or problems:
        record["result"] = "unknown"
        if problems:
            record["reason"] = clean("; ".join(problems), withheld)[:REASON]
        elif record["refused_hosts"] is None:
            record["reason"] = "what the sandbox's proxy refused couldn't be read"
    else:
        record["result"] = "passed"
    return Verified(record, tools)


def _entry(step: Planned) -> dict[str, Any]:
    return {
        "name": step.name,
        "command": list(step.command),
        "directory": step.directory,
        "state": "unknown",
        "exit_code": None,
        "duration_s": 0,
    }


def _not_run(reason: str | None) -> dict[str, Any]:
    return {"state": "unknown", "exit_code": None, "reason": (reason or "not run")[:REASON]}


def _seconds(value: float) -> float:
    return round(max(0.0, value), 1)


def _unknown(record: dict[str, Any], reason: str, withheld: Sequence[str]) -> dict[str, Any]:
    return record | {"result": "unknown", "reason": clean(reason, withheld)[:REASON]}


class _SandboxBox:
    """The sandbox as verification uses it: no credential, a home volume shared by the
    verification's commands, and each command in a container of its own."""

    def __init__(self, box: sandbox.Sandbox, home: str) -> None:
        self._box = box
        self._home = home
        self.image = box.agent.pinned if box.agent else ""

    def run(
        self,
        work: Path,
        command: list[str],
        *,
        directory: str,
        settings: dict[str, str],
        timeout: float,
    ) -> Result:
        return self._box.run(
            work,
            command,
            token=None,
            timeout=timeout,
            settings=settings,
            directory=directory,
            home=self._home,
        )

    def refused(self) -> list[str]:
        return self._box.refused_when_stopped()

    def tools(self) -> list[dict[str, str]]:
        return self._box.tools()


@contextmanager
def sandbox_box(withheld: Sequence[str]) -> Iterator[Box]:
    """A sandbox of its own for one verification."""
    with sandbox.Sandbox() as box:
        box.withhold(withheld)
        yield _SandboxBox(box, box.volume())
