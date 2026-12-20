"""The stages that push the integration to the fork and read what GitHub says of it: CI, the PR
inside the fork, the dry run and the release CI, and whether it is releasable."""

from pathlib import Path
from typing import Any

from sdlc import (
    branch,
    ci,
    deliver,
    fork_ci,
    integration_branch,
    release,
)
from sdlc.dependabot import Unavailable
from sdlc.prepare.reasons import (
    APPLY_FAILED,
    BASE_MOVED,
    BASE_NOT_AT_SCAN,
    BASE_NOT_KEPT,
    BASE_UNREAD,
    CHECK_FAILED,
    CI_FAILED,
    CI_NOT_PASSED,
    DEFERRED,
    DRY_RUN_CONCLUDED,
    DRY_RUN_UNDISPATCHED,
    HELD,
    HELD_BACK,
    INTEGRATION_MOVED,
    NO_UNIT,
    NOTHING_JOINED,
    OUTPUTS_UNREAD,
    REFUSALS_UNKNOWN,
    TIP_NOT_ON_FORK,
    VERIFY_FAILED,
    VERIFY_UNKNOWN,
    WAITS_CI,
    WAITS_DRY_RUN,
    WAITS_FAILED,
    WAITS_PUSH,
    WAITS_RELEASE_CI,
    WAITS_UNIT,
)
from sdlc.prepare.run import Run, _detail, _same, _State, _targets
from sdlc.prepare_record import (
    DETAIL_LENGTH,
)
from sdlc.subject import SubjectError

# The stages `releasable` checks, in order, are `unit`, `push`, `ci` (the fork's), `dry_run`
# and `release_ci` (the release PR's CI on the subject); each is `passed`, `pending`,
# `not_started` (CI with no check runs yet on a tip, or a dispatched dry run GitHub doesn't
# list yet), `failed`, `unknown` or `not_needed` (a push the fork didn't need, or no unit to
# release at all). A followed run decides from them (factory-visibility, design decision 2).
#
# A stage's state by the record's state of what it checks; a state not listed is the default.
# A push not attempted is unknown while the guard is, since whether it may push isn't known.
_PUSH = {"pushed": "passed", "not_needed": "not_needed"}  # else failed
_CI = {"passed": "passed", "pending": "pending", "failed": "failed"}  # else unknown
# A dry run not started waits on the stages before it, which say why.
_DRY_RUN = {"passed": "passed", "pending": "pending", "not_started": "pending", "failed": "failed"}


