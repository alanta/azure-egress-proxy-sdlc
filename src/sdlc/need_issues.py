"""An issue on the machine account's fork for each need that blocks until the maintainer
acts, which mentions the maintainer (factory-visibility, design decision 8).

Editing the status issue notifies no one, so each blocking need (an escalation that holds a unit
or the pushes, the release PR's CI awaiting approval, or a stuck unit) has its own issue on the
fork, which mentions the maintainer (`MAINTAINER`, a fixed string), so GitHub notifies them. A
unit is stuck when it was left out by a failure and its marker stops later runs from trying it
again (applier-first, design decision 6). A review escalation holds nothing: the release PR
lists it under "Needs review" and the status issue lists it, and it gets no need issue. A need
is known by a key hashed from its category and what it concerns, in the hidden marker its
issue's body starts with. One is opened when no issue has the need's key, or when the last one
was closed by the machine account; nothing is written while one is open; and none is opened
again once someone else closed it, as the maintainer did. The factory closes its open need
issues whose need is gone or doesn't block, but not one whose need this run couldn't establish
(a unit left out without a result, a stuck unit that failed again without a marker or whose
closed PR couldn't be read, or the release PR's CI not read): unknown is not gone. When the
fork's issues, or who closed one, can't be read, no need issue is opened or closed (`not_done`).

A title and body are public. They say what is at stake, why, and what the maintainer can do, in
the fixed text below, with a few values of the run's records: names, versions and advisory ids, cut
and through `report.text`, a guard setting by its name only when the guard is known to use it, and
numbers and addresses. The reason is chosen by enumerated values. Nothing of an escalation's
reason or evidence reaches them, nor any text of the agent or a tool.
"""

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any
from urllib.parse import quote

from sdlc import fork_ci, issues
from sdlc.prepare_record import AGENT_ERROR, CHANGED_NOTHING, REFUSED, canonical_targets
from sdlc.report import count, package, table, text, version

# The start of a need issue's body: its category and key.
MARKER = "<!-- sdlc-need: {category} {key} -->"
_MARKER = re.compile(r"<!-- sdlc-need: ([a-z_]+) ([0-9a-f]{64}) -->")
# Who a need issue mentions, the only one it notifies.
MAINTAINER = "@alanta"
CATEGORIES = {
    "supply_chain": "Supply chain: the sandbox's proxy refused a host the work on {name} asked for",
    "permissions": "Permissions: a setting of the fork's guard isn't met: {name}",
    "review": "Review: {name} needs review before it is released",
    "spending": "Spending: the agent's work on {name} is held for spending",
    "approval": "Approval: the release PR's CI awaits the maintainer's approval: {name}",
    "stuck": "Stuck: the attempt at {name} failed, and isn't repeated until `main` or the unit's "
    "targets change",
}
# The categories whose need concerns a unit by its name alone.
UNIT_CATEGORIES = ("supply_chain",)
_TITLE_UNSAFE = re.compile(r"[^A-Za-z0-9._/ -]")

# The bounds of a need issue's table, and of a value from outside in it.
ROWS = 20
ADVISORIES = 3
VALUE_LENGTH = 100
# An advisory's id that may be part of a link.
_LINKED_ID = re.compile(rf"[A-Za-z0-9-]{{1,{VALUE_LENGTH}}}")

# The factory's own repository, a fixed string as the maintainer's mention is.
FACTORY = "https://github.com/alanta/azure-egress-proxy-sdlc"
RUNS = f"{FACTORY}/actions/workflows/factory.yml"

