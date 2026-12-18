"""Build the integration: each unit the scan selected, in its order, applied, checked and
verified on the integration's state so far (integrated-release, design decisions 3, 4 and 6).

In a disposable checkout of the scanned commit, `sdlc/integration` starts at the scanned
commit. For each selected unit, in the selection's order:

- a unit whose last PR the maintainer closed, for the same targets, is left alone
  (`closed.respected`);
- a unit whose marker on `sdlc/<unit>` is for the same scanned commit, targets and reasons
  isn't attempted: it is already attempted, or held (`marker`);
- a unit whose group is at the bottom of the branch the run found on the fork, for the same
  scanned commit, targets and reasons, keeps it without checking or verifying it again; on a
  branch found for an earlier scanned commit, its group is carried: picked onto the state so
  far, its agent steps judged again by the copy-back's rules on the commit each is now built
  on (`agent.judge_commit`), then checked and verified as a new change, and built from scratch
  when it can't be (decision 7, decision 15). A group whose trailers name another version of
  the gate rules (`integration_branch.RULES`) is neither kept nor carried. A branch that can't
  be read keeps nothing;
- a breaking unit the run can't give the agent is deferred, without a marker: beyond
  `--max-agent-units`, not among the units the run names, or with less of the run's agent cap
  left than a step needs (decision 11);
- otherwise its change is made on the state so far, the commit it is built on: by the
  deterministic applier, or by the agent for a breaking unit. The scan's inventory is given
  with each line moved as the earlier units' changes moved it (`relocated`), and the applier
  the Go toolchain's declarations of that commit, with what the earlier units moved;
- the change is checked against the commit it was built on, then verified by the system's own
  commands (`verify`), whatever the agent ran or said. Each commit is stamped with the
  integration branch's trailers (`integration_branch.stamp`) right after its check;
- a check that failed on a reason a repair can address, or a verification that definitely
  failed, gets the unit's one repair by the agent, which is checked and verified in turn;
- a change that passes joins the branch, and the next unit builds on it. One that doesn't is
  left out, and the next unit builds on the state without it. A definite failure is
  remembered by a marker on `sdlc/<unit>` (decision 4); a result that may be transient, an
  unknown verification and an unknown proxy log leave none, so the next run tries again. A
  host the sandbox's proxy refused during the unit's agent steps or verification holds the
  unit for the maintainer, with a marker (decision 11).

The branch is then pushed to the fork when it differs from the fork's, with `sdlc/base` moved
to the scanned commit first. When the fork has the tip, the PR inside the fork from
`sdlc/integration` into `sdlc/base` runs the subject's CI on it; the tip's CI is read with the
read-only token, and once it passed, the release dry run is read, or dispatched when none exists
for the tip (decision 8). When the tip's CI definitely failed on a readable check that isn't
pre-existing, and the branch carries no integration repair, the agent gets one repair of the
whole integration (decision 9): checked against the tip, so that no dependency changes, and
verified, it joins the branch as a group of its own, named `integration`, and is pushed, so that
CI runs again. A repair that fails leaves nothing on the branch. A repair found on the fork is
kept when every unit below it was kept, carried, then checked and verified, when every unit
below it was carried, and dropped otherwise (decision 7).

When CI on the branch found for the same scanned commit still fails after its repair, or no
repair could run, on checks that aren't pre-existing, the search (`search`) reads each prefix's
CI and either tests the prefix halfway between the highest passing and the lowest failing one,
moving `sdlc/trial` to it with its PR inside the fork into `sdlc/base`, or blames the group at
the top of the first failing prefix: a unit is then left out as `ci_failed`, with a marker
naming the checks, and the branch is built without it; the integration repair is dropped. No
repair is made while a search is under way, which `sdlc/trial` at one of the branch's prefixes
says.
Nothing is pushed until the fork's guard is met (`Run.guard`). Every unit ends with an outcome,
and an error nothing here expected is recorded for its unit, by its type only, and the run goes
on with the next unit, on the state without it.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sdlc import (
    agent,
    branch,
    check,
    closed,
    deliver,
    derive,
    footprint,
    fork_ci,
    fork_guard,
    integration_branch,
    marker,
    prepare_record_v2,
    release,
    search,
    verify,
    verify_policy,
)
from sdlc import repair as repairing
from sdlc.apply import Stopped, apply_unit
from sdlc.branch import _changed, _message, _ok, branch_name, canonical_reasons
from sdlc.dependabot import Unavailable
from sdlc.dependabot import get as http_get
from sdlc.prepare_record import (
    ACTIONS_APP,
    DETAIL_LENGTH,
    FAILED_ATTEMPTS,
    TARGET_FIELDS,
    canonical_targets,
)
from sdlc.report import count as counted
from sdlc.subject import SubjectError, _git, github_url

INTEGRATED = "integrated"
APPLY_FAILED = "apply_failed"
CHECK_FAILED = "check_failed"
VERIFY_FAILED = "verify_failed"
VERIFY_UNKNOWN = "verify_unknown"
REFUSALS_UNKNOWN = "refusals_unknown"
ALREADY_ATTEMPTED = "already_attempted"
DEFERRED = "deferred"
HELD = "held"
CI_FAILED = "ci_failed"
CLOSED_BY_MAINTAINER = "closed_by_maintainer"
MAX_AGENT_UNITS = 2
# The version of the prepare record a run writes: the integration's (integrated-release).
RECORD_VERSION = "2"
# How many of the modules a change adds transitively an escalation's evidence names: each is
# at most ~210 characters, and the evidence at most 1000.
MODULES_SHOWN = 4
# The spending limits (design decision 11; the maintainer's decision 4).
CAP_USD = 5.0
STEP_USD = 1.5
MINIMUM_USD = 0.5
CENTS = 0.005
# The check's failures a repair can address: a target or a derived target not reached, and a
# lock file behind its declarations, which refreshing the lock files mends.
REPAIRABLE = (check.TARGET_NOT_REACHED, check.DERIVED_NOT_REACHED, check.LOCK_DRIFT)

AGENT_NOT_GIVEN = (
    "A breaking unit goes to the agent, and this run gives the agent only the units it names; "
    "it is deferred to a later run."
)
AGENT_UNITS_SPENT = (
    "A breaking unit goes to the agent, and this run gave the agent as many units as it may "
    "({count}); it is deferred to a later run."
)
REPAIR_NOT_GIVEN = (
    "A repair goes to the agent, which this run gives only the units it names; the unit is "
    "deferred to a later run."
)
REPAIR_UNITS_SPENT = (
    "A repair goes to the agent, and this run gave the agent as many units as it may "
    "({count}); the unit is deferred to a later run."
)
CAP_SPENT = (
    "The agent's work is deferred to a later run: {left} of the run's agent cap is left, less "
    "than the {minimum} a step needs."
)
COST_UNKNOWN = (
    "The agent's work is deferred to a later run: the cost of an earlier agent step couldn't "
    "be read, so what is left of the run's agent cap isn't known."
)
ATTEMPTED = (
    "An earlier run for the same scanned commit, targets and reasons left the unit out: "
    "{why}. Its marker on the fork remembers it, so it isn't attempted again until the scanned "
    "commit, the targets or the reasons change."
)
HELD_MARKER = (
    "An earlier run held the unit for the maintainer ({category}); its marker on the fork keeps "
    "it held until the scanned commit, the targets or the reasons change."
)
MARKERS_UNREAD = (
    "Whether an earlier run left the unit out can't be read from the fork, so it isn't "
    "attempted this run: {error}"
)
LINE_MOVED = (
    "an earlier unit's change rewrote line {line} of {file}, where the scan found {dependency}, "
    "so the change can't be made on the integration's state; it may be made once that unit "
    "changes, so it isn't remembered"
)
CHECK_UNKNOWN = (
    "the change's check couldn't tell whether it passes ({failures} unknown); that may be "
    "transient, so it isn't remembered and the next run tries again"
)
VERIFY_UNKNOWN_DETAIL = (
    "the change passed its check, but its verification couldn't establish a result; it isn't "
    "remembered, and the next run tries again"
)
VERIFY_FAILED_UNREAD = (
    "the change failed its verification, but what the sandbox's proxy refused couldn't be "
    "read, so a refused host may have caused it; it isn't repaired or remembered, and the next "
    "run tries again"
)
REFUSALS_UNKNOWN_DETAIL = (
    "what the sandbox's proxy refused the agent couldn't be read, so whether the agent stayed "
    "within the allowlist isn't known; the unit stops here, isn't remembered, and the next run "
    "tries again"
)
REFUSED_HOSTS = "the sandbox's proxy refused {hosts} during the unit's {where}"
MARKER_NOT_PUSHED = "the fork's guard isn't met, so nothing is pushed this run"
NOTHING_JOINED = "no unit joined the integration this run, so there is nothing to replace it with"
HELD_BACK = (
    "the fork's branch holds the change of {units}, which this run left out for a reason that "
    "may pass; it is left for the next run to keep or carry"
)

NO_UNIT = "no unit is on the integration, so there is nothing for CI or a dry run to judge"
TIP_NOT_ON_FORK = (
    "the integration's tip isn't on the fork ({push}), so the subject's CI doesn't run on it"
)
CI_NOT_PASSED = "the subject's CI on the integration's tip hasn't passed: it is {state}"
DEFAULT_BRANCH = (
    "the fork's default branch is {default!r}, not {base!r}, so release.yml isn't dispatched "
    "from it"
)
RELEASE_INACTIVE = "release.yml isn't active on the fork ({state}), so it isn't dispatched"
DRY_RUN_UNREAD = "the dry run on the tip couldn't be read: {error}"
DRY_RUN_UNDISPATCHED = "release.yml couldn't be dispatched on the tip: {error}"
DRY_RUN_CONCLUDED = "the dry run concluded {conclusion!r}, which says neither passed nor failed"
OUTPUTS_UNREAD = "the dry run passed, but what it built couldn't be read: {error}"
BASE_NOT_KEPT = "sdlc/base couldn't be kept at the scanned commit, so the integration isn't pushed"
BASE_NOT_AT_SCAN = (
    "sdlc/base couldn't be kept at the scanned commit, so the tip's CI isn't judged this run"
)
BASE_MOVED = (
    "sdlc/base had to be moved to the scanned commit under a tip the fork already had; the PR "
    "inside the fork is opened again so that CI runs against it, and the next run judges it"
)
INTEGRATION_MOVED = (
    "sdlc/integration on the fork isn't at the tip any more, so a dispatch would build another "
    "commit; it isn't dispatched"
)
BASE_UNREAD = "the scanned commit's CI on the subject couldn't be read: {error}"
INTEGRATION_NOT_GIVEN = (
    "The integration's repair goes to the agent, which this run gives only the units it names; "
    "it is deferred to a later run."
)
INTEGRATION_UNITS_SPENT = (
    "The integration's repair goes to the agent, and this run gave the agent as many units as "
    "it may ({count}); it is deferred to a later run."
)
REPAIRED = (
    "the integration was repaired this run, so CI runs again on the repaired tip, and the next "
    "run judges it"
)
REPAIR_HOSTS = "the sandbox's proxy refused {hosts} during the integration repair's {where}"
REPAIR_CHECK_FAILED = "the repaired integration failed its check: {kinds}"
REPAIR_VERIFY_FAILED = "the repaired integration failed its verification: {commands}"
REPAIR_UNKNOWN = (
    "the repaired integration's {what} couldn't establish a result; that may be transient, so "
    "it isn't remembered, and the next run tries again"
)
REPAIR_UNREAD_FAILURE = (
    "the repaired integration failed its verification, but what the sandbox's proxy refused "
    "couldn't be read; it isn't remembered, and the next run tries again"
)
CI_BLAMED = (
    "the search found that its change breaks CI: {checks} failed on the prefix it tops and "
    "passed below it"
)
TRIAL = "sdlc/trial"
TRIAL_UNREAD = "sdlc/trial couldn't be read, so whether a search is under way isn't known: {error}"
PREFIX_UNREAD = "a prefix's CI between the passing and the failing one couldn't be read"
SCAN_UNREAD = (
    "the scanned commit's CI on the subject couldn't be read, so whether it passes the failing "
    "checks isn't known"
)
TRIAL_NOT_MOVED = "sdlc/trial couldn't be moved to the prefix to test: {error}"
REPAIR_SEARCH = "{detail}; the search for the unit that breaks CI starts with the next run"
WAITS_UNIT = "A unit on the integration: none joined it this run."
WAITS_PUSH = "The integration's tip on the fork: its push was {push}."
WAITS_CI = "The subject's CI on the integration's tip to pass: it is {state}"
WAITS_FAILED = "The subject's CI on the integration's tip failed: {checks}"
WAITS_DRY_RUN = "The release dry run on the integration's tip to pass: it is {state}"
WAITS_RELEASE_CI = "The release PR's CI on the subject failed on the integration's tip: {checks}"
UNEXPECTED_REPAIR = (
    "an error nothing expected stopped the integration's repair ({error}); nothing of it is on "
    "the branch"
)
REPAIR_NOT_CARRIED = "the integration's repair couldn't be carried onto the scanned commit: {why}"
RELEASE_WORKFLOW = "release.yml"
# The guard's setting for the machine account's commit identity (`Run.identity`).
IDENTITY_SETTING = "commit identity"

UNIT_KEYS = ("name", "position", "reasons", "breaking", "targets", "scopes")


@dataclass
class Run:
    """What a prepare run integrates with: the scan record it works from, the policy text the
    scan's inventory was made with, the fork, the subject's branch and the tokens, the
    verification policy, and how it runs the agent: the Claude token, the runner, the breaking
    units the agent may take (all of them when None), how many, and the spending limits."""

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
    cap_usd: float = CAP_USD
    step_usd: float = STEP_USD
    # The checks the subject declares for verification, read before anything is applied.
    verification_policy: verify_policy.VerifyPolicy = verify_policy.NO_POLICY
    # How a change is verified; tests give a fake.
    verifier: Callable[..., verify.Verified] = verify.verify
    # How the check reads a Go module's go.mod at a version (check.GoSelection); tests give a
    # fake.
    go_mod_reader: Callable[..., str] = verify.go_mod_at
    # Where git fetches the subject from, for the head of a PR the maintainer closed.
    subject_url: str | None = None
    # How many units this run gave the agent, and what its agent steps cost: None once a
    # step's cost couldn't be read.
    given: int = 0
    spent: float | None = 0.0
    # The tools of the images this run used, by name and image.
    tools: dict[tuple[str, str], dict[str, str]] = field(default_factory=dict)
    # The units an error nothing here expected stopped, which makes the run fail.
    unexpected: list[str] = field(default_factory=list)
    # What the run did with the release PR, once the integration was judged.
    release_pr: dict[str, Any] | None = None
    _verified: deliver.Fork | deliver.DeliveryError | None = field(default=None, repr=False)
    # The machine account's name and noreply email, read with the guard; None until it is read.
    _identity: tuple[str, str] | None = field(default=None, repr=False)
    _guard: dict[str, Any] | None = field(default=None, repr=False)
    # The state of each workflow the fork lists, by path, as the guard last read it whole.
    _workflows: dict[str, Any] | None = field(default=None, repr=False)
    # The inventory of each commit changes are built on, by commit, made once.
    _base_inventories: dict[str, check.Inventory] = field(default_factory=dict, repr=False)
    # Each go.mod read for the check, by module and version, read once.
    _go_mods: dict[tuple[str, str], str] = field(default_factory=dict, repr=False)

    @property
    def identity(self) -> tuple[str, str]:
        """The author and committer of every commit the run makes: the machine account, once
        the guard has read it (`deliver.identity`), so that GitHub attributes what the run
        pushes to it. Until then, or when it can't be read, the guard isn't met and nothing is
        pushed, so a commit made meanwhile carries the system's local identity."""
        return self._identity or branch.IDENTITY

    def tokens(self) -> tuple[str, ...]:
        return tuple(t for t in (self.machine_token, self.read_token, self.claude_token) if t)

    def go_mod(self, module: str, version: str) -> str:
        """A module's go.mod at a version, verified by Go's own tooling, read once a run.
        Raises check.Unavailable when it can't be read; that isn't kept."""
        if (module, version) not in self._go_mods:
            self._go_mods[module, version] = self.go_mod_reader(
                module, version, withheld=self.tokens()
            )
        return self._go_mods[module, version]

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

    def budget(self) -> float | None:
        """The budget of the next agent step: the smaller of the step budget and what is left
        of the cap, or None when less than the minimum is left, or what is left is unknown."""
        if self.spent is None:
            return None
        left = self.cap_usd - self.spent
        if left < MINIMUM_USD - CENTS:
            return None
        return round(min(self.step_usd, left), 2)

    def withheld(self, unit_name: str, not_given: str, spent: str) -> str | None:
        """Why this run doesn't give the unit to the agent, or None when it does."""
        if self.agent_units is not None and unit_name not in self.agent_units:
            return not_given
        if self.given >= self.max_agent_units:
            return spent.format(count=self.max_agent_units)
        if self.spent is None:
            return COST_UNKNOWN
        if self.budget() is None:
            left = max(0.0, self.cap_usd - self.spent)
            return CAP_SPENT.format(left=f"${left:.2f}", minimum=f"${MINIMUM_USD:.2f}")
        return None

    def spend(self, step: dict[str, Any] | None) -> None:
        """Count an agent step's cost, and name its image's Claude Code among the tools."""
        if step is None or step.get("kind") != "agent":
            return
        self.tool("claude-code", step["claude_code_version"], step["image"])
        cost = step["result"].get("cost_usd")
        if cost is None or self.spent is None:
            self.spent = None
        else:
            self.spent += cost

    def tool(self, name: str, version: str, image: str) -> None:
        self.tools.setdefault((name, image), {"name": name, "version": version, "image": image})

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

    def guard(self, checkout: Path | None = None, commit: str | None = None) -> dict[str, Any]:
        """The fork's guard as the record holds it, checked once per run, before anything is
        pushed: the fork is the machine account's fork of the subject, its settings meet the
        guard (`fork_guard`), and, given a checkout, none of `commit`'s workflow files would
        run on the fork (`fork_guard.pushed`): a marker is that commit's tree, and `[skip ci]`
        doesn't stop every trigger. A setting that can't be read is never taken as met."""
        if self._guard is None:
            workflows: dict[str, Any] = {}

            def first() -> list[fork_guard.Problem]:
                problems = fork_guard.check(
                    self.verified_fork(), self.machine_token, send=self.send, workflows=workflows
                )
                self._workflows = dict(workflows) if not problems else None
                problems += self._read_identity()
                if problems or checkout is None or commit is None:
                    return problems
                return fork_guard.pushed(checkout, commit, workflows)

            problems = self._problems(first)
            self._guard = {
                "state": fork_guard.state(problems),
                "problems": [p.record() for p in problems],
            }
        return self._guard

    def _read_identity(self) -> list[fork_guard.Problem]:
        """Read the commit identity (`deliver.identity`): a problem of the guard when it can't
        be read, since nothing the run commits could then be pushed as the machine account's."""
        try:
            self._identity = deliver.identity(self.fork, self.machine_token, send=self.send)
        except deliver.DeliveryError as error:
            detail = deliver.redact(str(error), *self.tokens())[:DETAIL_LENGTH] or "unknown"
            known = isinstance(error, deliver.WrongAccount)
            return [fork_guard.Problem(IDENTITY_SETTING, detail, known=known)]
        return []

    def recheck(self, checkout: Path, tip: str) -> bool:
        """Whether the guard is still met right before the integration's tip is pushed: its
        settings read again, and none of the tip's workflow files would run on the fork
        (`fork_guard.pushed`). What this finds takes the guard's place in the record, marked
        as found again: what was pushed before then was pushed with the guard met."""
        if not self.may_push():
            return False
        workflows: dict[str, Any] = {}

        def again() -> list[fork_guard.Problem]:
            problems = fork_guard.check(
                self.verified_fork(), self.machine_token, send=self.send, workflows=workflows
            )
            self._workflows = dict(workflows) if not problems else None
            # The tip's workflows are judged by the fork's listing, once it was read whole.
            return problems or fork_guard.pushed(checkout, tip, workflows)

        problems = self._problems(again)
        if problems:
            self.guard().update(
                state=fork_guard.state(problems),
                problems=[p.record() for p in problems],
                rechecked=True,
            )
        return not problems

    def _problems(self, check: Callable[[], list[fork_guard.Problem]]) -> list[fork_guard.Problem]:
        try:
            return check()
        except deliver.DeliveryError as error:
            detail = deliver.redact(str(error), *self.tokens())[:DETAIL_LENGTH]
            return [fork_guard.Problem("fork", detail or "unknown")]
        except Exception as error:  # unknown is a guard that isn't met, never a pass
            detail = f"the guard couldn't be checked: {type(error).__name__}"
            return [fork_guard.Problem("fork", detail, known=False)]

    def may_push(self) -> bool:
        return self.guard()["state"] == "passed"

    def push(self, checkout: Path, branch: str, head: str, lease: str | None) -> None:
        """Push `head` to a branch of the fork (`deliver.push_branch`): every push of the run
        goes through here, and none while the guard isn't met. Raises DeliveryError, and
        PushRefused when the guard isn't met or refuses the push."""
        if not self.may_push():
            raise deliver.PushRefused("the fork's guard isn't met")
        fork = self.verified_fork()
        deliver.push_branch(checkout, fork, branch, head, lease, self.machine_token)

    def open_fork_pr(self, ref: str, *, renew: bool = False) -> tuple[dict[str, Any], str]:
        """The PR inside the fork from one of the factory's branches into `sdlc/base`
        (`deliver.ensure_fork_pr`), opened only while the guard is met; with `renew`, the open
        one is closed first and a new one opened, which starts CI again. Raises
        DeliveryError, and PushRefused when the guard isn't met."""
        if not self.may_push():
            raise deliver.PushRefused("the fork's guard isn't met")
        fork = self.verified_fork()
        if renew:
            deliver.close_fork_pr(fork, ref, self.machine_token, send=self.send)
        return deliver.ensure_fork_pr(fork, ref, self.machine_token, send=self.send)

    def dispatch_dry_run(self) -> None:
        """Dispatch release.yml on `sdlc/integration` as a snapshot, without a tag, only while
        the guard is met. Raises DeliveryError, and PushRefused when the guard isn't met."""
        if not self.may_push():
            raise deliver.PushRefused("the fork's guard isn't met")
        deliver.dispatch(
            self.verified_fork(),
            RELEASE_WORKFLOW,
            integration_branch.BRANCH,
            {"snapshot": "true"},
            self.machine_token,
            send=self.send,
        )

    def release_unready(self) -> str | None:
        """Why release.yml can't be dispatched on the fork, or None when it can: GitHub runs a
        dispatched workflow only once it is registered from the default branch, which must be
        the subject's base branch, and the guard's listing must show release.yml active."""
        try:
            default = self.verified_fork().default_branch
        except deliver.DeliveryError as error:
            return _detail(f"the fork couldn't be confirmed: {error}", self)
        if default != self.base:
            return DEFAULT_BRANCH.format(default=default, base=self.base)
        state = (self._workflows or {}).get(fork_ci.RELEASE)
        if state != "active":
            return RELEASE_INACTIVE.format(state=state or "not listed")
        return None

    def base_inventory(self, checkout: Path, commit: str) -> check.Inventory | None:
        """The inventory of a commit changes are built on, made once; None makes each check try
        again and record why it can't, if it still can't."""
        if commit not in self._base_inventories:
            try:
                self._base_inventories[commit] = check.inventory_at(checkout, commit, self.policy)
            except check.Unavailable:
                return None
        return self._base_inventories[commit]


