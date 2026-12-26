"""The Markdown report of a prepare run, rendered from its record and nothing else.

Like the scan report, it takes a record that passed validation and returns text. Names, paths,
versions, reasons and details can come from upstream or the subject, so every one goes through
`report.text`. A state that couldn't be established is shown as unknown, never as success.
"""

from collections import Counter
from typing import Any

from sdlc import fork_ci
from sdlc.need_issue_text import need_text
from sdlc.need_issues import needs_of
from sdlc.prepare_record import FAILED_ATTEMPTS, MOVE_KINDS, move_reasons
from sdlc.report import count, text

CLOSERS = {
    "maintainer": "closed by the maintainer",
    "unknown": "closed by someone this run couldn't tell, which is respected",
}
FAILURES = {
    "target_not_reached": "target not reached",
    "derived_target_not_reached": "derived target not reached",
    "declaration_added": "declaration added",
    "other_dependency_changed": "other dependency changed",
    "lock_drift": "lock drift",
    "unknown": "unknown",
}
# Why an agent attempt failed, as the step's `failed` says.
ATTEMPTS_FAILED = {k: why for k, (_, why) in FAILED_ATTEMPTS.items()} | {
    "verify_failed": "the agent's change failed its verification"
}


def _pr(pr: dict[str, Any]) -> str:
    return f"[#{pr['number']}]({pr['url']})"


def _version(value: str | None) -> str:
    return "unknown" if value is None else text(value)


def _paths(paths: list[str]) -> str:
    return ", ".join(text(p) for p in paths) or "none"


def _closed(found: dict[str, Any]) -> list[str]:
    if "pr" not in found:
        return ["- Closed PR: unknown, the unit's PRs couldn't all be listed"]
    targets = found["targets"]
    said = "the unit's" if targets is not None else "unknown, its head couldn't be read"
    lines = [f"- Closed PR: {_pr(found['pr'])}, {CLOSERS[found['closed_by']]}; its targets: {said}"]
    for t in targets or []:
        lines.append(
            f"  - closed PR target: {text(t['dependency'])} {_version(t['current'])} to "
            f"{text(t['version'])}"
        )
    return lines


def _short(digest: str) -> str:
    """A pinned image or hash cut to 12 hex digits of its digest."""
    head, sep, tail = digest.rpartition("@sha256:")
    return f"{text(head)}@sha256:{tail[:12]}" if sep else tail[:12]


def _step(step: dict[str, Any], *, run: bool = True) -> list[str]:
    """A step's lines; without `run`, they don't say which run took it, so they read the same
    on every run (a PR body)."""
    when = (", this run" if step["this_run"] else ", earlier run") if run else ""
    files = f"changed {_paths(step['changed_files'])}"
    if step["kind"] == "applier":
        return [f"  - applier{when}, {files}"]
    r = step["result"]
    outcome = (
        f"error: {text(r['error'])}"
        if "error" in r
        else f"{r['turns']} turns, ${r['cost_usd']:.2f}, session {text(r['session_id'])}"
    )
    lines = [
        f"  - agent ({text(step['role'])}){when}",
        f"    - model {text(step['model'])}, Claude Code {text(step['claude_code_version'])}",
        f"    - image {_short(step['image'])}, prompt {step['prompt_sha256'][:12]}",
        f"    - {outcome}",
        f"    - {files}",
    ]
    if "failed" in step:
        lines.append(f"    - attempt failed: {ATTEMPTS_FAILED[step['failed']]}")
    # What the proxy refused is the agent's text: the run's report shows it, a PR body doesn't.
    if run and "refused_hosts" in step:
        refused = step["refused_hosts"]
        shown = "unknown, the proxy's log couldn't be read" if refused is None else _paths(refused)
        lines.append(f"    - the proxy refused: {shown}")
    return lines


# Why a change needs review, for each kind of `move_reasons` (`MOVE_KINDS`), in their order.
MOVES_NEED_REVIEW = {
    "sdk_raise": "the MSBuild SDK raise",
    "forced_raise": "the forced raise",
    "raised_target": "the raised target",
    "pin": "the pin",
}


