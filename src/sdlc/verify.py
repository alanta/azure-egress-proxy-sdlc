"""Verification: the system's own build of a checked change (design decisions 6 and 15).

After a change passes its check, before it joins the integration, the code verifies it itself,
in the sandbox image, without any credential, on a disposable copy of the change's tree. What
the agent ran in its own sandbox, and anything it said or wrote about it, counts for nothing:
the result comes only from the commands here.

What runs, for the paths changed since the commit the change was built on:
- **Go:** for each module with a changed `go.mod`, `go.sum`, `go.work`, `go.work.sum`, `.go`
  file or vendored file, in the module's directory: `go version`, `go mod tidy -diff`,
  `go build ./...` and `go vet ./...`, with `GOTOOLCHAIN` as `gotoolchain` sets it. A module
  asking for a release the check didn't accept runs nothing: its commands are unknown, and the
  record names why. A file's module is the nearest `go.mod` at or above it, else every module
  below its directory. A `go.work` or `go.work.sum` belongs to every module at or below its
  directory, and a vendored file counts only inside a module.
- **.NET:** for each solution that holds a changed MSBuild input (a project, `.props`,
  `.targets`, `.rsp`, a solution), lock file, `nuget.config`, `global.json` or source file
  (`.cs`, `.fs`, `.vb`), found as the applier finds it, the nearest directory at or above the
  file that has one, else every solution below it: `dotnet restore --locked-mode`, then, once
  it passed, `dotnet build --no-restore`.
- **The subject's declared checks** whose globs match a changed path, in the policy's order.

A changed file that should run a command, yet belongs to no module or solution, leaves the
verification unknown: nothing is taken as checked that wasn't.

Each command runs as an argument list, never through a shell, in a container of its own, with
a time limit of 10 minutes, and 30 for the whole verification. The Go and .NET commands share
the tree and one home volume, so each module's downloads are made once. Every Go command runs
before any .NET command: a Go command runs none of the change's code, while an MSBuild target
can write into the home, such as a `go` binary on the image's PATH. Each declared check
runs on a fresh copy of the tree with a fresh home volume, so nothing an earlier command ran,
such as an MSBuild target of the change or a package, can change what the check runs. Before it
runs, each of its arguments, or the value after an argument's `=`, that names a path is made
what the scanned commit has there: a regular file is written from the scanned commit, and a
file or directory the scanned commit doesn't have is removed. A directory of the scanned
commit is left as the change has it, if the change has a directory there, and a link or a
submodule at the scanned commit leaves the check unknown. So a check runs the maintainer's script,
whatever the change did to it. What the script itself reads, such as a module it imports, is the
change's: the agent's footprint keeps the agent away from it (decision 15).

A command passed (exit 0), failed (another exit), or is unknown (the container didn't run, a
time limit, the runtime failed), with the reason. A failed command keeps an excerpt of its
output: escape and control characters stripped, every withheld value redacted, the last 8,000
characters, and 32,000 for the verification. The proxy's refusals are read once it stopped:
a list, or None when its log couldn't be read. The verification failed when a command failed,
is unknown when none failed but one is unknown, the refusals are unknown, or it couldn't run,
and passed otherwise.
"""

import json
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
from sdlc.sandbox import Lingering, Result, SandboxError
from sdlc.subject import SubjectError, _git
from sdlc.verify_policy import Check, VerifyPolicy, entry_at

COMMAND_SECONDS = 600
TOTAL_SECONDS = 1800
EXCERPT = 8000
EXCERPTS = 32000
REASON = 1000
GO_VERSION_LINE = re.compile(r"^go version (go[0-9][0-9A-Za-z.+-]{0,40}) ", re.MULTILINE)
# Escape sequences, then every control character but a newline and a tab.
ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-_])")
CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
GO_NAMES = ("go.mod", "go.sum", "go.work", "go.work.sum")
DOTNET_NAMES = ("packages.lock.json", "nuget.config", "global.json")
DOTNET_SUFFIXES = (*MSBUILD_SUFFIXES, ".rsp", ".sln", ".slnx", ".cs", ".fs", ".vb")
# Directories the go command leaves out of a module's packages, searched for no module.
NOT_SEARCHED = ("testdata", "vendor", ".git")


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

    def fresh(self) -> "Box":
        """The same sandbox, with a fresh home volume for the commands run through it."""
        ...

    def refused(self) -> list[str]: ...

    def tools(self) -> list[dict[str, str]]: ...


