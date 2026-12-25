"""What an issue about a need says: the need, its title and body, and its line in the status
issue (actionable-needs, design, "The issues"). Which needs a record has, and when their issues
are opened and closed, is `need_issues`.

A title and body are public. They say what is at stake, why, and what the maintainer can do, in
the fixed text below, with a few values of the run's records: names, versions and advisory ids, cut
and through `report.text`, a guard setting by its name only when the guard is known to use it, and
numbers, amounts and addresses. The reason is chosen by enumerated values. Nothing of an
escalation's reason or evidence reaches them, nor any text of the agent or a tool.
"""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from sdlc import fork_ci
from sdlc.prepare_record import AGENT_ERROR, CHANGED_NOTHING, INTEGRATION, REFUSED
from sdlc.report import count, package, table, text, version

# The start of a need issue's body: its category and key.
MARKER = "<!-- sdlc-need: {category} {key} -->"
MARKED = re.compile(r"<!-- sdlc-need: ([a-z_]+) ([0-9a-f]{64}) -->")
# Who a need issue mentions, the only one it notifies.
MAINTAINER = "@alanta"
CATEGORIES = {
    "supply_chain": "Supply chain: the sandbox's proxy refused a host the work on {name} asked for",
    "permissions": "Permissions: a setting of the fork's guard isn't met: {name}",
    "review": "Review: {name} needs review before it is released",
    "spending": "Spending: waiting for the agent's budget: {name}",
    "approval": "Approval: the release PR's CI awaits the maintainer's approval: {name}",
    "stuck": "Stuck: the attempt at {name} failed, and isn't repeated until `main` or the unit's "
    "targets change",
}
_TITLE_UNSAFE = re.compile(r"[^A-Za-z0-9._/ -]")

# The bounds of a need issue's table, and of a value from outside in it; and of the waiting
# updates the status issue's one line names.
ROWS = 20
ADVISORIES = 3
PACKAGES = 3
VALUE_LENGTH = 100
WAITING = 5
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
- **Retry:** delete [the branch that marks the failure]({branch}), then [start a run]({runs}).
- **Ignore it:** close this issue. You won't be told again that these versions are stuck.
""",
    "supply_chain": """\
the factory holds this update for you, so `main` still has these versions:

{table}

**Why:** the agent or a build asked for an internet address that isn't allowed. {details}

**Your options**

- **Allow it:** add it to [the allowlist]({factory}/blob/main/src/sdlc/containers/proxy/allowlist) in a PR, merge that, then retry.
- **Retry:** delete [the branch that marks the hold]({branch}) if it exists, then [start a run]({runs}).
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
    "spending": """\
{waits} for the factory's agent:

{table}

**Why:** {reason} {details}

**Your options**

- **Wait:** the next run has a full budget and tries again. They wait again if other work uses it up first.
- **Don't wait:** [start a run]({runs}) now.
{raise_limit}- **Ignore it:** close this issue. You won't be told again about exactly these updates.
""",  # noqa: E501
}
FIX_IT = (
    "- **Fix it yourself** in a PR. The first run after `main` has the new versions closes this "
    "issue."
)
# Only when what the agent spent is known: a higher limit doesn't help a cost that can't be read.
RAISE_LIMIT = (
    "- **Raise the limit:** change `CAP_USD` in "
    f"[reasons.py]({FACTORY}/blob/main/src/sdlc/prepare/reasons.py) in a PR.\n"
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
# The integration's repair, as what waits for the agent's budget.
RELEASE_REPAIR = "repair of the next release"
# A workflow's setting names its file, a path, so it is shown as `A_WORKFLOW`.
WORKFLOW = "workflow "
A_WORKFLOW = "a workflow on the fork"
A_SETTING = "a setting the run's report names"
_ELSEWHERE = ("The run's report says what is wrong.", "{fork}/settings")
# What each setting of the guard must be, and where it is set. A name that isn't here is never
# shown (`setting`). The guard's `commit identity` isn't here: without it, no issue is written
# (`issues.confirm`).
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
    "fork": _ELSEWHERE,
    A_SETTING: _ELSEWHERE,
}