def _check(check: dict[str, Any]) -> list[str]:
    lines = [f"- Check: {check['result']}; compared {_paths(check['compared'])}"]
    for f in check["failures"]:
        part = text(f["dependency"]) + ": " if "dependency" in f else ""
        part += f"in {text(f['file'])}: " if "file" in f else ""
        lines.append(f"  - failure, {FAILURES[f['kind']]}: {part}{text(f['detail'])}")
    lines.append(f"  - changed paths: {_paths(check['changed_paths'])}")
    for c in check["transitive_changes"]:
        if c["from"] is None:
            move = f"added {text(c['to'])}"
        elif c["to"] is None:
            move = f"removed {text(c['from'])}"
        else:
            move = f"{text(c['from'])} to {text(c['to'])}"
        lines.append(
            f"  - transitive change: {text(c['name'])} {move} "
            f"({text(c['file'])}, {text(c['dependency'])})"
        )
    for r in check["directive_raises"]:
        said = "Go directive" if r["to"] is None else "Go directive raised"
        lines.append(f"  - {said}: {raise_text(r, check['directive_raises'])}")
    for r in check.get("raised_targets", []):
        lines.append(f"  - {_raised(r)}")
    for p in check.get("pins", []):
        lines.append(
            f"  - pin: {text(p['dependency'])} at {text(p['version'])} in "
            f"{text(_and(p['projects']))}, declared in {text(p['central'])}"
        )
    if check["needs_review"]:
        why = [_paths(check["review_paths"])] if check["review_paths"] else []
        why += ["the Go directive raise"] if check["directive_raises"] else []
        moves = {r["kind"] for r in move_reasons(check)}
        why += [said for kind, said in MOVES_NEED_REVIEW.items() if kind in moves]
        lines.append(f"  - needs review: {'; '.join(why)}")
    return lines


def _raised(raised: dict[str, Any]) -> str:
    """A target the check accepted above its planned version, with its cause."""
    move = (
        f"{text(raised['dependency'])} {text(raised['planned'])} \u2192 {text(raised['version'])}"
    )
    if "superseded_by" in raised:
        new = raised["superseded_by"]
        return (
            f"raised past target, superseded by {text(new['dependency'])}'s move to "
            f"{text(new['version'])}: {move}"
        )
    by = raised["required_by"]
    if "package" in by:
        return (
            f"raised past target by NuGet's resolution: {move}, the minimum "
            f"{text(by['package'])} requires in {text(by['file'])}"
        )
    return (
        f"raised past target by Go's version selection: {move}, which "
        f"{text(by['dependency'])} at {text(by['version'])} requires"
    )


def move_text(reason: dict[str, Any]) -> str:
    """A review reason of `move_reasons` as the report, the PR body and the escalation's
    evidence say it, not yet escaped. A target's ecosystem says what raised it: a lock file's
    package is NuGet's, else Go's."""
    kind, dependency, version = reason["kind"], reason["dependency"], reason["version"]
    name = dependency.rpartition(":")[2]
    if kind == "sdk_raise":
        return f"raises the MSBuild SDK {name} to {version}"
    if kind == "forced_raise":
        by = reason["required_by"]
        return (
            f"raises the central version of {name} to {version}, required by {by['package']} "
            f"in {by['file']}"
        )
    if kind == "pin":
        return f"pins {name} {version} in {_and(reason['projects'])}"
    if dependency.startswith("locked:"):
        return (
            f"{dependency} went past its target to {version}: NuGet's resolution raised it, "
            "since another package of its lock file requires that version"
        )
    return (
        f"{dependency} went past its target to {version}: Go's version selection raised it, "
        "since another target requires that version"
    )


def _and(items: list[str]) -> str:
    """The items as one list in prose, not yet escaped."""
    return " and ".join([", ".join(items[:-1]), items[-1]] if len(items) > 1 else items)


def raise_text(raised: dict[str, Any], raises: list[dict[str, Any]]) -> str:
    """A raise of a go.mod version directive, or the toolchain line Go's tooling removed with
    the go raise of the same file among the raises, as the report and the PR body say it."""
    if raised["to"] is None:
        go = [r["to"] for r in raises if r["file"] == raised["file"] and r["directive"] == "go"]
        after = f" (redundant after raising go to {text(go[0])})" if go else ""
        return f"removed `toolchain {text(raised['from'])}` from {text(raised['file'])}{after}"
    old = "no toolchain line" if raised["from"] is None else text(raised["from"])
    return (
        f"{text(raised['directive'])} in {text(raised['file'])} from {old} to {text(raised['to'])}"
    )


