"""Read the CI results of the PRs the system manages, with the scan's read-only token.

A managed PR is an open PR on the subject whose head is `<fork account>:sdlc/<unit>`. Its CI
state comes from the check runs of the commit the caller gives, the unit's change, derived by
the same rules the prepare record checks (`prepare_record._ci_state`). The commit's check suites
say whether CI awaits approval: GitHub holds a first-time contributor's workflow runs until the
maintainer approves them, and the commit's GitHub Actions suite then concludes
`action_required`, with no check runs; another app's suite doesn't count. That makes the state
pending, saying so, whatever another app's runs concluded. A read that fails, for any reason, is
`unknown` with the reason, never passed or pending. Only GET requests are made, and no response
body is logged or recorded beyond the runs' names, statuses and conclusions. Each run's id is
kept apart from the record (`read`), so a repair can read a failed job's output (`sdlc.repair`).
"""

import re
import urllib.parse
from collections import Counter
from collections.abc import Callable
from typing import Any

from sdlc.dependabot import API, Response, Unavailable, decode, fetch, next_page
from sdlc.dependabot import get as http_get
from sdlc.prepare_record import ACTIONS_APP, AWAITING, _ci_state

PERMISSION = "Checks: read"
PULLS_PERMISSION = "Pull requests: read"
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_PREFIX = "sdlc/"
AWAITING_APPROVAL = (
    "CI awaits approval: GitHub holds the subject's workflow runs for this commit until the "
    'maintainer approves them ("Approve and run" on the PR).'
)
NO_RUNS = (
    "The commit has no check runs, and its workflow runs don't await approval; CI may not have "
    "started yet."
)
RUNNING = "A workflow run of the commit hasn't completed yet, so more of its jobs may still come."
NOTHING_SAID = (
    "The check runs show no success: each was neutral or skipped, or concluded in a way that "
    "says nothing about the change (such as stale)."
)

Get = Callable[[str, str], Response]


def _pages(
    get: Get,
    url: str,
    token: str,
    what: str,
    permission: str,
    items: str | None,
    totals: list[int] | None = None,
):
    """Every item of every page, in order; `totals` collects each page's total_count.
    Raises Unavailable."""
    seen: set[str] = set()
    next_url: str | None = url
    while next_url:
        if next_url in seen:
            raise Unavailable(f"GitHub's pagination links back to a page already read: {next_url}")
        seen.add(next_url)
        response = fetch(get, next_url, token, what=what, permission=permission)
        page = decode(response)
        if items is not None:
            if not isinstance(page, dict):
                raise Unavailable(f"GitHub's answer isn't an object with {what}.")
            if totals is not None:
                total = page.get("total_count")
                if not isinstance(total, int) or isinstance(total, bool):
                    raise Unavailable(f"GitHub's answer doesn't count the {what}.")
                totals.append(total)
            page = page.get(items)
        if not isinstance(page, list):
            raise Unavailable(f"GitHub's answer isn't a list of {what}.")
        yield from page
        next_url = next_page(response.headers.get("link"))


def managed_prs(
    repository: str, fork_owner: str, token: str | None, *, get: Get = http_get
) -> list[dict[str, Any]]:
    """The open PRs from `<fork_owner>:sdlc/<unit>`: number, url, unit branch, head SHA and
    base branch.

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
        base = pr.get("base") if isinstance(pr, dict) else None
        into = base.get("ref") if isinstance(base, dict) else None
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
            and isinstance(into, str)
            and into
        ):
            raise Unavailable(f"GitHub's answer for the PR from {owner}:{ref} is malformed.")
        found[number] = {
            "number": number,
            "url": pr["html_url"],
            "branch": ref,
            "head": sha,
            "base": into,
        }
    return sorted(found.values(), key=lambda p: p["number"])


def read_ci(repository: str, head: str, token: str | None, *, get: Get = http_get) -> dict:
    """The record's `ci` object for a head commit; unknown, with the reason, if unreadable."""
    return read(repository, head, token, get=get)[0]


def read(
    repository: str,
    head: str,
    token: str | None,
    *,
    get: Get = http_get,
    apart: frozenset[int] = frozenset(),
    latest: bool = False,
    running: bool = False,
) -> tuple[dict, list[dict[str, Any]]]:
    """The record's `ci` object for a head commit, and its check runs as read, each with its
    id (an int, or None when GitHub gave none), its app's slug (None when not given) and its
    check suite's id (None when not given) besides its name, status and conclusion. A
    check suite that awaits approval sets `awaiting_approval`, with the reason.

    The runs of the check suites in `apart` are left out: those of a workflow run that isn't
    CI, such as a dispatched release dry run; a run whose suite isn't given then can't be told
    apart, and makes CI unknown. With `latest`, only the latest run of each name counts
    (`latest_per_name`), as the integration's CI is read (integrated-release, design decision
    8); a name with a run GitHub gave no id makes CI unknown, since which is the latest isn't
    known. Without it, runs of the same name from different suites are all kept. `running`
    says a workflow run of the commit hasn't completed, so jobs may still be to come: CI is
    then pending unless a run failed, and the record says so (`workflows_running`)."""
    try:
        found = _read_runs(repository, head, token, get)
    except Unavailable as error:
        return _unknown(head, [], f"The check runs couldn't be read: {error}"), []
    if apart and any(r["suite"] is None for r in found):
        reason = "A check run's suite isn't given, so CI's runs can't be told from a dispatch's."
        return _unknown(head, [], reason), []
    found = [r for r in found if r["suite"] not in apart]
    if latest:
        names = Counter(r["name"] for r in found)
        if any(r["id"] is None and names[r["name"]] > 1 for r in found):
            reason = "A check name has several runs, one without an id, so the latest isn't known."
            return _unknown(head, [], reason), []
        found = latest_per_name(found)
    try:
        awaiting = _awaiting_approval(repository, head, token, get)
    except Unavailable as error:
        reason = f"Whether CI awaits approval couldn't be read from the check suites: {error}"
        return _unknown(head, [], reason), []
    runs = [
        {k: r[k] for k in ("name", "status", "conclusion")}
        | ({"app": r["app"]} if r["app"] is not None else {})
        for r in found
    ]
    state = _ci_state(runs, awaiting, running)
    ci: dict[str, Any] = {"state": state, "head": head, "check_runs": runs}
    reasons = [AWAITING_APPROVAL] if awaiting else []
    if running:
        reasons.append(RUNNING)
    if state == "unknown":
        reasons.append(NOTHING_SAID if runs else NO_RUNS)
    if awaiting:
        ci["awaiting_approval"] = True
    if running:
        ci["workflows_running"] = True
    if reasons:
        ci["reason"] = " ".join(reasons)
    return ci, found


