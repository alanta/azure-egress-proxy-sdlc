"""The release PR: one PR from `sdlc/release` on the fork into the subject's base branch, which
holds the integration's last releasable tip (integrated-release, design decision 10).

Its title and body are rendered from the prepare record and the scan record it came from, never
from agent text. Every name, version and path comes from upstream or the subject, so the body
escapes it as the reports do, and the title keeps only a safe set of characters. The body holds
nothing that changes from run to run for the same tip, such as a time or a release's age, so an
unchanged tip leaves the PR unchanged.
"""

import json
import re
from pathlib import Path
from typing import Any

from sdlc import branch, closed, deliver, integration_branch, prepare_report, report
from sdlc.prepare_record import DETAIL_LENGTH, canonical_targets
from sdlc.report import count, text
from sdlc.subject import COMMIT, SubjectError, _git, github_url

# The title starts with a gitmoji, as the subject's history does. It never says "needs review":
# the title becomes the squash commit's subject on the subject's main; the body says it.
TITLE_MARK = "\u2b06\ufe0f "
# A title's names and versions keep only these characters, each cut to NAME_LIMIT.
_UNSAFE = re.compile(r"[^A-Za-z0-9._/@:+-]")
NAME_LIMIT = 80
TITLE_LIMIT = 200
# The scan names a declaration `<manager>:<file>:<name>`; a second one of a name in a file is
# `<name>#<n>`.
_REPEAT = re.compile(r"#[0-9]+$")
# A go.mod's `go` directive.
_GO_DIRECTIVE = re.compile(r"^gomod:[^:]+:go$")