def _ci(ci: dict[str, Any]) -> list[str]:
    reason = f": {text(ci['reason'])}" if "reason" in ci else ""
    lines = [f"- CI: {ci['state']} on commit {text(ci['head'])}{reason}"]
    for run in ci["check_runs"]:
        conclusion = "none yet" if run["conclusion"] is None else text(run["conclusion"])
        lines.append(f"  - {text(run['name'])}: {text(run['status'])}, {conclusion}")
    return lines


# How many lines of a failed command's excerpt the report shows; the record keeps it all.
EXCERPT_LINES = 10


def verification(v: dict[str, Any]) -> list[str]:
    """A verification's lines (decision 6): its result, image, Go versions, refused hosts and
    each command, with the end of a failed command's excerpt. Excerpts are the build's output
    of code an agent or upstream may have written: untrusted, and never shown in a PR."""
    reason = f": {text(v['reason'])}" if "reason" in v else ""
    lines = [f"- Verification: {v['result']}{reason}"]
    if v["image"]:
        lines.append(f"  - image {_short(v['image'])}")
    for go in v["go"]:
        if "version" in go:
            lines.append(f"  - Go in {text(go['module'])}: {text(go['version'])}")
        else:
            lines.append(f"  - Go in {text(go['module'])}: not set, {text(go['refused'])}")
    refused = v["refused_hosts"]
    shown = "unknown, the proxy's log couldn't be read" if refused is None else _paths(refused)
    lines.append(f"  - the proxy refused: {shown}")
    for c in v["commands"]:
        where = "" if c["directory"] == "." else f" in {text(c['directory'])}"
        exit_code = "" if c["exit_code"] is None else f", exit {c['exit_code']}"
        why = f": {text(c['reason'])}" if "reason" in c else ""
        lines.append(
            f"  - {text(c['name'])}{where}: {c['state']}{exit_code}, {c['duration_s']:.1f}s"
            f"{why}; {text(' '.join(c['command']))}"
        )
        if "excerpt" in c:
            tail = [line for line in c["excerpt"].splitlines() if line.strip()][-EXCERPT_LINES:]
            lines += [f"    - {text(line)}" for line in tail]
    return lines


OUTCOMES = {
    "integrated": "integrated",
    "apply_failed": "left out, apply failed",
    "check_failed": "left out, check failed",
    "verify_failed": "left out, verification failed",
    "verify_unknown": "left out this run, verification unknown",
    "refusals_unknown": "left out this run, what the sandbox's proxy refused is unknown",
    "ci_failed": "left out, CI failed",
    "no_applier_yet": "no applier yet",
    "already_attempted": "already attempted",
    "deferred": "deferred",
    "held": "held for the maintainer",
    "closed_by_maintainer": "closed by the maintainer, left closed",
}
FOUND = {
    "absent": "absent",
    "same_scan": "built on the same scanned commit",
    "moved": "built on an earlier scanned commit",
    "unreadable": "unreadable",
    "unknown": "not read",
}
MARKERS = {
    "pushed": "pushed to the fork, so later runs for the same scanned commit, targets and "
    "reasons don't attempt it again",
    "not_pushed": "not pushed",
    "failed": "failed",
    "found": "found from an earlier run",
}
REPAIRS = {
    "passed": "made this run; the repaired change passed its check and verification",
    "failed": "made this run, and failed",
    "not_remembered": "made this run, and failed in a way that may be transient, so it isn't "
    "remembered",
    "deferred": "deferred to a later run",
    "not_run": "not made",
}


def pass_name(number: int) -> str:
    """The name of a followed run's record of one pass, in its run directory, without its
    suffix (.json, .md)."""
    return f"prepare.pass-{number}"


def _followed(follow: dict[str, Any] | None) -> list[str]:
    """Which pass of a followed run the record is, what came of it, the run's spending so far,
    and a line per earlier pass naming its record."""
    if follow is None:
        return []
    number = follow["pass"]
    stage = f" on {follow['stage']}" if "stage" in follow else ""
    then = (
        f"the run stopped: {follow['stop']}{stage}"
        if "stop" in follow
        else f"the next pass waits for {follow['stage']}"
    )
    spent = "unknown" if follow["spent_usd"] is None else f"${follow['spent_usd']:.2f}"
    lines = [
        f"Followed run (--follow), pass {number}, after {follow['seconds']:.0f} seconds: {then}. "
        f"The run's agent spending so far: {spent} of its ${follow['cap_usd']:.2f} cap; this "
        "report's spending is this pass's.",
        "",
    ]
    earlier = [f"- Pass {n}: {pass_name(n)}.json" for n in range(1, number)]
    return lines + ([*earlier, ""] if earlier else [])


