"""Take each unit a scan selected through apply, check and delivery, and read its CI back.

For each unit, in a disposable checkout of the scanned commit:
- a unit whose last PR the maintainer closed, for the same targets, is left alone
  (`closed.respected`): nothing is built, pushed or opened for it, not even a marker;
- read the unit's branch from the fork, and decide whether to rebuild it (design decision 2);
- a branch that is kept is checked again as it is on the fork. One that passes is delivered
  without a push. One whose check can't establish what it does is left as it is, unknown, and
  so is one that carries a repair: rebuilding it would drop the repair. Only a definite
  failure of a branch without a repair rebuilds it;
- a rebuild applies the unit on a fresh branch at the scanned commit and checks the result:
  the generic applier applies a routine unit, the agent a breaking one (`agent`), and the same
  check gates both. A kept branch isn't rebuilt, so the agent doesn't run again for it;
- a change that passed is delivered (`deliver`), and its PR's CI read with the scan's token,
  on the change itself: for a branch that ends in a repair's marker, which doesn't start CI,
  the commit below the marker (`branch.Found.change`);
- a kept branch whose PR's CI definitely failed, and that carries no repair, is repaired once
  (`_repair`): the agent gets the unit, the delivered change's diff and the failed checks'
  output (`sdlc.repair`), in the same sandbox, copy-back and commit as an apply. CI that
  awaits approval is pending, never failed, so another app's failed check doesn't spend the
  repair before the subject's own CI has run: the repair is deferred, with the reason. The repaired
  change goes through the same check; one that passes is pushed with `Sdlc-Repair: true`, and
  its CI is read again by the next run. A repair that fails, by the agent's own stop, a
  refusal or a check that failed definitely, is remembered by a marker commit on top of the
  delivered change, with `Sdlc-Repair: true`, so the PR's change stays as it was and no
  further repair is made. A branch that carries a repair, or its marker, whose CI failed is
  reported as failed. An error that may be transient leaves no marker, and the next run
  repairs again.

The agent gets a breaking unit only when it needs a rebuild: at most `max_agent_units` of them
per run, in the selection's order, and only those `agent_units` names when it is set; a unit
refused before the agent runs doesn't count. Any other is deferred to a later run, with the
reason. A repair counts like an apply, and one the run can't give the agent is deferred too,
with the reason. An agent attempt that fails, by the agent's own stop, a refusal or a check
that failed definitely, is remembered on the fork by a marker commit (`branch.commit_marker`)
on `sdlc/<unit>`, unless the unit has an open PR, whose checked change is kept. An error that may
be transient, such as a container that couldn't run or a check that could only say what it
couldn't tell, is never remembered: the next run tries again. A later run that finds the
marker, with the same base and targets, doesn't give the unit to the agent again: it records
the unit as already attempted, with the earlier outcome.

Nothing is pushed until GitHub confirms that Actions is off on the fork (`deliver.actions_off`).
Every unit ends with an outcome; a failure to read the fork, push or open the PR is a failed
delivery, never a success. So is an error nothing here expected: it is recorded for its unit,
by its type only, whatever was pushed before it, and the run goes on with the next unit.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sdlc import agent, branch, check, ci, closed, deliver, derive, footprint, repair, verify_policy
from sdlc.apply import Stopped, apply_unit
from sdlc.dependabot import get as http_get
from sdlc.prepare_record import (
    DETAIL_LENGTH,
    FAILED,
    FAILED_ATTEMPTS,
    TARGET_FIELDS,
    awaits_approval_failed,
)
from sdlc.subject import SubjectError, _git, github_url

APPLY_FAILED = "apply_failed"
CHECK_FAILED = "check_failed"
DELIVERY_FAILED = "delivery_failed"
ALREADY_ATTEMPTED = "already_attempted"
DEFERRED = "deferred"
CLOSED_BY_MAINTAINER = "closed_by_maintainer"
MAX_AGENT_UNITS = 2
AGENT_NOT_GIVEN = (
    "A breaking unit goes to the agent, and this run gives the agent only the units it names; "
    "it is deferred to a later run."
)
AGENT_UNITS_SPENT = (
    "A breaking unit goes to the agent, and this run gave the agent as many units as it may "
    "({count}); it is deferred to a later run."
)
ATTEMPTED = (
    "An earlier run gave this change to the agent, and the attempt failed: {why}. The fork's "
    "marker remembers it, so the agent doesn't attempt it again until the scanned commit or "
    "the targets change."
)
MARKER_KEPT_PR = (
    "The unit has an open PR, whose checked change is kept, so no marker was pushed; the next "
    "run attempts the unit again."
)
NOT_RECHECKED = (
    "The fork's branch couldn't be checked again, so what it does is unknown; it is left as it "
    "is, and so is its PR."
)
UNKNOWN_CHECK = (
    "the change's check couldn't tell whether it passes ({failures} unknown); that may be "
    "transient, so it isn't remembered and the next run tries again"
)
REPAIRED_FAILED = (
    "The fork's branch carries a repair and failed its check again. It isn't rebuilt, which "
    "would drop the repair; it is left as it is, and so is its PR."
)
REPAIR_NOT_GIVEN = (
    "CI failed, and a repair goes to the agent, which this run gives only the units it names; "
    "the repair is deferred to a later run."
)
REPAIR_UNITS_SPENT = (
    "CI failed, and this run gave the agent as many units as it may ({count}); the repair is "
    "deferred to a later run."
)
REPAIR_AWAITING_APPROVAL = (
    "the subject's CI awaits approval, so its own checks haven't run; another app's check that "
    "failed isn't repaired before they have, and the repair is deferred to a later run"
)
REPAIR_NOT_RUN = "the repair couldn't be made: {why}"
REPAIR_CI_OTHER = "the failed CI is not of the branch's head, so the branch isn't repaired"
REPAIR_AFTER_PUSH = (
    "the change was pushed this run, so it isn't repaired before the next run reads its CI again"
)
REPAIR_NOT_REMEMBERED = (
    "the repair failed in a way that may be transient, so it isn't remembered and the next run "
    "repairs again: {why}"
)
REPAIR_FAILED = (
    "the repair failed: {why}. Its marker on top of the delivered change remembers it, so no "
    "further repair is made."
)


@dataclass
class Run:
    """What a prepare run delivers with: the scan record it works from, the policy text the
    scan's inventory was made with, the fork, the PR's base branch and the tokens, and how it
    runs the agent: the Claude token, the runner, and the breaking units the agent may take
    (all of them when None)."""

    scan: dict[str, Any]
    policy: str | None
    fork: deliver.Fork
    base: str
    machine_token: str
    read_token: str
    send: deliver.Send = deliver.send
    get: Callable = http_get
    claude_token: str = ""
    agent_runner: agent.Runner = agent.run_in_sandbox
    agent_units: frozenset[str] | None = None
    max_agent_units: int = MAX_AGENT_UNITS
    # The checks the subject declares for verification, read before anything is applied.
    verification_policy: verify_policy.VerifyPolicy = verify_policy.NO_POLICY
    # How a repair downloads a failed job's log from the signed URL GitHub redirects to.
    download: repair.Download = repair.download
    # Where git fetches the subject from, for the head of a PR the maintainer closed.
    subject_url: str | None = None
    # How many breaking units this run gave the agent.
    given: int = 0
    _verified: deliver.Fork | deliver.DeliveryError | None = field(default=None, repr=False)
    _actions: deliver.DeliveryError | bool = field(default=False, repr=False)
    # The inventory of each commit changes are built on, by commit, made once.
    _base_inventories: dict[str, check.Inventory] = field(default_factory=dict, repr=False)
    # The units an error nothing here expected stopped, which makes the run fail.
    unexpected: list[str] = field(default_factory=list)
    # Units whose fork branch may have been pushed to, or read for a check, when an error
    # that wasn't a DeliveryError escaped: whether anything was pushed isn't known.
    pushing: set[str] = field(default_factory=set)
    # Each delivered unit's check runs as read, with their ids, which the record doesn't keep.
    check_runs: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def tokens(self) -> tuple[str, ...]:
        return tuple(t for t in (self.machine_token, self.read_token, self.claude_token) if t)

    def counted_runner(
        self,
        workspace: Path,
        command: list[str],
        token: str,
        settings: dict[str, str] | None = None,
    ) -> agent.Ran:
        """The agent's runner, counting the unit as given to the agent once it is called: a
        unit refused before then, such as for its prompt or a missing token, isn't."""
        self.given += 1
        return self.agent_runner(workspace, command, token, settings or {})

    def closed_reader(self) -> closed.Reader:
        return closed.Reader(
            subject=self.fork.subject,
            subject_url=self.subject_url or github_url(self.fork.subject),
            account=self.fork.account,
            base=self.base,
            token=self.read_token,
            get=self.get,
            tokens=self.tokens(),
        )

    def gives_agent(self, unit_name: str) -> bool:
        return self.agent_units is None or unit_name in self.agent_units

    def withheld(self, unit_name: str, not_given: str, spent: str) -> str | None:
        """Why this run doesn't give the unit to the agent, or None when it does."""
        if not self.gives_agent(unit_name):
            return not_given
        if self.given >= self.max_agent_units:
            return spent.format(count=self.max_agent_units)
        return None

    def verified_fork(self) -> deliver.Fork:
        """The fork as GitHub confirms it, asked once per run. Raises DeliveryError."""
        if self._verified is None:
            try:
                self._verified = deliver.verify(self.fork, self.machine_token, send=self.send)
            except deliver.DeliveryError as error:
                self._verified = error
        if isinstance(self._verified, deliver.DeliveryError):
            raise self._verified
        return self._verified

    def pushable_fork(self) -> deliver.Fork:
        """The verified fork, once GitHub confirms Actions is off on it, asked once per run.
        Raises DeliveryError."""
        fork = self.verified_fork()
        if self._actions is False:
            try:
                deliver.actions_off(fork, self.machine_token, send=self.send)
                self._actions = True
            except deliver.DeliveryError as error:
                self._actions = error
        if isinstance(self._actions, deliver.DeliveryError):
            raise self._actions
        return fork

    def base_inventory(self, checkout: Path, commit: str) -> check.Inventory | None:
        """The inventory of a commit changes are built on, made once; None makes each check try
        again and record why it can't, if it still can't."""
        if commit not in self._base_inventories:
            try:
                self._base_inventories[commit] = check.inventory_at(checkout, commit, self.policy)
            except check.Unavailable:
                return None
        return self._base_inventories[commit]


