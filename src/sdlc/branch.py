"""A unit's branch: read what the fork's branch records, decide whether to rebuild it, and
commit each step of a change with the trailers that record it.

The branch is the state (design decision 2). Every step commit carries an `Sdlc-Step`
trailer describing that step, and the `Sdlc-Base`, `Sdlc-Targets` and `Sdlc-Repair` trailers
of the change as it stands after it; the branch's last commit is the one that counts. Each
value is one line of JSON with only ASCII, so text from upstream, such as a version string,
can't add a line or a trailer of its own.

A branch whose trailers can't be read is rebuilt, never trusted, and a fork that can't be
reached is an error, never "no branch", so a repair already made is never forgotten silently.
Nothing here pushes; the work happens in a disposable checkout of the scanned commit.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from sdlc.prepare_record import schema
from sdlc.subject import COMMIT, SubjectError, _git

BASE = "Sdlc-Base"
TARGETS = "Sdlc-Targets"
REPAIR = "Sdlc-Repair"
STEP = "Sdlc-Step"
KEYS = (BASE, TARGETS, REPAIR, STEP)

# The system's own commit identity: no person's name or address.
IDENTITY = ("sdlc", "sdlc@noreply.invalid")
TARGET_FIELDS = ("dependency", "current", "version")

# Where the fork's branch is fetched to in the checkout, apart from the branch being built.
FORK_REF = "refs/sdlc-fork/"


class BranchError(Exception):
    """The fork's branch can't be read, or a step can't be committed."""


@dataclass(frozen=True)
class Found:
    """A branch whose trailers could all be read."""

    commit: str
    base: str
    targets: list[dict[str, Any]]
    repair: bool
    steps: list[dict[str, Any]]  # oldest first, as record steps with this_run false


@dataclass(frozen=True)
class Unreadable:
    """A branch exists, but what it records can't be read."""

    commit: str
    why: str


@dataclass(frozen=True)
class Decision:
    rebuild: bool
    reason: str


def branch_name(unit_name: str) -> str:
    return f"sdlc/{unit_name}"


def canonical_targets(targets: list[dict[str, Any]]) -> str:
    """The targets as one line, the same for the same targets whatever their order or extra
    fields, so that comparing two of them is exact."""
    kept = [{field: t[field] for field in TARGET_FIELDS} for t in targets]
    kept.sort(key=lambda t: (t["dependency"], t["current"] or "", t["version"]))
    return _line(kept)


