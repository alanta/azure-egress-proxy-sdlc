"""A unit's branch: read what the fork's branch records, decide whether to rebuild it, and
commit each step of a change with the trailers that record it.

The branch is the state (design decision 2). Every step commit carries an `Sdlc-Step`
trailer describing that step, and the `Sdlc-Base`, `Sdlc-Targets`, `Sdlc-Reasons` and
`Sdlc-Repair` trailers of the change as it stands after it. The reasons let a later run tell a
batch unit's branch from another's once the unit is no longer selected. Each value is one line
of JSON with only ASCII, so text from upstream, such as a version string, can't add a line or
a trailer of its own. The files a step changed are read from its commit, never from its
trailer.

A step whose `failed` is set is a marker (`commit_marker`): an empty commit that remembers an
agent attempt that failed, in the system's own words, so a later run with the same base and
targets doesn't attempt it again. Its tree is its parent's, so nothing unchecked is ever
pushed, and it is the branch's last commit: a failed apply is the branch's only step, and a
failed repair sits on the change it tried to repair, with `Sdlc-Repair: true`. Its subject line
ends in `[skip ci]`, which GitHub honours for `push` and `pull_request`, so a marker pushed on
top of a PR's change doesn't start the subject's CI again; the PR's CI is read on the change
below it (`Found.change`). A marker without it, as earlier runs wrote, is read all the same.

A branch is only trusted when it is exactly what commit_step and commit_marker build: a line
of step commits on its base, all naming the same base and targets, with steps that follow the
record's rules, each trailer in its canonical form. Anything else is unreadable and rebuilt.
A fork that can't be reached is an error, never "no branch", so a repair already made, or an
attempt that failed, is never forgotten silently. Nothing here pushes; the work happens in a
disposable checkout of the scanned commit.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from sdlc.prepare_record import TARGET_FIELDS, canonical_targets, schema, step_problems
from sdlc.selection import REASONS as REASON_VALUES
from sdlc.subject import COMMIT, SubjectError, _git

BASE = "Sdlc-Base"
TARGETS = "Sdlc-Targets"
REASONS = "Sdlc-Reasons"
REPAIR = "Sdlc-Repair"
STEP = "Sdlc-Step"
KEYS = (BASE, TARGETS, REASONS, REPAIR, STEP)

# Step fields the trailer doesn't hold: whether this run took it, the files it changed, which
# come from the commit itself, what the sandbox's proxy refused the agent, which is the agent's
# text and stays in the run's record, and the budget this run gave the step.
DERIVED = ("this_run", "changed_files", "refused_hosts", "budget_usd")

# The system's own commit identity: no person's name or address.
IDENTITY = ("sdlc", "sdlc@noreply.invalid")

# Where the fork's branch is fetched to in the checkout, apart from the branch being built.
FORK_REF = "refs/sdlc-fork/"
# Where a closed PR's head is fetched to in the checkout.
CLOSED_REF = "refs/sdlc-closed/"
# What a marker's subject line ends in, so that GitHub doesn't start CI for it.
SKIP_CI = "[skip ci]"


class BranchError(Exception):
    """The fork's branch can't be read, or a step can't be committed."""


@dataclass(frozen=True)
class Found:
    """A branch whose trailers could all be read."""

    commit: str
    base: str
    targets: list[dict[str, Any]]
    reasons: list[str]  # the unit's reasons, in the selection's order
    repair: bool
    steps: list[dict[str, Any]]  # oldest first, as record steps with this_run false
    below_marker: str = ""  # the commit below the tip, when the tip is a marker

    @property
    def failed(self) -> str | None:
        """How the attempt its marker remembers failed, when its last commit is a marker."""
        return self.steps[-1].get("failed")

    @property
    def change(self) -> str:
        """The branch's change: its last commit that isn't a marker, whose CI the PR shows. A
        marker is the branch's last commit, and empty, so this is the commit below it; for a
        failed apply's marker, which is the only step, that is the base."""
        return self.below_marker if self.failed is not None else self.commit


@dataclass(frozen=True)
class Unreadable:
    """A branch exists, but what it records can't be read or isn't consistent."""

    commit: str
    why: str


@dataclass(frozen=True)
class Decision:
    rebuild: bool
    reason: str


def branch_name(unit_name: str) -> str:
    """sdlc/<unit name>, for a name the prepare record accepts. Raises ValueError otherwise."""
    if not _valid(unit_name, "unit_name"):
        raise ValueError(f"not a unit name: {unit_name!r}")
    return f"sdlc/{unit_name}"


