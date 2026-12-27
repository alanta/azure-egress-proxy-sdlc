"""What a prepare run works with (`Run`), and the state of one integration as it is built
(`_State`)."""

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
    fork_ci,
    fork_guard,
    integration_branch,
    release_notes,
    verify,
    verify_policy,
)
from sdlc.agent_log import AgentLog
from sdlc.branch import _ok, canonical_reasons
from sdlc.dependabot import get as http_get
from sdlc.notes_agent import Explained
from sdlc.prepare.reasons import (
    CAP_SPENT,
    CAP_USD,
    CENTS,
    COST_UNKNOWN,
    DEFAULT_BRANCH,
    IDENTITY_SETTING,
    MAX_AGENT_UNITS,
    MINIMUM_USD,
    RELEASE_INACTIVE,
    RELEASE_WORKFLOW,
    STEP_USD,
    UNIT_KEYS,
)
from sdlc.prepare_record import (
    DETAIL_LENGTH,
    TARGET_FIELDS,
    canonical_targets,
    target_identity,
)
from sdlc.progress import Progress
from sdlc.subject import _git, github_url


@dataclass
class Pass:
    """What one pass of a run reads from GitHub and does with the release PR (factory-visibility,
    design decision 3). A run makes one pass; a followed run makes several, each starting with a
    new `Pass`, so that each confirms the fork and its guard again. Each pass has its own record
    (`prepare.records`), whose spending is the pass's own."""

    # What the run had spent on the agent when the pass started, None once a step's cost
    # couldn't be read: what is left of the cap is the pass's cap.
    spent_before: float | None = 0.0

    # What the pass did with the release PR, once the integration was judged.
    release_pr: dict[str, Any] | None = None
    verified: deliver.Fork | deliver.DeliveryError | None = None
    # The machine account's name and noreply email, read with the guard; None until it is read.
    identity: tuple[str, str] | None = None
    guard: dict[str, Any] | None = None
    # The state of each workflow the fork lists, by path, as the guard last read it whole.
    workflows: dict[str, Any] | None = None


@dataclass(frozen=True)
class Withheld:
    """Why a run doesn't give the agent a unit or the integration's repair, and whether its
    budget is the cause: too little left of it, or a cost that couldn't be read."""

    why: str
    by_budget: bool = False

    def recorded(self) -> dict[str, Any]:
        """What the deferred unit's or repair's record gets besides why."""
        return {"waits_for_budget": True} if self.by_budget else {}