def _line(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def message(
    subject: str, step: dict[str, Any], base: str, targets: list[dict[str, Any]], repair: bool
) -> str:
    """A step commit's message: a subject line, then the trailers."""
    recorded = {k: v for k, v in step.items() if k != "this_run"}
    trailers = [
        f"{BASE}: {base}",
        f"{TARGETS}: {canonical_targets(targets)}",
        f"{REPAIR}: {'true' if repair else 'false'}",
        f"{STEP}: {_line(recorded)}",
    ]
    return f"{subject.splitlines()[0] if subject else 'sdlc step'}\n\n" + "\n".join(trailers)


def parse(text: str) -> dict[str, Any]:
    """The trailers of a step commit's message, checked. Raises ValueError on anything that
    isn't exactly what message() writes."""
    paragraphs = [p for p in text.strip().split("\n\n") if p.strip()]
    if len(paragraphs) < 2:
        raise ValueError("no trailers")
    values: dict[str, str] = {}
    for line in paragraphs[-1].splitlines():
        key, sep, value = line.partition(": ")
        if not sep or key not in KEYS:
            raise ValueError(f"not an sdlc trailer: {line[:80]!r}")
        if key in values:
            raise ValueError(f"{key} appears twice")
        values[key] = value.strip()
    missing = [k for k in KEYS if k not in values]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")

    if not COMMIT.match(values[BASE]):
        raise ValueError(f"{BASE} is not a commit")
    if values[REPAIR] not in ("true", "false"):
        raise ValueError(f"{REPAIR} is neither true nor false")
    targets = _json(values[TARGETS], TARGETS)
    if not _valid(targets, "targets") or any(set(t) != set(TARGET_FIELDS) for t in targets):
        raise ValueError(f"{TARGETS} doesn't hold targets")
    step = _json(values[STEP], STEP)
    if not isinstance(step, dict) or "this_run" in step:
        raise ValueError(f"{STEP} doesn't hold a step")
    step = step | {"this_run": False}
    if not _valid(step, "step"):
        raise ValueError(f"{STEP} doesn't hold a step")
    return {
        "base": values[BASE],
        "targets": targets,
        "repair": values[REPAIR] == "true",
        "step": step,
    }


def _json(text: str, key: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as error:
        raise ValueError(f"{key} isn't JSON") from error


def _valid(value: Any, definition: str) -> bool:
    record = schema()
    check = {
        "$schema": record["$schema"],
        "$defs": record["$defs"],
        "$ref": f"#/$defs/{definition}",
    }
    return Draft202012Validator(check).is_valid(value)


def read(checkout: Path, fork_url: str, unit_name: str) -> Found | Unreadable | None:
    """Fetch the unit's branch from the fork into the checkout, read-only, and read it.

    None when the fork has no such branch. Raises BranchError when the fork can't be read."""
    name = branch_name(unit_name)
    try:
        listing = _git("ls-remote", fork_url, f"refs/heads/{name}", cwd=checkout)
        if not listing.strip():
            return None
        ref = FORK_REF + unit_name
        _git("fetch", "--quiet", "--no-tags", fork_url, f"+refs/heads/{name}:{ref}", cwd=checkout)
        tip = _git("rev-parse", f"{ref}^{{commit}}", cwd=checkout).strip()
    except SubjectError as error:
        raise BranchError(f"can't read {name} from the fork: {error}") from error

    try:
        last = parse(_git("log", "-1", "--format=%B", tip, cwd=checkout))
        base = last["base"]
        if not _ok(checkout, "cat-file", "-e", f"{base}^{{commit}}"):
            raise ValueError(f"{BASE} {base} isn't in the branch's history")
        if not _ok(checkout, "merge-base", "--is-ancestor", base, tip):
            raise ValueError(f"{BASE} {base} isn't an ancestor of the branch")
        if _git("rev-list", "--merges", f"{base}..{tip}", cwd=checkout).strip():
            raise ValueError("the branch has a merge commit")
        commits = _git("rev-list", "--reverse", f"{base}..{tip}", cwd=checkout).split()
        steps = []
        for commit in commits:
            parsed = parse(_git("log", "-1", "--format=%B", commit, cwd=checkout))
            if parsed["base"] != base:
                raise ValueError(f"commit {commit[:12]} names another base")
            steps.append(parsed["step"])
    except (ValueError, SubjectError) as error:
        return Unreadable(tip, str(error))
    return Found(tip, base, last["targets"], last["repair"], steps)


def _ok(checkout: Path, *args: str) -> bool:
    try:
        _git(*args, cwd=checkout)
    except SubjectError:
        return False
    return True


def decide(
    existing: Found | Unreadable | None, scanned: str, targets: list[dict[str, Any]]
) -> Decision:
    """Keep the branch only when it was built on the scanned commit for the same targets."""
    if existing is None:
        return Decision(True, "the fork has no branch for the unit")
    if isinstance(existing, Unreadable):
        return Decision(True, f"the branch's trailers can't be read: {existing.why}")
    if existing.base != scanned:
        return Decision(True, f"the branch was built on {existing.base}, not {scanned}")
    if canonical_targets(existing.targets) != canonical_targets(targets):
        return Decision(True, "the branch has other targets")
    return Decision(False, "the branch was built on the scanned commit for the same targets")


def start(checkout: Path, unit_name: str, at: str) -> None:
    """Check out the unit's branch, created afresh at a commit: the scanned commit for a
    rebuild, or the fork's tip to add a repair."""
    _git("checkout", "--quiet", "--force", "-B", branch_name(unit_name), at, cwd=checkout)
    _git("clean", "--quiet", "-ffdx", cwd=checkout)


def commit_step(
    checkout: Path,
    subject: str,
    step: dict[str, Any],
    base: str,
    targets: list[dict[str, Any]],
    repair: bool,
) -> dict[str, Any]:
    """Commit every change in the checkout as one step, and return the step as the record
    lists it: with the files it changed, taken this run. Raises BranchError when nothing
    changed."""
    try:
        _git("add", "--all", cwd=checkout)
        changed = _git("diff", "--cached", "--name-only", "-z", cwd=checkout).split("\0")
        changed = sorted(path for path in changed if path)
        if not changed:
            raise BranchError("the step changed nothing")
        full = {k: v for k, v in step.items() if k != "this_run"} | {"changed_files": changed}
        name, email = IDENTITY
        identity = {
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email,
        }
        _git(
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            "commit",
            "--quiet",
            "--no-verify",
            "--cleanup=verbatim",
            "-m",
            message(subject, full, base, targets, repair),
            cwd=checkout,
            env=identity,
        )
    except SubjectError as error:
        raise BranchError(f"can't commit the step: {error}") from error
    return full | {"this_run": True}