@dataclass(frozen=True)
class Need:
    """Something that needs the maintainer: an escalation's category and what it concerns, the
    release PR whose CI awaits approval (`{"pr": <number>}`), a stuck unit (its name and its
    targets, so that a failure with other targets is another need), or all that waits for the
    agent's budget (`{"waiting": [...]}`, by name, each as a stuck unit; the integration's
    repair as `INTEGRATION`, with the units on the integration for its targets)."""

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


def need_text(need: Need, subject: str) -> str:
    """What the need is, in fixed text, with what it concerns neutralised."""
    concerns = need.concerns
    if "unit" in concerns:
        name = text(concerns["unit"])
    elif "setting" in concerns:
        name = setting(concerns["setting"])
    elif "waiting" in concerns:
        names = [_waiting_name(w["unit"]) for w in concerns["waiting"]]
        name = _first(names, WAITING)
    else:
        number = concerns["pr"]
        name = f"[#{number}](https://github.com/{subject}/pull/{number})"
    return CATEGORIES[need.category].format(name=name)


def setting(name: str) -> str:
    """A guard setting as it may be shown in public: by its name only when the guard uses it."""
    if name in SETTINGS:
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
    if "waiting" in concerns:
        return _spending_title(concerns["waiting"], subject, background)
    fixes = _fixes([concerns["unit"]], background)
    if fixes:
        what = f"{count(fixes, 'security fix', 'security fixes')} for {subject} "
        what += "is" if fixes == 1 else "are"
    else:
        what = f"An update for {subject} is"
    how = {"stuck": "stuck", "supply_chain": "held over a blocked internet address"}
    name = _TITLE_UNSAFE.sub("_", concerns["unit"])[:VALUE_LENGTH]
    return f"{what} {how[need.category]} ({name})"


def _spending_title(waiting: list[dict[str, Any]], subject: str, background: Background) -> str:
    """What waits for the agent's budget: the updates, by their security fixes when they have
    any, or the next release when only its repair waits."""
    units = [w["unit"] for w in waiting if w["unit"] != INTEGRATION]
    if not units:
        return f"The next release of {subject} waits for the agent's budget"
    fixes = _fixes(units, background)
    what = count(fixes, "security fix", "security fixes") if fixes else count(len(units), "update")
    waits = "waits" if (fixes or len(units)) == 1 else "wait"
    return f"{what} for {subject} {waits} for the agent's budget"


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
    elif "waiting" in concerns:
        said |= _spending(concerns["waiting"], record)
        said |= {
            "table": _waiting_table(concerns["waiting"], record, background),
            "details": _details("See what happened", background),
        }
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
            "unit": _shown(unit["name"]),
            "table": _updates(unit, background),
            "reason": _reason(unit, attempt) if stuck else "",
            "details": details,
            "fix_it": FIX_IT,
            "branch": f"{fork}/branches/all?query={quote(branch, safe='')}",
        }
    marker = MARKER.format(category=need.category, key=need.key)
    return f"{marker}\n{MAINTAINER}, {BODIES[need.category].format(**said)}"


def _details(see: str, background: Background) -> str:
    """Where what this run found is: its page, or the machine it ran on."""
    url = background.run_url
    return NO_PAGE if url is None else DETAILS.format(see=see, run=url)


def _guarded(name: str) -> tuple[str, str, str]:
    """A guard setting as a need issue shows it, what it must be, and the page it is set on."""
    shown = setting(name)
    return shown, *SETTINGS[shown]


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


def _spending(waiting: list[dict[str, Any]], record: dict[str, Any]) -> dict[str, str]:
    """What waits for the agent's budget, why, and whether raising the limit helps. The amounts
    are the whole run's, which a followed run's `follow` has: its `spending` is the last pass's."""
    if len(waiting) > 1:
        waits = "these updates wait"
    elif waiting[0]["unit"] == INTEGRATION:
        waits = "the next release waits"
    else:
        waits = "this update waits"
    run = record.get("follow") or record["spending"]
    if run["spent_usd"] is None:
        reason = "what the agent spent couldn't be read, so it was stopped."
        return {"waits": waits, "reason": reason, "raise_limit": ""}
    spent, cap = f"${run['spent_usd']:.2f}", f"${run['cap_usd']:.2f}"
    reason = f"the agent spent {spent} of the {cap} it may spend in a run."
    return {"waits": waits, "reason": reason, "raise_limit": RAISE_LIMIT}


