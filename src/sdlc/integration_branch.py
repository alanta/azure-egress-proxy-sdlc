"""The integration branch, `sdlc/integration`: write each unit's commits with the trailers that
record them, and read the branch back as groups (integrated-release, design decision 3).

The branch is the scanned commit with each unit's change on top, in the selection's order.
Every commit carries, besides the trailers of a unit's branch (`branch`: `Sdlc-Base`, the
scanned commit; `Sdlc-Targets`; `Sdlc-Reasons`; `Sdlc-Repair`; `Sdlc-Step`):

- `Sdlc-Unit`: the unit's name, or `integration` for the integration's repair;
- `Sdlc-Derived`: the derived targets of the unit's change as it stands after the commit, each
  with its cause (a go directive raise, the targets an MSBuild SDK raise sets, or the minimum a
  lock-file package requires), as the host's check worked them out;
- `Sdlc-Review`: every reason the change, as it stands after the commit, needs review, as the
  host worked them out from the unit, its steps and its check;
- `Sdlc-Rules`: the version of the gate rules the commit was judged by (`RULES`): the
  copy-back's, the check's and the footprint's. A group whose commits name another version, or
  none, as a branch written before the trailer, is neither kept nor carried, but built again,
  so that a rule made stricter judges it too (design decision 15).

Only the host writes them, after its own check of the change (`stamp`), so a kept group, which
isn't checked again (decision 7), still gives the record and the release PR its derived
targets and review reasons. Each value is one line of ASCII JSON in a canonical form, the
trailers come in one order, and the reader refuses any other form, so text from upstream, such
as a version, can't add a line or a trailer of its own. The files a step changed are read from
its commit, never from a trailer. The targets are kept without their `pseudo_version` flag: the
record takes a unit's targets from the selection.

Reading walks the branch from the scanned commit up and splits it into *groups*: consecutive
commits with the same `Sdlc-Unit`. A group is one unit's change, judged by the rules of a
unit's branch: an apply, then at most one repair, every commit naming the same targets and
reasons and changing something, with `Sdlc-Repair` saying whether a repair is in it so far, and
the agent's review reason exactly when the agent made a step. The integration's repair is a
group of its own, `integration`, only at the top and above at least one unit: one agent repair
with no targets, reasons or derived targets. A commit without the trailers, a unit that appears
in two groups, a merge, or a scanned commit that isn't an ancestor makes the branch unreadable,
and it is rebuilt from the scanned commit; so does a commit git can't read, as on a unit's
branch. The top of each group is its *prefix*: the scanned commit with every unit up to that
one.

A fork that can't be reached is an error, never "no branch". Nothing here pushes.
"""

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from sdlc import branch
from sdlc.branch import _changed, _json, _line, _message, _ok
from sdlc.prepare_record import TARGET_FIELDS, canonical_targets, schema, step_problems
from sdlc.subject import COMMIT, SubjectError, _git, commit_as

NAME = "integration"
BRANCH = f"sdlc/{NAME}"
# Where the fork's integration branch is fetched to in the checkout.
FORK_REF = f"{branch.FORK_REF}{NAME}"

UNIT = "Sdlc-Unit"
DERIVED_KEY = "Sdlc-Derived"
REVIEW = "Sdlc-Review"
RULES_KEY = "Sdlc-Rules"
KEYS = (UNIT, *branch.KEYS, DERIVED_KEY, REVIEW, RULES_KEY)
# The version of the gate rules: bump it whenever a rule of the copy-back (`agent`), the check
# (`check`) or the footprint (`footprint`) changes, or what `Sdlc-Review` holds, so that no
# kept or carried group escapes it. A commit without `Sdlc-Rules` was judged by version 1.
RULES = 6
UNVERSIONED = 1

# Step fields no trailer holds: whether this run took it and the files it changed, which come
# from the commit; what the sandbox's proxy refused, which stays in the run's record; the
# derived targets an applier step moved, which `Sdlc-Derived` holds as the check found them;
# and the budget a step of this run was given.
NOT_RECORDED = (*branch.DERIVED, "derived_targets")
REVIEW_ORDER = (
    "breaking",
    "agent",
    "directive_raise",
    "sdk_raise",
    "forced_raise",
    "pseudo_version",
    "raised_target",
    "pin",
    "path",
    "transitive_modules",
)
AGENT_REVIEW = {"kind": "agent"}


class IntegrationError(Exception):
    """The fork's integration branch can't be read, or a commit can't be made."""