BoxFactory = Callable[[Sequence[str]], AbstractContextManager[Box]]


@dataclass(frozen=True)
class Planned:
    """A command verification will run."""

    name: str
    command: tuple[str, ...]
    directory: str  # relative to the tree's root; "." for the root
    module: str | None = None  # the Go module it runs in
    check: Check | None = None  # the declared check it is
    after: int | None = None  # the planned command, by index, that must pass first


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
    """The commands for the changed paths, and the problems that leave verification unknown.
    Every Go command comes before any .NET command and any declared check (see above)."""
    planned: list[Planned] = []
    problems: list[str] = []
    changed = sorted(set(changed))
    modules: set[str] = set()
    solutions: set[str] = set()
    for path in changed:
        name = PurePosixPath(path).name
        if name in ("go.work", "go.work.sum"):
            # A workspace changes the build of each module it uses: every one below it.
            found = _here_and_below(tree, PurePosixPath(path).parent, ("go.mod",))
            if found:
                modules.update(str(PurePosixPath(f).parent) for f in found)
            elif _still_there(tree, path):
                problems.append(f"no Go module at or below {path} to verify it with")
        elif _vendored(path):
            # A vendored file only counts inside a module: elsewhere it isn't Go's.
            modules.update(str(PurePosixPath(f).parent) for f in _above(tree, path, ("go.mod",)))
        elif _go_file(path):
            found = _owners(tree, path, ("go.mod",))
            if found:
                modules.update(str(PurePosixPath(f).parent) for f in found)
            elif _still_there(tree, path):
                problems.append(f"no Go module at or above {path} to verify it with")
        if _dotnet_file(path):
            found = _owners(tree, path, ("*.slnx", "*.sln"))
            if found:
                solutions.update(found)
            elif _still_there(tree, path):
                problems.append(f"no solution at or above {path} to verify it with")
    for module in sorted(modules):
        for name, command in (
            ("go version", ("go", "version")),
            ("go mod tidy -diff", ("go", "mod", "tidy", "-diff")),
            ("go build", ("go", "build", "./...")),
            ("go vet", ("go", "vet", "./...")),
        ):
            planned.append(Planned(name, command, module, module=module))
    for solution in sorted(solutions):
        restore = ("dotnet", "restore", "--locked-mode", solution)
        planned.append(Planned("dotnet restore", restore, "."))
        planned.append(
            Planned(
                "dotnet build",
                ("dotnet", "build", "--no-restore", solution),
                ".",
                after=len(planned) - 1,
            )
        )
    for check in policy.checks:
        if any(check.matches(p) for p in changed):
            planned.append(Planned(check.name, check.run, check.directory or ".", check=check))
    return planned, problems


def _go_file(path: str) -> bool:
    pure = PurePosixPath(path)
    return pure.name in GO_NAMES or pure.suffix == ".go"


def _vendored(path: str) -> bool:
    return "vendor" in PurePosixPath(path).parts[:-1]


