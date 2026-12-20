"""The fork's guard: the settings that keep what is pushed to the fork from reaching anything but
the fork (integrated-release, design decision 8; the maintainer's decision 1).

GitHub can't enable Actions for one branch, so the guard is a set of fork settings, applied by
hand ([running-a-prepare.md](../../docs/running-a-prepare.md#the-fork-guard)) and checked by
every run before it pushes anything, and again before it pushes the integration:

- the fork belongs to a user, not an organization, whose secrets and variables a repository's
  own settings don't show;
- no workflow but `ci.yml` and `release.yml` is active;
- where Actions is enabled, actions must be pinned to a full commit SHA;
- the default workflow token is read-only, and Actions can't create or approve PRs;
- the fork has no Actions or Dependabot secrets, no variables and no environments;
- the machine token's scopes are `repo` or `public_repo`, and at most `workflow` besides.

With Actions off nothing runs, so SHA pinning isn't asked for; every other setting still is,
so that turning Actions on again doesn't open what it guards. Before the integration is pushed
the run also checks the workflow files of the commit it pushes (`pushed`): a workflow GitHub
hasn't seen yet would start active.

Issues may be enabled on the fork: the need issues that mention the maintainer are opened there
(factory-visibility, design decision 8). An issue isn't Actions: neither `ci.yml` nor
`release.yml` of the subject runs on an `issues` event, which was checked by hand, as the guard
doesn't read triggers; and the guard keeps every other workflow disabled.

Each setting that differs is a problem, and so is each that can't be read, never taken as met:
unknown is reported as unknown. A setting that can't be read loses none of the problems found
before it. Only GitHub's API is read, with the machine token; nothing here writes.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from sdlc.deliver import API, DeliveryError, Fork, Send, _said, redact, send
from sdlc.subject import SubjectError, _git

# The workflows that may be active on the fork: the subject's CI and its release.
ACTIVE = (".github/workflows/ci.yml", ".github/workflows/release.yml")
WORKFLOWS = ".github/workflows/"
# The workflow states that run nothing; `active` runs, and any other state isn't known.
DISABLED = ("disabled_manually", "disabled_inactivity", "disabled_fork")
NOT_RUNNING = (*DISABLED, "deleted")
# What the machine token, a classic token, holds: `repo` or `public_repo` to push, and at most
# `workflow` besides, to push workflow files.
PUSH_SCOPES = frozenset({"repo", "public_repo"})
SCOPES = PUSH_SCOPES | {"workflow"}
PAGE = 100
MAX_PAGES = 10
# The settings that must hold none of their kind: path, the key of the listing, and the words.
EMPTY = (
    ("actions/secrets", "secrets", "secrets", "Actions secrets"),
    ("dependabot/secrets", "Dependabot secrets", "secrets", "Dependabot secrets"),
    ("actions/variables", "variables", "variables", "variables"),
    ("environments", "environments", "environments", "environments"),
)


@dataclass(frozen=True)
class Problem:
    """A guarded setting that isn't met, or can't be read (`known` false)."""

    setting: str
    detail: str
    known: bool = True

    def record(self) -> dict[str, str]:
        return {"setting": self.setting, "detail": self.detail}


class _Unread(Exception):
    """A setting GitHub's answer doesn't give."""


Problems = list[Problem]


def check(
    fork: Fork, token: str, *, send: Send = send, workflows: dict[str, Any] | None = None
) -> Problems:
    """Every guarded setting of the fork that isn't met or can't be read. An empty list: the
    guard is met. `workflows`, when given, is filled with the state of each workflow the fork
    lists, by path, for `pushed`."""
    get = _getter(send, token)
    problems: Problems = []
    judges: list[tuple[str, Callable[[Problems], None]]] = [
        ("owner", lambda p: _owner(get, fork, p)),
        ("Actions", lambda p: _actions(get, fork, p, token)),
        ("workflow token", lambda p: _workflow_token(get, fork, p)),
        ("workflows", lambda p: _workflows(get, fork, p, workflows)),
    ]
    for path, setting, key, what in EMPTY:
        judges.append(
            (
                setting,
                lambda p, path=path, setting=setting, key=key, what=what: _none(
                    get, fork, p, path, setting, key, what
                ),
            )
        )
    for setting, judge in judges:
        _judge(problems, setting, judge, token)
    return problems


def pushed(checkout: Path, commit: str, workflows: dict[str, Any] | None) -> Problems:
    """The workflow files of `commit` that could run on a push to the fork: each but `ci.yml`
    and `release.yml` that the fork doesn't list as disabled. A `deleted` one comes back, and
    one the fork doesn't list starts active. `workflows` is what `check` found; None when it
    couldn't list them."""
    try:
        listed = _git("ls-tree", "-r", "-z", "--name-only", commit, "--", WORKFLOWS, cwd=checkout)
    except SubjectError:
        return [
            Problem(
                "pushed workflows",
                "the workflow files of the commit to push couldn't be listed",
                known=False,
            )
        ]
    problems: Problems = []
    for path in sorted(p for p in listed.split("\0") if p):
        if path in ACTIVE or not path.lower().endswith((".yml", ".yaml")):
            continue
        if path[len(WORKFLOWS) :].count("/"):
            continue  # GitHub runs only the files directly in the directory
        setting = f"workflow {path[:150]}"
        if workflows is None:
            problems.append(
                Problem(setting, f"whether {path[:200]} would run isn't known", known=False)
            )
        elif workflows.get(path) not in DISABLED:
            problems.append(
                Problem(setting, f"{path[:200]} would run on the fork: it isn't disabled there")
            )
    return problems