def render(record: dict[str, Any]) -> str:
    """The report of a run, which builds the integration."""
    units = record["units"]
    integration = record["integration"]
    policy = record["verification_policy"]
    policy_said = (
        "none declared"
        if policy["source"] == "none"
        else f"{text(policy['path'])} ({policy['source']})"
    )
    lines = [
        f"# Prepare {text(record['subject']['repository'])} at {record['scan']['commit']}",
        "",
        f"Scan record: {text(record['scan']['path'])}. "
        f"Fork: {text(record['fork']['repository'])}. Prepared at {text(record['prepared_at'])} "
        f"for {text(record['date']['value'])} ({record['date']['source']}). "
        f"Verification policy: {policy_said}.",
        "",
        *_followed(record.get("follow")),
        "## Summary",
        "",
        f"{count(len(units), 'unit')} selected.",
        "",
    ]
    tally = Counter(u["outcome"] for u in units)
    lines += [f"- {OUTCOMES[o]}: {tally[o]}" for o in OUTCOMES if tally[o]]
    lines += ["", "## Integration", ""]
    lines += _integration(integration)
    lines += ["", "## Needs the maintainer", ""]
    blocking = [
        f"- {text(fork_ci.blocking_text(name))}, and blocks the release"
        for name in fork_ci.blocking(integration.get("ci"))
    ]
    subject = record["subject"]["repository"]
    notices = [n for n in needs_of(record) if n.category in ("spending", "stuck")]
    lines += [
        f"- {e['category']}, {text(_concerns(e))}: {text(e['reason'])}"
        + "".join(f"\n  - {text(x)}" for x in e["evidence"])
        for e in record["escalations"]
    ] + [f"- {need_text(n, subject)}" for n in notices] + blocking or ["Nothing."]
    lines += ["", "## Units", ""]
    if not units:
        lines += ["No units were selected.", ""]
    for unit in units:
        lines += _unit(unit)
    spending = record["spending"]
    spent = (
        f"unknown: {text(spending['reason'])}"
        if spending["spent_usd"] is None
        else f"${spending['spent_usd']:.2f}"
    )
    lines += [
        "## Agent spending",
        "",
        f"Spent {spent} of a ${spending['cap_usd']:.2f} cap; each step at most "
        f"${spending['step_usd']:.2f}, and a step starts only with ${spending['minimum_usd']:.2f} "
        "left.",
        "",
        "## Tools",
        "",
    ]
    lines += [
        f"- {text(t['name'])} {text(t['version'])} in {_short(t['image'])}" for t in record["tools"]
    ] or ["No sandbox was started."]
    release = record["release_pr"]
    said = release["action"]
    if "pr" in release:
        said += f", [#{release['pr']['number']}]({release['pr']['url']})"
    if "head" in release:
        said += f" at {release['head']}"
    why = release.get("reason") or release.get("error")
    lines += ["", "## Release PR", "", said + (f": {text(why)}" if why else "")]
    if "ci" in release:
        lines += ["", "Its CI on the subject:", ""]
        lines += _ci(release["ci"]) + _failed_checks(release["ci"])
    if "comment" in release:
        lines += ["", *_comment(release["comment"])]
    if record.get("closing", {}).get("state") == "not_done":
        lines += ["", f"Unit PRs not closed: {text(record['closing']['reason'])}"]
    return "\n".join(lines) + "\n"


def _comment(comment: dict[str, Any]) -> list[str]:
    """What came of the release PR's comment on its breaking updates, and the agent's steps."""
    said = comment["state"]
    if said == "none":
        said = "none, it holds no breaking update"
    if "url" in comment:
        said = f"[{said}]({comment['url']})"
    if "reason" in comment:
        said += f": {text(comment['reason'])}"
    steps = [line for step in comment.get("steps", []) for line in _step(step)]
    return [
        f"Its comment on what the breaking updates change: {said}",
        *([""] if steps else []),
        *steps,
    ]


def _concerns(escalation: dict[str, Any]) -> str:
    concerns = escalation["concerns"]
    return concerns.get("unit") or f"setting {concerns['setting']}"