def released(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The units on the integration's tip, in their order."""
    return sorted(
        (u for u in record["units"] if u["outcome"] == "integrated"), key=lambda u: u["position"]
    )


def _repaired(record: dict[str, Any]) -> bool:
    """Whether the integration's repair, an agent's change, is on the tip."""
    return record["integration"].get("repair", {}).get("state") == "passed"


def needs_review(record: dict[str, Any]) -> bool:
    """Whether any unit or change on the tip needs review (decision 10)."""
    return _repaired(record) or any(u.get("review") for u in released(record))


def package(dependency: str, entries: dict[str, dict[str, Any]]) -> str:
    """A target's package as a title names it: its scan name without the file, the Go
    directive as `Go`."""
    if _GO_DIRECTIVE.match(dependency):
        return "Go"
    entry = entries.get(dependency)
    name = entry["name"] if entry else dependency.split(":", 2)[-1]
    return _REPEAT.sub("", name)


def _safe(value: str) -> str:
    return _UNSAFE.sub("_", value)[:NAME_LIMIT]


def title(record: dict[str, Any], scan: dict[str, Any]) -> str:
    """`TITLE_MARK`, then `Update <package> to <version>`, naming the
    first package of the units' targets by name, with `and <n> more` for the other distinct
    packages. Derived targets don't count."""
    entries = {d["id"]: d for d in scan["inventory"]}
    moves = sorted(
        (package(t["dependency"], entries), t["version"], t["dependency"])
        for u in released(record)
        for t in u["targets"]
    )
    mark = TITLE_MARK
    if not moves:
        return f"{mark}Update dependencies"[:TITLE_LIMIT]
    name, version, _ = moves[0]
    others = len({m[0] for m in moves}) - 1
    more = f" and {others} more" if others else ""
    return f"{mark}Update {_safe(name)} to {_safe(version)}{more}"[:TITLE_LIMIT]


def _secured(selected: dict[str, Any] | None) -> set[str]:
    """The dependencies a unit's advisories are against: its security targets."""
    if selected is None:
        return set()
    return {a["dependency"] for a in selected.get("evidence", {}).get("advisories", [])}


def review_text(reason: dict[str, Any], secured: set[str]) -> str:
    """A "needs review" reason as the body says it. A pseudo-version pins a commit; for a
    security target, it is chosen only when no tagged release reaches the fix (decision 2)."""
    kind = reason["kind"]
    if kind == "pseudo_version":
        dependency = reason["dependency"]
        why = (
            "no tagged release reaches the fix, so it pins a commit"
            if dependency in secured
            else "it pins a commit"
        )
        return f"pseudo-version target {text(dependency)}: {why}"
    if kind == "raised_target":
        return (
            f"{text(reason['dependency'])} went past its target to {text(reason['version'])}: "
            "Go's version selection raised it, since another target requires that version"
        )
    if kind == "transitive_modules":
        return f"adds {count(len(reason['modules']), 'module')} transitively (supply chain)"
    if kind == "path":
        return f"changes {text(reason['path'])}"
    return {
        "breaking": "a breaking update",
        "agent": "the agent made part of the change",
        "directive_raise": "raises a Go directive, so CI, the Go images and developers' "
        "machines need that Go",
    }[kind]


def _made_by(unit: dict[str, Any]) -> str:
    roles = [s.get("role", "apply") for s in unit["steps"] if s["kind"] == "agent"]
    by = "the agent" if "apply" in roles else "the deterministic applier"
    if "repair" in roles:
        by += ", repaired by the agent"
    return by


def _verified(unit: dict[str, Any]) -> str:
    if unit.get("joined") == "kept":
        return "passed in the run that built it on the same scanned commit"
    v = unit.get("verification")
    if v is None:
        return "not recorded"
    go = ", ".join(
        f"{text(g['version'])} in {text(g['module'])}" for g in v["go"] if "version" in g
    )
    commands = count(len(v["commands"]), "command")
    return f"{v['result']}, {commands}" + (f", {go}" if go else "")


def _derived(unit: dict[str, Any]) -> list[dict[str, Any]]:
    if "derived_targets" in unit:
        return unit["derived_targets"]
    return (unit.get("check") or {}).get("derived_targets", [])


def body(record: dict[str, Any], scan: dict[str, Any]) -> str:
    """The release PR's body (decision 10): the units with their reasons, evidence, targets and
    derived targets, who made each change and why it needs review; the modules added
    transitively; the validation; what was left out; and what is held."""
    integration = record["integration"]
    units = released(record)
    selected = {u["name"]: u for u in scan["selection"]["units"]}
    view = report._View(scan)
    subject = scan["subject"]
    lines: list[str] = []
    reviews = [
        (u["name"], [review_text(r, _secured(selected.get(u["name"]))) for r in u["review"]])
        for u in units
        if u.get("review")
    ]
    if _repaired(record):
        reviews.append((integration_branch.NAME, ["the agent repaired the integration's CI"]))
    if reviews:
        lines += ["## Needs review", ""]
        lines += [f"- {text(name)}: {'; '.join(why)}" for name, why in reviews]
        lines.append("")
    lines += [
        f"Prepared by the SDLC system from a scan of {text(subject['repository'])} at "
        f"{text(subject['commit'])}. This is the integration's releasable commit "
        f"{text(integration['tip'])}: each unit below passed its check and local verification, "
        "and the subject's CI and the release dry run passed on the system's fork. The "
        "maintainer decides whether to merge it; the system never merges or approves it.",
        "",
    ]
    lines += ["## Units", ""]
    for unit in units:
        chosen = selected.get(unit["name"])
        if chosen is not None:
            lines += report._unit(view, chosen, ages=False)
        else:
            lines += [f"### {text(unit['name'])}"]
        while lines[-1] == "":
            lines.pop()
        lines += ["", f"- **Made by:** {_made_by(unit)}"]
        for d in _derived(unit):
            lines.append(
                f"- **Derived target:** {text(d['dependency'])} {text(d['current'])} to "
                f"{text(d['version'])}, after go in {text(d['raise']['file'])} went to "
                f"{text(d['raise']['to'])}"
            )
        lines.append(f"- **Local verification:** {_verified(unit)}")
        lines.append("")
    if _repaired(record):
        lines += [
            "### Integration repair",
            "",
            "- **Made by:** the agent, after the subject's CI failed on the integration; checked "
            "to change no dependency, and verified",
            "",
        ]

    supply = [
        (u["name"], r["modules"])
        for u in units
        for r in u.get("review", [])
        if r["kind"] == "transitive_modules"
    ]
    if supply:
        lines += ["## Review: supply chain", ""]
        lines += [
            f"- {text(name)}: adds {count(len(modules), 'module')} transitively: "
            + ", ".join(text(m) for m in modules)
            for name, modules in supply
        ]
        lines.append("")

    lines += ["## Validation", ""]
    ci = integration.get("ci") or {}
    fork_pr = integration.get("fork_pr", {}).get("pr")
    # The record's links are GitHub URLs its schema checks, so they are given as links.
    where = f", in [the PR inside the fork]({fork_pr['url']})" if fork_pr else ""
    lines.append(
        f"- **CI on the fork:** {ci.get('state', 'unknown')} on {text(ci.get('head', ''))}{where}"
    )
    dry = integration["dry_run"]
    built = " and ".join(dry.get("outputs", []))
    run = f" ([run]({dry['run']}))" if "run" in dry else ""
    lines.append(
        f"- **Release dry run:** {dry['state']}{run}" + (f", built {built}" if built else "")
    )
    lines.append("- **Local verification:** per unit, above")
    lines.append("")

    left = [u for u in record["units"] if u["outcome"] != "integrated"]
    if left:
        lines += ["## Left out", ""]
        lines += [
            f"- {text(u['name'])}: {prepare_report.OUTCOMES_V2[u['outcome']]}"
            for u in sorted(left, key=lambda u: u["position"])
        ]
        lines.append("")

    held = [e for e in record["escalations"] if e["holds"] == "unit"]
    if held:
        lines += ["## Held for the maintainer", ""]
        # By category and unit only: a refused host in the evidence is what the agent or the
        # build asked for, which the run's report shows and a PR body doesn't.
        lines += [
            f"- {e['category'].replace('_', ' ')}: {text(e['concerns']['unit'])}" for e in held
        ]
        lines += [
            "",
            'The run\'s prepare report lists why, under "Needs the maintainer".',
            "",
        ]
    return deliver.cut("\n".join(lines).rstrip("\n") + "\n")


# Opening, updating and closing the release PR (decision 10; tasks 8.1 and 8.3).

BRANCH = "sdlc/release"
NAME = BRANCH.removeprefix("sdlc/")
# Where a release PR's head is fetched to, from the subject, to read its units.
PR_REF = "refs/sdlc-release/"

NOT_RELEASABLE = "The integration isn't releasable: {why}"
NO_GUARD = "Nothing is pushed while the fork's guard isn't met."
SAME = "The release PR already holds the releasable tip, with this title and body."
DECLINED = (
    "Release PR #{number} was closed without being merged, {closer}, and the releasable tip "
    "holds {what}; no new release PR is opened until the tip's units or targets change."
)
GONE = (
    "The release PR's units are no longer selected, so its updates aren't needed any more, and "
    "the integration has no releasable commit to replace it with."
)
CLOSING_COMMENT = (
    "The SDLC system closes this release PR: none of its units ({units}) is selected on "
    "{commit} any more, for example because their updates reached the base branch another way. "
    "A later release PR will hold whatever is selected then."
)


def open_release_pr(run: Any) -> dict[str, Any] | None:
    """GitHub's answer for the open release PR, or None when there is none. Raises
    DeliveryError when the answer doesn't say."""
    return deliver.open_pr_from(run.fork, run.base, BRANCH, run.machine_token, send=run.send)


def head_of(found: dict[str, Any]) -> str | None:
    """An open release PR's head commit, as GitHub's answer gives it, or None."""
    head = deliver._at(found, "head", "sha")
    return head if isinstance(head, str) and COMMIT.match(head) else None


# `deliver_release` reads the open release PR itself unless it is given what was read.
_READ = object()


def deliver_release(
    checkout: Path,
    run: Any,
    units: list[dict[str, Any]],
    integration: dict[str, Any],
    escalations: list[dict[str, Any]],
    found: Any = _READ,
) -> dict[str, Any]:
    """Open, update, keep or close the release PR, and the record's `release_pr`. A releasable
    tip is pushed to `sdlc/release` and gets the one open release PR, ready for review, unless
    the maintainer closed the last one for the same units and targets. An unreleasable tip
    leaves the open PR as it is, unless none of its units is still selected: then it is
    closed. Nothing is pushed, opened or closed while the fork's guard isn't met. `found` is
    the open release PR as `open_release_pr` read it, or the DeliveryError it raised."""
    record = {"units": units, "integration": integration, "escalations": escalations}
    fork = run.fork
    try:
        if found is _READ:
            found = open_release_pr(run)
        if isinstance(found, deliver.DeliveryError):
            raise found
        pr = None if found is None else deliver.pr_link(fork.subject, deliver._number(found))
    except deliver.DeliveryError as error:
        return _failed(f"the open release PR couldn't be read: {error}", run)
    head = None if found is None else deliver._at(found, "head", "sha")
    releasable = integration["releasable"]
    if not releasable["value"]:
        why = NOT_RELEASABLE.format(why="; ".join(releasable["waits_for"]) or "unknown")
        if pr is None:
            return {"action": "none", "reason": why[:DETAIL_LENGTH]}
        return _not_releasable(checkout, run, pr, head, why)
    if not run.may_push():
        return {"action": "kept", "pr": pr, "reason": NO_GUARD} if pr else _none(NO_GUARD)
    tip = integration["tip"]
    if pr is None:
        declined = _declined(checkout, run, tip)
        if declined is not None:
            return _none(declined)
    try:
        lease = _fork_head(checkout, run)
        if lease != tip:
            # The guard is read again, with the tip's workflow files, right before the push,
            # as before every push of the integration (`Run.recheck`).
            if not run.recheck(checkout, tip):
                return {"action": "kept", "pr": pr, "reason": NO_GUARD} if pr else _none(NO_GUARD)
            run.push(checkout, BRANCH, tip, lease)
    except deliver.DeliveryError as error:
        return _failed(f"{BRANCH} wasn't pushed: {error}", run, pr)
    pr_title, pr_body = title(record, run.scan), body(record, run.scan)
    try:
        if found is None:
            pr = _open(run, pr_title, pr_body)
            return {"action": "opened", "pr": pr, "head": tip}
        if (
            head == tip
            and deliver._same(found.get("title"), pr_title)
            and deliver._same(found.get("body"), pr_body)
        ):
            return {"action": "kept", "pr": pr, "reason": SAME}
        url = f"{deliver.API}/repos/{fork.subject}/pulls/{pr['number']}"
        deliver._call(
            run.send, "PATCH", url, run.machine_token, {"title": pr_title, "body": pr_body}
        )
    except deliver.DeliveryError as error:
        return _failed(f"the release PR wasn't opened or updated: {error}", run, pr)
    return {"action": "updated", "pr": pr, "head": tip}


def _none(reason: str) -> dict[str, Any]:
    return {"action": "none", "reason": reason[:DETAIL_LENGTH]}


def _failed(error: str, run: Any, pr: dict[str, Any] | None = None) -> dict[str, Any]:
    said = deliver.redact(error, *run.tokens())[:DETAIL_LENGTH] or "unknown"
    return {"action": "failed", "error": said} | ({"pr": pr} if pr else {})


def _fork_head(checkout: Path, run: Any) -> str | None:
    """`sdlc/release`'s head on the fork, which a push may replace. Raises DeliveryError."""
    try:
        return branch.fork_head(checkout, run.fork.url, BRANCH)
    except SubjectError as error:
        raise deliver.DeliveryError(f"{BRANCH} couldn't be read from the fork: {error}") from error


def _open(run: Any, pr_title: str, pr_body: str) -> dict[str, Any]:
    """Open the release PR, ready for review: what it holds has passed everything the factory
    can run. Raises DeliveryError."""
    fork = run.fork
    payload = {
        "title": pr_title,
        "body": pr_body,
        "head": f"{fork.account}:{BRANCH}",
        "base": run.base,
        "draft": False,
        # Only the factory moves sdlc/release: a push by anyone else would be force-pushed over.
        "maintainer_can_modify": False,
    }
    url = f"{deliver.API}/repos/{fork.subject}/pulls"
    created = deliver._call(run.send, "POST", url, run.machine_token, payload, ok=(201,))
    if not isinstance(created, dict):
        raise deliver.DeliveryError("GitHub's answer to opening the release PR isn't an object.")
    return deliver.pr_link(fork.subject, deliver._number(created))


def _groups_at(
    checkout: Path, run: Any, number: int, head: Any
) -> integration_branch.Integration | str:
    """The integration on a release PR's head, fetched from the subject as
    `refs/pull/<number>/head`, or why it can't be read."""
    if not (isinstance(head, str) and COMMIT.match(head)):
        return "GitHub's answer gives no head commit for it"
    ref = f"{PR_REF}{number}"
    url = run.subject_url or github_url(run.fork.subject)
    try:
        _git("fetch", "--quiet", "--no-tags", url, f"+refs/pull/{number}/head:{ref}", cwd=checkout)
        fetched = _git("rev-parse", f"{ref}^{{commit}}", cwd=checkout).strip()
    except SubjectError as error:
        return deliver.redact(f"its head couldn't be fetched: {error}", *run.tokens())
    if fetched != head:
        return f"its head is {fetched}, not {head} as GitHub said"
    found = integration_branch.read_at(checkout, head)
    if not isinstance(found, integration_branch.Integration):
        return f"its head isn't an integration of the system's units: {found.why}"
    return found


def _unit_groups(found: integration_branch.Integration) -> list[integration_branch.Group]:
    """The units' groups: the integration's repair isn't a unit."""
    return [g for g in found.groups if g.unit != integration_branch.NAME]


def _tip_groups(checkout: Path, tip: str) -> list[integration_branch.Group]:
    """The units' groups on the integration's tip, which this run built and could read."""
    found = integration_branch.read_at(checkout, tip)
    if not isinstance(found, integration_branch.Integration):
        raise RuntimeError(f"the integration's tip can't be read: {found.why}")
    return [g for g in found.groups if g.unit != integration_branch.NAME]


def _units(groups: list[integration_branch.Group]) -> set[tuple[str, str]]:
    """Each unit with its targets, to compare two releases by."""
    return {(g.unit, json.dumps(canonical_targets(g.targets), sort_keys=True)) for g in groups}


def _declined(checkout: Path, run: Any, tip: str) -> str | None:
    """Why no release PR is opened for the tip, or None when one may be: the most recent
    release PR was closed without being merged, by someone other than the system, and held the
    same units for the same targets as the tip. Unknown is respected."""
    reader = run.closed_reader()
    try:
        prs = closed._prs(reader, NAME)
    except closed.Unavailable as error:
        return f"Whether the maintainer closed the last release PR isn't known: {error}"
    if not prs:
        return None
    last = max(prs, key=lambda p: p["number"])
    if last["state"] == "open" or last["merged"]:
        return None
    closer = closed._closer(reader, last["number"])
    if closer is None:
        return None  # the system closed it itself
    on_head = _groups_at(checkout, run, last["number"], last["head"])
    if isinstance(on_head, str):
        what = f"units that can't be compared, so they count as the same ({on_head})"
    else:
        if _units(_unit_groups(on_head)) != _units(_tip_groups(checkout, tip)):
            return None
        what = "the same units for the same targets"
    said = closer[1] if closer[0] == closed.UNKNOWN else "by the maintainer"
    return deliver.redact(
        DECLINED.format(number=last["number"], closer=said, what=what), *run.tokens()
    )


def _cant_tell(checkout: Path, run: Any, base: str) -> str | None:
    """Why this run can't tell whether the release PR's units are gone, or None when it can:
    a scan that found no dependencies at all, or a run older than the PR, whose head was built
    on a commit that isn't the scanned commit or one of its ancestors."""
    if not run.scan["inventory"]:
        return "The scan found no dependencies at all, so it can't tell whether its units are gone."
    scanned = run.scan["subject"]["commit"]
    if base != scanned and not _at_or_before(checkout, base, scanned):
        return (
            "Its head was built on a commit that isn't the scanned commit or one of its "
            "ancestors, so this run can't tell whether its units are gone."
        )
    return None


def _at_or_before(checkout: Path, commit: str, scanned: str) -> bool:
    """Whether a commit is one of the scanned commit's ancestors."""
    try:
        _git("merge-base", "--is-ancestor", commit, scanned, cwd=checkout)
    except SubjectError:
        return False
    return True


def _not_releasable(
    checkout: Path, run: Any, pr: dict[str, Any], head: Any, why: str
) -> dict[str, Any]:
    """The open release PR while the tip isn't releasable: closed when none of its units is
    still selected, a batch unit outside its window counting as selected; else kept."""
    on_head = _groups_at(checkout, run, pr["number"], head)
    if isinstance(on_head, str):
        reason = f"{why}. Its units can't be read: {on_head}"
        return {"action": "kept", "pr": pr, "reason": reason[:DETAIL_LENGTH]}
    stale = _cant_tell(checkout, run, on_head.base)
    if stale is not None:
        return {"action": "kept", "pr": pr, "reason": f"{why}. {stale}"[:DETAIL_LENGTH]}
    selection = run.scan["selection"]
    selected = {u["name"] for u in selection["units"]}
    window_closed = not selection["batch_window"]["open"]
    groups = _unit_groups(on_head)
    held = [g.unit for g in groups]
    gone = [
        g.unit
        for g in groups
        if g.unit not in selected and not (window_closed and "batch" in g.reasons)
    ]
    if not held or len(gone) < len(held):
        return {"action": "kept", "pr": pr, "reason": why[:DETAIL_LENGTH]}
    if not run.may_push():
        return {"action": "kept", "pr": pr, "reason": NO_GUARD}
    comment = CLOSING_COMMENT.format(
        units=", ".join(text(u) for u in held), commit=text(run.scan["subject"]["commit"])
    )
    try:
        deliver.close_pr_from(
            run.fork,
            run.base,
            pr["number"],
            BRANCH,
            head,
            comment,
            run.machine_token,
            send=run.send,
        )
    except deliver.DeliveryError as error:
        return _failed(f"the release PR wasn't closed: {error}", run, pr)
    return {"action": "closed", "pr": pr, "reason": GONE}