def prepare_units(
    checkout: Path,
    run: Run,
    report: Callable[[str], None] = print,
    entries: list[dict] | None = None,
) -> list[dict]:
    """The prepare record's entry for every unit of the scan's selection, in its order, each
    added to `entries` as soon as it is done, so a caller has them whatever happens next."""
    entries = [] if entries is None else entries
    for unit in run.scan["selection"]["units"]:
        try:
            entry = prepare_unit(checkout, run, unit)
        except Exception as error:  # recorded for the unit, and the run fails
            run.unexpected.append(unit["name"])
            entry = stopped_by(unit, error, run.tokens(), push_unknown=unit["name"] in run.pushing)
        report(f"{entry['name']}: {entry['outcome']}")
        entries.append(_bounded(entry))
    return entries


def _entry(unit: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": unit["name"],
        "breaking": unit["breaking"],
        "targets": [{f: t[f] for f in TARGET_FIELDS} for t in unit["targets"]],
        "outcome": "",
        "steps": [],
    }


def _bounded(entry: dict[str, Any]) -> dict[str, Any]:
    """The entry with its details cut to the length the record allows."""
    for key, field_name in (("stopped", "detail"), ("delivery", "error"), ("marker", "detail")):
        part = entry.get(key)
        if part and len(part.get(field_name, "")) > DETAIL_LENGTH:
            part[field_name] = part[field_name][: DETAIL_LENGTH - 6] + " [cut]"
    return entry