@dataclass(frozen=True)
class Group:
    """One unit's change on the branch, or the integration's repair."""

    unit: str
    commits: list[str]  # oldest first
    targets: list[dict[str, Any]]  # without `pseudo_version`, which the selection holds
    reasons: list[str]
    repair: bool
    steps: list[dict[str, Any]]  # oldest first, as record steps with this_run false
    derived: list[dict[str, Any]]  # of the change as it stands at the group's top
    review: list[dict[str, Any]]  # of the change as it stands at the group's top
    rules: int | None = None  # the gate rules' version all its commits name, else None
    # The (name, email) of each of its commits' authors and committers.
    identities: frozenset[tuple[str, str]] = frozenset()

    @property
    def top(self) -> str:
        """The group's prefix: the scanned commit with every unit up to this one."""
        return self.commits[-1]

    def record(self) -> dict[str, Any]:
        """The group as the prepare record lists it."""
        return {
            "unit": self.unit,
            "top": self.top,
            "commits": len(self.commits),
            "repair": self.repair,
        }


def reusable(group: Group, *, kept: bool, identity: tuple[str, str] | None) -> str | None:
    """Why a found group can't be reused, or None when it can. A group judged by another
    version of the gate rules is built again. A group kept as it is (`kept`: the branch was
    found for the same scanned commit) must also be the machine account's in every commit, as
    a commit GitHub attributes to it, so that no commit the subject would count as an unknown
    author's reaches the release PR; a carried group is stamped again as the account, and
    without the `identity` nothing is pushed, so either may have been made by anyone."""
    if group.rules != RULES:
        return f"it was judged by gate rules {group.rules}, not {RULES}"
    if kept and identity is not None and group.identities != {identity}:
        return "its commits aren't all the machine account's"
    return None


@dataclass(frozen=True)
class Integration:
    """A branch whose groups could all be read."""

    tip: str
    base: str  # the scanned commit it was built on
    groups: list[Group]

    @property
    def prefixes(self) -> list[str]:
        """Each group's top commit, from the scanned commit up: the last is the tip."""
        return [g.top for g in self.groups]


@dataclass(frozen=True)
class Unreadable:
    """The branch exists, but it isn't groups of the system's units on one scanned commit."""

    tip: str
    why: str


