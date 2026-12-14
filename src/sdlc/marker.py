"""A unit's marker: the empty commit on `sdlc/<unit>` that remembers why the unit was left out
or held (integrated-release, design decisions 3, 4 and 11).

`sdlc/<unit>` carries no change any more: only a marker, one empty commit on the scanned
commit, with the trailers of the integration branch's commits that say which change it is
about (`Sdlc-Unit`, `Sdlc-Base`, `Sdlc-Targets`, `Sdlc-Reasons`, `Sdlc-Repair`), and
`Sdlc-Marker`: the outcome it remembers (`apply_failed`, `check_failed`, `verify_failed`,
`ci_failed` with the checks the unit was blamed for, or `held` with the escalation's
category). Its subject line ends in `[skip ci]`, and nothing runs on a push to it.

A later run for the same scanned commit, targets and reasons finds the marker and doesn't
attempt the unit again: it records it as already attempted, or as held. A branch that isn't
exactly such a marker, such as a unit's branch from before the integration, is unreadable, and
the unit is attempted as if it had none; a marker the run pushes replaces it. A fork that can't
be reached is an error, never "no marker". Nothing here pushes.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sdlc import branch
from sdlc.branch import _json, _line, _message, _ok
from sdlc.integration_branch import UNIT, _valid
from sdlc.prepare_record import TARGET_FIELDS, canonical_targets
from sdlc.subject import COMMIT, SubjectError, _git

MARKER = "Sdlc-Marker"
KEYS = (UNIT, branch.BASE, branch.TARGETS, branch.REASONS, branch.REPAIR, MARKER)
OUTCOMES = ("apply_failed", "check_failed", "verify_failed", "ci_failed", "held")


class MarkerError(Exception):
    """The fork's marker branch can't be read, or a marker can't be committed."""


@dataclass(frozen=True)
class Marker:
    """A marker that could be read."""

    tip: str
    base: str  # the scanned commit it is about
    targets: list[dict[str, Any]]
    reasons: list[str]
    repair: bool
    outcome: str
    checks: list[str] | None = None  # for ci_failed
    category: str | None = None  # for held

    def matches(self, scanned: str, targets: list[dict[str, Any]], reasons: list[str]) -> bool:
        """Whether it is about the same scanned commit, targets and reasons."""
        return (
            self.base == scanned
            and canonical_targets(self.targets) == canonical_targets(targets)
            and self.reasons == branch.canonical_reasons(reasons)
        )

    def record(self) -> dict[str, Any]:
        """The marker as the prepare record lists one found from an earlier run."""
        found: dict[str, Any] = {"state": "found", "outcome": self.outcome, "repair": self.repair}
        if self.checks is not None:
            found["checks"] = self.checks
        if self.category is not None:
            found["category"] = self.category
        return found


@dataclass(frozen=True)
class Unreadable:
    """The branch exists, but it isn't a marker."""

    tip: str
    why: str


def _remembered(outcome: str, checks: list[str] | None, category: str | None) -> dict[str, Any]:
    """What `Sdlc-Marker` holds, checked against the record's marker."""
    value: dict[str, Any] = {"outcome": outcome}
    if checks is not None:
        value["checks"] = checks
    if category is not None:
        value["category"] = category
    if not _valid({"state": "found", "repair": False, **value}, "marker"):
        raise ValueError("not a marker the prepare record accepts")
    return value


def message(
    unit: str,
    base: str,
    targets: list[dict[str, Any]],
    reasons: list[str],
    repair: bool,
    outcome: str,
    checks: list[str] | None = None,
    category: str | None = None,
) -> str:
    """A marker's message: a subject line ending in `[skip ci]`, then the trailers. Raises
    ValueError on a value `parse` would refuse."""
    if "\n" in unit or not _valid(unit, "unit_name"):
        raise ValueError(f"not a unit name: {unit!r}")
    if not isinstance(base, str) or not COMMIT.match(base) or "\n" in base:
        raise ValueError("the base isn't a commit")
    kept = [{f: t.get(f) for f in TARGET_FIELDS} for t in targets]
    if not kept or not _valid(kept, "targets"):
        raise ValueError("not a unit's targets")
    remembered = _remembered(outcome, checks, category)
    trailers = [
        f"{UNIT}: {unit}",
        f"{branch.BASE}: {base}",
        f"{branch.TARGETS}: {canonical_targets(targets)}",
        f"{branch.REASONS}: {_line(branch.canonical_reasons(reasons))}",
        f"{branch.REPAIR}: {'true' if repair else 'false'}",
        f"{MARKER}: {_line(remembered)}",
    ]
    return f"Record why {unit} was left out {branch.SKIP_CI}\n\n" + "\n".join(trailers)