def _line(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def canonical_reasons(reasons: list[str]) -> list[str]:
    """The reasons in the selection's order, each once. Raises ValueError on any other."""
    if not reasons or any(r not in REASON_VALUES for r in reasons):
        raise ValueError(f"not a unit's reasons: {reasons!r}")
    return [r for r in REASON_VALUES if r in reasons]


def message(
    subject: str,
    step: dict[str, Any],
    base: str,
    targets: list[dict[str, Any]],
    repair: bool,
    *,
    reasons: list[str],
) -> str:
    """A step commit's message: a subject line, then the trailers."""
    recorded = {k: v for k, v in step.items() if k not in DERIVED}
    trailers = [
        f"{BASE}: {base}",
        f"{TARGETS}: {canonical_targets(targets)}",
        f"{REASONS}: {_line(canonical_reasons(reasons))}",
        f"{REPAIR}: {'true' if repair else 'false'}",
        f"{STEP}: {_line(recorded)}",
    ]
    first = subject.splitlines()[0] if subject.strip() else "sdlc step"
    return f"{first}\n\n" + "\n".join(trailers)


def parse(text: str) -> dict[str, Any]:
    """The trailers of a step commit's message, checked as far as the message allows; the
    step lacks its changed files. Raises ValueError on anything message() doesn't write."""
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
    if canonical_targets(targets) != values[TARGETS]:
        raise ValueError(f"{TARGETS} isn't in canonical form")
    reasons = _json(values[REASONS], REASONS)
    if (
        not isinstance(reasons, list)
        or not all(isinstance(r, str) for r in reasons)
        or _line(canonical_reasons(reasons)) != values[REASONS]
    ):
        raise ValueError(f"{REASONS} doesn't hold a unit's reasons in canonical form")
    step = _json(values[STEP], STEP)
    if not isinstance(step, dict) or any(k in step for k in DERIVED):
        raise ValueError(f"{STEP} doesn't hold a step")
    if _line(step) != values[STEP]:
        raise ValueError(f"{STEP} isn't in canonical form")
    return {
        "base": values[BASE],
        "targets": targets,
        "reasons": reasons,
        "repair": values[REPAIR] == "true",
        "step": step,
    }


def _json(text: str, key: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as error:
        raise ValueError(f"{key} isn't JSON") from error


@cache
def _validator(definition: str) -> Draft202012Validator:
    record = schema()
    return Draft202012Validator(
        {"$schema": record["$schema"], "$defs": record["$defs"], "$ref": f"#/$defs/{definition}"}
    )


def _valid(value: Any, definition: str) -> bool:
    return _validator(definition).is_valid(value)


def fork_head(checkout: Path, fork_url: str, ref: str) -> str | None:
    """The head of a branch on the fork, as `ls-remote` lists it; None when it has no such
    branch. Raises SubjectError when the fork can't be read."""
    wanted = f"refs/heads/{ref}"
    listing = _git("ls-remote", fork_url, wanted, cwd=checkout)
    # ls-remote matches the pattern's tail, so refs/heads/x/<ref> would match too.
    heads = [line.split("\t")[0] for line in listing.splitlines() if line.split("\t")[-1] == wanted]
    return heads[0] if heads else None


def read(checkout: Path, fork_url: str, unit_name: str) -> Found | Unreadable | None:
    """Fetch the unit's branch from the fork into the checkout, read-only, and read it.

    None when the fork has no such branch. Raises BranchError when the fork can't be read."""
    name = branch_name(unit_name)
    wanted = f"refs/heads/{name}"
    try:
        if fork_head(checkout, fork_url, name) is None:
            return None
        ref = FORK_REF + unit_name
        _git("fetch", "--quiet", "--no-tags", fork_url, f"+{wanted}:{ref}", cwd=checkout)
        tip = _git("rev-parse", f"{ref}^{{commit}}", cwd=checkout).strip()
    except SubjectError as error:
        raise BranchError(f"can't read {name} from the fork: {error}") from error

    try:
        return _found(checkout, tip)
    except (ValueError, SubjectError) as error:
        return Unreadable(tip, str(error))


def read_pr_head(checkout: Path, subject_url: str, number: int, head: str) -> Found | Unreadable:
    """Fetch a PR's head from the subject, as `refs/pull/<number>/head`, which still holds a
    closed PR's head once its branch on the fork moved or is gone, and read it as a branch.

    Unreadable when the commit fetched isn't `head`, the head GitHub gave for the PR. Raises
    BranchError when it can't be fetched."""
    if not COMMIT.match(head) or number < 1:
        raise BranchError("not a PR's number and head commit")
    ref = f"{CLOSED_REF}{number}"
    try:
        _git(
            "fetch",
            "--quiet",
            "--no-tags",
            subject_url,
            f"+refs/pull/{number}/head:{ref}",
            cwd=checkout,
        )
        tip = _git("rev-parse", f"{ref}^{{commit}}", cwd=checkout).strip()
    except SubjectError as error:
        raise BranchError(f"can't read the head of PR #{number}: {error}") from error
    if tip != head:
        return Unreadable(tip, f"PR #{number}'s head is {tip}, not {head} as GitHub said")
    try:
        return _found(checkout, tip)
    except (ValueError, SubjectError) as error:
        return Unreadable(tip, str(error))


def _found(checkout: Path, tip: str) -> Found:
    last = parse(_message(checkout, tip))
    base = last["base"]
    if not _ok(checkout, "cat-file", "-e", f"{base}^{{commit}}"):
        raise ValueError(f"{BASE} {base} isn't in the branch's history")
    if base == tip or not _ok(checkout, "merge-base", "--is-ancestor", base, tip):
        raise ValueError(f"{BASE} {base} isn't an ancestor of the branch")
    if _git("rev-list", "--merges", f"{base}..{tip}", cwd=checkout).strip():
        raise ValueError("the branch has a merge commit")
    # With no merges, the commits after the base are one line from it to the tip.
    commits = _git("rev-list", "--reverse", f"{base}..{tip}", cwd=checkout).split()
    if _git("rev-parse", f"{commits[0]}^", cwd=checkout).strip() != base:
        raise ValueError("the branch doesn't start at its base")

    targets = canonical_targets(last["targets"])
    steps = []
    for commit in commits:
        short = commit[:12]
        parsed = parse(_message(checkout, commit))
        if parsed["base"] != base:
            raise ValueError(f"commit {short} names another base")
        if canonical_targets(parsed["targets"]) != targets:
            raise ValueError(f"commit {short} names other targets")
        if parsed["reasons"] != last["reasons"]:
            raise ValueError(f"commit {short} names other reasons")
        step = parsed["step"] | {"this_run": False, "changed_files": _changed(checkout, commit)}
        if not _valid(step, "step"):
            raise ValueError(f"commit {short} doesn't hold a step")
        if "failed" in step:
            if commit != tip:
                raise ValueError(f"commit {short} is a marker, yet not the branch's last")
            if _tree(checkout, commit) != _tree(checkout, f"{commit}^"):
                raise ValueError(f"commit {short} is a marker, yet it changes files")
        elif not step["changed_files"]:
            raise ValueError(f"commit {short} changes nothing, yet it isn't a marker")
        steps.append(step)
        if parsed["repair"] != any(s.get("role") == "repair" for s in steps):
            raise ValueError(f"commit {short}: {REPAIR} disagrees with its steps")
    if steps[0].get("role", "apply") != "apply":
        raise ValueError("the branch's first step isn't an apply")
    problems = step_problems(steps, "steps")
    if problems:
        raise ValueError("; ".join(problems))
    below = _git("rev-parse", f"{tip}^", cwd=checkout).strip() if "failed" in steps[-1] else ""
    return Found(tip, base, last["targets"], last["reasons"], last["repair"], steps, below)


def _tree(checkout: Path, commit: str) -> str:
    return _git("rev-parse", f"{commit}^{{tree}}", cwd=checkout).strip()


def _message(checkout: Path, commit: str) -> str:
    return _git("log", "-1", "--format=%B", commit, cwd=checkout)


def _changed(checkout: Path, commit: str) -> list[str]:
    out = _git(
        "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", f"{commit}^", commit, cwd=checkout
    )
    return sorted(path for path in out.split("\0") if path)


def _ok(checkout: Path, *args: str) -> bool:
    try:
        _git(*args, cwd=checkout)
    except SubjectError:
        return False
    return True


def decide(
    existing: Found | Unreadable | None,
    scanned: str,
    targets: list[dict[str, Any]],
    reasons: list[str],
) -> Decision:
    """Keep the branch only when it was built on the scanned commit for the same targets and
    reasons."""
    if existing is None:
        return Decision(True, "the fork has no branch for the unit")
    if isinstance(existing, Unreadable):
        return Decision(True, f"the branch can't be read: {existing.why}")
    if existing.base != scanned:
        return Decision(True, f"the branch was built on {existing.base}, not {scanned}")
    if canonical_targets(existing.targets) != canonical_targets(targets):
        return Decision(True, "the branch has other targets")
    if existing.reasons != canonical_reasons(reasons):
        return Decision(True, "the branch records other reasons")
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
    *,
    reasons: list[str],
) -> dict[str, Any]:
    """Commit every change in the checkout as one step, and return the step as the record
    lists it: with the files it changed, taken this run. Raises BranchError when nothing
    changed or the step isn't one the record accepts."""
    kept = [{f: t.get(f) for f in TARGET_FIELDS} for t in targets]
    try:
        canonical_reasons(reasons)
    except ValueError as error:
        raise BranchError(str(error)) from error
    if not COMMIT.match(base) or not _valid(kept, "targets"):
        raise BranchError("the step needs a commit as its base and the unit's targets")
    return _commit_all(
        checkout, step, lambda full: message(subject, full, base, targets, repair, reasons=reasons)
    )


def commit_unstamped(checkout: Path, subject: str, step: dict[str, Any]) -> dict[str, Any]:
    """Commit every change in the checkout as one step with a subject line and no trailers,
    for the integration's repair, which has no targets and which the host stamps with the
    integration branch's trailers right after its check (`integration_branch.stamp`). Returns
    the step as the record lists it. Raises BranchError when nothing changed or the step isn't
    one the record accepts."""
    return _commit_all(checkout, step, lambda full: subject)


def _commit_all(
    checkout: Path, step: dict[str, Any], text: Callable[[dict[str, Any]], str]
) -> dict[str, Any]:
    """Commit every change in the checkout with the message `text` gives for the step as the
    record lists it, and return that step."""
    try:
        _git("add", "--all", cwd=checkout)
        # Without rename detection, a moved file lists both its old and its new path, as
        # _changed and the check list it.
        out = _git("diff", "--cached", "--name-only", "--no-renames", "-z", cwd=checkout)
        changed = sorted(path for path in out.split("\0") if path)
        if not changed:
            raise BranchError("the step changed nothing")
        full = {k: v for k, v in step.items() if k not in DERIVED}
        full |= {"this_run": True, "changed_files": changed}
        if not _valid(full, "step"):
            raise BranchError(f"not a step the prepare record accepts: {_line(step)[:200]}")
        name, email = IDENTITY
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
            text(full),
            cwd=checkout,
            env={
                "GIT_AUTHOR_NAME": name,
                "GIT_AUTHOR_EMAIL": email,
                "GIT_COMMITTER_NAME": name,
                "GIT_COMMITTER_EMAIL": email,
            },
        )
    except SubjectError as error:
        raise BranchError(f"can't commit the step: {error}") from error
    return full