def stopped_by(
    unit: dict[str, Any],
    error: BaseException,
    tokens: tuple[str, ...],
    *,
    push_unknown: bool = False,
) -> dict:
    """The entry of a unit an unexpected error stopped. Before any push, its change couldn't
    be made and the fork's branch is as it was. If git may have pushed, or the kept branch
    was being checked, it is a failed delivery whose push state is unknown."""
    # Only its type: its text may quote git's output, or names the agent chose.
    detail = f"an unexpected error stopped the unit: {type(error).__name__}"
    if push_unknown:
        detail += "; whether anything was pushed to the fork isn't known"
        return _entry(unit) | {
            "outcome": DELIVERY_FAILED,
            "stopped": {"detail": detail},
            "delivery": {"push": "failed", "pr": "not_attempted", "error": detail},
        }
    return _entry(unit) | {"outcome": APPLY_FAILED, "stopped": {"detail": detail}}


def prepare_unit(checkout: Path, run: Run, unit: dict[str, Any]) -> dict[str, Any]:
    name = unit["name"]
    scanned = run.scan["subject"]["commit"]
    entry = _entry(unit)
    targets = entry["targets"]

    # A PR the maintainer closed for these targets: nothing is pushed, and no PR opened.
    held = closed.respected(checkout, run.closed_reader(), name, targets)
    if held is not None:
        return entry | {
            "outcome": CLOSED_BY_MAINTAINER,
            "stopped": {"detail": held.detail},
            "closed_pr": held.record(),
        }

    try:
        existing = branch.read(checkout, run.fork.url, name)
    except branch.BranchError as error:
        return _failed(entry, "read_failed", "not_attempted", str(error), run)
    kept = existing if isinstance(existing, branch.Found) else None

    if not branch.decide(existing, scanned, targets, unit["reasons"]).rebuild and kept is not None:
        # A failed apply's marker; a failed repair's sits on a delivered change, checked below.
        if kept.failed is not None and kept.steps[-1].get("role") != "repair":
            why = FAILED_ATTEMPTS[kept.failed][1]
            return _kept(entry | {"steps": kept.steps}, kept) | {
                "outcome": ALREADY_ATTEMPTED,
                "stopped": {"detail": ATTEMPTED.format(why=why)},
            }
        try:
            checked = _check(
                checkout,
                scanned,
                targets,
                run.policy,
                head=branch.FORK_REF + name,
                base_inventory=run.base_inventory(checkout, scanned),
            )
        except SubjectError as error:
            checked = _unknown_check(f"git couldn't read the fork's branch to check it: {error}")
        except Exception:
            run.pushing.add(name)  # the kept branch's state, and so the push's, is unknown
            raise
        recheck = _kept(entry | {"steps": kept.steps, "check": checked}, kept)
        if checked["result"] == check.PASSED:
            delivered = _deliver(checkout, run, recheck, unit, kept.change, None)
            try:
                return _repair(checkout, run, delivered, unit, kept)
            except Exception as error:
                if name in run.pushing:  # whether the repair or its marker was pushed is unknown
                    raise
                run.unexpected.append(name)  # recorded for the unit, and the run fails
                detail = f"an unexpected error stopped the repair: {type(error).__name__}"
                return delivered | {"repair": {"state": "not_run", "detail": detail}}
        if not _definite(checked):
            return recheck | {"outcome": CHECK_FAILED, "stopped": {"detail": NOT_RECHECKED}}
        if kept.repair:
            return recheck | {"outcome": CHECK_FAILED, "stopped": {"detail": REPAIRED_FAILED}}
        # A definite failure of a branch without a repair: the change is made again.

    if unit["breaking"]:
        deferred = run.withheld(name, AGENT_NOT_GIVEN, AGENT_UNITS_SPENT)
        if deferred is not None:
            return _kept(entry, kept) | {"outcome": DEFERRED, "stopped": {"detail": deferred}}
    try:
        branch.start(checkout, name, scanned)
        if unit["breaking"]:
            made = agent.apply_unit(
                checkout,
                unit,
                run.scan["inventory"],
                scanned,
                token=run.claude_token,
                footprint=footprint.of_units([unit], run.scan, run.verification_policy),
                policy=run.verification_policy,
                known_tokens=run.tokens(),
                runner=run.counted_runner,
            )
            if isinstance(made, agent.Refused):
                stopped = made.stopped
                failed = _kept(entry, kept) | {
                    "outcome": stopped.outcome,
                    "stopped": stopped.stopped,
                }
                if made.step is None:  # the agent didn't run: nothing to remember
                    return failed
                if "failed" not in made.step:  # may be transient: not remembered
                    return failed | {"steps": [made.step]}
                return _mark(checkout, run, failed | {"steps": [made.step]}, unit, existing)
            applied: Any = made
        else:
            applied = apply_unit(
                checkout,
                unit,
                run.scan["inventory"],
                scanned,
                toolchains=derive.record_declarations(run.scan),
            )
        if isinstance(applied, Stopped):
            return _kept(entry, kept) | {"outcome": applied.outcome, "stopped": applied.stopped}
        entry["steps"] = [applied.step]
        checked = _check(
            checkout,
            scanned,
            targets,
            run.policy,
            base_inventory=run.base_inventory(checkout, scanned),
        )
        head = _git("rev-parse", "HEAD", cwd=checkout).strip()
    except SubjectError as error:
        stopped = {"detail": f"the change couldn't be built or checked: {error}"}
        return _kept(entry | {"steps": []}, kept) | {"outcome": APPLY_FAILED, "stopped": stopped}
    entry["check"] = checked
    if checked["result"] != check.PASSED:
        failures = len(checked["failures"])
        stopped = {"detail": f"the change failed its check ({failures} failures)"}
        failed = _kept(entry, kept) | {"outcome": CHECK_FAILED, "stopped": stopped}
        if not unit["breaking"]:
            return failed
        if not _definite(checked):  # only what it couldn't tell: may be transient
            return failed | {"stopped": {"detail": UNKNOWN_CHECK.format(failures=failures)}}
        step = entry["steps"][0] | {"failed": "check_failed"}
        return _mark(checkout, run, failed | {"steps": [step]}, unit, existing)
    expected = existing.commit if existing is not None else None
    delivered = _deliver(checkout, run, entry, unit, head, (expected, kept))
    if delivered["outcome"] == "checks_failed":  # a branch pushed this run isn't repaired
        return delivered | {"repair": {"state": "not_run", "detail": REPAIR_AFTER_PUSH}}
    return delivered