def _integration(integration: dict[str, Any]) -> list[str]:
    found = integration["found"]
    why = f": {text(found['reason'])}" if "reason" in found else ""
    guard = integration["guard"]
    push = integration["push"]
    lines = [
        f"- Branch: {integration['branch']} on {integration['scanned']}, found "
        f"{FOUND[found['state']]}{why}",
        f"- Tip: {integration['tip']}",
        f"- Guard: {guard['state']}"
        + (", when checked again before the integration's push" if guard.get("rechecked") else ""),
    ]
    lines += [f"  - {text(p['setting'])}: {text(p['detail'])}" for p in guard["problems"]]
    error = f": {text(push['error'])}" if "error" in push else ""
    lines.append(f"- Push: {push['state'].replace('_', ' ')}{error}")
    lines.append(
        "- Groups, from the scanned commit up:" if integration["groups"] else "- Groups: none"
    )
    for g in integration["groups"]:
        repaired = ", with its repair" if g["repair"] else ""
        commits = count(g["commits"], "commit")
        lines.append(f"  - {text(g['unit'])}: {commits}{repaired}, top {g['top']}")
    if "base_branch" in integration:
        base = integration["base_branch"]
        error = f": {text(base['error'])}" if "error" in base else ""
        lines.append(f"- sdlc/base at the scanned commit: {base['state'].replace('_', ' ')}{error}")
    if "fork_pr" in integration:
        lines.append(f"- PR inside the fork: {_fork_pr(integration['fork_pr'])}")
    if "ci" in integration:
        lines += _ci(integration["ci"])
        lines += _failed_checks(integration["ci"])
    if "repair" in integration:
        lines += _integration_repair(integration["repair"])
    if "search" in integration:
        lines += _search(integration["search"])
    dry = integration["dry_run"]
    reason = f": {text(dry['reason'])}" if "reason" in dry else ""
    run = f" ({text(dry['run'])})" if "run" in dry else ""
    dispatched = ", dispatched this run" if dry["dispatched"] else ""
    built = f", built {', '.join(dry['outputs'])}" if dry["outputs"] else ""
    lines.append(f"- Dry run: {dry['state'].replace('_', ' ')}{dispatched}{built}{run}{reason}")
    releasable = integration["releasable"]
    lines.append(f"- Releasable: {'yes' if releasable['value'] else 'no'}")
    lines += [f"  - waits for: {text(w)}" for w in releasable["waits_for"]]
    return lines


def _failed_checks(ci: dict[str, Any]) -> list[str]:
    checks = ci["failed_checks"]
    if not checks:
        return []
    base = ci.get("base", {})
    said = "read" if base.get("state") == "read" else f"unknown: {text(base.get('reason', ''))}"
    lines = [f"- Failed checks, against the scanned commit's CI ({said}):"]
    for title in fork_ci.GROUPS:
        names = [
            f"{text(c['name'])} ({c['base'].replace('_', ' ')})"
            for c in checks
            if fork_ci.group_of(c) == title
        ]
        if names:
            lines.append(f"  - {title}: {', '.join(names)}")
    return lines


INTEGRATION_REPAIRS = {
    "kept": "kept from an earlier run for the same scanned commit",
    "carried": "carried onto the scanned commit with every unit below it, checked and verified",
    "built": "made this run, checked and verified, and on the branch; CI runs again on it",
}


SEARCHES = {
    "testing": "testing a prefix this run",
    "pending": "waiting for the prefix under test",
    "found": "found the culprit",
    "unknown": "unknown",
}


def _search(found: dict[str, Any]) -> list[str]:
    """The search for the unit that breaks CI: its state, the failing checks, each prefix."""
    said = SEARCHES[found["state"]]
    if "culprit" in found:
        said += f", {text(found['culprit'])}"
    if "reason" in found:
        said += f": {text(found['reason'])}"
    checks = ", ".join(text(c) for c in found["failing_checks"])
    lines = [f"- Search: {said}", f"  - failing checks: {checks}"]
    testing = found.get("testing", {}).get("commit")
    for prefix in found["prefixes"]:
        marked = " (under test on sdlc/trial)" if prefix["commit"] == testing else ""
        lines.append(
            f"  - up to {text(prefix['unit'])}, {prefix['commit']}: {prefix['result']}{marked}"
        )
    return lines


CARRIES = {
    "failed": "and failed, so it was dropped",
    "not_remembered": "with a result that may be transient, so the fork's branch is left",
}


