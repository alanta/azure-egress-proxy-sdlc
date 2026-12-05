"""Take each unit a scan selected through apply, check and delivery, and read its CI back.

For each unit, in a disposable checkout of the scanned commit:
- read the unit's branch from the fork, and decide whether to rebuild it (design decision 2);
- a branch that is kept is checked again as it is on the fork. One that passes is delivered
  without a push. One whose check can't establish what it does is left as it is, unknown, and
  so is one that carries a repair: rebuilding it would drop the repair. Only a definite
  failure of a branch without a repair rebuilds it;
- a rebuild applies the unit on a fresh branch at the scanned commit and checks the result:
  the generic applier applies a routine unit, the agent a breaking one (`agent`), and the same
  check gates both. A kept branch isn't rebuilt, so the agent doesn't run again for it;
- a change that passed is delivered (`deliver`), and its PR's CI read with the scan's token.

A run may give the agent only the breaking units it names (`agent_units`), to limit what it
spends; any other breaking unit that needs a rebuild is "no applier yet" for this run. Every
unit ends with an outcome; a failure to read the fork, push or open the PR is a failed delivery,
never a success. So is an error nothing here expected: it is recorded for its unit, whatever
was pushed before it, and the run goes on with the next unit.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sdlc import agent, branch, check, ci, deliver
from sdlc.apply import NO_APPLIER_YET, Stopped, apply_unit
from sdlc.dependabot import get as http_get
from sdlc.prepare_record import TARGET_FIELDS
from sdlc.subject import SubjectError, _git

APPLY_FAILED = "apply_failed"
CHECK_FAILED = "check_failed"
DELIVERY_FAILED = "delivery_failed"
AGENT_NOT_GIVEN = (
    "A breaking unit goes to the agent, and this run gives the agent only the units it names."
)
NOT_RECHECKED = (
    "The fork's branch couldn't be checked again, so what it does is unknown; it is left as it "
    "is, and so is its PR."
)
REPAIRED_FAILED = (
    "The fork's branch carries a repair and failed its check again. It isn't rebuilt, which "
    "would drop the repair; it is left as it is, and so is its PR."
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
    _verified: deliver.Fork | deliver.DeliveryError | None = field(default=None, repr=False)
    _base_inventory: check.Inventory | None = field(default=None, repr=False)
    # The units an error nothing here expected stopped, which makes the run fail.
    unexpected: list[str] = field(default_factory=list)
    # Units whose fork branch may have been pushed to, or read for a check, when an error
    # that wasn't a DeliveryError escaped: whether anything was pushed isn't known.
    pushing: set[str] = field(default_factory=set)

    def tokens(self) -> tuple[str, ...]:
        return tuple(t for t in (self.machine_token, self.read_token, self.claude_token) if t)

    def gives_agent(self, unit_name: str) -> bool:
        return self.agent_units is None or unit_name in self.agent_units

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
        entries.append(entry)
    return entries


def _entry(unit: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": unit["name"],
        "breaking": unit["breaking"],
        "targets": [{f: t[f] for f in TARGET_FIELDS} for t in unit["targets"]],
        "outcome": "",
        "steps": [],
    }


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
    detail = deliver.redact(f"an unexpected error stopped the unit: {error!r}", *tokens)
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

    try:
        existing = branch.read(checkout, run.fork.url, name)
    except branch.BranchError as error:
        return _failed(entry, "read_failed", "not_attempted", str(error), run)
    kept = existing if isinstance(existing, branch.Found) else None

    if not branch.decide(existing, scanned, targets, unit["reasons"]).rebuild and kept is not None:
        try:
            checked = check.check(
                checkout,
                scanned,
                targets,
                run.policy,
                head=branch.FORK_REF + name,
                base_inventory=run.base_inventory(checkout),
            )
        except SubjectError as error:
            checked = _unknown_check(f"git couldn't read the fork's branch to check it: {error}")
        except Exception:
            run.pushing.add(name)  # the kept branch's state, and so the push's, is unknown
            raise
        recheck = _kept(entry | {"steps": kept.steps, "check": checked}, kept)
        if checked["result"] == check.PASSED:
            return _deliver(checkout, run, recheck, unit, kept.commit, None)
        if not _definite(checked):
            return recheck | {"outcome": CHECK_FAILED, "stopped": {"detail": NOT_RECHECKED}}
        if kept.repair:
            return recheck | {"outcome": CHECK_FAILED, "stopped": {"detail": REPAIRED_FAILED}}
        # A definite failure of a branch without a repair: the change is made again.

    if unit["breaking"] and not run.gives_agent(name):
        stopped = {"detail": AGENT_NOT_GIVEN, "dependency": targets[0]["dependency"]}
        return _kept(entry, kept) | {"outcome": NO_APPLIER_YET, "stopped": stopped}
    try:
        branch.start(checkout, name, scanned)
        if unit["breaking"]:
            made = agent.apply_unit(
                checkout,
                unit,
                run.scan["inventory"],
                scanned,
                token=run.claude_token,
                known_tokens=run.tokens(),
                runner=run.agent_runner,
            )
            if isinstance(made, agent.Refused):
                steps = [made.step] if made.step is not None else []
                stopped = made.stopped
                return _kept(entry | {"steps": steps}, kept) | {
                    "outcome": stopped.outcome,
                    "stopped": stopped.stopped,
                }
            applied: Any = made
        else:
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
    open or update the PR and read its CI. `push` is the fork's head this run read, which the
    push may replace, and the fork's branch when it could be read."""
    name = entry["name"]
    if push is not None:
        expected, kept = push
        try:
            fork = run.verified_fork()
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
    except Exception as error:  # whatever was pushed is still recorded
        run.unexpected.append(name)
        return _failed(entry, pushed, "failed", f"an unexpected error: {error!r}", run)
    entry["pr"] = pr
    entry["delivery"] = {"push": pushed, "pr": action}
    try:
        entry["ci"] = ci.read_ci(run.fork.subject, head, run.read_token, get=run.get)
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