# What a need issue says after the maintainer's mention, by category, as the maintainer agreed to
# it (actionable-needs, design, "The issues"). `body` fills in the names, which are links and
# values made safe, and the parts below that more than one of them has.
BODIES = {
    "stuck": """\
the factory couldn't deliver this update, so `main` still has these versions:

{table}

**Why:** {reason} {details}

**Your options**

{fix_it}
{retry}
- **Ignore it:** close this issue. You won't be told again that these versions are stuck.
""",
    "supply_chain": """\
the factory holds this update for you, so `main` still has these versions:

{table}

**Why:** the agent or a build asked for an internet address that isn't allowed. {details}

**Your options**

- **Allow it:** add it to [the allowlist]({factory}/blob/main/src/sdlc/containers/proxy/allowlist) in a PR, merge that, then retry. Merging alone doesn't release the update.
{retry}
{fix_it}
- **Ignore it:** close this issue. Later blocked addresses for {unit} are silenced too.
""",  # noqa: E501 - one line per option, as Markdown wants it
    "permissions": """\
the factory delivers no updates, security fixes included, until a setting of [its fork]({fork}) is in order.

**{setting}:** {must_be}

**Why:** the setting is wrong, or the factory couldn't read it. {details}

**Your options**

- **Fix it:** sign in as {account} and change [the setting]({page}), or follow [the guide]({factory}/blob/main/docs/running-a-prepare.md#the-fork-guard). The next [run]({runs}) closes this issue.
- **Ignore it:** close this issue. The factory stays blocked, and you're never told about this setting again, not even if it breaks after a fix.
""",  # noqa: E501
    "approval": """\
[release PR {pr}]({pr_url}) is ready for you, but its CI doesn't run until you approve it. The PR lists its updates.

**Why:** the PR comes from the factory's fork, and GitHub can hold the CI of such a PR.

**Your options**

- **Approve it:** check [the changed files]({pr_url}/files), above all `.github/workflows`, then approve the workflows at the bottom of [the PR]({pr_url}).
- **Turn it down:** close the PR. The factory opens no new one until its updates change.
- **Ignore it:** close this issue. You won't be told again that this PR waits for approval.
""",  # noqa: E501
}
FIX_IT = (
    "- **Fix it yourself** in a PR. The first run after `main` has the new versions closes this "
    "issue."
)
RETRY = (
    "- **Retry:** delete [the branch that marks the {marks}]({branch}), then [start a run]({runs})."
)
# What follows the reason: links to this run's page, or why there are none.
DETAILS = "[{see}]({run}) or [download all files]({run}#artifacts)."
NO_PAGE = "The run wasn't on GitHub Actions, so its report is only on the machine it ran on."
EARLIER_RUN = (
    "An earlier run found this and its details aren't known here; look in [the factory's runs]"
    "({runs}) around the date of the latest commit on [the branch]({commits})."
)
# Why a unit is stuck, by the outcome its marker remembers.
REASONS = {
    "apply_failed": "the agent didn't make the update.",
    "check_failed": "the update didn't pass the factory's check of what it may change.",
    "verify_failed": "the project didn't build or pass its checks with the update.",
    "ci_failed": "the project's CI fails with the update and passes without it.",
}

ACTIONS = ("opened", "open", "closed_by_maintainer", "closed")
# A unit left out this run without a result: whether its needs are gone isn't known.
UNSETTLED = ("deferred", "verify_unknown", "refusals_unknown")
# A unit left out by a failure: stuck when its marker was pushed, and tried again when not.
FAILED = ("apply_failed", "check_failed", "verify_failed", "ci_failed")
# A guard setting is shown by its name when that is only words, as the guard's own names are;
# a workflow's setting names its file, a path, so it is shown as this.
WORD_NAME = re.compile(r"[A-Za-z][A-Za-z ]{0,60}")
WORKFLOW = "workflow "
A_WORKFLOW = "a workflow on the fork"
A_SETTING = "a setting the prepare record names"
_ELSEWHERE = ("The run's page says what is wrong.", "{fork}/settings")
# What each setting of the guard must be, and where it is set. A name that isn't here is never
# shown: a workflow's is shown as `A_WORKFLOW`, any other as `A_SETTING`.
SETTINGS = {
    "owner": (
        "The fork must belong to a user account, not an organization.",
        "{fork}/settings",
    ),
    "token scopes": (
        "The factory's token must have the scopes `repo` and `workflow`, and no others.",
        "https://github.com/settings/tokens",
    ),
    "SHA pinning": (
        "GitHub Actions must require that actions are pinned to a full-length commit SHA.",
        "{fork}/settings/actions",
    ),
    "workflow token": (
        "The workflow token's default permissions must be read-only.",
        "{fork}/settings/actions",
    ),
    "PR approval by Actions": (
        "GitHub Actions must not be allowed to create and approve pull requests.",
        "{fork}/settings/actions",
    ),
    A_WORKFLOW: (
        "Every workflow except `ci.yml` and `release.yml` must be disabled.",
        "{fork}/actions",
    ),
    "secrets": ("The fork must have no Actions secrets.", "{fork}/settings/secrets/actions"),
    "Dependabot secrets": (
        "The fork must have no Dependabot secrets.",
        "{fork}/settings/secrets/dependabot",
    ),
    "variables": ("The fork must have no variables.", "{fork}/settings/variables/actions"),
    "environments": ("The fork must have no environments.", "{fork}/settings/environments"),
    "Actions": _ELSEWHERE,
    "workflows": _ELSEWHERE,
    "pushed workflows": _ELSEWHERE,
    "commit identity": _ELSEWHERE,
    "fork": _ELSEWHERE,
    A_SETTING: _ELSEWHERE,
}