@dataclass
class _State:
    """The integration as the run builds it: the commit the next unit is built on, and the
    branch the run found on the fork, whose groups it may keep or carry (decision 7)."""

    scanned: str
    built_on: str
    found: integration_branch.Integration | None = None
    # How many of the found branch's groups, from the bottom, this run kept.
    kept: int = 0
    # The group the search blamed for breaking CI, left out this run, and the failing checks
    # it was blamed for (decision 9).
    culprit: str | None = None
    failing: list[str] = field(default_factory=list)
    # The machine account's commit identity (`Run.identity`), None when it wasn't read.
    identity: tuple[str, str] | None = None

    def keepable(self, name: str, targets: list[dict], reasons: list[str]):
        """The found group the unit keeps: the next one from the bottom, found for the same
        scanned commit, when it is the unit's with the same targets and reasons, sits on the
        state so far, was judged by this version of the gate rules, and whose commits are all
        the machine account's (`attributed`). None when there is none."""
        found = self.found
        if found is None or found.base != self.scanned or self.kept >= len(found.groups):
            return None
        group = found.groups[self.kept]
        below = found.groups[self.kept - 1].top if self.kept else found.base
        if below != self.built_on or not _same(group, name, targets, reasons):
            return None
        if group.rules != integration_branch.RULES or not self.attributed(group):
            return None
        return group

    def attributed(self, group: integration_branch.Group) -> bool:
        """Whether every commit of the group is authored and committed by the machine account,
        as a commit GitHub attributes to it: a group made with another identity is built again
        rather than kept, so that no commit the subject would count as an unknown author's
        reaches the release PR. A carried group is stamped again, as the account. Without the
        identity, or the guard, nothing is pushed, so any group may be kept."""
        return self.identity is None or group.identities == {self.identity}

    def blamable(self, name: str, targets: list[dict], reasons: list[str]) -> bool:
        """Whether the found group the search blamed is the unit's, with the same targets and
        reasons: a marker remembers what was blamed, never a change that wasn't built."""
        groups = self.found.groups if self.found is not None else []
        return any(_same(g, name, targets, reasons) for g in groups)

    def carriable(self, name: str, targets: list[dict], reasons: list[str]):
        """The found group the unit carries onto the new scanned commit: the unit's, with the
        same targets and reasons, on a branch found for an earlier scanned commit, judged by
        this version of the gate rules."""
        found = self.found
        if found is None or found.base == self.scanned:
            return None
        group = next((g for g in found.groups if _same(g, name, targets, reasons)), None)
        return group if group is not None and group.rules == integration_branch.RULES else None