def _mark(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    existing: branch.Found | branch.Unreadable | None,
) -> dict[str, Any]:
    """Remember the failed agent attempt of `entry`, whose last step says how it failed, with
    a marker commit on the scanned commit, pushed to the unit's branch in place of what the
    fork had. Not when the unit has an open PR: its checked change is kept, and the next run
    attempts the unit again. Opens or updates no PR."""
    name = entry["name"]
    scanned = run.scan["subject"]["commit"]
    try:
        fork = run.pushable_fork()
        pr = deliver.open_pr(fork, run.base, name, run.machine_token, send=run.send)
    except deliver.DeliveryError as error:
        detail = deliver.redact(f"the marker wasn't pushed: {error}", *run.tokens())
        return entry | {"marker": {"state": "failed", "detail": detail}}
    if pr is not None:
        return entry | {"pr": pr, "marker": {"state": "not_pushed", "detail": MARKER_KEPT_PR}}
    expected = existing.commit if existing is not None else None
    subject = f"Record a failed attempt at {name} (agent)"
    return _push_marker(checkout, run, entry, unit, fork, scanned, expected, subject)


def _push_marker(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    fork: deliver.Fork,
    parent: str,
    expected: str | None,
    subject: str,
) -> dict[str, Any]:
    """Commit the marker of `entry`'s last step, a failed attempt, on `parent`, and push it to
    the unit's branch in place of `expected`, the fork's head this run read. The marker is
    empty, so nothing unchecked is pushed. A failed apply's marker sits on the scanned commit,
    a failed repair's on the delivered change, with `Sdlc-Repair: true`."""
    name = entry["name"]
    step = entry["steps"][-1]
    repaired = step.get("role") == "repair"
    try:
        branch.start(checkout, name, parent)
        marker = branch.commit_marker(
            checkout,
            subject,
            step,
            run.scan["subject"]["commit"],
            entry["targets"],
            repaired,
            reasons=unit["reasons"],
        )
    except (branch.BranchError, SubjectError):
        detail = "the marker wasn't pushed: it couldn't be committed"
        return entry | {"marker": {"state": "failed", "detail": detail}}
    try:
        run.pushing.add(name)
        deliver.push(checkout, fork, name, marker, expected, run.machine_token)
    except deliver.PushRefused as error:
        run.unexpected.append(name)
        detail = deliver.redact(f"the marker wasn't pushed: {error}", *run.tokens())
        return entry | {"marker": {"state": "failed", "detail": detail}}
    except deliver.DeliveryError as error:
        detail = deliver.redact(f"the marker wasn't pushed: {error}", *run.tokens())
        return entry | {"marker": {"state": "failed", "detail": detail}}
    return entry | {
        "marker": {"state": "pushed"},
        "branch": {
            "name": branch.branch_name(name),
            "base": run.scan["subject"]["commit"],
            "targets": entry["targets"],
            "repair": repaired,
            "state": "marked",
        },
    }


