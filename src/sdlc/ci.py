"""Read the CI results of the PRs the system manages, with the scan's read-only token.

A managed PR is an open PR on the subject whose head is `<fork account>:sdlc/<unit>`. Its CI
state comes from the check runs of its head commit, derived by the same rules the prepare
record checks (`prepare_record._ci_state`). A read that fails, for any reason, is `unknown`
with the reason, never passed or pending. Only GET requests are made, and no response body
is logged or recorded beyond the runs' names, statuses and conclusions.
"""

import re
import urllib.parse
from collections.abc import Callable
from typing import Any

from sdlc.dependabot import API, Response, Unavailable, decode, fetch, next_page
from sdlc.dependabot import get as http_get
from sdlc.prepare_record import _ci_state

PERMISSION = "Checks: read"
PULLS_PERMISSION = "Pull requests: read"
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_PREFIX = "sdlc/"

Get = Callable[[str, str], Response]


def _pages(get: Get, url: str, token: str, what: str, permission: str, items: str | None):
    """Every item of every page, in order. Raises Unavailable."""
    seen: set[str] = set()
    next_url: str | None = url
    while next_url:
        if next_url in seen:
            raise Unavailable(f"GitHub's pagination links back to a page already read: {next_url}")
        seen.add(next_url)
        response = fetch(get, next_url, token, what=what, permission=permission)
        page = decode(response)
        if items is not None:
            page = page.get(items) if isinstance(page, dict) else None
        if not isinstance(page, list):
            raise Unavailable(f"GitHub's answer isn't a list of {what}.")
        yield from page
        next_url = next_page(response.headers.get("link"))


def managed_prs(
    repository: str, fork_owner: str, token: str | None, *, get: Get = http_get
) -> list[dict[str, Any]]:
    """The open PRs from `<fork_owner>:sdlc/<unit>`: number, url, unit branch and head SHA.

    Raises Unavailable when the PRs can't be read."""
    if not token:
        raise Unavailable("No token in SDLC_GITHUB_TOKEN; reading PRs needs one.")
    url = f"{API}/repos/{repository}/pulls?state=open&per_page=100"
    found: dict[int, dict[str, Any]] = {}
    for pr in _pages(get, url, token, "pull requests", PULLS_PERMISSION, None):
        head = pr.get("head") if isinstance(pr, dict) else None
        repo = head.get("repo") if isinstance(head, dict) else None
        owner = (repo.get("owner") or {}).get("login") if isinstance(repo, dict) else None
        ref, sha, number = (
            (head or {}).get("ref"),
            (head or {}).get("sha"),
            pr.get("number") if isinstance(pr, dict) else None,
        )
        if (
            not isinstance(owner, str)
            or owner.casefold() != fork_owner.casefold()
            or not isinstance(ref, str)
            or not ref.startswith(_PREFIX)
            or len(ref) == len(_PREFIX)
        ):
            continue  # someone else's PR, not one of ours
        if not (
            isinstance(sha, str)
            and _COMMIT.match(sha)
            and isinstance(number, int)
            and not isinstance(number, bool)
            and isinstance(pr.get("html_url"), str)
        ):
            raise Unavailable(f"GitHub's answer for the PR from {owner}:{ref} is malformed.")
        found[number] = {"number": number, "url": pr["html_url"], "branch": ref, "head": sha}
    return sorted(found.values(), key=lambda p: p["number"])


def read_ci(repository: str, head: str, token: str | None, *, get: Get = http_get) -> dict:
    """The record's `ci` object for a head commit; unknown, with the reason, if unreadable."""
    try:
        runs = _read_runs(repository, head, token, get)
    except Unavailable as error:
        return _unknown(head, [], f"The check runs couldn't be read: {error}")
    state = _ci_state(runs)
    ci: dict[str, Any] = {"state": state, "head": head, "check_runs": runs}
    if state == "unknown":
        ci["reason"] = (
            "The head commit has no check runs; CI may be awaiting approval, as for a "
            "first-time contributor's workflow, or not have started."
            if not runs
            else "The check runs show no success: each was neutral or skipped, or concluded "
            "in a way that says nothing about the change (such as stale)."
        )
    return ci


def _unknown(head: str, runs: list[dict[str, Any]], reason: str) -> dict:
    return {"state": "unknown", "head": head, "check_runs": runs, "reason": reason}


def _read_runs(repository: str, head: str, token: str | None, get: Get) -> list[dict[str, Any]]:
    if not token:
        raise Unavailable("No token in SDLC_GITHUB_TOKEN; reading check runs needs one.")
    if not _COMMIT.match(head):
        raise Unavailable(f"{head!r} isn't a commit SHA.")
    url = f"{API}/repos/{repository}/commits/{urllib.parse.quote(head)}/check-runs?per_page=100"
    runs = []
    for run in _pages(get, url, token, "check runs", PERMISSION, "check_runs"):
        name = run.get("name") if isinstance(run, dict) else None
        status, conclusion = run.get("status"), run.get("conclusion")
        if not (
            isinstance(name, str)
            and name
            and isinstance(status, str)
            and status
            and (conclusion is None or isinstance(conclusion, str))
            and (status == "completed") == (conclusion is not None)
        ):
            raise Unavailable("GitHub's answer has a check run that isn't understood.")
        runs.append({"name": name, "status": status, "conclusion": conclusion})
    return runs