def releasable(
    integration: dict[str, Any], release_ci: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Whether the integration is releasable (decision 10): a unit on it, its tip on the fork,
    CI on that tip complete without a failure, the release dry run on it passed, and no failure
    that blocks the release. Anything pending or unknown makes it not releasable; what it waits
    for, or what blocks it, is said in the order of those conditions. `release_ci` is the release
    PR's CI on the subject, once it is read: only a readable failure there for the same tip
    counts against it.

    `stages` holds the state of each condition checked, in that order: none after a
    missing unit or a tip that isn't on the fork. `waits_for` is the text of the stages that keep
    it unreleasable."""
    judged = _stages(integration, release_ci)
    waits = [w for _, said in judged for w in said]
    return {
        "value": not waits,
        "waits_for": [w[:DETAIL_LENGTH] for w in waits],
        "stages": [stage for stage, _ in judged],
    }


# A stage's state, and what it waits for or what blocks the release.
_Judged = tuple[dict[str, Any], list[str]]


def _stages(integration: dict[str, Any], release_ci: dict[str, Any] | None) -> list[_Judged]:
    if not any(g["unit"] != integration_branch.NAME for g in integration["groups"]):
        return [_stage("unit", "not_needed", [WAITS_UNIT])]
    tip, push = integration["tip"], integration["push"]
    stages = [_stage("unit", "passed")]
    pushed = _PUSH.get(push["state"], "failed")
    if push["state"] == "not_attempted" and integration.get("guard", {}).get("state") == "unknown":
        pushed = "unknown"
    if pushed not in ("passed", "not_needed"):
        said = push["state"].replace("_", " ")
        return [*stages, _stage("push", pushed, [WAITS_PUSH.format(push=said)])]
    stages += [
        _stage("push", pushed),
        _fork_ci_stage(integration),
        _dry_run_stage(integration["dry_run"], tip),
    ]
    if release_ci is not None and release_ci["head"] == tip:
        readable = [c["name"] for c in release_ci.get("failed_checks", []) if c["readable"]]
        waits = [WAITS_RELEASE_CI.format(checks=", ".join(readable))] if readable else []
        # An unreadable failure is the maintainer's to judge: it fails the stage, not the gate.
        stages.append(({"stage": "release_ci"} | ci_stage(release_ci), waits))
    return stages


def _stage(stage: str, state: str, waits: list[str] | None = None) -> _Judged:
    return {"stage": stage, "state": state}, waits or []


def ci_stage(ci_record: dict[str, Any]) -> dict[str, Any]:
    """The stage state of a commit's CI as read (`ci.read`): `not_started` when it has no check
    runs and nothing runs or awaits approval, and `awaiting_approval` when GitHub holds it for
    the maintainer."""
    if ci.not_started(ci_record):
        return {"state": "not_started"}
    found: dict[str, Any] = {"state": _CI.get(ci_record["state"], "unknown")}
    if ci_record.get("awaiting_approval"):
        found["awaiting_approval"] = True
    return found


def _fork_ci_stage(integration: dict[str, Any]) -> _Judged:
    """The fork's CI on the tip. Not read on it, it is pending when the tip or sdlc/base was
    pushed this run, so that CI runs on it again, and unknown otherwise. A check that failed
    on the scanned commit too blocks the release, and fails the stage."""
    tip, ci_record = integration["tip"], integration.get("ci")
    if ci_record is None or ci_record["head"] != tip:
        moved = "pushed" in (
            integration["push"]["state"],
            integration.get("base_branch", {}).get("state"),
        )
        waits = [WAITS_CI.format(state="not read on it yet")]
        return _stage("ci", "pending" if moved else "unknown", waits)
    waits = [
        f"{fork_ci.blocking_text(name)}, and blocks the release"
        for name in fork_ci.blocking(ci_record)
    ]
    if ci_record["state"] == "failed":
        others = [c["name"] for c in ci_record["failed_checks"] if c["base"] != "pre_existing"]
        if others:
            waits.append(WAITS_FAILED.format(checks=", ".join(others)))
    elif ci_record["state"] != "passed":
        reason = f": {ci_record['reason']}" if ci_record.get("reason") else ""
        waits.append(WAITS_CI.format(state=ci_record["state"] + reason))
    return {"stage": "ci"} | ci_stage(ci_record), waits


def _dry_run_stage(dry: dict[str, Any], tip: str) -> _Judged:
    """The release dry run on the tip: passed only on the tip, having built something; not
    started while GitHub lists no run of the one this run dispatched."""
    if dry["state"] == "pending" and dry["dispatched"] and "run" not in dry:
        return _stage("dry_run", "not_started", [WAITS_DRY_RUN.format(state="pending")])
    if dry["state"] != "passed":
        said = dry["state"].replace("_", " ")
        if dry.get("reason"):
            said += f": {dry['reason']}"
        state = _DRY_RUN.get(dry["state"], "unknown")
        return _stage("dry_run", state, [WAITS_DRY_RUN.format(state=said)])
    if dry.get("head") != tip:
        return _stage(
            "dry_run", "unknown", [WAITS_DRY_RUN.format(state="passed on another commit")]
        )
    if not dry["outputs"]:
        said = "passed, naming nothing it built"
        return _stage("dry_run", "unknown", [WAITS_DRY_RUN.format(state=said)])
    return _stage("dry_run", "passed")


def _found(
    checkout: Path, run: Run
) -> tuple[dict[str, Any], str | None, integration_branch.Integration | None]:
    """How the run found `sdlc/integration` on the fork, for the record, the tip the push may
    replace, and the branch when it could be read, whose groups the run may keep or carry. A
    branch that can't be read is rebuilt from the scanned commit: nothing of it is kept."""
    scanned = run.scan["subject"]["commit"]
    try:
        found = integration_branch.read(checkout, run.fork.url)
    except integration_branch.IntegrationError as error:
        reason = deliver.redact(str(error), *run.tokens())[:DETAIL_LENGTH]
        return {"state": "unknown", "reason": reason or "unknown"}, None, None
    if found is None:
        return {"state": "absent"}, None, None
    if isinstance(found, integration_branch.Unreadable):
        reason = found.why[:DETAIL_LENGTH] or "unknown"
        return {"state": "unreadable", "tip": found.tip, "reason": reason}, found.tip, None
    state = "same_scan" if found.base == scanned else "moved"
    return {"state": state, "tip": found.tip}, found.tip, found


def _push(
    checkout: Path,
    run: Run,
    tip: str,
    found: tuple[dict[str, Any], str | None],
    held_back: list[str],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Push the integration's tip to the fork in place of what the run found there, unless
    the fork has it already or the guard isn't met; and `sdlc/base` with it, at the scanned
    commit, first, so that the PR inside the fork compares the tip with the scanned commit
    (decision 8). The fork's branch is left as it is when nothing joined, and when it holds
    the group of a unit this run left out for a reason that may pass, so that the next run
    keeps or carries that group rather than building it again (`_held_back`). Returns the
    integration's push and sdlc/base's, None when the run has no tip to judge on the fork."""
    if not run.may_push():
        return {"state": "not_attempted"}, None
    state, fork_tip = found[0]["state"], found[1]
    nothing = tip == run.scan["subject"]["commit"]
    if state == "absent" and nothing:
        return {"state": "not_needed"}, None  # the fork has nothing to replace
    if fork_tip == tip:
        return {"state": "not_needed"}, None if nothing else _base_branch(checkout, run)
    if state == "unknown" and nothing:
        # What the fork has isn't known, and there is nothing of this run's to push.
        return {"state": "not_attempted"}, None
    if held_back:
        return {"state": "left", "reason": HELD_BACK.format(units=", ".join(held_back))}, None
    if nothing:
        return {"state": "left", "reason": NOTHING_JOINED}, None
    if not run.recheck(checkout, tip):
        return {"state": "not_attempted"}, None
    base = _base_branch(checkout, run)
    if base["state"] not in ("pushed", "not_needed"):
        return {"state": "failed", "error": BASE_NOT_KEPT}, base
    return _pushed(checkout, run, integration_branch.BRANCH, tip, fork_tip, "integration"), base


def _pushed(
    checkout: Path, run: Run, ref: str, head: str, lease: str | None, name: str
) -> dict[str, Any]:
    """Push one of the factory's branches, and the record's push. `name` is what an unexpected
    refusal is recorded against."""
    try:
        run.push(checkout, ref, head, lease)
    except deliver.PushRefused as error:
        run.unexpected.append(name)  # the guard refused the system's own push
        return {"state": "failed", "error": _detail(str(error), run)}
    except deliver.LeaseRefused as error:
        return {"state": "refused", "error": _detail(str(error), run)}
    except deliver.DeliveryError as error:
        return {"state": "failed", "error": _detail(str(error), run)}
    return {"state": "pushed"}


def _base_branch(checkout: Path, run: Run) -> dict[str, Any]:
    """Keep `sdlc/base` on the fork at the scanned commit: the base of the PRs inside the fork,
    against which the subject's CI filters its paths (decision 8)."""
    scanned = run.scan["subject"]["commit"]
    try:
        head = branch.fork_head(checkout, run.fork.url, deliver.FORK_BASE)
    except SubjectError as error:
        return {"state": "failed", "error": _detail(f"sdlc/base couldn't be read: {error}", run)}
    if head == scanned:
        return {"state": "not_needed"}
    return _pushed(checkout, run, deliver.FORK_BASE, scanned, head, "base")


def _on_fork(
    checkout: Path,
    run: Run,
    tip: str,
    groups: list[dict[str, Any]],
    push: dict[str, Any],
    base: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The subject's CI and the release dry run on the integration's tip on the fork
    (decision 8), and the tip's check runs as read, with their ids: the PR inside the fork
    from `sdlc/integration` into `sdlc/base`, the tip's CI read with the read-only token, and
    the dry run: read when one exists for the tip, else dispatched once CI passed. Nothing here
    is judged on what an agent wrote (decision 15).

    CI is judged only when `sdlc/base` was at the scanned commit when the tip's CI started: it
    was already, or it moved in the same push as the tip. When it had to move under a tip the
    fork already had, the PR inside the fork is closed and opened again, so that CI runs again
    against the scanned commit, and this run judges nothing."""
    if not any(g["unit"] != integration_branch.NAME for g in groups):
        return {"dry_run": _not_started(NO_UNIT)}, []
    if push["state"] not in ("pushed", "not_needed"):
        why = TIP_NOT_ON_FORK.format(push=push["state"].replace("_", " "))
        return {"dry_run": _not_started(why)}, []
    if base is None or base["state"] not in ("pushed", "not_needed"):
        return {"dry_run": _not_started(BASE_NOT_AT_SCAN)}, []
    if base["state"] == "pushed" and push["state"] == "not_needed":
        # The tip's CI ran against another base: it runs again, and the next run judges it.
        return {"fork_pr": _fork_pr(run, renew=True), "dry_run": _not_started(BASE_MOVED)}, []
    found: dict[str, Any] = {"fork_pr": _fork_pr(run)}
    run.progress("reading CI on the fork")
    read, check_runs, runs = fork_ci.read_ci(run.fork.repository, tip, run.read_token, get=run.get)
    found["ci"] = _classified(run, read)
    found["dry_run"] = _dry_run(checkout, run, tip, found["ci"], runs)
    return found, check_runs


def _classified(run: Run, read: dict[str, Any]) -> dict[str, Any]:
    """The tip's CI with each failed check classified against the scanned commit's CI on the
    subject (decision 9), which is read only when a check failed. A base that can't be read
    makes every failed check base unknown."""
    if not any(r["conclusion"] in fork_ci.FAILED for r in read["check_runs"]):
        return fork_ci.classify(read, [])
    scanned = run.scan["subject"]["commit"]
    try:
        base = fork_ci.base_runs(run.fork.subject, scanned, run.read_token, get=run.get)
    except Unavailable as error:
        return fork_ci.classify(read, None, _detail(BASE_UNREAD.format(error=error), run))
    return fork_ci.classify(read, base)


def _release_ci(
    run: Run, found: Any, integration: dict[str, Any]
) -> tuple[dict[str, dict[str, Any]], str | None]:
    """The open release PR's head, None when none is open or its head isn't known, and the
    release PR's CI on the subject, by commit, read with the read-only token and
    classified against the scanned commit's CI like the integration's (decision 9): on the
    open release PR's head, and on the integration's tip when that tip is releasable without it
    and may be pushed to the PR, since check runs belong to a commit and the tip may have some
    already. Nothing when no release PR is open, or its head isn't known, and the tip can't be
    delivered."""
    heads = []
    head = release.head_of(found) if isinstance(found, dict) else None
    if head is not None:
        heads.append(head)
    tip = integration["tip"]
    if not isinstance(found, deliver.DeliveryError) and integration["releasable"]["value"]:
        heads.append(tip)
    return {h: _subject_ci(run, h) for h in dict.fromkeys(heads)}, head


def _subject_ci(run: Run, head: str) -> dict[str, Any]:
    read, _, _ = fork_ci.read_ci(run.fork.subject, head, run.read_token, get=run.get)
    return _classified(run, read)


def _with_release_ci(
    run: Run, release_pr: dict[str, Any], pr_head: str | None, read: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """The record's `release_pr` with its CI on the subject on the PR's head: as read before
    delivery for that head, else read for the head delivery pushed. A closed PR, or none, has
    none, nor has a kept PR whose head isn't known."""
    if release_pr["action"] not in ("kept", "opened", "updated"):
        return release_pr
    # Kept: its head is the open PR's, read before delivery, when it was known.
    head = release_pr.get("head") or pr_head
    if head is None:
        return release_pr
    return release_pr | {"ci": read.get(head) or _subject_ci(run, head)}


def _fork_pr(run: Run, *, renew: bool = False) -> dict[str, Any]:
    return _fork_pr_of(run, integration_branch.BRANCH, renew=renew)


def _fork_pr_of(run: Run, ref: str, *, renew: bool = False) -> dict[str, Any]:
    """The PR inside the fork from `ref` into sdlc/base, opened when there is none."""
    try:
        link, action = run.open_fork_pr(ref, renew=renew)
    except deliver.PushRefused:
        return {"state": "not_attempted"}
    except deliver.DeliveryError as error:
        return {"state": "failed", "error": _detail(str(error), run)}
    return {"state": action, "pr": link}


def _not_started(reason: str) -> dict[str, Any]:
    return {"state": "not_started", "dispatched": False, "outputs": [], "reason": reason}


def _dry_run(
    checkout: Path,
    run: Run,
    tip: str,
    ci_record: dict[str, Any],
    runs: list[fork_ci.WorkflowRun],
) -> dict[str, Any]:
    """The release dry run on the tip: the latest release.yml run dispatched on
    `sdlc/integration` for it, whatever CI shows now, with what it built when it passed;
    else, once CI passed, dispatched now, once, as a snapshot without a tag, after the fork's
    branch is read again to be the tip."""
    unknown = {"state": "unknown", "head": tip, "dispatched": False, "outputs": []}
    pending = {"state": "pending", "head": tip, "dispatched": True, "outputs": []}
    found = fork_ci.release_run(runs, integration_branch.BRANCH)
    if found is None and tip in run.dispatched:
        return pending  # an earlier pass dispatched it; GitHub doesn't list it yet
    if found is None:
        if ci_record["state"] != "passed":
            return _not_started(CI_NOT_PASSED.format(state=ci_record["state"]))
        why = run.release_unready()
        if why is None:
            why = _moved_on(checkout, run, tip)
        if why is not None:
            return unknown | {"reason": why[:DETAIL_LENGTH]}
        try:
            run.dispatch_dry_run()
        except deliver.DeliveryError as error:
            return unknown | {"reason": _detail(DRY_RUN_UNDISPATCHED.format(error=error), run)}
        run.dispatched.add(tip)
        return pending
    state = fork_ci.state_of(found)
    dry = {"state": state, "head": tip, "dispatched": False, "run": found.url, "outputs": []}
    if state == "unknown":
        conclusion = found.conclusion or found.status
        return dry | {"reason": _detail(DRY_RUN_CONCLUDED.format(conclusion=conclusion), run)}
    if state == "passed":
        try:
            built = fork_ci.outputs(run.fork.repository, found, run.read_token, get=run.get)
        except Unavailable as error:
            reason = _detail(OUTPUTS_UNREAD.format(error=error), run)
            return dry | {"state": "unknown", "reason": reason}
        if not built:
            reason = OUTPUTS_UNREAD.format(error="no build or image job succeeded")
            return dry | {"state": "unknown", "reason": reason}
        dry["outputs"] = built
    return dry


def _moved_on(checkout: Path, run: Run, tip: str) -> str | None:
    """Why the dispatch would build another commit than the tip, or None when the fork's
    `sdlc/integration` is still at it: GitHub runs a dispatch on the branch's head then."""
    try:
        head = branch.fork_head(checkout, run.fork.url, integration_branch.BRANCH)
    except SubjectError as error:
        return _detail(f"sdlc/integration couldn't be read again: {error}", run)
    if head != tip:
        return INTEGRATION_MOVED
    return None


def _held_back(entries: list[dict[str, Any]], state: _State) -> list[str]:
    """The units this run left out for a reason that may pass (deferred, unknown, an error, or
    a marker that wasn't pushed) whose group, for the same targets and reasons, the branch
    found on the fork holds, where a later run could still keep or carry it: a group judged by
    other gate rules, or found for the same scanned commit with commits by another identity,
    is built again anyway, so holding the branch back for it would only rebuild it, with the
    agent, run after run."""
    if state.found is None:
        return []
    kept = state.found.base == state.scanned
    usable = [
        g
        for g in state.found.groups
        if integration_branch.reusable(g, kept=kept, identity=state.identity) is None
    ]
    held = []
    for entry in entries:
        outcome = entry["outcome"]
        passing = outcome in (DEFERRED, VERIFY_UNKNOWN, REFUSALS_UNKNOWN) or (
            outcome in (APPLY_FAILED, CHECK_FAILED, VERIFY_FAILED, CI_FAILED, HELD)
            and (entry.get("marker") or {}).get("state") != "pushed"
        )
        targets = _targets(entry)
        if passing and any(_same(g, entry["name"], targets, entry["reasons"]) for g in usable):
            held.append(entry["name"])
    return held