def _repair(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    kept: branch.Found,
) -> dict[str, Any]:
    """Repair the kept branch's delivered change once, when its PR's CI definitely failed and
    the branch carries no repair, nor a repair's marker; else return `entry` as it is, so a
    unit whose repaired change fails CI is reported as failed. While the subject's CI awaits
    approval, its CI is pending, and another app's check that failed defers the repair, with
    the reason, so that the one repair isn't spent before the subject's own CI has run.

    The agent gets the unit, the diff of the delivered change and the failed checks' output.
    A repaired change that passes its check is pushed and its PR updated, and the next run
    reads its CI. A repair that fails for the agent's own stop, a refusal or a check that
    failed definitely is remembered by a marker on top of the delivered change. Anything that
    may be transient leaves the branch as it is, and the next run repairs again."""
    if kept.repair:
        return entry
    if entry["outcome"] == "checks_pending" and awaits_approval_failed(entry.get("ci")):
        return entry | {"repair": {"state": "deferred", "detail": REPAIR_AWAITING_APPROVAL}}
    if entry["outcome"] != "checks_failed":
        return entry
    if kept.change != entry["ci"]["head"]:  # the failed CI isn't the kept branch's
        return entry | {"repair": {"state": "not_run", "detail": REPAIR_CI_OTHER}}
    name = entry["name"]
    deferred = run.withheld(name, REPAIR_NOT_GIVEN, REPAIR_UNITS_SPENT)
    if deferred is not None:
        return entry | {"repair": {"state": "deferred", "detail": deferred}}
    scanned = run.scan["subject"]["commit"]
    runs = run.check_runs.get(name, [])
    failed = [{"name": r["name"], "conclusion": r["conclusion"]} for r in runs]
    failed = [r for r in failed if r["conclusion"] in FAILED]
    try:
        branch.start(checkout, name, kept.commit)
        diff = repair.diff(checkout, scanned, kept.commit)
    except SubjectError:
        why = "git couldn't check out the delivered change or show its diff"
        return entry | {"repair": {"state": "not_run", "detail": REPAIR_NOT_RUN.format(why=why)}}
    checks, output = repair.failed_output(
        run.fork.subject,
        runs,
        run.read_token,
        get=run.get,
        fetch=run.download,
        tokens=run.tokens(),
    )
    attempted = {"failed_checks": failed[: repair.MAX_CHECKS], "output": output}
    made = agent.repair_unit(
        checkout,
        unit,
        run.scan["inventory"],
        scanned,
        {"failed_checks": checks, "output": output, "diff": diff},
        token=run.claude_token,
        footprint=footprint.of_units([unit], run.scan, run.verification_policy),
        raises=(entry.get("check") or {}).get("directive_raises") or (),
        policy=run.verification_policy,
        known_tokens=run.tokens(),
        runner=run.counted_runner,
    )
    if isinstance(made, agent.Refused):
        why = made.stopped.stopped["detail"]
        if made.step is None:  # the agent didn't run: nothing to remember
            detail = REPAIR_NOT_RUN.format(why=why)
            return entry | {"repair": {"state": "not_run", "detail": detail}}
        steps = [*entry["steps"], made.step]
        if "failed" not in made.step:  # may be transient: not remembered
            detail = REPAIR_NOT_REMEMBERED.format(why=why)
            return entry | {
                "steps": steps,
                "repair": {"state": "not_remembered", "detail": detail, **attempted},
            }
        detail = REPAIR_FAILED.format(why=why)
        repaired = {"state": "failed", "detail": detail, **attempted}
        return _mark_repair(checkout, run, entry | {"steps": steps, "repair": repaired}, unit, kept)

    steps = [*entry["steps"], made.step]
    try:
        checked = _check(
            checkout,
            scanned,
            entry["targets"],
            run.policy,
            base_inventory=run.base_inventory(checkout, scanned),
        )
        head = _git("rev-parse", "HEAD", cwd=checkout).strip()
    except SubjectError as error:
        checked = _unknown_check(f"git couldn't read the repaired change to check it: {error}")
    if checked["result"] == check.PASSED:
        repaired = {k: v for k, v in entry.items() if k not in ("ci", "delivery")}
        repaired |= {"steps": steps, "check": checked, "repair": {"state": "passed", **attempted}}
        return _deliver(checkout, run, repaired, unit, head, (kept.commit, kept))
    failures = len(checked["failures"])
    if not _definite(checked):  # only what it couldn't tell: may be transient
        why = f"its check couldn't tell whether it passes ({failures} unknown)"
        repaired = {
            "state": "not_remembered",
            "detail": REPAIR_NOT_REMEMBERED.format(why=why),
            "check": checked,
            **attempted,
        }
        return entry | {"steps": steps, "repair": repaired}
    steps[-1] = steps[-1] | {"failed": "check_failed"}
    why = f"the repaired change failed its check ({failures} failures)"
    repaired = {
        "state": "failed",
        "detail": REPAIR_FAILED.format(why=why),
        "check": checked,
        **attempted,
    }
    return _mark_repair(checkout, run, entry | {"steps": steps, "repair": repaired}, unit, kept)