def parse(text: str) -> dict[str, Any]:
    """A marker's trailers. Raises ValueError on anything `message` doesn't write."""
    paragraphs = text.strip("\n").split("\n\n")
    if len(paragraphs) != 2 or "\n" in paragraphs[0]:
        raise ValueError("not a subject line and the trailers")
    lines = paragraphs[1].split("\n")
    values: dict[str, str] = {}
    for line in lines:
        key, sep, value = line.partition(": ")
        if not sep or key not in KEYS or key in values:
            raise ValueError(f"not a marker's trailer: {line[:80]!r}")
        values[key] = value
    if list(values) != list(KEYS):
        raise ValueError("not a marker's trailers in their order")
    targets = _json(values[branch.TARGETS], branch.TARGETS)
    reasons = _json(values[branch.REASONS], branch.REASONS)
    remembered = _json(values[MARKER], MARKER)
    if not isinstance(remembered, dict) or not isinstance(targets, list):
        raise ValueError("not a marker's values")
    try:
        text_again = message(
            values[UNIT],
            values[branch.BASE],
            targets,
            reasons,
            values[branch.REPAIR] == "true",
            remembered.get("outcome"),
            remembered.get("checks"),
            remembered.get("category"),
        )
    except (ValueError, TypeError, AttributeError) as error:
        raise ValueError(f"not a marker: {error}") from None
    if text_again != text.strip("\n") or values[branch.REPAIR] not in ("true", "false"):
        raise ValueError("not a marker in its canonical form")
    return {
        "unit": values[UNIT],
        "base": values[branch.BASE],
        "targets": targets,
        "reasons": reasons,
        "repair": values[branch.REPAIR] == "true",
        "outcome": remembered["outcome"],
        "checks": remembered.get("checks"),
        "category": remembered.get("category"),
    }


def read(checkout: Path, fork_url: str, unit: str) -> Marker | Unreadable | None:
    """Fetch `sdlc/<unit>` from the fork into the checkout, read-only, and read its marker.
    None when the fork has no such branch. Raises MarkerError when the fork can't be read."""
    name = branch.branch_name(unit)
    wanted = f"refs/heads/{name}"
    ref = branch.FORK_REF + unit
    try:
        listing = _git("ls-remote", fork_url, wanted, cwd=checkout)
        if not any(line.split("\t")[-1] == wanted for line in listing.splitlines()):
            return None
        _git("fetch", "--quiet", "--no-tags", fork_url, f"+{wanted}:{ref}", cwd=checkout)
        tip = _git("rev-parse", f"{ref}^{{commit}}", cwd=checkout).strip()
    except SubjectError as error:
        raise MarkerError(f"can't read {name} from the fork: {error}") from error
    try:
        parsed = parse(_message(checkout, tip))
        if parsed["unit"] != unit:
            raise ValueError("it names another unit")
        parents = _git("rev-list", "--parents", "-n", "1", tip, cwd=checkout).split()[1:]
        if parents != [parsed["base"]]:
            raise ValueError("it isn't one commit on the scanned commit it names")
        if not _ok(checkout, "diff", "--quiet", parsed["base"], tip):
            raise ValueError("it changes files")
    except (ValueError, SubjectError) as error:
        return Unreadable(tip, str(error))
    return Marker(
        tip,
        parsed["base"],
        parsed["targets"],
        parsed["reasons"],
        parsed["repair"],
        parsed["outcome"],
        parsed["checks"],
        parsed["category"],
    )


def commit(
    checkout: Path,
    unit: str,
    base: str,
    targets: list[dict[str, Any]],
    reasons: list[str],
    repair: bool,
    outcome: str,
    checks: list[str] | None = None,
    category: str | None = None,
) -> str:
    """Commit a marker on `base`, the scanned commit, on the checkout's `sdlc/<unit>`, and
    return it. The working tree is put back at `base` first, so the marker changes nothing.
    Raises MarkerError when the values aren't a marker the record accepts or git can't commit
    it."""
    try:
        text = message(unit, base, targets, reasons, repair, outcome, checks, category)
    except (ValueError, TypeError) as error:
        raise MarkerError(f"not a marker: {error}") from error
    name, email = branch.IDENTITY
    try:
        _git("checkout", "--quiet", "--force", "-B", branch.branch_name(unit), base, cwd=checkout)
        _git("clean", "--quiet", "-ffdx", cwd=checkout)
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
            text,
            cwd=checkout,
            env={
                "GIT_AUTHOR_NAME": name,
                "GIT_AUTHOR_EMAIL": email,
                "GIT_COMMITTER_NAME": name,
                "GIT_COMMITTER_EMAIL": email,
            },
        )
        made = _git("rev-parse", "HEAD", cwd=checkout).strip()
        same = _ok(checkout, "diff", "--quiet", base, made)
    except SubjectError as error:
        raise MarkerError(f"can't commit the marker: {error}") from error
    if not same:
        raise MarkerError("the marker changes files")
    return made