@dataclass(frozen=True)
class Need:
    """Something that needs the maintainer: an escalation's category and what it concerns, the
    release PR whose CI awaits approval (`{"pr": <number>}`), or a stuck unit (its name and its
    targets, so that a failure with other targets is another need)."""

    category: str
    concerns: dict[str, Any]

    @property
    def key(self) -> str:
        """Stable across runs, from enumerated fields only."""
        named = json.dumps([self.category, self.concerns], sort_keys=True)
        return hashlib.sha256(named.encode()).hexdigest()


@dataclass(frozen=True)
class Background:
    """What a need issue says that the prepare record doesn't hold: the scan record, this
    run's latest attempt at each unit, as the unit's entry by its name, and the address of this
    run's page, or None when there is none to link.

    An attempt counts only for a unit whose marker the prepare record says was found: with one,
    an earlier pass of this run made it, and without one, an earlier run did. Any other unit's
    own entry in the prepare record is this run's."""

    scan: dict[str, Any]
    attempts: dict[str, dict[str, Any]]
    run_url: str | None


def run_url(environ: Mapping[str, str]) -> str | None:
    """The address of this run's page on GitHub Actions, from the variables GitHub sets there;
    None outside GitHub Actions, or when they don't make the address of a run."""
    if environ.get("GITHUB_ACTIONS") != "true":
        return None
    repository, run = environ.get("GITHUB_REPOSITORY", ""), environ.get("GITHUB_RUN_ID", "")
    url = f"https://github.com/{repository}/actions/runs/{run}"
    return url if fork_ci.RUN_URL.fullmatch(url) else None


def _stuck(unit: dict[str, Any]) -> Need:
    """The need a unit of the record is when it is stuck."""
    return Need("stuck", {"unit": unit["name"], "targets": canonical_targets(unit["targets"])})


def needs_of(record: dict[str, Any]) -> list[Need]:
    """The record's needs, once each, in the order of its escalations, then the release PR's
    CI awaiting approval, then the stuck units. A held unit's marker stops later runs too, but
    its escalation is its need."""
    found = [Need(e["category"], e["concerns"]) for e in record["escalations"]]
    release = record["release_pr"]
    if "pr" in release and awaits_approval(release.get("ci")):
        found.append(Need("approval", {"pr": release["pr"]["number"]}))
    found += [
        _stuck(u)
        for u in record["units"]
        if u["outcome"] != "held" and u.get("marker", {}).get("state") in ("pushed", "found")
    ]
    once: dict[str, Need] = {}
    for need in found:
        once.setdefault(need.key, need)
    return list(once.values())


def awaits_approval(ci_record: dict[str, Any] | None) -> bool:
    """Whether CI is pending only because GitHub holds it for the maintainer's approval."""
    return bool(
        ci_record and ci_record["state"] == "pending" and ci_record.get("awaiting_approval")
    )


def need_text(need: Need, subject: str) -> str:
    """What the need is, in fixed text, with what it concerns neutralised."""
    concerns = need.concerns
    if "unit" in concerns:
        name = text(concerns["unit"])
    elif "setting" in concerns:
        name = setting(concerns["setting"])
    else:
        number = concerns["pr"]
        name = f"[#{number}](https://github.com/{subject}/pull/{number})"
    return CATEGORIES[need.category].format(name=name)


