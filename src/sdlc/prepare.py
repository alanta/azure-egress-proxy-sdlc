"""Take each unit a scan selected through apply, check and delivery, and read its CI back.

For each routine unit, in a disposable checkout of the scanned commit:
- read the unit's branch from the fork, and decide whether to rebuild it (design decision 2);
- a branch that is kept is checked again as it is on the fork; one that passes is delivered
  without a push, and one that fails is rebuilt;
- a rebuild applies the unit on a fresh branch at the scanned commit and checks the result;
- a change that passed is delivered (`deliver`), and its PR's CI read with the scan's token.

Breaking units go to the agent, which this doesn't run yet: they are "no applier yet". Every
unit ends with an outcome; a failure to read the fork, push or open the PR is a failed delivery,
never a success.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sdlc import branch, check, ci, deliver
from sdlc.apply import NO_APPLIER_YET, Stopped, apply_unit
from sdlc.dependabot import get as http_get
from sdlc.prepare_record import TARGET_FIELDS
from sdlc.subject import SubjectError, _git

APPLY_FAILED = "apply_failed"
CHECK_FAILED = "check_failed"
DELIVERY_FAILED = "delivery_failed"
AGENT_NOT_YET = "A breaking unit goes to the agent, which prepare doesn't run yet."


@dataclass
class Run:
    """What a prepare run delivers with: the scan record it works from, the policy text the
    scan's inventory was made with, the fork, the PR's base branch and the two tokens."""

    scan: dict[str, Any]
    policy: str | None
    fork: deliver.Fork
    base: str
    machine_token: str
    read_token: str
    send: deliver.Send = deliver.send
    get: Callable = http_get
    _verified: deliver.Fork | deliver.DeliveryError | None = field(default=None, repr=False)
    _base_inventory: check.Inventory | None = field(default=None, repr=False)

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

    def base_inventory(self, checkout: Path) -> check.Inventory | None:
        """The scanned commit's inventory, made once; None makes each check try again and
        record why it can't, if it still can't."""
        if self._base_inventory is None:
            try:
                self._base_inventory = check.inventory_at(
                    checkout, self.scan["subject"]["commit"], self.policy
                )
            except check.Unavailable:
                return None
        return self._base_inventory


def prepare_units(checkout: Path, run: Run, report: Callable[[str], None] = print) -> list[dict]:
    """The prepare record's entry for every unit of the scan's selection, in its order."""
    entries = []
    for unit in run.scan["selection"]["units"]:
        entry = prepare_unit(checkout, run, unit)
        report(f"{entry['name']}: {entry['outcome']}")
        entries.append(entry)
    return entries


def prepare_unit(checkout: Path, run: Run, unit: dict[str, Any]) -> dict[str, Any]:
    name = unit["name"]
    scanned = run.scan["subject"]["commit"]
    targets = [{f: t[f] for f in TARGET_FIELDS} for t in unit["targets"]]
    entry: dict[str, Any] = {
        "name": name,
        "breaking": unit["breaking"],
        "targets": targets,
        "outcome": "",
        "steps": [],
    }
    if unit["breaking"]:
        stopped = {"detail": AGENT_NOT_YET, "dependency": targets[0]["dependency"]}
        return entry | {"outcome": NO_APPLIER_YET, "stopped": stopped}

    try:
        existing = branch.read(checkout, run.fork.url, name)
    except branch.BranchError as error:
        return _failed(entry, "failed", "not_attempted", str(error), run)
    kept = existing if isinstance(existing, branch.Found) else None

    if not branch.decide(existing, scanned, targets).rebuild and kept is not None:
        try:
            checked = check.check(
                checkout,
                scanned,
                targets,
                run.policy,
                head=branch.FORK_REF + name,
                base_inventory=run.base_inventory(checkout),
            )
        except SubjectError:
            checked = None  # rebuilt below, where a failure is recorded
        if checked is not None and checked["result"] == check.PASSED:
            entry |= {"steps": kept.steps, "check": checked}
            return _deliver(checkout, run, _kept(entry, kept), unit, kept.commit, None)

    try:
        branch.start(checkout, name, scanned)
        applied = apply_unit(checkout, unit, run.scan["inventory"], scanned)
        if isinstance(applied, Stopped):
            return _kept(entry, kept) | {"outcome": applied.outcome, "stopped": applied.stopped}
        entry["steps"] = [applied.step]
        checked = check.check(
            checkout, scanned, targets, run.policy, base_inventory=run.base_inventory(checkout)
        )
        head = _git("rev-parse", "HEAD", cwd=checkout).strip()
    except SubjectError as error:
        stopped = {"detail": f"the change couldn't be built or checked: {error}"}
        return _kept(entry | {"steps": []}, kept) | {"outcome": APPLY_FAILED, "stopped": stopped}
    entry["check"] = checked
    if checked["result"] != check.PASSED:
        failures = len(checked["failures"])
        stopped = {"detail": f"the change failed its check ({failures} failures)"}
        return _kept(entry, kept) | {"outcome": CHECK_FAILED, "stopped": stopped}
    expected = existing.commit if existing is not None else None
    return _deliver(checkout, run, entry, unit, head, (expected, kept))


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
    open or update the PR and read its CI. `push` is the fork's head this run read, which the
    push may replace, and the fork's branch when it could be read."""
    name = entry["name"]
    if push is not None:
        expected, kept = push
        try:
            fork = run.verified_fork()
            deliver.push(checkout, fork, name, head, expected, run.machine_token)
        except deliver.DeliveryError as error:
            return _failed(_kept(entry, kept), "failed", "not_attempted", str(error), run)
        entry["branch"] = {
            "name": branch.branch_name(name),
            "base": run.scan["subject"]["commit"],
            "targets": entry["targets"],
            "repair": False,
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
    entry["pr"] = pr
    entry["delivery"] = {"push": pushed, "pr": action}
    entry["ci"] = ci.read_ci(run.fork.subject, head, run.read_token, get=run.get)
    entry["outcome"] = f"checks_{entry['ci']['state']}"
    return entry


def _failed(entry: dict[str, Any], push: str, pr: str, error: str, run: Run) -> dict[str, Any]:
    detail = deliver.redact(error, run.machine_token, run.read_token) or "unknown error"
    return entry | {
        "outcome": DELIVERY_FAILED,
        "stopped": {"detail": detail},
        "delivery": {"push": push, "pr": pr, "error": detail},
    }