def canonical_derived(derived: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The derived targets with only the recorded fields of each and of its cause, sorted by
    all of them. Raises
    ValueError on anything that isn't the record's derived targets."""
    kept: list[dict[str, Any]] = []
    try:
        for d in derived:
            entry = {k: d[k] for k in ("dependency", "current", "version")}
            if "raise" in d:
                entry["raise"] = {k: d["raise"][k] for k in ("file", "from", "to")}
            if "sets" in d:
                entry["sets"] = d["sets"]
            if "required_by" in d:
                entry["required_by"] = {
                    k: d["required_by"][k] for k in ("file", "package", "version")
                }
            kept.append(entry)
    except (KeyError, TypeError) as error:
        raise ValueError("not derived targets the prepare record accepts") from error
    if not _valid(kept, "derived_targets"):
        raise ValueError("not derived targets the prepare record accepts")
    return sorted(kept, key=_line)


def canonical_review(review: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The review reasons in a fixed order, each once. Raises ValueError on anything that
    isn't a list of the record's review reasons."""
    if not isinstance(review, list) or not all(_valid(r, "review_reason") for r in review):
        raise ValueError("not review reasons the prepare record accepts")
    unique = {_line(r): r for r in review}
    return sorted(
        unique.values(),
        key=lambda r: (REVIEW_ORDER.index(r["kind"]), _line(r)),
    )


def message(
    subject: str,
    unit: str,
    step: dict[str, Any],
    base: str,
    targets: list[dict[str, Any]],
    reasons: list[str],
    repair: bool,
    derived: list[dict[str, Any]],
    review: list[dict[str, Any]],
) -> str:
    """A commit's message on the integration branch: a subject line, then the trailers.
    Raises ValueError on a value `parse` would refuse."""
    recorded = {k: v for k, v in step.items() if k not in NOT_RECORDED}
    if not isinstance(base, str) or not COMMIT.match(base) or "\n" in base:
        raise ValueError("the base isn't a commit")
    if unit == NAME:
        if targets or reasons or derived:
            raise ValueError("the integration's repair has no targets, reasons or derived targets")
        if recorded.get("kind") != "agent" or recorded.get("role") != "repair":
            raise ValueError("the integration's repair is a repair by the agent")
        listed_reasons = "[]"
    else:
        if "\n" in unit or not _valid(unit, "unit_name"):
            raise ValueError(f"not a unit name: {unit!r}")
        kept = [{f: t.get(f) for f in TARGET_FIELDS} for t in targets]
        if not kept or not _valid(kept, "targets"):
            raise ValueError("not a unit's targets")
        listed_reasons = _line(branch.canonical_reasons(reasons))
    trailers = [
        f"{UNIT}: {unit}",
        f"{branch.BASE}: {base}",
        f"{branch.TARGETS}: {canonical_targets(targets)}",
        f"{branch.REASONS}: {listed_reasons}",
        f"{branch.REPAIR}: {'true' if repair else 'false'}",
        f"{branch.STEP}: {_line(recorded)}",
        f"{DERIVED_KEY}: {_line(canonical_derived(derived))}",
        f"{REVIEW}: {_line(canonical_review(review))}",
        f"{RULES_KEY}: {RULES}",
    ]
    first = next((line.strip() for line in subject.splitlines() if line.strip()), f"sdlc {unit}")
    return f"{first}\n\n" + "\n".join(trailers)


def parse(text: str) -> dict[str, Any]:
    """The trailers of a commit on the integration branch, checked as far as the message
    allows. Raises ValueError on anything `message` doesn't write."""
    paragraphs = text.strip("\n").split("\n\n")
    if len(paragraphs) != 2 or "\n" in paragraphs[0]:
        raise ValueError("not a subject line and the trailers")
    values: dict[str, str] = {}
    lines = paragraphs[1].split("\n")
    for line in lines:
        key, sep, value = line.partition(": ")
        if not sep or key not in KEYS:
            raise ValueError(f"not an sdlc trailer: {line[:80]!r}")
        if key in values:
            raise ValueError(f"{key} appears twice")
        if value != value.strip() or not value:
            raise ValueError(f"{key} isn't in canonical form")
        values[key] = value
    # A commit written before `Sdlc-Rules` has every other trailer.
    expected = [k for k in KEYS if k != RULES_KEY or RULES_KEY in values]
    missing = [k for k in expected if k not in values]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    if [line.partition(": ")[0] for line in lines] != expected:
        raise ValueError("the trailers aren't in their order")
    rules = values.get(RULES_KEY, str(UNVERSIONED))
    if not rules.isascii() or not rules.isdigit() or str(int(rules)) != rules or int(rules) < 1:
        raise ValueError(f"{RULES_KEY} isn't a version of the gate rules")

    unit = values[UNIT]
    if unit != NAME and not _valid(unit, "unit_name"):
        raise ValueError(f"{UNIT} isn't a unit's name")
    if not COMMIT.match(values[branch.BASE]):
        raise ValueError(f"{branch.BASE} is not a commit")
    if values[branch.REPAIR] not in ("true", "false"):
        raise ValueError(f"{branch.REPAIR} is neither true nor false")
    targets = _json(values[branch.TARGETS], branch.TARGETS)
    if not isinstance(targets, list) or not all(
        isinstance(t, dict) and set(t) == set(TARGET_FIELDS) for t in targets
    ):
        raise ValueError(f"{branch.TARGETS} doesn't hold targets")
    if (targets and not _valid(targets, "targets")) or canonical_targets(targets) != values[
        branch.TARGETS
    ]:
        raise ValueError(f"{branch.TARGETS} doesn't hold targets in canonical form")
    reasons = _json(values[branch.REASONS], branch.REASONS)
    if unit == NAME:
        if targets or values[branch.REASONS] != "[]":
            raise ValueError("the integration's repair names targets or reasons")
    else:
        if not targets:
            raise ValueError(f"{branch.TARGETS} holds no targets")
        try:
            canonical = _line(branch.canonical_reasons(reasons))
        except (ValueError, TypeError):
            canonical = None
        if canonical != values[branch.REASONS]:
            raise ValueError(f"{branch.REASONS} doesn't hold a unit's reasons in canonical form")
    step = _json(values[branch.STEP], branch.STEP)
    if not isinstance(step, dict) or any(k in step for k in NOT_RECORDED):
        raise ValueError(f"{branch.STEP} doesn't hold a step")
    if _line(step) != values[branch.STEP]:
        raise ValueError(f"{branch.STEP} isn't in canonical form")
    derived = _json(values[DERIVED_KEY], DERIVED_KEY)
    review = _json(values[REVIEW], REVIEW)
    try:
        if (
            not isinstance(derived, list)
            or _line(canonical_derived(derived)) != values[DERIVED_KEY]
        ):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise ValueError(f"{DERIVED_KEY} doesn't hold derived targets in canonical form") from None
    try:
        if _line(canonical_review(review)) != values[REVIEW]:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise ValueError(f"{REVIEW} doesn't hold review reasons in canonical form") from None
    if unit == NAME and derived:
        raise ValueError("the integration's repair names derived targets")
    return {
        "unit": unit,
        "base": values[branch.BASE],
        "targets": targets,
        "reasons": reasons,
        "repair": values[branch.REPAIR] == "true",
        "step": step,
        "derived": derived,
        "review": review,
        "rules": int(rules),
    }


@cache
def _validator(definition: str) -> Draft202012Validator:
    record = schema()
    return Draft202012Validator(
        {"$schema": record["$schema"], "$defs": record["$defs"], "$ref": f"#/$defs/{definition}"}
    )


def _valid(value: Any, definition: str) -> bool:
    return _validator(definition).is_valid(value)


def read(checkout: Path, fork_url: str) -> Integration | Unreadable | None:
    """Fetch `sdlc/integration` from the fork into the checkout, read-only, and read it.

    None when the fork has no such branch. Raises IntegrationError when the fork can't be
    read."""
    wanted = f"refs/heads/{BRANCH}"
    try:
        if branch.fork_head(checkout, fork_url, BRANCH) is None:
            return None
        _git("fetch", "--quiet", "--no-tags", fork_url, f"+{wanted}:{FORK_REF}", cwd=checkout)
        tip = _git("rev-parse", f"{FORK_REF}^{{commit}}", cwd=checkout).strip()
    except SubjectError as error:
        raise IntegrationError(f"can't read {BRANCH} from the fork: {error}") from error
    return read_at(checkout, tip)


def read_at(checkout: Path, tip: str) -> Integration | Unreadable:
    """Read the integration branch whose tip is `tip`, a commit of the checkout."""
    try:
        return _groups(checkout, tip)
    except (ValueError, SubjectError) as error:
        return Unreadable(tip, str(error))


def _groups(checkout: Path, tip: str) -> Integration:
    last = parse(_message(checkout, tip))
    base = last["base"]
    if not _ok(checkout, "cat-file", "-e", f"{base}^{{commit}}"):
        raise ValueError(f"{branch.BASE} {base} isn't in the branch's history")
    if base == tip or not _ok(checkout, "merge-base", "--is-ancestor", base, tip):
        raise ValueError(f"{branch.BASE} {base} isn't an ancestor of the branch")
    if _git("rev-list", "--merges", f"{base}..{tip}", cwd=checkout).strip():
        raise ValueError("the branch has a merge commit")
    # With no merges, the commits after the base are one line from it to the tip.
    commits = _git("rev-list", "--reverse", f"{base}..{tip}", cwd=checkout).split()
    if _git("rev-parse", f"{commits[0]}^", cwd=checkout).strip() != base:
        raise ValueError("the branch doesn't start at its base")

    runs: list[list[tuple[str, dict[str, Any]]]] = []
    for commit in commits:
        parsed = parse(_message(checkout, commit))
        if parsed["base"] != base:
            raise ValueError(f"commit {commit[:12]} names another base")
        if runs and parsed["unit"] == runs[-1][-1][1]["unit"]:
            runs[-1].append((commit, parsed))
        else:
            runs.append([(commit, parsed)])

    names = [run[0][1]["unit"] for run in runs]
    for name in names:
        if names.count(name) > 1:
            raise ValueError(f"{name!r} appears in two groups")
    if NAME in names[:-1] or names == [NAME]:
        raise ValueError("the integration's repair isn't a top group above the units")
    return Integration(tip, base, [_group(checkout, run) for run in runs])


def _group(checkout: Path, commits: list[tuple[str, dict[str, Any]]]) -> Group:
    """One group's commits, each judged by the rules of a unit's branch."""
    top = commits[-1][1]
    unit = top["unit"]
    targets = canonical_targets(top["targets"])
    steps = []
    for commit, parsed in commits:
        short = commit[:12]
        if canonical_targets(parsed["targets"]) != targets:
            raise ValueError(f"commit {short} names other targets than its group")
        if parsed["reasons"] != top["reasons"]:
            raise ValueError(f"commit {short} names other reasons than its group")
        step = parsed["step"] | {"this_run": False, "changed_files": _changed(checkout, commit)}
        if not _valid(step, "step"):
            raise ValueError(f"commit {short} doesn't hold a step")
        if "failed" in step:
            raise ValueError(f"commit {short} is a failed attempt, which the branch never holds")
        if not step["changed_files"]:
            raise ValueError(f"commit {short} changes nothing")
        steps.append(step)
        if parsed["repair"] != any(s.get("role") == "repair" for s in steps):
            raise ValueError(f"commit {short}: {branch.REPAIR} disagrees with its steps")
    if unit == NAME:
        if len(steps) != 1 or steps[0]["kind"] != "agent" or steps[0].get("role") != "repair":
            raise ValueError("the integration's group isn't one repair by the agent")
    else:
        if steps[0].get("role", "apply") != "apply":
            raise ValueError(f"{unit!r}'s first step isn't an apply")
        problems = step_problems(steps, "steps")
        if problems:
            raise ValueError(f"{unit!r}: " + "; ".join(problems))
    if (AGENT_REVIEW in top["review"]) != any(s["kind"] == "agent" for s in steps):
        raise ValueError(f"{unit!r}'s review reasons disagree with who made its steps")
    return Group(
        unit=unit,
        commits=[c for c, _ in commits],
        targets=top["targets"],
        reasons=top["reasons"],
        repair=top["repair"],
        steps=steps,
        derived=top["derived"],
        review=top["review"],
        rules=top["rules"] if all(p["rules"] == top["rules"] for _, p in commits) else None,
        identities=frozenset(i for c, _ in commits for i in _identities(checkout, c)),
    )


def _identities(checkout: Path, commit: str) -> tuple[tuple[str, str], tuple[str, str]]:
    """The commit's author and committer, each as (name, email)."""
    author_name, author_email, name, email = _git(
        "log", "-1", "--format=%an%x00%ae%x00%cn%x00%ce", commit, cwd=checkout
    ).split("\0")
    return (author_name, author_email), (name, email.rstrip("\n"))


def stamp(
    checkout: Path,
    unit: str,
    step: dict[str, Any],
    built_on: str,
    base: str,
    targets: list[dict[str, Any]],
    reasons: list[str],
    derived: list[dict[str, Any]],
    review: list[dict[str, Any]],
    *,
    identity: tuple[str, str],
) -> str:
    """Rewrite the message of the checkout's HEAD, a step just committed for the unit on
    `built_on`, with the integration branch's trailers: the unit, the scanned commit `base`,
    and the derived targets and review reasons of the change as it stands, from the host's own
    check. Its subject line and tree stay as they are; its author and committer become
    `identity`, the machine account (`Run.identity`). A unit's repair is its last step, so
    the change carries a repair exactly when this step is one. Returns the new HEAD. Raises
    IntegrationError when HEAD isn't a commit on `built_on` that changes something, the step
    or the values aren't what the record accepts, or git can't amend the commit."""
    recorded = {k: v for k, v in step.items() if k not in NOT_RECORDED}
    if not _valid(recorded | {"this_run": False, "changed_files": ["x"]}, "step"):
        raise IntegrationError("not a step the prepare record accepts")
    if "failed" in recorded:
        raise IntegrationError("a failed attempt is never on the integration branch")
    try:
        parent = _git("rev-parse", "--verify", "--quiet", "HEAD^", cwd=checkout).strip()
    except SubjectError:
        parent = ""  # HEAD has no parent
    try:
        tree = _git("rev-parse", "HEAD^{tree}", cwd=checkout).strip()
        subject = _git("log", "-1", "--format=%s", "HEAD", cwd=checkout).strip()
        below = _git("rev-parse", f"{parent}^{{tree}}", cwd=checkout).strip() if parent else ""
    except SubjectError as error:
        raise IntegrationError(f"can't read the commit to stamp: {error}") from error
    if parent != built_on:
        raise IntegrationError("the commit to stamp isn't built on the commit it should be")
    if tree == below:
        raise IntegrationError("the commit to stamp changes nothing")
    repair = step.get("role") == "repair"
    try:
        text = message(subject, unit, step, base, targets, reasons, repair, derived, review)
    except (ValueError, KeyError, TypeError) as error:
        raise IntegrationError(f"the commit can't be stamped: {error}") from error
    try:
        commit_as(
            checkout,
            identity,
            "commit",
            "--quiet",
            "--amend",
            "--reset-author",
            "--no-verify",
            "--only",
            "--cleanup=verbatim",
            "-m",
            text,
        )
        stamped = _git("rev-parse", "HEAD", cwd=checkout).strip()
        same = _git("rev-parse", "HEAD^{tree}", cwd=checkout).strip() == tree
    except SubjectError as error:
        raise IntegrationError(f"can't stamp the commit: {error}") from error
    if not same:
        raise IntegrationError("stamping the commit changed its tree")
    return stamped