def setting(name: str) -> str:
    """A guard setting as it may be shown in public."""
    if WORD_NAME.fullmatch(name):
        return name
    return A_WORKFLOW if name.startswith(WORKFLOW) else A_SETTING


def title(need: Need, record: dict[str, Any], background: Background) -> str:
    """What is at stake for the subject, in characters that mention and reference nothing."""
    subject = record["subject"]["repository"].split("/")[1]
    concerns = need.concerns
    if "setting" in concerns:
        shown, _, _ = _guarded(concerns["setting"])
        return f"The factory can't deliver updates for {subject}: check {shown}"
    if "pr" in concerns:
        return f"Release PR {concerns['pr']} for {subject} waits for you to approve its CI"
    fixes = len({a["advisory"] for a in _advisories(concerns["unit"], background)})
    if fixes:
        what = f"{count(fixes, 'security fix', 'security fixes')} for {subject} "
        what += "is" if fixes == 1 else "are"
    else:
        what = f"An update for {subject} is"
    how = {"stuck": "stuck", "supply_chain": "held over a blocked internet address"}
    name = _TITLE_UNSAFE.sub("_", concerns["unit"])[:VALUE_LENGTH]
    return f"{what} {how[need.category]} ({name})"


def body(need: Need, record: dict[str, Any], background: Background) -> str:
    """A need issue's body: its marker, the maintainer's mention, and its category's text of
    `BODIES` with what the run knows filled in."""
    fork = f"https://github.com/{record['fork']['repository']}"
    concerns = need.concerns
    said = {"fork": fork, "factory": FACTORY, "runs": RUNS}
    if "setting" in concerns:
        shown, must_be, page = _guarded(concerns["setting"])
        said |= {
            "setting": shown,
            "must_be": must_be,
            "page": page.format(fork=fork),
            "account": text(record["fork"]["account"]),
            "details": _details("See which", background),
        }
    elif "pr" in concerns:
        url = f"https://github.com/{record['subject']['repository']}/pull/{concerns['pr']}"
        said |= {"pr": str(concerns["pr"]), "pr_url": url}
    else:
        stuck = need.category == "stuck"
        unit = next(u for u in record["units"] if u["name"] == concerns["unit"])
        # This run's attempt at the unit, or None when an earlier run made it (`Background`).
        found = unit["marker"]["state"] == "found"
        attempt = background.attempts.get(unit["name"]) if found else unit
        branch = f"sdlc/{unit['name']}"
        if attempt is None:
            details = EARLIER_RUN.format(runs=RUNS, commits=f"{fork}/commits/{quote(branch)}")
        else:
            details = _details("See what happened" if stuck else "See which one", background)
        said |= {
            "unit": text(unit["name"][:VALUE_LENGTH]),
            "table": _updates(unit, background),
            "reason": _reason(unit, attempt) if stuck else "",
            "details": details,
            "fix_it": FIX_IT,
            "retry": RETRY.format(
                marks="failure" if stuck else "hold",
                branch=f"{fork}/branches/all?query={quote(branch, safe='')}",
                runs=RUNS,
            ),
        }
    marker = MARKER.format(category=need.category, key=need.key)
    return f"{marker}\n{MAINTAINER}, {BODIES[need.category].format(**said)}"


def _details(see: str, background: Background) -> str:
    """Where what this run found is: its page, or the machine it ran on."""
    url = background.run_url
    return NO_PAGE if url is None else DETAILS.format(see=see, run=url)


def _guarded(name: str) -> tuple[str, str, str]:
    """A guard setting as a need issue shows it, what it must be, and the page it is set on."""
    if name not in SETTINGS:
        name = A_WORKFLOW if name.startswith(WORKFLOW) else A_SETTING
    return name, *SETTINGS[name]