def commit_marker(
    checkout: Path,
    subject: str,
    step: dict[str, Any],
    base: str,
    targets: list[dict[str, Any]],
    repair: bool,
    *,
    reasons: list[str],
) -> str:
    """Commit a marker on the checkout's HEAD: an empty commit whose trailers remember an
    agent attempt that failed (`step`, with `failed` set), and return it. Its subject line ends
    in `[skip ci]`. The working tree is put back at HEAD first, so the marker's tree is HEAD's.
    Raises BranchError when the step isn't a failed attempt the record accepts, or git can't
    commit it."""
    try:
        canonical_reasons(reasons)
    except ValueError as error:
        raise BranchError(str(error)) from error
    kept = [{f: t.get(f) for f in TARGET_FIELDS} for t in targets]
    if not COMMIT.match(base) or not _valid(kept, "targets"):
        raise BranchError("the marker needs a commit as its base and the unit's targets")
    recorded = {k: v for k, v in step.items() if k not in DERIVED}
    if "failed" not in recorded or not _valid(
        recorded | {"this_run": True, "changed_files": []}, "step"
    ):
        raise BranchError("not a failed attempt the prepare record accepts")
    first = subject.splitlines()[0].strip() if subject.strip() else "Record a failed attempt"
    subject = f"{first} {SKIP_CI}"
    name, email = IDENTITY
    try:
        _git("reset", "--quiet", "--hard", cwd=checkout)
        _git("clean", "--quiet", "-ffdx", cwd=checkout)
        parent = _git("rev-parse", "HEAD", cwd=checkout).strip()
        _git(
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            "commit",
            "--quiet",
            "--no-verify",
            "--allow-empty",
            "--cleanup=verbatim",
            "-m",
            message(subject, recorded, base, targets, repair, reasons=reasons),
            cwd=checkout,
            env={
                "GIT_AUTHOR_NAME": name,
                "GIT_AUTHOR_EMAIL": email,
                "GIT_COMMITTER_NAME": name,
                "GIT_COMMITTER_EMAIL": email,
            },
        )
        marker = _git("rev-parse", "HEAD", cwd=checkout).strip()
        same = _tree(checkout, marker) == _tree(checkout, parent)
    except SubjectError as error:
        raise BranchError("can't commit the marker") from error
    if not same:
        raise BranchError("the marker's tree isn't its parent's")
    return marker