def _integration_repair(repair: dict[str, Any]) -> list[str]:
    """The integration's repair: on the branch, how it joined; else what became of it."""
    if repair["state"] == "passed":
        said = INTEGRATION_REPAIRS[repair["joined"]]
    elif "step" in repair and not repair["step"]["this_run"]:
        said = f"carried from an earlier run, {CARRIES[repair['state']]}: {text(repair['detail'])}"
    else:
        said = REPAIRS[repair["state"]].replace("the repaired change", "the repair")
        said += f": {text(repair['detail'])}"
    lines = [f"- Integration repair: {said}"]
    if "failed_checks" in repair:
        checks = ", ".join(text(name) for name in repair["failed_checks"])
        lines.append(f"  - failed checks whose output it got: {checks}")
    return lines


def _fork_pr(state: dict[str, Any]) -> str:
    said = state["state"].replace("_", " ")
    if "pr" in state:
        said += f", #{state['pr']['number']} ({text(state['pr']['url'])})"
    if "error" in state:
        said += f": {text(state['error'])}"
    return said


def _unit(unit: dict[str, Any]) -> list[str]:
    breaking = " (breaking)" if unit["breaking"] else ""
    lines = [
        f"### {unit['position']}. {text(unit['name'])}{breaking}",
        "",
        f"- Outcome: {OUTCOMES[unit['outcome']]}",
    ]
    if "joined" in unit:
        lines.append(f"- Joined: {unit['joined']}")
    if "built_on" in unit:
        lines.append(f"- Built on: {unit['built_on']}")
    for t in unit["targets"]:
        pseudo = ", a pseudo-version" if t.get("pseudo_version") else ""
        lines.append(
            f"- Target: {text(t['dependency'])} {_version(t['current'])} to "
            f"{text(t['version'])}{pseudo}"
        )
    if "stopped" in unit:
        s = unit["stopped"]
        dep = f" [{text(s['dependency'])}]" if "dependency" in s else ""
        lines.append(f"- Stopped: {text(s['detail'])}{dep}")
    if "closed_pr" in unit:
        lines += _closed(unit["closed_pr"])
    if "marker" in unit:
        m = unit["marker"]
        detail = f": {text(m['detail'])}" if "detail" in m else ""
        lines.append(f"- Marker ({m['outcome'].replace('_', ' ')}): {MARKERS[m['state']]}{detail}")
    if unit.get("review"):
        lines.append("- Needs review: " + "; ".join(_evidence(r) for r in unit["review"]))
    if "repair" in unit:
        r = unit["repair"]
        detail = f": {text(r['detail'])}" if "detail" in r else ""
        lines.append(f"- Repair, for its {r['trigger']}: {REPAIRS[r['state']]}{detail}")
    lines.append(f"- Steps: {len(unit['steps'])}" if unit["steps"] else "- Steps: none")
    for step in unit["steps"]:
        lines += _step(step)
        if "budget_usd" in step:
            lines.append(f"    - budget ${step['budget_usd']:.2f}")
    if "check" in unit:
        lines += _check(unit["check"])
        lines += _derived(unit["check"]["derived_targets"])
    if "derived_targets" in unit:
        lines.append("- Kept: not checked again; from its trailers:")
        lines += _derived(unit["derived_targets"])
    if "verification" in unit:
        lines += verification(unit["verification"])
    return [*lines, ""]


def _derived(targets: list[dict[str, Any]]) -> list[str]:
    return [f"  - derived target: {derived_text(d)}" for d in targets]


def derived_text(derived: dict[str, Any]) -> str:
    """A derived target with its cause, as the report and the PR body say it, escaped."""
    move = f"{text(derived['dependency'])} {text(derived['current'])} to {text(derived['version'])}"
    if "sets" in derived:
        return f"{move}, the MSBuild SDK raise that sets {text(_and(derived['sets']))}"
    if "required_by" in derived:
        by = derived["required_by"]
        return f"{move}, the minimum {text(by['package'])} requires in {text(by['file'])}"
    cause = derived["raise"]
    return f"{move}, after go in {text(cause['file'])} went to {text(cause['to'])}"


def _evidence(reason: dict[str, Any]) -> str:
    if reason["kind"] == "transitive_modules":
        modules = reason["modules"]
        return text(f"review: supply chain ({count(len(modules), 'module')}: {', '.join(modules)})")
    if reason["kind"] in MOVE_KINDS:
        return text(move_text(reason))
    detail = reason.get("path") or reason.get("dependency")
    return text(f"{reason['kind']} ({detail})" if detail else reason["kind"])