def _reason(unit: dict[str, Any], attempt: dict[str, Any] | None) -> str:
    """Why a stuck unit failed: what its marker remembers, or, for this run's `attempt`, how the
    agent's step failed when that says more."""
    if attempt is not None:
        if attempt["stopped"]["detail"] == CHANGED_NOTHING:
            return f"{CHANGED_NOTHING}."
        last = attempt["steps"][-1] if attempt["steps"] else {}
        if last.get("failed") == AGENT_ERROR:
            return "the agent reached its limit of turns, money or time."
        # A refused repair may have changed nothing, which its step doesn't tell apart.
        if last.get("failed") == REFUSED and last["role"] != "repair":
            return "the factory couldn't accept what the agent left."
    return REASONS[unit["marker"]["outcome"]]


def _advisories(unit: str, background: Background) -> list[dict[str, Any]]:
    """The advisories the scan selected the unit for; none for a routine update."""
    selected = background.scan["selection"]["units"]
    return [a for u in selected if u["name"] == unit for a in u["evidence"].get("advisories", [])]


def _updates(unit: dict[str, Any], background: Background) -> str:
    """The table of a unit's packages with their versions and the advisories the update fixes,
    those with advisories first. A package with the same versions in several files is one row."""
    entries = {d["id"]: d for d in background.scan["inventory"]}
    advisories = _advisories(unit["name"], background)
    fixed: dict[tuple[str, str | None, str], set[str]] = {}
    for t in unit["targets"]:
        row = (package(t["dependency"], entries), t["current"], t["version"])
        ids = {a["advisory"] for a in advisories if a["dependency"] == t["dependency"]}
        fixed.setdefault(row, set()).update(ids)
    rows = []
    for (name, current, to), ids in sorted(
        fixed.items(), key=lambda r: (not r[1], r[0][0].casefold(), r[0][0], r[0][1] or "", r[0][2])
    ):
        links = ", ".join(_advisory(i) for i in sorted(ids)[:ADVISORIES])
        more = f" and {len(ids) - ADVISORIES} more" if len(ids) > ADVISORIES else ""
        shown = [version(None if v is None else v[:VALUE_LENGTH]) for v in (name, current, to)]
        rows.append([*shown, links + more])
    if len(rows) > ROWS:
        rows = [*rows[:ROWS], [f"and {len(rows) - ROWS} more", "", "", ""]]
    headings = ["Package", "On `main`", "Update to", "Security advisories"]
    if not advisories:
        headings, rows = headings[:-1], [row[:-1] for row in rows]
    return "\n".join(table(headings, rows))


def _advisory(advisory: str) -> str:
    """An advisory's id, linked when it is only letters, digits and hyphens."""
    shown = text(advisory[:VALUE_LENGTH])
    if not _LINKED_ID.fullmatch(advisory):
        return shown
    return f"[{shown}](https://osv.dev/vulnerability/{advisory})"


@dataclass(frozen=True)
class _Found:
    """A need issue on the fork: its number, whether it is open, and its marker's parts."""

    number: int
    open: bool
    category: str
    key: str


@dataclass(frozen=True)
class _Step:
    """What a run does about a need or a need issue: open an issue for `need`, leave one as it
    is, or close one; with the action the record names, unless `recorded` is false (an older
    duplicate of a key, closed with nothing recorded)."""

    key: str
    category: str
    action: str
    number: int | None
    need: Need | None = None
    recorded: bool = True