def _advisories(unit: str, background: Background) -> list[dict[str, Any]]:
    """The advisories the scan selected the unit for; none for a routine update."""
    selected = background.scan["selection"]["units"]
    return [a for u in selected if u["name"] == unit for a in u["evidence"].get("advisories", [])]


def _fixes(units: list[str], background: Background) -> int:
    """How many security fixes the units bring together: an advisory counts once."""
    return len({a["advisory"] for unit in units for a in _advisories(unit, background)})


def _packages(
    unit: dict[str, Any], background: Background
) -> list[tuple[tuple[str, str | None, str], set[str]]]:
    """A unit's packages, each as its name and versions with the advisories the update fixes,
    those with advisories first. A package with the same versions in several files is one."""
    entries = {d["id"]: d for d in background.scan["inventory"]}
    advisories = _advisories(unit["name"], background)
    fixed: dict[tuple[str, str | None, str], set[str]] = {}
    for t in unit["targets"]:
        row = (package(t["dependency"], entries), t["current"], t["version"])
        ids = {a["advisory"] for a in advisories if a["dependency"] == t["dependency"]}
        fixed.setdefault(row, set()).update(ids)
    return sorted(
        fixed.items(), key=lambda r: (not r[1], r[0][0].casefold(), r[0][0], r[0][1] or "", r[0][2])
    )


def _updates(unit: dict[str, Any], background: Background) -> str:
    """The table of a unit's packages with their versions and the advisories the update fixes."""
    rows = [
        [*map(_shown, moved), _first([_advisory(i) for i in sorted(ids)], ADVISORIES)]
        for moved, ids in _packages(unit, background)
    ]
    headings = ["Package", "On `main`", "Update to", "Security advisories"]
    return _table(headings, rows, _fixes([unit["name"]], background))


def _waiting_table(
    waiting: list[dict[str, Any]], record: dict[str, Any], background: Background
) -> str:
    """The table of the updates that wait for the agent's budget, with their packages, those
    with advisories first, and how many security fixes each brings."""
    units = {u["name"]: u for u in record["units"]}
    rows = []
    names = [w["unit"] for w in waiting]
    for name in names:
        moved = [] if name == INTEGRATION else _packages(units[name], background)
        packages = dict.fromkeys(moves[0] for moves, _ in moved)
        listed = _first([_shown(p) for p in packages], PACKAGES)
        rows.append([_waiting_name(name), listed, str(_fixes([name], background) or "")])
    return _table(["Update", "Packages", "Security fixes"], rows, _fixes(names, background))


def _waiting_name(name: str) -> str:
    """What waits for the agent's budget, as an issue names it."""
    return RELEASE_REPAIR if name == INTEGRATION else _shown(name)


def _table(headings: list[str], rows: list[list[str]], fixes: int) -> str:
    """A need issue's table, bounded in rows, saying how many it leaves out; its last column,
    the security fixes, goes when there are none."""
    if len(rows) > ROWS:
        rows = [*rows[:ROWS], [f"and {len(rows) - ROWS} more", *[""] * (len(headings) - 1)]]
    if not fixes:
        headings, rows = headings[:-1], [row[:-1] for row in rows]
    return "\n".join(table(headings, rows))


def _first(shown: list[str], most: int) -> str:
    """The first of what is shown, at most `most`, and how many more there are."""
    more = f" and {len(shown) - most} more" if len(shown) > most else ""
    return ", ".join(shown[:most]) + more


def _shown(value: str | None) -> str:
    """A value from outside as an issue shows it: cut before it is escaped, so that no escape is
    cut in half; unknown for a version the scan doesn't know."""
    return version(None if value is None else value[:VALUE_LENGTH])


def _advisory(advisory: str) -> str:
    """An advisory's id, linked when it is only letters, digits and hyphens."""
    shown = _shown(advisory)
    if not _LINKED_ID.fullmatch(advisory):
        return shown
    return f"[{shown}](https://osv.dev/vulnerability/{advisory})"