def _dotnet_file(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return name.endswith(DOTNET_SUFFIXES) or name in DOTNET_NAMES


def _still_there(tree: Path, path: str) -> bool:
    """Whether the changed path is in the tree, or is a removed go.mod whose directory still
    holds Go files: either way something is left that a command should judge."""
    if _lstat(tree, path) is not None:
        return True
    directory = PurePosixPath(path).parent
    here = tree / directory
    if PurePosixPath(path).name != "go.mod" or _linked(tree, directory.as_posix()):
        return False
    return here.is_dir() and any(p.suffix == ".go" for p in here.iterdir())


def _owners(tree: Path, path: str, patterns: tuple[str, ...]) -> list[str]:
    """The files matching the patterns in the nearest directory at or above the path that has
    any, else every one below the path's directory; relative to the tree, sorted."""
    return _above(tree, path, patterns) or _here_and_below(
        tree, PurePosixPath(path).parent, patterns
    )


def _above(tree: Path, path: str, patterns: tuple[str, ...]) -> list[str]:
    """The files matching the patterns in the nearest directory at or above the path that has
    any."""
    directory = PurePosixPath(path).parent
    while True:
        found = _matching(tree, directory, patterns)
        if found:
            return found
        if directory == PurePosixPath("."):
            return []
        directory = directory.parent


def _here_and_below(tree: Path, start: PurePosixPath, patterns: tuple[str, ...]) -> list[str]:
    """Every file matching the patterns in the directory or below it, but in a directory the
    go command leaves out, or past a link."""
    below: list[str] = []
    if _linked(tree, start.as_posix()) or not (tree / start).is_dir():
        return below
    for root, directories, names in os.walk(tree / start):
        here = PurePosixPath(Path(root).relative_to(tree).as_posix())
        directories[:] = sorted(
            d for d in directories if d not in NOT_SEARCHED and not (Path(root) / d).is_symlink()
        )
        below += _matching(tree, here, patterns, names)
    return sorted(below)


def _matching(
    tree: Path, directory: PurePosixPath, patterns: tuple[str, ...], names: list[str] | None = None
) -> list[str]:
    if names is None:
        if _linked(tree, directory.as_posix()) or not (tree / directory).is_dir():
            return []
        names = os.listdir(tree / directory)
    # Case aside, as `_dotnet_file` takes a solution's name.
    return sorted(
        (directory / name).as_posix()
        for name in names
        if any(PurePosixPath(name.lower()).match(p) for p in patterns)
        and _is_regular(tree, (directory / name).as_posix())
    )


def _linked(tree: Path, path: str) -> bool:
    """Whether any part of the path, inside the tree, is a link: the host never follows one."""
    parts = [p for p in PurePosixPath(path).parts if p != "."]
    return any((tree.joinpath(*parts[: i + 1])).is_symlink() for i in range(len(parts)))


def _lstat(tree: Path, path: str) -> os.stat_result | None:
    """The path's own status in the tree, or None when it isn't there or lies past a link."""
    parent = PurePosixPath(path).parent.as_posix()
    if parent != "." and _linked(tree, parent):
        return None
    try:
        return (tree / path).lstat()
    except OSError:
        return None


def _is_regular(tree: Path, path: str) -> bool:
    status = _lstat(tree, path)
    return status is not None and stat.S_ISREG(status.st_mode)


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


def _take_from_scanned(checkout: Path, scanned: str, tree: Path, check: Check) -> None:
    """Make each path the check's arguments name what the scanned commit has there. Raises
    SandboxError when one can't be."""
    base = PurePosixPath(check.directory or ".")
    for argument in check.run:
        for candidate in (argument, *argument.split("=", 1)[1:]):
            path = _inside(base, candidate)
            if path is None:
                continue
            try:
                found = entry_at(checkout, scanned, path)
            except SubjectError as error:
                raise SandboxError(f"can't read {path} at the scanned commit: {error}") from error
            parent = PurePosixPath(path).parent.as_posix()
            if parent != "." and _linked(tree, parent):
                raise SandboxError(f"{parent} is a link in the change's tree")
            status = _lstat(tree, path)
            if found == "tree":
                # A directory: the change's, as the check is meant to judge it, if it is one.
                if status is not None and not stat.S_ISDIR(status.st_mode):
                    raise SandboxError(f"{path} is a directory at the scanned commit, not here")
                continue
            if found is None:
                # The scanned commit has nothing there: neither has the tree the check runs on.
                if status is not None and stat.S_ISDIR(status.st_mode):
                    shutil.rmtree(tree / path)
                elif status is not None:
                    (tree / path).unlink()
                continue
            if found == "other":
                raise SandboxError(f"{path} is a link or a submodule at the scanned commit")
            data, executable = found
            if status is not None:
                if stat.S_ISDIR(status.st_mode):
                    shutil.rmtree(tree / path)
                else:
                    (tree / path).unlink()
            (tree / path).parent.mkdir(parents=True, exist_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            descriptor = os.open(tree / path, flags, 0o755 if executable else 0o644)
            with os.fdopen(descriptor, "wb") as written:
                written.write(data)


def _inside(base: PurePosixPath, argument: str) -> str | None:
    """The argument as a path inside the tree, relative to the check's directory, or None when
    it can't name one. The policy refuses `..` in an argument, so none is resolved here."""
    if not argument or argument.startswith(("/", "-")) or "\\" in argument or "\0" in argument:
        return None
    parts = [p for p in (*base.parts, *PurePosixPath(argument).parts) if p not in ("", ".")]
    if ".." in parts:
        return None
    return "/".join(parts) or None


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
            if not _is_regular(tree, file):
                raise OSError("not a regular file")
            now = _directives((tree / file).read_text(encoding="utf-8"), file)
        except (OSError, UnicodeDecodeError, Unavailable):
            # The file's own text isn't repeated: it is the change's.
            chosen[module] = gotoolchain.Toolchain(None, f"{file} can't be read")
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


@dataclass
class _Run:
    """One verification as it goes."""

    checkout: Path
    scanned: str
    withheld: tuple[str, ...]
    clock: Callable[[], float]
    commands: list[dict[str, Any]] = field(default_factory=list)
    go: list[dict[str, str]] = field(default_factory=list)
    excerpts: int = 0
    started: float = 0.0
    stopped: str | None = None  # why no further command may run

    def reason(self, text: str | None) -> str:
        return clean(text or "not run", self.withheld)[:REASON]

    def not_run(self, step: Planned, why: str | None) -> None:
        self.commands.append(_entry(step) | {"reason": self.reason(why)})

    def run(
        self, box: Box, tree: Path, step: Planned, settings: dict[str, str]
    ) -> dict[str, Any] | None:
        """Run one command and record it; the entry, or None when it didn't run."""
        if self.stopped is not None:
            self.not_run(step, self.stopped)
            return None
        left = TOTAL_SECONDS - (self.clock() - self.started)
        if left <= 0:
            self.not_run(step, "the verification's time ran out")
            return None
        entry = _entry(step)
        began = self.clock()
        try:
            ran = box.run(
                tree,
                list(step.command),
                directory=step.directory,
                settings=settings,
                timeout=min(COMMAND_SECONDS, left),
            )
        except SandboxError as error:
            if isinstance(error, Lingering):
                self.stopped = "a container of this verification may still be running"
            entry |= {"duration_s": _seconds(self.clock() - began)}
            entry["reason"] = self.reason(str(error))
            self.commands.append(entry)
            return None
        entry |= {"duration_s": _seconds(self.clock() - began), "exit_code": ran.returncode}
        if ran.returncode == 0:
            entry["state"] = "passed"
        else:
            output = clean(ran.stdout + ran.stderr, self.withheld)[-EXCERPT:]
            room = max(0, EXCERPTS - self.excerpts)
            output = output[len(output) - min(len(output), room) :]
            entry |= {"state": "failed", "excerpt": output}
            self.excerpts += len(output)
        self.commands.append(entry)
        return entry | {"stdout": ran.stdout}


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
    `withheld` the values never to show. The checkout must be clean. Nothing here takes what an
    agent said or wrote: the result comes from the commands alone."""
    factory = box or sandbox_box
    run = _Run(checkout, scanned, tuple(v for v in withheld if v), clock)
    record: dict[str, Any] = {"image": None, "refused_hosts": None}
    problems: list[str] = []
    tools: list[dict[str, str]] = []
    chosen: dict[str, gotoolchain.Toolchain] = {}
    try:
        changed = changed_paths(checkout, built_on)
        with disposable_tree(checkout) as tree, factory(run.withheld) as runner:
            record["image"] = runner.image or None
            run.started = clock()
            planned, problems = plan(changed, tree, policy)
            chosen = toolchains(
                checkout, tree, built_on, sorted({p.module for p in planned if p.module}), raises
            )
            passed: set[int] = set()
            for index, step in enumerate(planned):
                if step.check is not None:
                    continue
                settings: dict[str, str] = {}
                if step.module is not None:
                    toolchain = chosen[step.module]
                    if toolchain.setting is None:
                        run.not_run(step, toolchain.refused)
                        continue
                    settings = {"GOTOOLCHAIN": toolchain.setting}
                if step.after is not None and step.after not in passed:
                    run.not_run(step, f"{' '.join(planned[step.after].command)} didn't pass")
                    continue
                entry = run.run(runner, tree, step, settings)
                if entry is None or entry["state"] != "passed":
                    continue
                passed.add(index)
                if step.command == ("go", "version"):
                    _go_version(run, step, entry, settings["GOTOOLCHAIN"])
            for step in planned:
                if step.check is not None:
                    _declared(run, runner, step)
            try:
                record["refused_hosts"] = runner.refused()
            except SandboxError as error:
                problems.append(f"what the proxy refused is unknown: {error}")
            tools = list(runner.tools())
    except (SandboxError, OSError, SubjectError, ValueError) as error:
        problems.append(f"verification couldn't run: {error}")
    for module, toolchain in sorted(chosen.items()):
        if toolchain.setting is None:
            run.go.append({"module": module, "refused": run.reason(toolchain.refused)})
    record |= {"commands": run.commands, "go": sorted(run.go, key=lambda g: g["module"])}
    states = {c["state"] for c in run.commands}
    if "failed" in states:
        # A command that failed decides, whatever else went wrong.
        record["result"] = "failed"
    elif (
        "unknown" in states
        or record["refused_hosts"] is None
        or problems
        or (any("refused" in g for g in run.go))
    ):
        record["result"] = "unknown"
        if problems:
            record["reason"] = run.reason("; ".join(problems))
        elif record["refused_hosts"] is None:
            record["reason"] = "what the sandbox's proxy refused couldn't be read"
    else:
        record["result"] = "passed"
    order = ("result", "image", "commands", "go", "refused_hosts", "reason")
    return Verified({k: record[k] for k in order if k in record}, tools)


def _go_version(run: _Run, step: Planned, entry: dict[str, Any], setting: str) -> None:
    """The Go a module ran with, from its `go version`: one that can't be read, or isn't the
    release set, leaves the command unknown."""
    found = GO_VERSION_LINE.search(entry["stdout"])
    why = None
    if not found:
        why = "its output doesn't name a Go version"
    elif setting != gotoolchain.LOCAL and found[1] != setting:
        why = f"it ran {found[1]}, not {setting}"
    if why is not None:
        run.commands[-1] |= {"state": "unknown", "exit_code": None, "reason": run.reason(why)}
        return
    run.go.append({"module": step.module or ".", "version": found[1]})


def _declared(run: _Run, runner: Box, step: Planned) -> None:
    """A declared check, on a fresh copy of the change's tree with the scanned commit's files
    its arguments name, and a fresh home: nothing an earlier command ran reaches it."""
    if step.check is None:
        return
    if run.stopped is not None:
        run.not_run(step, run.stopped)
        return
    if TOTAL_SECONDS - (run.clock() - run.started) <= 0:
        run.not_run(step, "the verification's time ran out")
        return
    try:
        home = runner.fresh()
    except SandboxError as error:
        run.not_run(step, f"a fresh home couldn't be made: {error}")
        return
    recorded = len(run.commands)
    try:
        with disposable_tree(run.checkout) as fresh:
            _take_from_scanned(run.checkout, run.scanned, fresh, step.check)
            run.run(home, fresh, step, {})
    except (SandboxError, OSError, SubjectError, ValueError) as error:
        why = f"the scanned commit's files couldn't be put in place: {error}"
        if len(run.commands) == recorded:
            run.not_run(step, why)


def _entry(step: Planned) -> dict[str, Any]:
    return {
        "name": step.name,
        "command": list(step.command),
        "directory": step.directory,
        "state": "unknown",
        "exit_code": None,
        "duration_s": 0,
    }


def _seconds(value: float) -> float:
    return round(max(0.0, value), 1)


class _SandboxBox:
    """The sandbox as verification uses it: no credential, a home volume shared by the
    commands run through it, and each command in a container of its own."""

    def __init__(self, box: sandbox.Sandbox) -> None:
        self._box = box
        self._home = box.volume()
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

    def fresh(self) -> "_SandboxBox":
        return _SandboxBox(self._box)

    def refused(self) -> list[str]:
        return self._box.refused_when_stopped()

    def tools(self) -> list[dict[str, str]]:
        return self._box.tools()


# What Go's own tooling must be set to for a go.mod it downloads to be verified: the module
# proxy, the checksum database, and nothing left out of either or let through unverified.
GO_LOOKUP_ENV = {
    "GOPROXY": ("https://proxy.golang.org,direct", "https://proxy.golang.org"),
    "GOSUMDB": ("sum.golang.org",),
    "GONOSUMDB": ("",),
    "GONOPROXY": ("",),
    "GOPRIVATE": ("",),
    "GOINSECURE": ("",),
    "GOFLAGS": ("",),
}
# A module path and a version, as go.mod writes them, safe as one argument of the go command.
MODULE_PATH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._~/-]{0,250}", re.ASCII)
MODULE_VERSION = re.compile(r"v[0-9][0-9A-Za-z.+-]{0,127}", re.ASCII)
LOOKUP_SECONDS = 300


def go_mod_at(
    module: str,
    version: str,
    *,
    withheld: Sequence[str] = (),
    box: BoxFactory | None = None,
) -> str:
    """The go.mod of `module` at `version`, as `go mod download -json` fetches it in a sandbox
    of its own, without a credential, through the module proxy, verified against the checksum
    database. Raises Unavailable when it can't be read, or when Go's settings in the image
    would let it go unverified."""
    if not MODULE_PATH.fullmatch(module or "") or ".." in module.split("/"):
        raise Unavailable(f"not a module path to look up: {str(module)[:80]!r}")
    if not MODULE_VERSION.fullmatch(version or ""):
        raise Unavailable(f"not a module version to look up: {str(version)[:80]!r}")
    kept = tuple(v for v in withheld if v)
    where = f"{module}@{version}"
    try:
        with (
            tempfile.TemporaryDirectory(prefix="sdlc-gomod-") as work,
            (box or sandbox_box)(kept) as runner,
        ):

            def go(*command: str) -> str:
                ran = runner.run(
                    Path(work),
                    list(command),
                    directory=".",
                    settings={"GOTOOLCHAIN": "local"},
                    timeout=LOOKUP_SECONDS,
                )
                if ran.returncode != 0:
                    output = clean(ran.stderr or ran.stdout, kept).strip()[-REASON // 2 :]
                    raise Unavailable(f"{command[0]} exited {ran.returncode}: {output}")
                return ran.stdout

            env = _json_object(go("go", "env", "-json", "GOMODCACHE", *GO_LOOKUP_ENV))
            for name, allowed in GO_LOOKUP_ENV.items():
                if env.get(name) not in allowed:
                    raise Unavailable(f"Go's {name} in the sandbox wouldn't verify {where}")
            cache = env.get("GOMODCACHE")
            downloaded = _json_object(go("go", "mod", "download", "-json", where))
            if downloaded.get("Error"):
                raise Unavailable(clean(str(downloaded["Error"]), kept)[: REASON // 2])
            path = downloaded.get("GoMod")
            if (
                downloaded.get("Path") != module
                or downloaded.get("Version") != version
                or not str(downloaded.get("GoModSum", "")).startswith("h1:")
                or not isinstance(cache, str)
                or not cache.startswith("/")
                or not isinstance(path, str)
                or not path.startswith(f"{cache}/cache/download/")
                or not path.endswith(f"/@v/{version}.mod")
                or ".." in path.split("/")
            ):
                raise Unavailable(f"go mod download didn't report the verified go.mod of {where}")
            return go("cat", "--", path)
    except (SandboxError, OSError, Unavailable) as error:
        why = clean(str(error), kept)[: REASON // 2]
        raise Unavailable(f"the go.mod of {where} couldn't be read: {why}") from error


def _json_object(output: str) -> dict[str, Any]:
    try:
        found = json.loads(output)
    except ValueError as error:
        raise Unavailable("the go command's output isn't JSON") from error
    if not isinstance(found, dict):
        raise Unavailable("the go command's output isn't a JSON object")
    return found


@contextmanager
def sandbox_box(withheld: Sequence[str]) -> Iterator[Box]:
    """A sandbox of its own for one verification."""
    with sandbox.Sandbox() as box:
        box.withhold(withheld)
        yield _SandboxBox(box)