def keep(
    record: dict[str, Any],
    background: Background,
    token: str,
    send: issues.Send,
    hide: tuple[str, ...],
) -> dict[str, Any]:
    """The record's `needs`, after opening an issue on the fork for each new blocking need and
    closing the factory's own whose need is gone or no longer blocks, written with the run's
    `background`. Every read comes before the first write: when one fails, nothing is written
    (`not_done`). A write that fails stops the rest (`failed`), and the needs done so far are
    recorded."""
    fork, account = record["fork"]["repository"], record["fork"]["account"]
    try:
        found = _found(fork, account, token, send)
        ours = partial(issues.closed_by, fork, account=account, token=token, send=send)
        # An escalation blocks when it holds something; a review escalation holds nothing.
        escalations = record["escalations"]
        held = {
            Need(e["category"], e["concerns"]).key for e in escalations if e["holds"] != "nothing"
        }
        blocking = [
            n for n in needs_of(record) if n.category in ("approval", "stuck") or n.key in held
        ]
        steps = _plan(blocking, found, ours, _unsettled(record))
    except Exception as error:
        return issues.not_kept(error, hide) | {"needs": []}
    done: list[dict[str, Any]] = []
    try:
        for step in steps:
            number = step.number
            if step.action == "opened" and step.need is not None:
                text_of = body(step.need, record, background)
                titled = title(step.need, record, background)
                number = issues.open_issue(fork, titled, text_of, token, send)
            elif step.action == "closed" and number is not None:
                closing = {"state": "closed", "state_reason": "completed"}
                issues.edit(fork, number, closing, token, send)
            if step.recorded:
                entry = {"key": step.key, "category": step.category, "issue": number}
                done.append(entry | {"action": step.action})
    except Exception as error:
        return issues.not_kept(error, hide) | {"needs": done}
    return {"state": "done", "needs": done}


def _found(fork: str, account: str, token: str, send: issues.Send) -> list[_Found]:
    """The account's need issues on the fork, those whose body starts with a need's marker,
    oldest first."""
    found = []
    for issue in issues.listed(fork, account, token, send):
        marked = _MARKER.match(issue.body)
        if marked and marked.group(1) in CATEGORIES:
            found.append(_Found(issue.number, issue.open, marked.group(1), marked.group(2)))
    return sorted(found, key=lambda f: f.number)


def _may_be_stuck(unit: dict[str, Any]) -> bool:
    """Whether this run can't tell that a unit it doesn't list as stuck no longer is: left out
    without a result, failed without its marker being pushed, or left alone for a closed PR
    whose closer or targets couldn't be read. That PR is looked at before the marker, so the
    next run that can read it may find the marker again."""
    closed = unit.get("closed_pr")
    if closed is not None:
        return closed["closed_by"] == "unknown" or closed["targets"] is None
    return unit["outcome"] in (*UNSETTLED, *FAILED)


def _unsettled(record: dict[str, Any]) -> Callable[[_Found], bool]:
    """Whether this run couldn't establish if an issue's need is gone: one of a unit left out
    without a result, of a unit that may still be stuck, or of approval when the release PR's
    CI wasn't read."""
    units = record["units"]
    unsettled = [u["name"] for u in units if u["outcome"] in UNSETTLED]
    keys = {Need(c, {"unit": u}).key for u in unsettled for c in UNIT_CATEGORIES}
    keys |= {_stuck(u).key for u in units if _may_be_stuck(u)}
    release = record["release_pr"]
    ci_record = release.get("ci")
    unread = release["action"] == "failed" or (
        "pr" in release and (ci_record is None or ci_record["state"] == "unknown")
    )
    return lambda issue: issue.key in keys or (unread and issue.category == "approval")


def _plan(
    needs: list[Need],
    found: list[_Found],
    ours: Callable[[int], bool],
    unsettled: Callable[[_Found], bool],
) -> list[_Step]:
    """The steps, by the last issue of each key: for a need, none or one the account closed
    (`ours`) opens one, an open one is left as it is, and one closed by anyone else stays
    closed. An open issue whose need is gone is closed, unless that isn't known (`unsettled`),
    when it is left open. An older open issue of a key is a duplicate, closed unrecorded."""
    last = {f.key: f for f in found}  # oldest first, so the last of each key wins
    steps = [
        _Step(f.key, f.category, "closed", f.number, recorded=False)
        for f in found
        if f.open and f is not last[f.key]
    ]
    for need in needs:
        issue = last.get(need.key)
        if issue is None or (not issue.open and ours(issue.number)):
            steps.append(_Step(need.key, need.category, "opened", None, need))
        else:
            action = "open" if issue.open else "closed_by_maintainer"
            steps.append(_Step(need.key, need.category, action, issue.number, need))
    keys = {n.key for n in needs}
    for issue in last.values():
        if issue.open and issue.key not in keys:
            action = "open" if unsettled(issue) else "closed"
            steps.append(_Step(issue.key, issue.category, action, issue.number))
    return steps