@dataclass(frozen=True)
class NotesRead:
    """What a run read about a breaking unit: the release notes of its targets, by dependency,
    and what the agent made of them, None when there were none to give it."""

    collected: dict[str, release_notes.Collected]
    explained: Explained | None = None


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
    # How a target's release notes are collected; tests give a fake.
    collect_notes: Callable[..., release_notes.Collected] = release_notes.collect
    # Where git fetches the subject from, for the head of a PR the maintainer closed.
    subject_url: str | None = None
    # How many units this run gave the agent, and what its agent steps cost: None once a
    # step's cost couldn't be read.
    given: int = 0
    spent: float | None = 0.0
    # The tools of the images this run used, by name and image.
    tools: dict[tuple[str, str], dict[str, str]] = field(default_factory=dict)
    # The tips this run dispatched the dry run on, in any pass: GitHub may not list the
    # dispatched run yet when the next pass reads it.
    dispatched: set[str] = field(default_factory=set)
    # The release notes read for the release PR's comment, by breaking unit, in any pass: no
    # later pass pays for them again (`prepare.notes_comment`).
    notes: dict[str, NotesRead] = field(default_factory=dict)
    # The units an error nothing here expected stopped, in any pass, which makes the run fail.
    unexpected: list[str] = field(default_factory=list)
    # What the current pass has read; a followed run starts each pass with a new one.
    this_pass: Pass = field(default_factory=Pass)
    # Where each step is reported as it starts; nowhere by default.
    progress: Progress = field(default_factory=Progress)
    # The run directory, where the agent's logs go; none without one.
    directory: Path | None = None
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
        return self.this_pass.identity or branch.IDENTITY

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
        settings: dict[str, str],
        log: AgentLog,
    ) -> agent.Ran:
        """The agent's runner, counting the unit as given to the agent once it is called: a
        unit refused before then, such as for its prompt or a missing token, isn't."""
        self.given += 1
        return self.agent_runner(workspace, command, token, settings, log)

    def start_agent(self, unit: str, role: str, what: str) -> AgentLog | None:
        """The log of the agent's run for a unit in a role (`apply`, `repair`,
        `integration-repair` or `notes`), in the run directory, reporting `what` the agent does
        with the log's path: None without a run directory, and the stream is read for its result and
        tool calls only."""
        if self.directory is None:
            self.progress(what, unit)
            return None
        log = AgentLog.in_run(self.directory, unit, role)
        self.progress(f"{what}; log {log.relative}", unit)
        return log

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

    def withheld(self, unit_name: str, not_given: str, spent: str) -> Withheld | None:
        """Why this run doesn't give the unit to the agent, or None when it does. The limits on
        agent units come first: a larger budget wouldn't give the agent what they put off."""
        if self.agent_units is not None and unit_name not in self.agent_units:
            return Withheld(not_given)
        if self.given >= self.max_agent_units:
            return Withheld(spent.format(count=self.max_agent_units))
        if self.spent is None:
            return Withheld(COST_UNKNOWN, by_budget=True)
        if self.budget() is None:
            left = max(0.0, self.cap_usd - self.spent)
            why = CAP_SPENT.format(left=f"${left:.2f}", minimum=f"${MINIMUM_USD:.2f}")
            return Withheld(why, by_budget=True)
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
        """The fork as GitHub confirms it, asked once per pass. Raises DeliveryError."""
        this = self.this_pass
        if this.verified is None:
            try:
                this.verified = deliver.verify(self.fork, self.machine_token, send=self.send)
            except deliver.DeliveryError as error:
                this.verified = error
        if isinstance(this.verified, deliver.DeliveryError):
            raise this.verified
        return this.verified

    def guard(self, checkout: Path | None = None, commit: str | None = None) -> dict[str, Any]:
        """The fork's guard as the record holds it, checked once per pass, before anything
        is pushed: the fork is the machine account's fork of the subject, its settings meet the
        guard (`fork_guard`), and, given a checkout, none of `commit`'s workflow files would
        run on the fork (`fork_guard.pushed`): a marker is that commit's tree, and `[skip ci]`
        doesn't stop every trigger. A setting that can't be read is never taken as met."""
        if self.this_pass.guard is None:
            workflows: dict[str, Any] = {}

            def first() -> list[fork_guard.Problem]:
                problems = fork_guard.check(
                    self.verified_fork(), self.machine_token, send=self.send, workflows=workflows
                )
                self.this_pass.workflows = dict(workflows) if not problems else None
                problems += self._read_identity()
                if problems or checkout is None or commit is None:
                    return problems
                return fork_guard.pushed(checkout, commit, workflows)

            problems = self._problems(first)
            self.this_pass.guard = {
                "state": fork_guard.state(problems),
                "problems": [p.record() for p in problems],
            }
        return self.this_pass.guard

    def _read_identity(self) -> list[fork_guard.Problem]:
        """Read the commit identity (`deliver.identity`): a problem of the guard when it can't
        be read, since nothing the run commits could then be pushed as the machine account's."""
        try:
            self.this_pass.identity = deliver.identity(
                self.fork, self.machine_token, send=self.send
            )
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
            self.this_pass.workflows = dict(workflows) if not problems else None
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
        self.progress(f"pushing {branch}")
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
        self.progress("dispatching the release dry run")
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
        state = (self.this_pass.workflows or {}).get(fork_ci.RELEASE)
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
        state so far, and that may be reused as it is (`integration_branch.reusable`). None when
        there is none."""
        found = self.found
        if found is None or found.base != self.scanned or self.kept >= len(found.groups):
            return None
        group = found.groups[self.kept]
        below = found.groups[self.kept - 1].top if self.kept else found.base
        if below != self.built_on or not _same(group, name, targets, reasons):
            return None
        if integration_branch.reusable(group, kept=True, identity=self.identity):
            return None
        return group

    def blamable(self, name: str, targets: list[dict], reasons: list[str]) -> bool:
        """Whether the found group the search blamed is the unit's, with the same targets and
        reasons: a marker remembers what was blamed, never a change that wasn't built."""
        groups = self.found.groups if self.found is not None else []
        return any(_same(g, name, targets, reasons) for g in groups)

    def carriable(self, name: str, targets: list[dict], reasons: list[str]):
        """The found group the unit carries onto the new scanned commit: the unit's, with the
        same targets and reasons, on a branch found for an earlier scanned commit, that may be
        reused (`integration_branch.reusable`)."""
        found = self.found
        if found is None or found.base == self.scanned:
            return None
        group = next((g for g in found.groups if _same(g, name, targets, reasons)), None)
        if group is None or integration_branch.reusable(group, kept=False, identity=self.identity):
            return None
        return group


def _same(group: integration_branch.Group, name: str, targets: list[dict], reasons: list[str]):
    return (
        group.unit == name
        and canonical_targets(group.targets) == canonical_targets(targets)
        and group.reasons == canonical_reasons(reasons)
    )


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
    return [target_identity(t) for t in unit["targets"]]


def _bounded(entry: dict[str, Any]) -> dict[str, Any]:
    """The entry with its details cut to the length the record allows."""
    for key in ("stopped", "marker", "repair"):
        part = entry.get(key)
        if part and len(part.get("detail", "")) > DETAIL_LENGTH:
            part["detail"] = part["detail"][: DETAIL_LENGTH - 6] + " [cut]"
    return entry


def tools(run: Run) -> list[dict[str, str]]:
    return sorted(run.tools.values(), key=lambda t: (t["image"], t["name"]))