def latest_per_name(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The latest run of each check name, in the order the names first appear: the one GitHub
    gave the highest id, as it numbers runs in the order it makes them. A run without an id
    counts as the earliest (`read` refuses a name with several runs where one has none)."""
    kept: dict[str, dict[str, Any]] = {}
    for run in runs:
        found = kept.get(run["name"])
        if found is None or (run["id"] or 0) > (found["id"] or 0):
            kept[run["name"]] = run
    order = list(dict.fromkeys(r["name"] for r in runs))
    return [kept[name] for name in order]


def _unknown(head: str, runs: list[dict[str, Any]], reason: str) -> dict:
    return {"state": "unknown", "head": head, "check_runs": runs, "reason": reason}


def _awaiting_approval(repository: str, head: str, token: str, get: Get) -> bool:
    """Whether the commit's GitHub Actions check suite concluded `action_required`: its workflow
    runs wait for the maintainer's approval. Another app's suite that does says something else
    (such as "authorise me"), and its runs, if any, show it. Raises Unavailable."""
    sha = urllib.parse.quote(head)
    url = f"{API}/repos/{repository}/commits/{sha}/check-suites?per_page=100"
    read = 0
    awaiting = False
    totals: list[int] = []
    for suite in _pages(get, url, token, "check suites", PERMISSION, "check_suites", totals):
        if not isinstance(suite, dict):
            raise Unavailable("GitHub's answer has a check suite that isn't understood.")
        conclusion, app = suite.get("conclusion"), suite.get("app")
        slug = app.get("slug") if isinstance(app, dict) else None
        if not (
            (conclusion is None or isinstance(conclusion, str))
            and (app is None or isinstance(app, dict))
            and (slug is None or isinstance(slug, str))
        ):
            raise Unavailable("GitHub's answer has a check suite that isn't understood.")
        read += 1
        awaiting = awaiting or (slug == ACTIONS_APP and conclusion in AWAITING)
    if read < max(totals, default=0):
        raise Unavailable(f"Only {read} of {max(totals)} check suites were read.")
    return awaiting


def _read_runs(repository: str, head: str, token: str | None, get: Get) -> list[dict[str, Any]]:
    if not token:
        raise Unavailable("No token in SDLC_GITHUB_TOKEN; reading check runs needs one.")
    if not _COMMIT.match(head):
        raise Unavailable(f"{head!r} isn't a commit SHA.")
    sha = urllib.parse.quote(head)
    url = f"{API}/repos/{repository}/commits/{sha}/check-runs?filter=latest&per_page=100"
    runs = []
    totals: list[int] = []
    # Runs with the same name from different suites (two workflows that each have a `build`
    # job) are different checks: all are kept, and a failure in either is a failure.
    for run in _pages(get, url, token, "check runs", PERMISSION, "check_runs", totals):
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
        app = run.get("app")
        slug = app.get("slug") if isinstance(app, dict) else None
        if not (isinstance(slug, str) and slug):
            slug = None  # not known: a failed run then counts as the subject's own
        number = run.get("id")
        if not isinstance(number, int) or isinstance(number, bool) or number < 1:
            number = None
        found_suite = run.get("check_suite")
        suite = found_suite.get("id") if isinstance(found_suite, dict) else None
        if not isinstance(suite, int) or isinstance(suite, bool) or suite < 1:
            suite = None
        runs.append(
            {
                "name": name,
                "status": status,
                "conclusion": conclusion,
                "id": number,
                "app": slug,
                "suite": suite,
            }
        )
    complete(totals, [r["id"] for r in runs], "check runs")
    return runs


def complete(totals: list[int], ids: list[int | None], what: str) -> None:
    """That a paged listing was read whole: every page gave the same total, no item came twice,
    and as many came as the total says. Raises Unavailable."""
    if len(set(totals)) > 1:
        raise Unavailable(f"The {what} changed while they were read.")
    known = [i for i in ids if i is not None]
    if len(set(known)) < len(known):
        raise Unavailable(f"GitHub listed one of the {what} twice.")
    if len(ids) < max(totals, default=0):
        raise Unavailable(f"Only {len(ids)} of {max(totals)} {what} were read.")