def state(problems: Problems) -> str:
    """The guard's state in the record: failed when a setting differs, unknown when every
    problem is one that couldn't be read, passed when there is none."""
    if any(p.known for p in problems):
        return "failed"
    return "unknown" if problems else "passed"


Get = Callable[[str], tuple[Any, dict[str, str]]]


def _judge(problems: Problems, setting: str, judge: Callable[[Problems], None], token: str) -> None:
    """Run one judge, which adds the problems it finds as it goes; one that can't read its
    setting adds that as unknown, after what it found."""
    try:
        judge(problems)
    except (_Unread, DeliveryError) as error:
        detail = redact(str(error), token)[:1000] or "unknown"
        problems.append(Problem(setting, f"it couldn't be read: {detail}", known=False))


def _getter(send: Send, token: str) -> Get:
    def get(path: str) -> tuple[Any, dict[str, str]]:
        """GitHub's decoded answer to a GET with the machine token, and its headers."""
        url = f"{API}{path}"
        where = f"GET {path.split('?')[0]}"
        try:
            response = send("GET", url, token, None)
        except (OSError, HTTPException) as error:
            raise DeliveryError(f"GitHub's API couldn't be reached for {where}.") from error
        if response.status != 200:
            raise DeliveryError(f"GitHub answered {response.status} to {where}{_said(response)}.")
        try:
            return json.loads(response.body), response.headers
        except ValueError as error:
            raise DeliveryError(f"GitHub's answer to {where} isn't JSON.") from error

    return get


def _object(answer: Any, what: str) -> dict[str, Any]:
    if not isinstance(answer, dict):
        raise _Unread(f"GitHub's answer for {what} isn't an object")
    return answer


def _owner(get: Get, fork: Fork, problems: Problems) -> None:
    """A user's fork: an organization's secrets and variables aren't among the fork's own."""
    answer, _ = get(f"/repos/{fork.repository}")
    owner = _object(answer, "the fork").get("owner")
    kind = owner.get("type") if isinstance(owner, dict) else None
    if not isinstance(kind, str):
        raise _Unread("GitHub's answer doesn't say what kind of account owns the fork")
    if kind != "User":
        problems.append(Problem("owner", f"the fork belongs to {kind[:50]!r}, not to a user"))


def _actions(get: Get, fork: Fork, problems: Problems, token: str) -> None:
    """Actions' permissions, and the machine token's scopes from the same answer's headers."""
    answer, headers = get(f"/repos/{fork.repository}/actions/permissions")
    _judge(problems, "token scopes", lambda p: _scopes(headers, p), token)
    found = _object(answer, "the Actions permissions")
    enabled = found.get("enabled")
    if not isinstance(enabled, bool):
        raise _Unread("GitHub's answer doesn't say whether Actions is enabled")
    if not enabled:
        return  # nothing runs, so no action does
    pinning = found.get("sha_pinning_required")
    if not isinstance(pinning, bool):
        raise _Unread("GitHub's answer doesn't say whether actions must be pinned to a SHA")
    if not pinning:
        problems.append(
            Problem("SHA pinning", "pinning actions to a full commit SHA is not required")
        )


