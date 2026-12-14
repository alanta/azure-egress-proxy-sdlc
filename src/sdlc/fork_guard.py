"""The fork's guard: the settings that keep what is pushed to the fork from reaching anything but
the fork (integrated-release, design decision 8; the maintainer's decision 1).

GitHub can't enable Actions for one branch, so the guard is a set of fork settings, applied by
hand ([running-a-prepare.md](../../docs/running-a-prepare.md#the-fork-guard)) and checked by
every run before it pushes anything:

- no workflow but `ci.yml` and `release.yml` is active;
- actions must be pinned to a full commit SHA, where GitHub's answer has that setting;
- the default workflow token is read-only, and Actions can't create or approve PRs;
- the fork has no Actions secrets, variables or environments;
- the machine token's scopes are no broader than `repo` and `workflow`.

Actions being off meets the guard too: then nothing runs at all. Each setting that differs is
a problem, and so is each that can't be read, never taken as met: unknown is reported as
unknown. Only GitHub's API is read, with the machine token; nothing here writes.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from sdlc.deliver import API, DeliveryError, Fork, Send, _said, redact, send

# The workflows that may be active on the fork: the subject's CI and its release.
ACTIVE = (".github/workflows/ci.yml", ".github/workflows/release.yml")
# The workflow states that run nothing; `active` runs, and any other state isn't known.
NOT_RUNNING = ("disabled_manually", "disabled_inactivity", "disabled_fork", "deleted")
# What the machine token, a classic token, may hold: `workflow` to push workflow files, and
# `repo`, which GitHub gives with it.
SCOPES = frozenset({"repo", "workflow"})
PAGE = 100
MAX_PAGES = 10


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


def check(fork: Fork, token: str, *, send: Send = send) -> list[Problem]:
    """Every guarded setting of the fork that isn't met or can't be read. An empty list: the
    guard is met."""
    get = _getter(send, token)
    problems: list[Problem] = []
    for setting, judge in (
        ("Actions", lambda: _actions(get, fork)),
        ("workflow token", lambda: _workflow_token(get, fork)),
        ("workflows", lambda: _workflows(get, fork)),
        ("secrets", lambda: _none(get, fork, "actions/secrets", "secrets", "Actions secrets")),
        ("variables", lambda: _none(get, fork, "actions/variables", "variables", "variables")),
        ("environments", lambda: _none(get, fork, "environments", "environments", "environments")),
    ):
        try:
            problems += judge()
        except (_Unread, DeliveryError) as error:
            detail = redact(str(error), token)[:1000] or "unknown"
            problems.append(Problem(setting, f"it couldn't be read: {detail}", known=False))
    return problems


def state(problems: list[Problem]) -> str:
    """The guard's state in the record: failed when a setting differs, unknown when every
    problem is one that couldn't be read, passed when there is none."""
    if any(p.known for p in problems):
        return "failed"
    return "unknown" if problems else "passed"


Get = Callable[[str], tuple[Any, dict[str, str]]]


def _getter(send: Send, token: str) -> Get:
    def get(path: str) -> tuple[Any, dict[str, str]]:
        """GitHub's decoded answer to a GET with the machine token, and its headers."""
        url = f"{API}{path}"
        where = f"GET {path.split('?')[0]}"
        try:
            response = send("GET", url, token, None)
        except OSError as error:
            raise DeliveryError(f"GitHub's API couldn't be reached for {where}.") from error
        if response.status != 200:
            raise DeliveryError(f"GitHub answered {response.status} to {where}{_said(response)}.")
        try:
            import json

            return json.loads(response.body), response.headers
        except ValueError as error:
            raise DeliveryError(f"GitHub's answer to {where} isn't JSON.") from error

    return get


def _object(answer: Any, what: str) -> dict[str, Any]:
    if not isinstance(answer, dict):
        raise _Unread(f"GitHub's answer for {what} isn't an object")
    return answer


def _actions(get: Get, fork: Fork) -> list[Problem]:
    """Actions' permissions, and the machine token's scopes from the same answer's headers."""
    answer, headers = get(f"/repos/{fork.repository}/actions/permissions")
    found = _object(answer, "the Actions permissions")
    problems = _scopes(headers)
    enabled = found.get("enabled")
    if not isinstance(enabled, bool):
        raise _Unread("GitHub's answer doesn't say whether Actions is enabled")
    pinning = found.get("sha_pinning_required", True)  # absent: GitHub offers no such setting
    if pinning is not True:
        said = "not required" if pinning is False else "not known"
        problems.append(
            Problem(
                "SHA pinning", f"pinning actions to a full commit SHA is {said}", pinning is False
            )
        )
    return problems


def _scopes(headers: dict[str, str]) -> list[Problem]:
    said = headers.get("x-oauth-scopes")
    if said is None:
        return [
            Problem(
                "token scopes",
                "GitHub's answer doesn't give the machine token's scopes, so whether they are "
                "broader than repo and workflow isn't known",
                known=False,
            )
        ]
    scopes = {s.strip() for s in said.split(",") if s.strip()}
    broader = sorted(scopes - SCOPES)
    if broader:
        return [
            Problem(
                "token scopes",
                f"the machine token has scopes beyond repo and workflow: {', '.join(broader)}",
            )
        ]
    return []


def _workflow_token(get: Get, fork: Fork) -> list[Problem]:
    answer, _ = get(f"/repos/{fork.repository}/actions/permissions/workflow")
    found = _object(answer, "the workflow permissions")
    problems = []
    default = found.get("default_workflow_permissions")
    if default != "read":
        if not isinstance(default, str):
            raise _Unread("GitHub's answer doesn't say whether the default token is read-only")
        problems.append(Problem("workflow token", f"the default workflow token is {default!r}"))
    approve = found.get("can_approve_pull_request_reviews")
    if approve is not False:
        if approve is not True:
            raise _Unread("GitHub's answer doesn't say whether Actions can approve PRs")
        problems.append(Problem("PR approval by Actions", "Actions can create and approve PRs"))
    return problems


def _workflows(get: Get, fork: Fork) -> list[Problem]:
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
    problems = []
    for workflow in workflows:
        if not isinstance(workflow, dict) or not isinstance(workflow.get("path"), str):
            raise _Unread("a workflow GitHub listed has no path")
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
    return problems


def _none(get: Get, fork: Fork, path: str, key: str, what: str) -> list[Problem]:
    """The fork holds none of these."""
    answer, _ = get(f"/repos/{fork.repository}/{path}?per_page=1")
    count = _object(answer, what).get("total_count")
    if not isinstance(count, int) or isinstance(count, bool):
        raise _Unread(f"GitHub's answer doesn't count the fork's {what}")
    if count:
        return [Problem(key, f"the fork has {count} {what}")]
    return []