def _same(group: integration_branch.Group, name: str, targets: list[dict], reasons: list[str]):
    return (
        group.unit == name
        and canonical_targets(group.targets) == canonical_targets(targets)
        and group.reasons == canonical_reasons(reasons)
    )


def prepare_units(
    checkout: Path,
    run: Run,
    report: Callable[[str], None] = print,
    entries: list[dict] | None = None,
) -> dict[str, Any]:
    """Build the integration from the scan's selection and push it, adding each unit's entry
    to `entries` as soon as it is done. Returns the record's `integration`, with the units in
    `entries`."""
    entries = [] if entries is None else entries
    scanned = run.scan["subject"]["commit"]
    # Read before anything is pushed, and recorded however the run goes on.
    run.guard(checkout, run.scan["subject"]["commit"])
    found = _found(checkout, run)
    # Without a guard met nothing is pushed, so nothing is built again for its identity.
    identity = run._identity if run.may_push() else None
    state = _State(scanned, scanned, found[2], identity=identity)
    plan = _search_plan(checkout, run, found[2])
    if plan is not None and plan.step.state == search.FOUND:
        state.culprit = plan.prefixes[plan.step.index]["unit"]
        state.failing = plan.failing
    for unit in run.scan["selection"]["units"]:
        try:
            # Each unit that makes a change starts from the state so far (`_start`).
            entry = prepare_unit(checkout, run, unit, state)
        except Exception as error:  # recorded for the unit, and the run fails
            run.unexpected.append(unit["name"])
            entry = stopped_by(unit, error)
        report(f"{entry['name']}: {entry['outcome']}")
        entries.append(_bounded(entry))
    found_repair = _found_repair(checkout, run, state, entries)
    held_back = _held_back(entries, state)
    if found_repair is not None and found_repair["state"] == "not_remembered":
        held_back.append(integration_branch.NAME)  # its carry may pass on the next run
    tip = state.built_on
    push, base_branch = _push(checkout, run, tip, found[:2], held_back)
    integration: dict[str, Any] = {
        "branch": integration_branch.BRANCH,
        "scanned": scanned,
        "found": found[0],
        "tip": tip,
        "groups": _groups(checkout, scanned, tip),
        "guard": run.guard(),
        "push": push,
    }
    if base_branch is not None:
        integration["base_branch"] = base_branch
    if found_repair is not None:
        integration["repair"] = found_repair
    on_fork, check_runs = _on_fork(checkout, run, tip, integration["groups"], push, base_branch)
    integration |= on_fork
    if "repair" not in integration and plan is None:  # no repair while a search is under way
        attempt: dict[str, Any] = {}
        try:
            integration |= _repair_integration(
                checkout, run, entries, integration, check_runs, attempt
            )
        except Exception as error:  # recorded for the repair, and the run fails
            run.unexpected.append(integration_branch.NAME)
            _start(checkout, integration["tip"])
            if "failed_checks" in attempt:  # what the attempt got to, its agent step included
                detail = UNEXPECTED_REPAIR.format(error=type(error).__name__)
                kept = {k: v for k, v in attempt.items() if k not in ("state", "joined")}
                integration["repair"] = kept | {"state": "not_remembered", "detail": detail}
    integration |= _searched(checkout, run, plan, integration, entries)
    integration["releasable"] = releasable(integration)
    try:
        try:
            found: Any = release.open_release_pr(run)
        except deliver.DeliveryError as error:
            found = error  # recorded as the release PR's failure
        read = _release_ci(run, found, integration)
        integration["releasable"] = releasable(integration, read.get(integration["tip"]))
        run.release_pr = release.deliver_release(
            checkout, run, entries, integration, escalations(entries, integration["guard"]), found
        )
    except Exception as error:  # recorded for the release PR, and the run fails
        run.unexpected.append(release.NAME)
        detail = f"an unexpected error: {type(error).__name__}"
        run.release_pr = {"action": "failed", "error": detail}
    else:
        try:
            pr_head = release.head_of(found) if isinstance(found, dict) else None
            run.release_pr = _with_release_ci(run, run.release_pr, pr_head, read)
        except Exception:  # what was delivered stays recorded, and the run fails
            run.unexpected.append(release.NAME)
    return integration


