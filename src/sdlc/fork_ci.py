"""Read the subject's CI and the release dry run on the fork, with the scan's read-only token
(integrated-release, design decisions 8 and 15).

The CI of a commit is its check runs on the fork, the latest run of each name counting, apart
from the runs of a dispatched workflow: the dry run's jobs are check runs of the same commit,
yet they are the dry run's result, not CI's. The dry run is the latest `workflow_dispatch` run
of `release.yml` whose head commit is the one asked about. What it built is read from its jobs:
the binaries from the `build` job, the images from the jobs of the images workflow it calls.

Every result here is read from GitHub for the commit; nothing an agent wrote is read. A read
that fails is unknown, with the reason, never passed. Only GET requests are made here.
"""

import re
import urllib.parse
from dataclasses import dataclass
from typing import Any

from sdlc import ci
from sdlc.dependabot import API, Unavailable
from sdlc.prepare_record import AWAITING, FAILED

ACTIONS_PERMISSION = "Actions: read"
DISPATCH = "workflow_dispatch"
RELEASE = ".github/workflows/release.yml"
# The jobs of the subject's release.yml whose success says what a snapshot built: `build` the
# Linux binaries, and the jobs of images.yml it calls (`snapshot-images / Build ... image`, or
# `images / ...` when it pushes) the images.
BINARIES_JOB = "build"
IMAGE_JOBS = ("snapshot-images / ", "images / ")
PENDING = ("queued", "in_progress", "waiting", "requested", "pending")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_RUN_URL = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/actions/runs/[0-9]+$")


@dataclass(frozen=True)
class WorkflowRun:
    """A workflow run as GitHub lists it, as far as the dry run needs it."""

    id: int
    path: str
    status: str
    conclusion: str | None
    suite: int | None
    url: str


def dispatched(repository: str, head: str, token: str, *, get: ci.Get) -> list[WorkflowRun]:
    """The `workflow_dispatch` runs of any workflow on the commit. Raises Unavailable."""
    if not _COMMIT.match(head):
        raise Unavailable(f"{head!r} isn't a commit SHA.")
    query = urllib.parse.urlencode({"event": DISPATCH, "head_sha": head, "per_page": 100})
    url = f"{API}/repos/{repository}/actions/runs?{query}"
    runs = []
    totals: list[int] = []
    read = 0
    for run in ci._pages(
        get, url, token, "workflow runs", ACTIONS_PERMISSION, "workflow_runs", totals
    ):
        if not isinstance(run, dict):
            raise Unavailable("GitHub's answer has a workflow run that isn't understood.")
        read += 1
        number, path, status = run.get("id"), run.get("path"), run.get("status")
        conclusion, suite = run.get("conclusion"), run.get("check_suite_id")
        link = run.get("html_url")
        if run.get("head_sha") != head or run.get("event") != DISPATCH:
            continue  # GitHub filters on both; another commit's run isn't this one's
        if not (
            _id(number)
            and isinstance(path, str)
            and isinstance(status, str)
            and status
            and (conclusion is None or isinstance(conclusion, str))
            and (suite is None or _id(suite))
            and isinstance(link, str)
            and _RUN_URL.match(link)
        ):
            raise Unavailable("GitHub's answer has a workflow run that isn't understood.")
        runs.append(WorkflowRun(number, path, status, conclusion, suite, link))
    if read < max(totals, default=0):
        raise Unavailable(f"Only {read} of {max(totals)} workflow runs were read.")
    return runs


def _id(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def read_ci(repository: str, head: str, token: str, *, get: ci.Get) -> tuple[dict, list]:
    """The record's `ci` of a commit on the fork, without its failed checks' classes, and its
    check runs as read (`ci.read`): the latest run of each name, apart from the runs of a
    dispatched workflow. Unknown, with the reason, when the dispatched runs can't be read,
    since CI's runs can't then be told from theirs."""
    try:
        apart = frozenset(r.suite for r in dispatched(repository, head, token, get=get) if r.suite)
    except Unavailable as error:
        reason = f"The workflow runs dispatched on the commit couldn't be read: {error}"
        return {"state": "unknown", "head": head, "check_runs": [], "reason": reason}, []
    return ci.read(repository, head, token, get=get, apart=apart, latest=True)


def release_run(runs: list[WorkflowRun]) -> WorkflowRun | None:
    """The latest dispatched run of release.yml among a commit's dispatched runs."""
    releases = [r for r in runs if r.path == RELEASE]
    return max(releases, key=lambda r: r.id) if releases else None


def state_of(run: WorkflowRun) -> str:
    """A workflow run's state as the dry run's: passed, failed, pending or unknown."""
    if run.status != "completed":
        return "pending" if run.status in PENDING else "unknown"
    if run.conclusion == "success":
        return "passed"
    if run.conclusion in FAILED:
        return "failed"
    if run.conclusion in AWAITING:
        return "pending"
    return "unknown"


def outputs(repository: str, run: WorkflowRun, token: str, *, get: ci.Get) -> list[str]:
    """What a passed dry run built, from its jobs: `binaries` when the build job succeeded,
    `images` when a job of the images workflow did. Raises Unavailable."""
    url = f"{API}/repos/{repository}/actions/runs/{run.id}/jobs?per_page=100"
    built = set()
    totals: list[int] = []
    read = 0
    for job in ci._pages(get, url, token, "jobs", ACTIONS_PERMISSION, "jobs", totals):
        name = job.get("name") if isinstance(job, dict) else None
        conclusion = job.get("conclusion") if isinstance(job, dict) else None
        if not isinstance(name, str) or not (conclusion is None or isinstance(conclusion, str)):
            raise Unavailable("GitHub's answer has a job that isn't understood.")
        read += 1
        if conclusion != "success":
            continue
        if name == BINARIES_JOB:
            built.add("binaries")
        elif name.startswith(IMAGE_JOBS):
            built.add("images")
    if read < max(totals, default=0):
        raise Unavailable(f"Only {read} of {max(totals)} jobs were read.")
    return sorted(built)


def classify(
    ci_record: dict[str, Any], base_runs: list[dict[str, Any]] | None, base_reason: str = ""
) -> dict[str, Any]:
    """The `ci` record with each failed check classified (design decision 9): against the
    scanned commit's CI on the subject, `base_runs` (the latest run of each name), as
    `pre_existing` when the same-named check failed there, `new` when it succeeded there, and
    `base_unknown` otherwise, as every one is when the base's CI couldn't be read (`base_runs`
    None, with `base_reason`); and as readable when it is a GitHub Actions run, whose output
    the system can read."""
    failed = [r for r in ci_record["check_runs"] if r["conclusion"] in FAILED]
    on_base = {r["name"]: r for r in base_runs or []}
    checks = []
    for run in failed:
        base = on_base.get(run["name"])
        if base_runs is None or base is None:
            kind = "base_unknown"
        elif base["conclusion"] in FAILED:
            kind = "pre_existing"
        elif base["conclusion"] == "success":
            kind = "new"
        else:
            kind = "base_unknown"
        checks.append(
            {
                "name": run["name"],
                "conclusion": run["conclusion"],
                "base": kind,
                "readable": run.get("app") == ci.ACTIONS_APP,
            }
        )
    classified = ci_record | {"failed_checks": checks}
    if checks:
        classified["base"] = (
            {"state": "read"}
            if base_runs is not None
            else {"state": "unknown", "reason": (base_reason or "unknown")[:1000]}
        )
    return classified