def _scopes(headers: dict[str, str], problems: Problems) -> None:
    said = headers.get("x-oauth-scopes")
    scopes = {s.strip() for s in (said or "").split(",") if s.strip()}
    if not scopes & PUSH_SCOPES:
        # Not a classic token that can push: what it may do isn't shown.
        raise _Unread(
            "GitHub's answer doesn't give the machine token's scopes as a classic token's with "
            "repo or public_repo, so whether they are broader isn't known"
        )
    broader = sorted(scopes - SCOPES)
    if broader:
        problems.append(
            Problem(
                "token scopes",
                "the machine token has scopes beyond repo, public_repo and workflow: "
                + ", ".join(broader),
            )
        )


def _workflow_token(get: Get, fork: Fork, problems: Problems) -> None:
    answer, _ = get(f"/repos/{fork.repository}/actions/permissions/workflow")
    found = _object(answer, "the workflow permissions")
    default = found.get("default_workflow_permissions")
    approve = found.get("can_approve_pull_request_reviews")
    if isinstance(default, str) and default != "read":
        problems.append(Problem("workflow token", f"the default workflow token is {default!r}"))
    if approve is True:
        problems.append(Problem("PR approval by Actions", "Actions can create and approve PRs"))
    if not isinstance(default, str):
        raise _Unread("GitHub's answer doesn't say whether the default token is read-only")
    if not isinstance(approve, bool):
        raise _Unread("GitHub's answer doesn't say whether Actions can approve PRs")


def _workflows(get: Get, fork: Fork, problems: Problems, states: dict[str, Any] | None) -> None:
    """Each active workflow but ci.yml and release.yml, and each whose state isn't known."""
    workflows: list[Any] = []
    total = None
    for page in range(1, MAX_PAGES + 1):
        query = urlencode({"per_page": PAGE, "page": page})
        answer, _ = get(f"/repos/{fork.repository}/actions/workflows?{query}")
        found = _object(answer, "the workflows")
        listed, count = found.get("workflows"), found.get("total_count")
        if not isinstance(listed, list) or not isinstance(count, int) or isinstance(count, bool):
            raise _Unread("GitHub's answer doesn't list the workflows")
        if total is not None and count != total:
            raise _Unread("the workflows changed while they were listed")
        total = count
        workflows += listed
        if len(workflows) >= total or not listed:
            break
    if total is None or len(workflows) != total:
        raise _Unread(f"GitHub listed {len(workflows)} workflows of {total}")
    for workflow in workflows:
        if not isinstance(workflow, dict) or not isinstance(workflow.get("path"), str):
            raise _Unread("a workflow GitHub listed has no path")
    for workflow in workflows:
        path, state = workflow["path"], workflow.get("state")
        setting = f"workflow {path[:150]}"
        if state == "active":
            if path not in ACTIVE:
                problems.append(Problem(setting, f"{path[:200]} is active on the fork"))
        elif state not in NOT_RUNNING:
            problems.append(
                Problem(
                    setting, f"whether {path[:200]} runs isn't known: {str(state)[:50]!r}", False
                )
            )
        # A path listed twice is disabled only if every listing says so.
        if states is not None and states.get(path, DISABLED[0]) in DISABLED:
            states[path] = state


def _none(
    get: Get, fork: Fork, problems: Problems, path: str, setting: str, key: str, what: str
) -> None:
    """The fork holds none of these: neither GitHub's count nor its listing names one."""
    answer, _ = get(f"/repos/{fork.repository}/{path}?per_page=1")
    found = _object(answer, what)
    count, listed = found.get("total_count"), found.get(key)
    counted = isinstance(count, int) and not isinstance(count, bool)
    held = max(count if counted else 0, len(listed) if isinstance(listed, list) else 0)
    if held > 0:
        problems.append(Problem(setting, f"the fork has {held} {what}"))
    elif not counted or not isinstance(listed, list):
        raise _Unread(f"GitHub's answer doesn't count and list the fork's {what}")