def releasable(
    integration: dict[str, Any], release_ci: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Whether the integration is releasable (decision 10): a unit on it, its tip on the fork,
    CI on that tip complete without a failure, the release dry run on it passed, and no failure
    that blocks the release. Anything pending or unknown makes it not releasable; what it waits
    for, or what blocks it, is said in the order of those conditions. `release_ci` is the release
    PR's CI on the subject, once it is read: a readable failure there for the same tip counts
    against it."""
    if not any(g["unit"] != integration_branch.NAME for g in integration["groups"]):
        return {"value": False, "waits_for": [WAITS_UNIT]}
    tip, push = integration["tip"], integration["push"]
    if push["state"] not in ("pushed", "not_needed"):
        said = push["state"].replace("_", " ")
        return {"value": False, "waits_for": [WAITS_PUSH.format(push=said)]}
    waits: list[str] = []
    ci_record = integration.get("ci")
    if ci_record is None or ci_record["head"] != tip:
        waits.append(WAITS_CI.format(state="not read on it yet"))
    else:
        waits += [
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
    dry = integration["dry_run"]
    if dry["state"] != "passed":
        said = dry["state"].replace("_", " ")
        if dry.get("reason"):
            said += f": {dry['reason']}"
        waits.append(WAITS_DRY_RUN.format(state=said))
    elif dry.get("head") != tip:
        waits.append(WAITS_DRY_RUN.format(state="passed on another commit"))
    elif not dry["outputs"]:
        waits.append(WAITS_DRY_RUN.format(state="passed, naming nothing it built"))
    if release_ci is not None and release_ci["head"] == tip:
        readable = [c["name"] for c in release_ci.get("failed_checks", []) if c["readable"]]
        if readable:
            waits.append(WAITS_RELEASE_CI.format(checks=", ".join(readable)))
    return {"value": not waits, "waits_for": [w[:DETAIL_LENGTH] for w in waits]}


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
    read, check_runs, runs = fork_ci.read_ci(run.fork.repository, tip, run.read_token, get=run.get)
    found["ci"] = _classified(run, read)
    found["dry_run"] = _dry_run(checkout, run, tip, found["ci"], runs)
    return found, check_runs


@dataclass
class _Plan:
    """Where the search stands at the start of the run, on the branch found on the fork for
    the same scanned commit: the failing set, each prefix with its result, the next step, and
    sdlc/trial's head as read."""

    tip: str
    failing: list[str]
    prefixes: list[dict[str, Any]]
    step: search.Step
    trial: str | None
    reason: str | None = None


def _search_plan(
    checkout: Path, run: Run, found: integration_branch.Integration | None
) -> _Plan | None:
    """The search on the branch found on the fork (decision 9), or None when there is none:
    the found tip's CI must have failed on checks that aren't pre-existing, and the branch
    carry the integration repair, or a search be under way (sdlc/trial at one of its
    prefixes), or no repair be possible (no readable failure that isn't pre-existing). The
    repair goes first otherwise. A branch found for an earlier scanned commit is built again,
    and its CI says nothing of the new one."""
    if found is None or found.base != run.scan["subject"]["commit"]:
        return None
    read, _, _ = fork_ci.read_ci(run.fork.repository, found.tip, run.read_token, get=run.get)
    if read["state"] != "failed":
        return None
    ci_record = _classified(run, read)
    failing = search.failing_set(ci_record)
    if not failing:
        return None  # only pre-existing failures: they block, and start nothing
    tops = found.prefixes
    units = [g.unit for g in found.groups]

    def prefixes(results: list[str]) -> list[dict[str, Any]]:
        return [
            {"unit": u, "commit": c, "result": r}
            for u, c, r in zip(units, tops, results, strict=True)
        ]

    repaired = units[-1] == integration_branch.NAME
    due = repaired or not fork_ci.repairable(ci_record)
    unread = [search.UNKNOWN] * (len(tops) - 1) + [search.FAILS]
    try:
        trial = branch.fork_head(checkout, run.fork.url, TRIAL)
    except SubjectError as error:
        if due:
            trial = None
        else:  # whether a search is under way, which stops the repair, isn't known
            reason = _detail(TRIAL_UNREAD.format(error=error), run)
            unknown = search.Step(search.UNKNOWN)
            return _Plan(found.tip, failing, prefixes(unread), unknown, None, reason)
    if not (due or trial in tops):
        return None
    if ci_record.get("base", {}).get("state") == "unknown":
        # The scanned commit counts as passing the failing checks only as far as its CI says
        # they aren't pre-existing: unread, nothing below the first prefix is known.
        unknown = search.Step(search.UNKNOWN)
        return _Plan(found.tip, failing, prefixes(unread), unknown, trial, SCAN_UNREAD)
    actions = {r["name"] for r in ci_record["check_runs"] if r.get("app") == ACTIONS_APP}
    results = []
    for top in tops[:-1]:
        prefix, _, _ = fork_ci.read_ci(run.fork.repository, top, run.read_token, get=run.get)
        results.append(search.result(prefix, failing, actions))
    results.append(search.FAILS)  # the tip, which failed them
    step = search.next_step(results, tops.index(trial) if trial in tops else None)
    reason = PREFIX_UNREAD if step.state == search.UNKNOWN else None
    return _Plan(found.tip, failing, prefixes(results), step, trial, reason)


def _blamed(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    lease: str | None,
    state: _State,
) -> dict[str, Any]:
    """The unit the search blamed for breaking CI: left out with a marker naming the failing
    checks, its group as the branch found on the fork holds it (decision 9). The units above it
    are built again without it."""
    groups = state.found.groups if state.found is not None else []
    index = next(i for i, g in enumerate(groups) if g.unit == entry["name"])
    failing = state.failing
    entry = entry | {
        "outcome": CI_FAILED,
        "built_on": groups[index - 1].top if index else state.scanned,
        "steps": groups[index].steps,
        "stopped": {"detail": CI_BLAMED.format(checks=", ".join(failing))},
    }
    return _mark(checkout, run, entry, unit, lease, checks=failing)


def _searched(
    checkout: Path,
    run: Run,
    plan: _Plan | None,
    integration: dict[str, Any],
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    """The search's record and its move of sdlc/trial, at the end of the run. A culprit is
    recorded once it was left out; a step on the found branch only while the run left that
    branch as it was. Whenever the integration's tip is replaced, sdlc/trial goes back to the
    scanned commit, so that a later failure gets the repair first; when the repair was blamed,
    it goes to the new tip instead, so that the search goes on among the units without a second
    repair. A repair that failed this run moves sdlc/trial to the tip, and the next run starts
    the search."""
    scanned = run.scan["subject"]["commit"]
    pushed = integration["push"]["state"] == "pushed"
    changed: dict[str, Any] = {}
    repair = integration.get("repair", {})
    if plan is None:
        trial = _trial_head(checkout, run)
        if repair.get("state") == "failed" and repair.get("step", {}).get("this_run"):
            moved = _move_trial(checkout, run, integration["tip"], trial, test=False)
            if moved is None:
                changed["repair"] = repair | {
                    "detail": REPAIR_SEARCH.format(detail=repair["detail"])[:DETAIL_LENGTH]
                }
        elif pushed and trial not in (None, scanned):
            _move_trial(checkout, run, scanned, trial, test=False)
        return changed
    record: dict[str, Any] = {
        "state": plan.step.state,
        "failing_checks": plan.failing,
        "prefixes": plan.prefixes,
    }
    if plan.step.state == search.FOUND:
        culprit = plan.prefixes[plan.step.index]["unit"]
        blamed = culprit == integration_branch.NAME or any(
            e["name"] == culprit and e["outcome"] == CI_FAILED for e in entries
        )
        if pushed:
            to = integration["tip"] if culprit == integration_branch.NAME else scanned
            _move_trial(checkout, run, to, plan.trial, test=False)
        return {"search": record | {"culprit": culprit}} if blamed else {}
    if integration["tip"] != plan.tip:
        if pushed and plan.trial not in (None, scanned):
            _move_trial(checkout, run, scanned, plan.trial, test=False)
        return {}  # the branch it searched was replaced
    if plan.step.state == search.UNKNOWN:
        return {"search": record | {"reason": plan.reason or PREFIX_UNREAD}}
    record["testing"] = plan.prefixes[plan.step.index]
    if plan.step.state == search.PENDING:
        if record["testing"]["result"] == search.UNTESTED:
            # Moved there, and no CI yet: its PR inside the fork may never have been opened.
            opened = _fork_pr_of(run, TRIAL)
            return {"search": record | {"trial_pr": opened}}
        return {"search": record}
    why = _move_trial(checkout, run, record["testing"]["commit"], plan.trial, test=True)
    if isinstance(why, str):
        return {"search": record | {"state": search.UNKNOWN, "reason": why}}
    return {"search": record | ({"trial_pr": why} if why is not None else {})}


def _trial_head(checkout: Path, run: Run) -> str | None:
    """sdlc/trial's head on the fork, None when it is absent or can't be read."""
    try:
        return branch.fork_head(checkout, run.fork.url, TRIAL)
    except SubjectError:
        return None


def _move_trial(
    checkout: Path, run: Run, to: str, lease: str | None, *, test: bool
) -> dict[str, Any] | str | None:
    """Move sdlc/trial to `to` on the fork in place of `lease`. To test a prefix, the guard is
    checked again for its workflow files, and the PR inside the fork from sdlc/trial into
    sdlc/base runs CI on it; returns that PR's state. Otherwise its PR is closed first, so that
    no CI runs. Returns why it couldn't be moved, or None."""
    if not run.may_push():
        return TRIAL_NOT_MOVED.format(error="the fork's guard isn't met")
    try:
        if not test:
            deliver.close_fork_pr(run.verified_fork(), TRIAL, run.machine_token, send=run.send)
        if to != run.scan["subject"]["commit"] and not run.recheck(checkout, to):
            return TRIAL_NOT_MOVED.format(error="the fork's guard isn't met for its workflows")
        if to != lease:
            run.push(checkout, TRIAL, to, lease)
        if not test:
            return None
        link, action = run.open_fork_pr(TRIAL)
    except deliver.PushRefused as error:
        run.unexpected.append(integration_branch.NAME)
        return _detail(TRIAL_NOT_MOVED.format(error=error), run)
    except deliver.DeliveryError as error:
        return _detail(TRIAL_NOT_MOVED.format(error=error), run)
    return {"state": action, "pr": link}


def _groups(checkout: Path, scanned: str, tip: str) -> list[dict[str, Any]]:
    """The groups of the integration this run built, from the scanned commit up."""
    if tip == scanned:
        return []
    built = integration_branch.read_at(checkout, tip)
    if not isinstance(built, integration_branch.Integration):
        raise RuntimeError(f"the integration this run built can't be read: {built.why}")
    return [g.record() for g in built.groups]


def _found_repair(
    checkout: Path, run: Run, state: _State, entries: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The integration repair at the top of the branch found on the fork, when the run keeps
    or carries it: kept when every unit below it was kept for the same scanned commit, and
    carried, then checked and verified, when every unit below it was carried onto a new one
    (decision 7). Any other unit list drops it, unrecorded. Returns its record, or None."""
    found = state.found
    if found is None or len(found.groups) < 2 or found.groups[-1].unit != integration_branch.NAME:
        return None
    if state.culprit == integration_branch.NAME:
        return None  # the search blamed it
    group, below = found.groups[-1], found.groups[:-1]
    if group.rules != integration_branch.RULES:
        return None  # judged by other gate rules: dropped, and repaired again if CI fails
    if found.base == state.scanned and not state.attributed(group):
        return None  # made as another identity: dropped, as for other gate rules
    joined = [e for e in entries if e["outcome"] == INTEGRATED]
    if [e["name"] for e in joined] != [g.unit for g in below]:
        return None
    if found.base == state.scanned:
        if state.kept != len(below) or state.built_on != below[-1].top:
            return None
        state.built_on = group.top
        return {"state": "passed", "joined": "kept", "step": group.steps[0]}
    if any(e["joined"] != "carried" for e in joined):
        return None
    try:
        return _carry_repair(checkout, run, state, group, joined)
    except Exception as error:  # recorded for the repair, and the run fails
        run.unexpected.append(integration_branch.NAME)
        _start(checkout, state.built_on)
        detail = UNEXPECTED_REPAIR.format(error=type(error).__name__)
        return {"state": "not_remembered", "step": group.steps[0], "detail": detail}


def _carry_repair(
    checkout: Path,
    run: Run,
    state: _State,
    group: integration_branch.Group,
    joined: list[dict[str, Any]],
) -> dict[str, Any]:
    """Carry the integration repair onto the carried units: picked, stamped for the new scanned
    commit, checked against the commit below it and verified as a new change, without the
    agent. A repair that can't be carried leaves nothing on the branch; an unknown result
    leaves nothing either, and isn't remembered."""
    built_on = state.built_on
    step = group.steps[0]
    _start(checkout, built_on)
    old = integration_branch.parse(_message(checkout, group.commits[0]))
    if not _picked(checkout, group.commits[0], run.identity):
        _start(checkout, built_on)
        return _not_carried(step, "it doesn't apply cleanly")
    head = _git("rev-parse", "HEAD", cwd=checkout).strip()
    step = old["step"] | {"this_run": False, "changed_files": _changed(checkout, head)}
    carried: dict[str, Any] = {"step": step}
    # Judged again by the copy-back's rules, on the commit it is now built on (decision 15),
    # before the check, so that the inventory stage never runs on a step the rules refuse.
    inventory, _ = relocated(checkout, state.scanned, built_on, run.scan["inventory"])
    allowed = _repair_footprint(run, joined)
    if agent.judge_commit(checkout, built_on, head, [], [], inventory, allowed) is not None:
        _start(checkout, built_on)
        return _not_carried(step, "the copy-back's rules refuse it on the units below it")
    checked = _check(checkout, run, built_on, [], integration=True)
    carried["check"] = checked
    if checked["result"] != check.PASSED:
        _start(checkout, built_on)
        if not any(f["kind"] != check.UNKNOWN for f in checked["failures"]):
            detail = REPAIR_UNKNOWN.format(what="check")
            return carried | {"state": "not_remembered", "detail": detail}
        kinds = ", ".join(sorted({f["kind"] for f in checked["failures"]}))
        return carried | _not_carried(step, REPAIR_CHECK_FAILED.format(kinds=kinds))
    _stamp_repair(checkout, step, built_on, checked, state.scanned, run.identity)
    carried["verification"] = _verify(
        checkout, run, built_on, checked, {"targets": []}, run.scan["inventory"]
    )
    judged = _judged(carried["verification"])
    if judged is not None:
        _start(checkout, built_on)
        state_, detail = judged
        if state_ == "failed":
            detail = REPAIR_NOT_CARRIED.format(why=detail)
        return carried | {"state": state_, "detail": detail}
    state.built_on = _git("rev-parse", "HEAD", cwd=checkout).strip()
    return carried | {"state": "passed", "joined": "carried"}


def _not_carried(step: dict[str, Any], why: str) -> dict[str, Any]:
    return {"state": "failed", "step": step, "detail": REPAIR_NOT_CARRIED.format(why=why)}


def _judged(verified: dict[str, Any]) -> tuple[str, str] | None:
    """The integration repair's state and detail from its verification, or None when it
    passed. A host the proxy refused fails it; a log that couldn't be read leaves it unknown,
    as does an unknown result."""
    if verified["refused_hosts"]:
        hosts = ", ".join(verified["refused_hosts"])
        return "failed", REPAIR_HOSTS.format(hosts=hosts, where="verification")
    if verified["result"] == "unknown":
        return "not_remembered", REPAIR_UNKNOWN.format(what="verification")
    if verified["refused_hosts"] is None:
        return "not_remembered", REPAIR_UNREAD_FAILURE
    if verified["result"] != "passed":
        commands = [c["name"] for c in verified["commands"] if c["state"] == "failed"]
        return "failed", REPAIR_VERIFY_FAILED.format(commands=", ".join(commands))
    return None


def _repair_footprint(run: Run, joined: list[dict[str, Any]]) -> footprint.Footprint:
    """Where the integration repair may write: the units' below it together, with their derived
    targets' declarations (`footprint.of_units`)."""
    names = {e["name"] for e in joined}
    units = [u for u in run.scan["selection"]["units"] if u["name"] in names]
    derived = [
        d
        for e in joined
        for d in e.get("derived_targets") or (e.get("check") or {}).get("derived_targets") or []
    ]
    return footprint.of_units(units, run.scan, run.verification_policy, derived)


def _stamp_repair(
    checkout: Path,
    step: dict[str, Any],
    below: str,
    checked: dict[str, Any],
    scanned: str,
    identity: tuple[str, str],
) -> None:
    """Stamp the integration repair's commit with its group's trailers, from its check."""
    reasons = [{"kind": "agent"}, *({"kind": "path", "path": p} for p in checked["review_paths"])]
    integration_branch.stamp(
        checkout,
        integration_branch.NAME,
        step,
        below,
        scanned,
        [],
        [],
        [],
        integration_branch.canonical_review(reasons),
        identity=identity,
    )


def _repair_integration(
    checkout: Path,
    run: Run,
    entries: list[dict[str, Any]],
    integration: dict[str, Any],
    check_runs: list[dict[str, Any]],
    repair: dict[str, Any],
) -> dict[str, Any]:
    """The integration's one repair, when its CI definitely failed on a readable check that
    isn't pre-existing and the branch carries no repair (decision 9): the agent gets those
    checks' output and the others by name and group, works on the tip within the units'
    footprint together, and its change is checked (no dependency may change) and verified,
    then pushed, so that CI runs again. A repair that fails leaves nothing on the branch.
    Returns what changes in the record's integration: nothing when no repair is due. `repair`
    is filled in as the attempt goes, so that an error nothing expected leaves what it got to."""
    ci, groups = integration.get("ci"), integration["groups"]
    if ci is None or ci["state"] != "failed" or groups[-1]["unit"] == integration_branch.NAME:
        return {}
    eligible = set(fork_ci.repairable(ci))
    # The checks whose output the agent gets, as many as the prompt holds; the others go by
    # name and group.
    given = [r for r in check_runs if r["name"] in eligible and r["conclusion"] in fork_ci.FAILED][
        : repairing.MAX_CHECKS
    ]
    if not given:
        return {}
    shown = {r["name"] for r in given}
    repair["failed_checks"] = [r["name"] for r in given]
    deferred = run.withheld(integration_branch.NAME, INTEGRATION_NOT_GIVEN, INTEGRATION_UNITS_SPENT)
    if deferred is not None:
        return {"repair": repair | {"state": "deferred", "detail": deferred}}
    tip, scanned = integration["tip"], integration["scanned"]
    joined = [e for e in entries if e["outcome"] == INTEGRATED]
    inventory, _ = relocated(checkout, scanned, tip, run.scan["inventory"])
    output, read = repairing.failed_output(
        run.fork.repository,
        given,
        run.read_token,
        get=run.get,
        tokens=run.tokens(),
    )
    _start(checkout, tip)
    failure = {
        "failed_checks": output,
        "output": read,
        "other_failed_checks": [
            {"name": c["name"], "group": fork_ci.group_of(c)}
            for c in ci["failed_checks"]
            if c["name"] not in shown
        ],
        "diff": _diff(checkout, scanned),
    }
    budget = run.budget()
    made = agent.repair_integration(
        checkout,
        [e["name"] for e in joined],
        inventory,
        tip,
        failure,
        token=run.claude_token,
        footprint=_repair_footprint(run, joined),
        policy=run.verification_policy,
        known_tokens=run.tokens(),
        runner=run.counted_runner,
        budget_usd=budget if budget is not None else STEP_USD,
    )
    run.spend(made.step)
    if made.step is None:  # the agent didn't run
        return {"repair": repair | {"state": "not_run", "detail": made.stopped.stopped["detail"]}}
    step = repair["step"] = made.step
    stopped = _repair_stopped(made)
    if stopped is not None:
        _start(checkout, tip)
        return {"repair": repair | {"state": stopped[0], "detail": stopped[1]}}
    checked = repair["check"] = _check(checkout, run, tip, [], integration=True)
    if checked["result"] != check.PASSED:
        _start(checkout, tip)
        if not any(f["kind"] != check.UNKNOWN for f in checked["failures"]):
            detail = REPAIR_UNKNOWN.format(what="check")
            return {"repair": repair | {"state": "not_remembered", "detail": detail}}
        kinds = ", ".join(sorted({f["kind"] for f in checked["failures"]}))
        detail = REPAIR_CHECK_FAILED.format(kinds=kinds)
        return {"repair": repair | {"state": "failed", "detail": detail}}
    _stamp_repair(checkout, step, tip, checked, scanned, run.identity)
    repair["verification"] = _verify(checkout, run, tip, checked, {"targets": []}, inventory)
    judged = _judged(repair["verification"])
    if judged is not None:
        _start(checkout, tip)
        return {"repair": repair | {"state": judged[0], "detail": judged[1]}}
    repaired = _git("rev-parse", "HEAD", cwd=checkout).strip()
    changed: dict[str, Any] = {
        "repair": repair | {"state": "passed", "joined": "built"},
        "tip": repaired,
        "groups": _groups(checkout, scanned, repaired),
    }
    if not run.recheck(checkout, repaired):
        push = {"state": "not_attempted"}
    else:
        push = _pushed(checkout, run, integration_branch.BRANCH, repaired, tip, "integration")
    changed["push"] = push
    if push["state"] == "pushed":
        changed["dry_run"] = _not_started(REPAIRED)
    else:
        changed["dry_run"] = _not_started(
            TIP_NOT_ON_FORK.format(push=push["state"].replace("_", " "))
        )
    return changed


def _repair_stopped(made: agent.Applied | agent.Refused) -> tuple[str, str] | None:
    """The integration repair's state and detail when its agent step stops it, or None: a
    proxy log that couldn't be read leaves it unknown whatever else failed, a host the proxy
    refused fails it, and a refused attempt fails it unless it may be transient."""
    hosts = made.step["refused_hosts"]
    if hosts is None:
        return "not_remembered", REFUSALS_UNKNOWN_DETAIL
    if hosts:
        return "failed", REPAIR_HOSTS.format(hosts=", ".join(hosts), where="agent step")
    if isinstance(made, agent.Applied):
        return None
    why = made.stopped.stopped["detail"]
    if "failed" not in made.step:  # may be transient
        return "not_remembered", why
    return "failed", f"the repair failed: {why}"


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


def _release_ci(run: Run, found: Any, integration: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The release PR's CI on the subject, by commit, read with the read-only token and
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
    return {h: _subject_ci(run, h) for h in dict.fromkeys(heads)}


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
    found = fork_ci.release_run(runs, integration_branch.BRANCH)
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
        return {"state": "pending", "head": tip, "dispatched": True, "outputs": []}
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


def _held_back(entries: list[dict[str, Any]], state: "_State") -> list[str]:
    """The units this run left out for a reason that may pass (deferred, unknown, an error, or
    a marker that wasn't pushed) whose group, for the same targets and reasons, the branch
    found on the fork holds, where a later run could still keep or carry it: a group judged by
    other gate rules, or found for the same scanned commit with commits by another identity,
    is built again anyway, so holding the branch back for it would only rebuild it, with the
    agent, run after run."""
    if state.found is None:
        return []
    usable = [
        g
        for g in state.found.groups
        if g.rules == integration_branch.RULES
        and (state.found.base != state.scanned or state.attributed(g))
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


def _detail(text: str, run: Run) -> str:
    return (deliver.redact(text, *run.tokens()) or "unknown error")[:DETAIL_LENGTH]


def _start(checkout: Path, at: str) -> None:
    """Put the checkout's `sdlc/integration` at a commit, with a clean tree and no pick left
    half done."""
    _ok(checkout, "cherry-pick", "--quit")
    _git("checkout", "--quiet", "--force", "-B", integration_branch.BRANCH, at, cwd=checkout)
    _git("clean", "--quiet", "-ffdx", cwd=checkout)


def _entry(unit: dict[str, Any]) -> dict[str, Any]:
    entry = {k: unit[k] for k in UNIT_KEYS}
    entry["targets"] = [
        {f: t[f] for f in (*TARGET_FIELDS, "pseudo_version") if f in t} for t in unit["targets"]
    ]
    return entry | {"outcome": "", "steps": []}


def _targets(unit: dict[str, Any]) -> list[dict[str, Any]]:
    return [{f: t[f] for f in TARGET_FIELDS} for t in unit["targets"]]


def _bounded(entry: dict[str, Any]) -> dict[str, Any]:
    """The entry with its details cut to the length the record allows."""
    for key in ("stopped", "marker", "repair"):
        part = entry.get(key)
        if part and len(part.get("detail", "")) > DETAIL_LENGTH:
            part["detail"] = part["detail"][: DETAIL_LENGTH - 6] + " [cut]"
    return entry


def stopped_by(unit: dict[str, Any], error: BaseException) -> dict[str, Any]:
    """The entry of a unit an unexpected error stopped: left out, its change not made, and
    nothing pushed for it."""
    # Only its type: its text may quote git's output, or names the agent chose.
    detail = f"an unexpected error stopped the unit: {type(error).__name__}"
    return _entry(unit) | {"outcome": APPLY_FAILED, "stopped": {"detail": detail}}


def prepare_unit(checkout: Path, run: Run, unit: dict[str, Any], state: _State) -> dict[str, Any]:
    """Integrate one unit on the state so far, and return its entry. `state.built_on` moves to
    its change when it joins."""
    name = unit["name"]
    entry = _entry(unit)
    targets = _targets(unit)

    held = closed.respected(checkout, run.closed_reader(), name, targets)
    if held is not None:
        return entry | {
            "outcome": CLOSED_BY_MAINTAINER,
            "stopped": {"detail": held.detail},
            "closed_pr": held.record(),
        }

    try:
        found = marker.read(checkout, run.fork.url, name)
    except marker.MarkerError as error:
        detail = MARKERS_UNREAD.format(error=_detail(str(error), run))
        return entry | {"outcome": DEFERRED, "stopped": {"detail": detail}}
    earlier = found if isinstance(found, marker.Marker) else None
    lease = found.tip if found is not None else None
    if earlier is not None and earlier.matches(state.scanned, targets, unit["reasons"]):
        if earlier.outcome == HELD:
            detail = HELD_MARKER.format(category=earlier.category)
            return (
                entry
                | {"outcome": HELD, "stopped": {"detail": detail}}
                | {"marker": earlier.record()}
            )
        why = earlier.outcome.replace("_", " ")
        return entry | {
            "outcome": ALREADY_ATTEMPTED,
            "stopped": {"detail": ATTEMPTED.format(why=why)},
            "marker": earlier.record(),
        }

    if name == state.culprit and state.blamable(name, targets, unit["reasons"]):
        return _blamed(checkout, run, entry, unit, lease, state)
    group = state.keepable(name, targets, unit["reasons"])
    if group is not None:
        return _keep(entry, group, state)
    group = state.carriable(name, targets, unit["reasons"])
    if group is not None:
        carried = _carry(checkout, run, entry, unit, group, lease, state)
        if carried is not None:
            return carried
        entry = _entry(unit)  # it can't be carried: it is built from scratch

    if unit["breaking"]:
        deferred = run.withheld(name, AGENT_NOT_GIVEN, AGENT_UNITS_SPENT)
        if deferred is not None:
            return entry | {"outcome": DEFERRED, "stopped": {"detail": deferred}}

    built_on = state.built_on
    inventory, moved = relocated(checkout, state.scanned, built_on, run.scan["inventory"])
    for target in targets:
        if target["dependency"] in moved:
            file, line = moved[target["dependency"]]
            detail = LINE_MOVED.format(line=line, file=file, dependency=target["dependency"])
            return entry | {
                "outcome": APPLY_FAILED,
                "built_on": built_on,
                "stopped": {"detail": detail, "dependency": target["dependency"]},
            }
    unit_footprint = footprint.of_units([unit], run.scan, run.verification_policy)
    entry["built_on"] = built_on
    _start(checkout, built_on)
    if unit["breaking"]:
        budget = run.budget()
        made = agent.apply_unit(
            checkout,
            unit,
            inventory,
            built_on,
            token=run.claude_token,
            footprint=unit_footprint,
            policy=run.verification_policy,
            known_tokens=run.tokens(),
            runner=run.counted_runner,
            budget_usd=budget if budget is not None else STEP_USD,
        )
        if isinstance(made, agent.Refused):
            run.spend(made.step)
            failed = entry | {"outcome": made.stopped.outcome, "stopped": made.stopped.stopped}
            if made.step is None:  # the agent didn't run: nothing to remember
                return failed
            failed["steps"] = [made.step]
            if made.step["refused_hosts"] is None:
                return _refusals_unknown(failed)
            if made.step["refused_hosts"]:
                return _hold(checkout, run, failed, unit, lease, "agent step")
            if "failed" not in made.step:  # may be transient: not remembered
                return failed
            return _mark(checkout, run, failed, unit, lease)
        step = made.step
        run.spend(step)
    else:
        toolchains = _toolchains(checkout, run, built_on)
        applied = apply_unit(checkout, unit, inventory, built_on, toolchains=toolchains)
        if isinstance(applied, Stopped):
            return entry | {"outcome": applied.outcome, "stopped": applied.stopped}
        step = applied.step
        if applied.derived:
            step = step | {"derived_targets": applied.derived}
    entry["steps"] = [step]
    if step.get("refused_hosts") is None and step["kind"] == "agent":
        return _refusals_unknown(entry)
    if step.get("refused_hosts"):
        return _hold(checkout, run, entry, unit, lease, "agent step")

    checked = _check(checkout, run, built_on, targets, unit=unit)
    _stamp(checkout, entry, step, built_on, checked, state.scanned, run.identity)
    entry["check"] = checked
    if checked["result"] != check.PASSED:
        return _check_failed(checkout, run, entry, unit, inventory, unit_footprint, lease, state)
    verified = _verify(checkout, run, built_on, checked, unit, inventory)
    entry["verification"] = verified
    return _verified(checkout, run, entry, unit, inventory, unit_footprint, lease, state)


def _keep(entry: dict[str, Any], group: integration_branch.Group, state: _State) -> dict[str, Any]:
    """The unit keeps its group from the branch found for the same scanned commit, without
    checking or verifying it again: its steps, derived targets and review reasons are those
    its trailers hold, which the host wrote from its own check (decision 7)."""
    state.kept += 1
    kept = entry | {
        "outcome": INTEGRATED,
        "joined": "kept",
        "built_on": state.built_on,
        "steps": group.steps,
    }
    # The reasons this run knows of itself (breaking, the agent's steps, pseudo-versions) are
    # always given, whatever the trailers say; the check's come from the trailers.
    kept["review"] = integration_branch.canonical_review([*group.review, *review(kept)])
    if group.derived:
        kept["derived_targets"] = group.derived
    state.built_on = group.top
    return kept


def _carry(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    group: integration_branch.Group,
    lease: str | None,
    state: _State,
) -> dict[str, Any] | None:
    """Carry the unit's group from a branch found for an earlier scanned commit onto the state
    so far: its commits picked in order, each stamped for the new scanned commit, then the
    change checked and verified as a new one, keeping its repair and getting no other
    (decision 7). Every commit but the top keeps the derived targets and review reasons its
    trailers held; the top's come from this run's check. None when it can't be carried: a
    commit doesn't apply cleanly or comes out empty, or the change fails its check or
    verification; the unit is then built from scratch. An unknown verification leaves the
    unit out, and a host the proxy refused holds it, as for a change built this run."""
    built_on = state.built_on
    targets = _targets(unit)
    _start(checkout, built_on)
    olds = [integration_branch.parse(_message(checkout, c)) for c in group.commits]
    steps: list[dict[str, Any]] = []
    picked: list[tuple[str, str]] = []  # each agent step's commit, with the one it is on
    below = built_on
    for i, (commit, old) in enumerate(zip(group.commits, olds, strict=True)):
        if i:
            below = _git("rev-parse", "HEAD", cwd=checkout).strip()
        if not _picked(checkout, commit, run.identity):
            _start(checkout, built_on)
            return None
        head = _git("rev-parse", "HEAD", cwd=checkout).strip()
        steps.append(old["step"] | {"this_run": False, "changed_files": _changed(checkout, head)})
        if old["step"]["kind"] == "agent":
            picked.append((below, head))
        if i < len(olds) - 1:
            integration_branch.stamp(
                checkout,
                entry["name"],
                old["step"],
                below,
                state.scanned,
                targets,
                unit["reasons"],
                old["derived"],
                old["review"],
                identity=run.identity,
            )
    entry = entry | {"built_on": built_on, "steps": steps}
    # Judged by the copy-back's rules before the check, with the derived targets its trailers
    # hold, so that the inventory stage never runs on a step the rules refuse.
    if _refused_again(checkout, run, unit, group.derived, picked, state.scanned, built_on):
        _start(checkout, built_on)
        return None
    checked = _check(checkout, run, built_on, targets, unit=unit)
    if checked["result"] != check.PASSED:
        if not any(f["kind"] != check.UNKNOWN for f in checked["failures"]):
            # Unknown isn't a failure: the unit is left out of this run, and nothing of the
            # group is built again.
            detail = CHECK_UNKNOWN.format(failures=len(checked["failures"]))
            return entry | {
                "outcome": CHECK_FAILED,
                "check": checked,
                "stopped": {"detail": detail},
            }
        _start(checkout, built_on)
        return None
    # The check works the derived targets out on the new commit: judged again by those when
    # they differ, since they widen the footprint and the lines held files may change on.
    if not _same_derived(checked["derived_targets"], group.derived) and _refused_again(
        checkout, run, unit, checked["derived_targets"], picked, state.scanned, built_on
    ):
        _start(checkout, built_on)
        return None
    entry["check"] = checked
    _stamp(checkout, entry, steps[-1], below, checked, state.scanned, run.identity)
    inventory, _ = relocated(checkout, state.scanned, built_on, run.scan["inventory"])
    entry["verification"] = _verify(checkout, run, built_on, checked, unit, inventory)
    verified = entry["verification"]
    if verified["refused_hosts"]:
        return _hold(checkout, run, entry, unit, lease, "verification")
    if verified["result"] == "unknown":
        return entry | {"outcome": VERIFY_UNKNOWN, "stopped": {"detail": VERIFY_UNKNOWN_DETAIL}}
    if verified["refused_hosts"] is None:
        return _unread_failure(entry)
    if verified["result"] != "passed":
        _start(checkout, built_on)
        return None
    carried = entry | {"outcome": INTEGRATED, "joined": "carried", "review": review(entry)}
    state.built_on = _git("rev-parse", "HEAD", cwd=checkout).strip()
    return carried


def _same_derived(derived: list[dict[str, Any]], held: list[dict[str, Any]]) -> bool:
    """Whether the check's derived targets are those a group's trailers hold (canonical)."""
    try:
        return integration_branch.canonical_derived(derived) == held
    except ValueError:
        return False


def _refused_again(
    checkout: Path,
    run: Run,
    unit: dict[str, Any],
    derived: list[dict[str, Any]],
    picked: list[tuple[str, str]],
    scanned: str,
    built_on: str,
) -> bool:
    """Whether a carried agent step breaks a rule the copy-back judges what the agent leaves
    by, judged again on the commit it is now built on (decision 15, `agent.judge_commit`): its
    footprint, with its derived targets' files, and the protected paths; the files held to its
    targets' lines, which on the new commit may be more, such as a project that has become a
    test project; ordinary project files; an import of `testing`; the workflow rule; the files
    that steer git; and the modes. The applier's steps are held by the check."""
    if not picked:
        return False
    allowed = footprint.of_units([unit], run.scan, run.verification_policy)
    # As the copy-back judged it: with the lines where they are below the unit's change.
    inventory, _ = relocated(checkout, scanned, built_on, run.scan["inventory"])
    for parent, commit in picked:
        why = agent.judge_commit(
            checkout,
            parent,
            commit,
            _targets(unit),
            derived,
            inventory,
            allowed,
        )
        if why is not None:
            return True
    return False


def _file_of(by_id: dict[str, dict[str, Any]], dependency: str) -> str | None:
    return (by_id.get(dependency) or {}).get("location", {}).get("file")


def _picked(checkout: Path, commit: str, identity: tuple[str, str]) -> bool:
    """Pick a commit onto the checkout's HEAD, committed as `identity`; False when it doesn't
    apply cleanly or comes out empty, with the pick abandoned. The pick keeps the commit's
    author until it is stamped (`integration_branch.stamp`)."""
    name, email = identity
    try:
        _git(
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            "cherry-pick",
            "--no-rerere-autoupdate",
            commit,
            cwd=checkout,
            env={
                "GIT_AUTHOR_NAME": name,
                "GIT_AUTHOR_EMAIL": email,
                "GIT_COMMITTER_NAME": name,
                "GIT_COMMITTER_EMAIL": email,
            },
        )
    except SubjectError:
        _ok(checkout, "cherry-pick", "--abort")
        return False
    return True


def _verified(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    unit_footprint: footprint.Footprint,
    lease: str | None,
    state: _State,
) -> dict[str, Any]:
    """Hold a change whose verification the sandbox's proxy refused a host for, whatever its
    result; otherwise join one whose verification passed, repair one whose verification failed,
    and leave out one whose verification is unknown."""
    verified = entry["verification"]
    if verified["refused_hosts"]:
        return _hold(checkout, run, entry, unit, lease, "verification")
    if verified["result"] == "passed":
        return _join(checkout, entry, state)
    if verified["result"] == "unknown":
        return entry | {"outcome": VERIFY_UNKNOWN, "stopped": {"detail": VERIFY_UNKNOWN_DETAIL}}
    if verified["refused_hosts"] is None:
        return _unread_failure(entry)
    entry["outcome"] = VERIFY_FAILED
    failed = [c["name"] for c in verified["commands"] if c["state"] == "failed"]
    entry["stopped"] = {"detail": f"the change failed its verification: {', '.join(failed)}"}
    if any(s.get("role") == "repair" for s in entry["steps"]):
        return _mark(checkout, run, entry, unit, lease)
    return _repair(checkout, run, entry, unit, inventory, unit_footprint, lease, state)


def _unread_failure(entry: dict[str, Any]) -> dict[str, Any]:
    """A change whose verification failed while the proxy's log couldn't be read: the failure
    may come from a host the proxy refused, which holds a unit (decision 11), so it is left out
    of this run as failed, without a repair or a marker, as an unknown refusal is."""
    return entry | {"outcome": VERIFY_FAILED, "stopped": {"detail": VERIFY_FAILED_UNREAD}}


def _check_failed(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    unit_footprint: footprint.Footprint,
    lease: str | None,
    state: _State | None = None,
) -> dict[str, Any]:
    """A change whose check failed: repaired once when every definite failure is one a repair
    can address, else left out, with a marker when something definitely failed."""
    checked = entry["check"]
    failures = checked["failures"]
    definite = [f for f in failures if f["kind"] != check.UNKNOWN]
    entry["outcome"] = CHECK_FAILED
    if not definite:
        detail = CHECK_UNKNOWN.format(failures=len(failures))
        return entry | {"stopped": {"detail": detail}}
    kinds = sorted({f["kind"] for f in definite})
    entry["stopped"] = {"detail": f"the change failed its check: {', '.join(kinds)}"}
    repaired = any(s.get("role") == "repair" for s in entry["steps"])
    if repaired or any(f["kind"] not in REPAIRABLE for f in definite) or state is None:
        return _mark(checkout, run, entry, unit, lease)
    return _repair(checkout, run, entry, unit, inventory, unit_footprint, lease, state)


def _repair(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
    unit_footprint: footprint.Footprint,
    lease: str | None,
    state: _State,
) -> dict[str, Any]:
    """The unit's one repair, by the agent, of a change whose check or verification
    definitely failed: checked and verified in turn, it joins the branch when both pass."""
    name = entry["name"]
    trigger = "verification" if entry["outcome"] == VERIFY_FAILED else "check"
    before = {"check": entry["check"]}
    if trigger == "verification":
        before["verification"] = entry["verification"]
    repair: dict[str, Any] = {"trigger": trigger, "before": before}
    deferred = run.withheld(name, REPAIR_NOT_GIVEN, REPAIR_UNITS_SPENT)
    if deferred is not None:
        repair |= {"state": "deferred", "detail": deferred}
        return entry | {"outcome": DEFERRED, "stopped": {"detail": deferred}, "repair": repair}
    built_on = entry["built_on"]
    failure = {
        "failed_checks": _failed_checks(entry, trigger),
        "output": _failed_output(entry, trigger),
        "diff": _diff(checkout, built_on),
    }
    budget = run.budget()
    made = agent.repair_unit(
        checkout,
        unit,
        inventory,
        built_on,
        failure,
        token=run.claude_token,
        footprint=unit_footprint,
        derived=entry["check"]["derived_targets"],
        raises=[
            *entry["check"]["directive_raises"],
            *agent.directive_targets(checkout, built_on, unit["targets"], inventory),
        ],
        policy=run.verification_policy,
        known_tokens=run.tokens(),
        runner=run.counted_runner,
        budget_usd=budget if budget is not None else STEP_USD,
    )
    if isinstance(made, agent.Refused):
        run.spend(made.step)
        why = made.stopped.stopped["detail"]
        if made.step is None:  # the agent didn't run: nothing to remember
            return entry | {"repair": repair | {"state": "not_run", "detail": why}}
        entry["steps"] = [*entry["steps"], made.step]
        if made.step["refused_hosts"] is None:
            repair |= {"state": "not_remembered", "detail": REFUSALS_UNKNOWN_DETAIL}
            return _refusals_unknown(entry | {"repair": repair})
        if made.step["refused_hosts"]:
            repair |= {"state": "failed", "detail": f"the repair was held: {why}"}
            return _hold(checkout, run, entry | {"repair": repair}, unit, lease, "repair")
        if "failed" not in made.step:  # may be transient: not remembered
            return entry | {"repair": repair | {"state": "not_remembered", "detail": why}}
        entry["repair"] = repair | {"state": "failed", "detail": f"the repair failed: {why}"}
        return _mark(checkout, run, entry, unit, lease)

    step = made.step
    run.spend(step)
    entry["steps"] = [*entry["steps"], step]
    if step["refused_hosts"] is None:
        repair |= {"state": "not_remembered", "detail": REFUSALS_UNKNOWN_DETAIL}
        _start(checkout, built_on)
        return _refusals_unknown(entry | {"repair": repair})
    if step["refused_hosts"]:
        repair |= {"state": "failed", "detail": "the sandbox's proxy refused a host"}
        return _hold(checkout, run, entry | {"repair": repair}, unit, lease, "repair")
    below = _git("rev-parse", "HEAD^", cwd=checkout).strip()
    targets = _targets(unit)
    checked = _check(checkout, run, built_on, targets, unit=unit)
    _stamp(checkout, entry, step, below, checked, state.scanned, run.identity)
    entry["check"] = checked
    entry.pop("verification", None)
    if checked["result"] != check.PASSED:
        definite = [f for f in checked["failures"] if f["kind"] != check.UNKNOWN]
        if not definite:
            detail = CHECK_UNKNOWN.format(failures=len(checked["failures"]))
            repair |= {"state": "not_remembered", "detail": f"the repaired change: {detail}"}
            return entry | {
                "outcome": CHECK_FAILED,
                "repair": repair,
                "stopped": {"detail": detail},
            }
        repair |= {"state": "failed", "detail": "the repaired change failed its check"}
        entry["repair"] = repair
        return _check_failed(checkout, run, entry, unit, inventory, unit_footprint, lease)
    entry["verification"] = _verify(checkout, run, built_on, checked, unit, inventory)
    result = entry["verification"]["result"]
    if entry["verification"]["refused_hosts"]:
        repair |= {"state": "failed", "detail": "the sandbox's proxy refused a host"}
        return _hold(checkout, run, entry | {"repair": repair}, unit, lease, "verification")
    if result == "passed":
        return _join(checkout, entry | {"repair": repair | {"state": "passed"}}, state)
    if result == "unknown":
        repair |= {"state": "not_remembered", "detail": VERIFY_UNKNOWN_DETAIL}
        return entry | {
            "outcome": VERIFY_UNKNOWN,
            "repair": repair,
            "stopped": {"detail": VERIFY_UNKNOWN_DETAIL},
        }
    if entry["verification"]["refused_hosts"] is None:
        repair |= {"state": "not_remembered", "detail": VERIFY_FAILED_UNREAD}
        return _unread_failure(entry | {"repair": repair})
    repair |= {"state": "failed", "detail": "the repaired change failed its verification"}
    entry["repair"] = repair
    return _verified(checkout, run, entry, unit, inventory, unit_footprint, lease, state)


def _join(checkout: Path, entry: dict[str, Any], state: _State) -> dict[str, Any]:
    """The change joins the integration: the next unit builds on it."""
    entry = {k: v for k, v in entry.items() if k != "stopped"}
    joined = entry | {"outcome": INTEGRATED, "joined": "built", "review": review(entry)}
    state.built_on = _git("rev-parse", "HEAD", cwd=checkout).strip()
    return joined


def review(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Each reason the unit's change needs review (decision 10): a breaking unit, an agent's
    step, a Go directive raise, a pseudo-version target, a target Go's version selection raised
    past its planned version, each path the diff policy flags, and
    the modules it adds transitively, listed for review rather than held (the maintainer's
    decision 5), in the integration branch's canonical order."""
    reasons: list[dict[str, Any]] = []
    if entry["breaking"]:
        reasons.append({"kind": "breaking"})
    if any(s["kind"] == "agent" for s in entry["steps"]):
        reasons.append({"kind": "agent"})
    checked = entry.get("check") or {}
    if checked.get("directive_raises"):
        reasons.append({"kind": "directive_raise"})
    reasons += [
        {"kind": "pseudo_version", "dependency": t["dependency"]}
        for t in entry["targets"]
        if t.get("pseudo_version")
    ]
    reasons += [
        {"kind": "raised_target", "dependency": r["dependency"], "version": r["version"]}
        for r in checked.get("raised_targets", [])
    ]
    reasons += [{"kind": "path", "path": p} for p in checked.get("review_paths", [])]
    modules = prepare_record_v2.added_modules(checked)
    if modules:
        reasons.append({"kind": "transitive_modules", "modules": modules})
    return integration_branch.canonical_review(reasons)


def _stamp(
    checkout: Path,
    entry: dict[str, Any],
    step: dict[str, Any],
    below: str,
    checked: dict[str, Any],
    scanned: str,
    identity: tuple[str, str],
) -> None:
    """Stamp the step's commit with the integration branch's trailers, from its check."""
    integration_branch.stamp(
        checkout,
        entry["name"],
        step,
        below,
        scanned,
        _targets(entry),
        entry["reasons"],
        checked["derived_targets"],
        review(entry | {"check": checked}),
        identity=identity,
    )


def _check(
    checkout: Path,
    run: Run,
    built_on: str,
    targets: list[dict[str, Any]],
    *,
    integration: bool = False,
    unit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The check of the checkout's HEAD against the commit it was built on; `integration` for
    the integration's repair, which has no targets. A unit's check may accept a Go module
    target that Go's version selection raised past its planned version, with the fixed versions
    of the unit's advisories (check.raised_targets)."""
    extra: dict[str, Any] = {"integration": True} if integration else {}
    if unit is not None:
        extra["go_selection"] = go_selection(run, unit)
    try:
        return check.check(
            checkout,
            built_on,
            targets,
            run.policy,
            base_inventory=run.base_inventory(checkout, built_on),
            **extra,
        )
    except SubjectError as error:
        return _unknown_check(f"git couldn't read the change to check it: {error}")


def _verify(
    checkout: Path,
    run: Run,
    built_on: str,
    checked: dict[str, Any],
    unit: dict[str, Any],
    inventory: list[dict[str, Any]],
) -> dict[str, Any]:
    """The system's own verification of the checkout's HEAD. The Go releases it may set are
    those of the commit the change was built on, the raises the check accepted and the
    unit's targets on go.mod's `go` and `toolchain` lines."""
    raises = [
        *checked["directive_raises"],
        *agent.directive_targets(checkout, built_on, unit["targets"], inventory),
    ]
    verified = run.verifier(
        checkout,
        built_on=built_on,
        scanned=run.scan["subject"]["commit"],
        policy=run.verification_policy,
        raises=raises,
        withheld=run.tokens(),
    )
    for tool in verified.tools:
        run.tool(tool["name"], tool["version"], tool["image"])
    return verified.record


def go_selection(run: Run, unit: dict[str, Any]) -> check.GoSelection:
    """What the check needs to accept a raised Go module target of the unit: the fixes its
    advisories name, by dependency, and the run's go.mod reader."""
    fixes: dict[str, list[check.Fix]] = {}
    for advisory in unit.get("evidence", {}).get("advisories", []):
        fix = check.Fix(advisory.get("fixed_version"), advisory.get("last_affected"))
        fixes.setdefault(advisory["dependency"], []).append(fix)
    return check.GoSelection({k: tuple(v) for k, v in fixes.items()}, run.go_mod)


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
        "derived_targets": [],
    }


def _toolchains(checkout: Path, run: Run, built_on: str) -> list[derive.Declaration] | None:
    """The Go toolchain's declarations in the commit a change is built on: the scan's on the
    scanned commit, else those of the commit's inventory, with what earlier units moved."""
    if built_on == run.scan["subject"]["commit"]:
        return derive.record_declarations(run.scan)
    inventory = run.base_inventory(checkout, built_on)
    return check.toolchain_declarations(inventory) if inventory is not None else None


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def relocated(
    checkout: Path, scanned: str, built_on: str, inventory: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, tuple[str, int]]]:
    """The scan's inventory with each declaration's line where it is in `built_on`, as the
    earlier units' changes moved it, and the declarations on a line they rewrote, by id, with
    their file and scanned line: those have no line in the copy."""
    if built_on == scanned:
        return inventory, {}
    changed = set(check.changed_paths(checkout, scanned, built_on))
    maps: dict[str, list[tuple[int, int, int, int]]] = {}
    moved: dict[str, tuple[str, int]] = {}
    copied = []
    for entry in inventory:
        location = entry.get("location") or {}
        file, line = location.get("file"), location.get("line")
        if file not in changed or not isinstance(line, int) or isinstance(line, bool):
            copied.append(entry)
            continue
        if file not in maps:
            maps[file] = _hunks(checkout, scanned, built_on, file)
        now = _moved_line(maps[file], line)
        if now is None:
            moved[entry["id"]] = (file, line)
            copied.append(entry | {"location": {k: v for k, v in location.items() if k != "line"}})
        else:
            copied.append(entry | {"location": location | {"line": now}})
    return copied, moved


def _hunks(checkout: Path, old: str, new: str, file: str) -> list[tuple[int, int, int, int]]:
    out = _git(
        "diff",
        "-U0",
        "--no-renames",
        "--no-ext-diff",
        "--no-color",
        old,
        new,
        "--",
        f":(literal){file}",
        cwd=checkout,
    )
    hunks = []
    for line in out.splitlines():
        found = HUNK.match(line)
        if found:
            a, b, c, d = found.groups()
            hunks.append((int(a), int(b or 1), int(c), int(d or 1)))
    return hunks


def _moved_line(hunks: list[tuple[int, int, int, int]], line: int) -> int | None:
    """Where an old line is after the hunks, or None when a hunk rewrote it (or removed it)."""
    shift = 0
    for start, count, _new_start, new_count in hunks:
        if count == 0:
            if start < line:  # lines added after `start`
                shift += new_count
            continue
        if start + count - 1 < line:
            shift += new_count - count
        elif start <= line:
            return None
    return line + shift


def _diff(checkout: Path, built_on: str) -> str:
    """The change's diff against the commit it was built on, bounded, for the repair prompt."""
    try:
        return repairing.diff(checkout, built_on, "HEAD")
    except SubjectError:
        return ""


def _failed_checks(entry: dict[str, Any], trigger: str) -> list[dict[str, str]]:
    """What failed, by name, for the repair prompt."""
    if trigger == "check":
        kinds = sorted({f["kind"] for f in entry["check"]["failures"]})
        return [{"name": f"check: {kind}", "conclusion": "failure"} for kind in kinds]
    return [
        {"name": c["name"], "conclusion": "failure"}
        for c in entry["verification"]["commands"]
        if c["state"] == "failed"
    ]


def _failed_output(entry: dict[str, Any], trigger: str) -> list[dict[str, Any]]:
    """The failures' details for the repair prompt: the check's own words, or each failed
    command with its exit code and excerpt, cleaned and bounded by verification."""
    if trigger == "check":
        return [
            {k: f[k] for k in ("kind", "dependency", "detail") if k in f}
            for f in entry["check"]["failures"]
        ]
    return [
        {
            "name": c["name"],
            "command": c["command"],
            "directory": c["directory"],
            "exit_code": c["exit_code"],
            "excerpt": c.get("excerpt", ""),
        }
        for c in entry["verification"]["commands"]
        if c["state"] == "failed"
    ]


def _refusals_unknown(entry: dict[str, Any]) -> dict[str, Any]:
    return entry | {"outcome": REFUSALS_UNKNOWN, "stopped": {"detail": REFUSALS_UNKNOWN_DETAIL}}


def _hold(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    lease: str | None,
    where: str,
) -> dict[str, Any]:
    """Hold the unit for the maintainer: a host the sandbox's proxy refused (supply chain).
    Its marker keeps it held for the same scanned commit, targets and reasons."""
    hosts = sorted(
        {h for s in entry["steps"] if s.get("this_run") for h in s.get("refused_hosts") or []}
        | {h for v in _verifications(entry) for h in v.get("refused_hosts") or []}
    )
    detail = REFUSED_HOSTS.format(hosts=", ".join(hosts[:5]) or "a host", where=where)
    entry = entry | {"outcome": HELD, "stopped": {"detail": detail}}
    return _mark(checkout, run, entry, unit, lease, category="supply_chain")


def _verifications(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """The unit's verifications this run: before its repair, and its last."""
    before = (entry.get("repair") or {}).get("before", {}).get("verification")
    return [v for v in (before, entry.get("verification")) if v is not None]


def _mark(
    checkout: Path,
    run: Run,
    entry: dict[str, Any],
    unit: dict[str, Any],
    lease: str | None,
    *,
    category: str | None = None,
    checks: list[str] | None = None,
) -> dict[str, Any]:
    """Remember the unit's outcome with a marker on `sdlc/<unit>`, on the scanned commit, in
    place of `lease`, what the run found there. A failed agent attempt's outcome is the one its
    step says, as the marker of a unit's branch said."""
    last = entry["steps"][-1] if entry["steps"] else {}
    if entry["outcome"] == APPLY_FAILED and "failed" in last and last.get("role") != "repair":
        entry["outcome"] = FAILED_ATTEMPTS[last["failed"]][0]
    repaired = any(s.get("role") == "repair" for s in entry["steps"])
    record: dict[str, Any] = {"outcome": entry["outcome"], "repair": repaired}
    if category is not None:
        record["category"] = category
    if checks is not None:
        record["checks"] = checks
    if not run.may_push():
        return entry | {"marker": record | {"state": "not_pushed", "detail": MARKER_NOT_PUSHED}}
    scanned = run.scan["subject"]["commit"]
    try:
        made = marker.commit(
            checkout,
            entry["name"],
            scanned,
            _targets(unit),
            unit["reasons"],
            repaired,
            entry["outcome"],
            checks=checks,
            category=category,
            identity=run.identity,
        )
        run.push(checkout, branch_name(entry["name"]), made, lease)
    except marker.MarkerError as error:
        detail = _detail(f"the marker wasn't pushed: {error}", run)
        return entry | {"marker": record | {"state": "failed", "detail": detail}}
    except deliver.PushRefused as error:
        run.unexpected.append(entry["name"])  # the guard refused the system's own push
        detail = _detail(f"the marker wasn't pushed: {error}", run)
        return entry | {"marker": record | {"state": "failed", "detail": detail}}
    except deliver.DeliveryError as error:
        detail = _detail(f"the marker wasn't pushed: {error}", run)
        return entry | {"marker": record | {"state": "failed", "detail": detail}}
    return entry | {"marker": record | {"state": "pushed"}}


def spending(run: Run) -> dict[str, Any]:
    """The record's spending: the run's limits and what its agent steps cost."""
    spent: dict[str, Any] = {
        "cap_usd": run.cap_usd,
        "step_usd": run.step_usd,
        "minimum_usd": MINIMUM_USD,
        "spent_usd": None if run.spent is None else round(run.spent, 6),
    }
    if run.spent is None:
        spent["reason"] = "the cost of an agent step couldn't be read"
    return spent


def escalations(units: list[dict[str, Any]], guard: dict[str, Any]) -> list[dict[str, Any]]:
    """What needs the maintainer, from facts this run's code observed: each guard setting that
    isn't met stops every push; each unit held for a refused host; and each integrated unit
    with a reason for review, which the release PR lists."""
    found: list[dict[str, Any]] = []
    for problem in guard["problems"]:
        setting = problem["setting"]
        same = [f for f in found if f["concerns"] == {"setting": setting}]
        if same:
            same[0]["evidence"].append(problem["detail"])
            continue
        found.append(
            {
                "category": "permissions",
                "concerns": {"setting": setting},
                "reason": "A setting of the fork's guard isn't met, or couldn't be read, so "
                "nothing is pushed once that is found.",
                "evidence": [problem["detail"]],
                "holds": "pushes",
            }
        )
    for unit in units:
        if unit["outcome"] == HELD:
            found.append(
                {
                    "category": "supply_chain",
                    "concerns": {"unit": unit["name"]},
                    "reason": "The sandbox's proxy refused a host the unit's work asked for.",
                    "evidence": [unit["stopped"]["detail"]],
                    "holds": "unit",
                }
            )
        if unit.get("review"):
            found.append(
                {
                    "category": "review",
                    "concerns": {"unit": unit["name"]},
                    "reason": "The unit's change needs review before it is released.",
                    "evidence": [_evidence(r) for r in unit["review"]],
                    "holds": "nothing",
                }
            )
    return found


def _evidence(reason: dict[str, Any]) -> str:
    """A review reason as the escalation's evidence. A pseudo-version target is said to pin a
    commit, which holds for every one; whether no tagged release reaches a fix is the release
    PR's to say (decision 2). The modules a change adds transitively are listed under "review:
    supply chain", with their count (the maintainer's decision 5)."""
    if reason["kind"] == "transitive_modules":
        modules = reason["modules"]
        shown = ", ".join(modules[:MODULES_SHOWN])
        more = len(modules) - MODULES_SHOWN
        return f"review: supply chain: adds {counted(len(modules), 'module')} transitively: " + (
            f"{shown} and {more} more" if more > 0 else shown
        )
    if reason["kind"] == "pseudo_version":
        return f"pseudo_version: {reason['dependency']} pins a commit"
    if reason["kind"] == "raised_target":
        return (
            f"raised_target: {reason['dependency']} raised past its target to "
            f"{reason['version']} by Go's version selection"
        )
    detail = reason.get("path") or reason.get("dependency")
    return f"{reason['kind']}: {detail}" if detail else reason["kind"]


def tools(run: Run) -> list[dict[str, str]]:
    return sorted(run.tools.values(), key=lambda t: (t["image"], t["name"]))


def record(
    run: Run,
    units: list[dict[str, Any]],
    integration: dict[str, Any],
    *,
    scan_path: str,
    prepared_at: str,
    date_source: str = "scan",
) -> dict[str, Any]:
    """The prepare record of a run that built `integration` from `units`. `date_source` says
    whether selection was made for the scan's date or for `--date`."""
    scan = run.scan
    return {
        "schema_version": RECORD_VERSION,
        "scan": {"path": scan_path, "commit": scan["subject"]["commit"]},
        "subject": {"repository": run.fork.subject},
        "fork": _fork_record(run),
        "prepared_at": prepared_at,
        "date": {"value": scan["selection"]["date"], "source": date_source},
        "tools": tools(run),
        "verification_policy": policy_source(run.verification_policy),
        "units": units,
        "integration": integration,
        "release_pr": run.release_pr
        or {"action": "none", "reason": "This run didn't get as far as the release PR."},
        "escalations": escalations(units, integration["guard"]),
        "spending": spending(run),
        "closing": {
            "state": "not_done",
            "reason": "This run doesn't close the PRs of the units' branches yet.",
        },
        "closed_prs": [],
        "prs_not_closed": [],
    }


def _fork_record(run: Run) -> dict[str, Any]:
    """The fork as the record lists it, with the commit identity once the guard read it."""
    fork: dict[str, Any] = {"account": run.fork.account, "repository": run.fork.repository}
    if run._identity is not None:
        fork["commit_identity"] = {"name": run._identity[0], "email": run._identity[1]}
    return fork


def policy_source(policy: verify_policy.VerifyPolicy) -> dict[str, str]:
    """Where the verification policy came from. A trial file given by an absolute path is
    named by its file name alone, so the record names no local directory."""
    source = dict(policy.source)
    if source.get("source") == "trial" and Path(source["path"]).is_absolute():
        source["path"] = Path(source["path"]).name
    return source