def _mark_repair(
    checkout: Path, run: Run, entry: dict[str, Any], unit: dict[str, Any], kept: branch.Found
) -> dict[str, Any]:
    """Remember the failed repair of `entry` with a marker on top of the delivered change, in
    place of it on the fork. The PR keeps the delivered change, and isn't updated."""
    try:
        fork = run.pushable_fork()
    except deliver.DeliveryError as error:
        detail = deliver.redact(f"the marker wasn't pushed: {error}", *run.tokens())
        return entry | {"marker": {"state": "failed", "detail": detail}}
    subject = f"Record a failed repair of {entry['name']} (agent)"
    return _push_marker(checkout, run, entry, unit, fork, kept.commit, kept.commit, subject)


# How a failure of the check reads in version 1 of the prepare record, which this flow still
# writes, for the kinds it doesn't have. Both are definite failures of a declaration that isn't
# one of the unit's targets, as "another dependency changed" is in version 1; their details say
# what happened. Version 2 records them as they are, with the derived targets (task 6.2).
VERSION_1_KINDS = {
    check.DERIVED_NOT_REACHED: check.OTHER_CHANGED,
    check.DECLARATION_ADDED: check.OTHER_CHANGED,
}


def _check(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """The check of a change, as version 1 of the prepare record holds it: without the derived
    targets, which version 1 has no place for (the changed paths and the compared ids still
    show each one), and with the failures it has no kind for as another dependency changed."""
    checked = dict(check.check(*args, **kwargs))
    checked.pop("derived_targets", None)
    checked["failures"] = [
        f | {"kind": VERSION_1_KINDS.get(f["kind"], f["kind"])} for f in checked["failures"]
    ]
    return checked


def _definite(checked: dict[str, Any]) -> bool:
    """Whether a failed check found something wrong, rather than only what it couldn't tell."""
    return any(f["kind"] != check.UNKNOWN for f in checked["failures"])


def _unknown_check(detail: str) -> dict[str, Any]:
    """The check of a change git couldn't even read: nothing compared, nothing known."""
    return {
        "result": check.FAILED,
        "compared": [],
        "failures": [{"kind": check.UNKNOWN, "detail": detail}],
        "changed_paths": [],
        "transitive_changes": [],
        "needs_review": False,
        "review_paths": [],
        "directive_raises": [],
    }


def _branch(name: str, found: branch.Found, state: str) -> dict[str, Any]:
    return {
        "name": branch.branch_name(name),
        "base": found.base,
        "targets": found.targets,
        "repair": found.repair,
        "state": state,
    }


def _kept(entry: dict[str, Any], kept: branch.Found | None) -> dict[str, Any]:
    """The entry with the fork's branch as it stays, when there is one that can be read."""
    if kept is None:
        return entry
    return entry | {"branch": _branch(entry["name"], kept, "unchanged")}


def _deliver(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    head: str,
    push: tuple[str | None, branch.Found | None] | None,
) -> dict[str, Any]:
    """Push the change, unless `push` is None because the fork already has it at `head`, then
    open or update the PR and read the CI of `head`. `push` is the fork's head this run read,
    which the push may replace, and the fork's branch when it could be read. A kept branch
    that ends in a marker is delivered with the commit below the marker as `head`, the change
    whose CI the PR shows."""
    name = entry["name"]
    if push is not None:
        expected, kept = push
        try:
            fork = run.pushable_fork()
            run.pushing.add(name)
            deliver.push(checkout, fork, name, head, expected, run.machine_token)
        except deliver.PushRefused as error:
            # The guard refused what the system itself built: a bug, so the run fails.
            run.unexpected.append(name)
            return _failed(_kept(entry, kept), "failed", "not_attempted", str(error), run)
        except deliver.LeaseRefused as error:
            # The fork's branch moved since it was read: what it holds now isn't known.
            return _failed(entry, "refused", "not_attempted", str(error), run)
        except deliver.DeliveryError as error:
            return _failed(_kept(entry, kept), "failed", "not_attempted", str(error), run)
        entry["branch"] = {
            "name": branch.branch_name(name),
            "base": run.scan["subject"]["commit"],
            "targets": entry["targets"],
            "repair": any(s.get("role") == "repair" for s in entry["steps"]),
            "state": "pushed",
        }
    pushed = "pushed" if push is not None else "not_needed"
    try:
        fork = run.verified_fork()
        pr, action = deliver.ensure_pr(
            fork,
            run.base,
            name,
            deliver.title(entry),
            deliver.body(entry, unit, run.scan),
            run.machine_token,
            send=run.send,
        )
    except deliver.DeliveryError as error:
        failed = _failed(entry, pushed, "failed", str(error), run)
        return failed | ({"pr": error.pr} if error.pr else {})
    except Exception as error:  # whatever was pushed is still recorded
        run.unexpected.append(name)
        return _failed(entry, pushed, "failed", f"an unexpected error: {error!r}", run)
    entry["pr"] = pr
    entry["delivery"] = {"push": pushed, "pr": action}
    try:
        entry["ci"], run.check_runs[name] = ci.read(
            run.fork.subject, head, run.read_token, get=run.get
        )
    except Exception as error:  # the PR is there; its CI is unknown
        run.unexpected.append(name)
        reason = deliver.redact(f"an unexpected error: {error!r}", *run.tokens())
        entry["ci"] = {"state": "unknown", "head": head, "check_runs": [], "reason": reason}
    entry["outcome"] = f"checks_{entry['ci']['state']}"
    return entry


def _failed(entry: dict[str, Any], push: str, pr: str, error: str, run: Run) -> dict[str, Any]:
    detail = deliver.redact(error, *run.tokens()) or "unknown error"
    return entry | {
        "outcome": DELIVERY_FAILED,
        "stopped": {"detail": detail},
        "delivery": {"push": push, "pr": pr, "error": detail},
    }
