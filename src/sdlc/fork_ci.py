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
from collections import Counter
from dataclasses import dataclass
from typing import Any, TypeGuard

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
# A base's run that says main fails the check; a cancelled one says nothing of main.
BASE_FAILED = ("failure", "timed_out")
PENDING = ("queued", "in_progress", "waiting", "requested", "pending")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
# A workflow run's page.
RUN_URL = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/actions/runs/[0-9]+$")


@dataclass(frozen=True)
class WorkflowRun:
    """A workflow run as GitHub lists it, as far as CI and the dry run need it."""

    id: int
    path: str
    event: str
    branch: str | None
    status: str
    conclusion: str | None
    suite: int | None
    url: str


def workflow_runs(repository: str, head: str, token: str, *, get: ci.Get) -> list[WorkflowRun]:
    """The workflow runs of any workflow and event on the commit. Raises Unavailable."""
    if not _COMMIT.match(head):
        raise Unavailable(f"{head!r} isn't a commit SHA.")
    query = urllib.parse.urlencode({"head_sha": head, "per_page": 100})
    url = f"{API}/repos/{repository}/actions/runs?{query}"
    runs = []
    totals: list[int] = []
    ids: list[int | None] = []
    for run in ci.pages(
        get, url, token, "workflow runs", ACTIONS_PERMISSION, "workflow_runs", totals
    ):
        if not isinstance(run, dict):
            raise Unavailable("GitHub's answer has a workflow run that isn't understood.")
        number, path, status = run.get("id"), run.get("path"), run.get("status")
        event, branch = run.get("event"), run.get("head_branch")
        conclusion, suite = run.get("conclusion"), run.get("check_suite_id")
        link = run.get("html_url")
        if not (
            _id(number)
            and isinstance(path, str)
            and isinstance(event, str)
            and (branch is None or isinstance(branch, str))
            and isinstance(status, str)
            and status
            and (conclusion is None or isinstance(conclusion, str))
            and (suite is None or _id(suite))
            and isinstance(link, str)
            and RUN_URL.match(link)
        ):
            raise Unavailable("GitHub's answer has a workflow run that isn't understood.")
        ids.append(number)
        if run.get("head_sha") != head:
            continue  # GitHub filters on it; another commit's run isn't this one's
        runs.append(WorkflowRun(number, path, event, branch, status, conclusion, suite, link))
    ci.complete(totals, ids, "workflow runs")
    return runs


def _id(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def read_ci(
    repository: str, head: str, token: str, *, get: ci.Get
) -> tuple[dict, list, list[WorkflowRun]]:
    """The record's `ci` of a commit on the fork, without its failed checks' classes, its check
    runs as read (`ci.read`), and the commit's workflow runs. CI is the latest check run of
    each name, apart from the runs of a dispatched workflow, and is pending while a workflow
    run that isn't a dispatch hasn't completed, since its later jobs have no check runs yet.
    Unknown, with the reason, when the workflow runs can't be read, or a dispatched one names
    no check suite: CI's runs can't then be told from its."""
    try:
        runs = workflow_runs(repository, head, token, get=get)
    except Unavailable as error:
        reason = f"The commit's workflow runs couldn't be read: {error}"
        return {"state": "unknown", "head": head, "check_runs": [], "reason": reason}, [], []
    dispatched = [r for r in runs if r.event == DISPATCH]
    if any(r.suite is None for r in dispatched):
        reason = "A dispatched workflow run names no check suite, so CI's runs can't be told apart."
        return {"state": "unknown", "head": head, "check_runs": [], "reason": reason}, [], runs
    apart = frozenset(r.suite for r in dispatched if r.suite is not None)
    running = any(r.event != DISPATCH and r.status != "completed" for r in runs)
    found, read = ci.read(
        repository, head, token, get=get, apart=apart, latest=True, running=running
    )
    return found, read, runs


def release_run(runs: list[WorkflowRun], branch: str) -> WorkflowRun | None:
    """The latest run of release.yml dispatched on `branch` among a commit's workflow runs."""
    releases = [r for r in runs if r.path == RELEASE and r.event == DISPATCH and r.branch == branch]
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
    ids: list[int | None] = []
    for job in ci.pages(get, url, token, "jobs", ACTIONS_PERMISSION, "jobs", totals):
        name = job.get("name") if isinstance(job, dict) else None
        conclusion = job.get("conclusion") if isinstance(job, dict) else None
        if not isinstance(name, str) or not (conclusion is None or isinstance(conclusion, str)):
            raise Unavailable("GitHub's answer has a job that isn't understood.")
        number = job.get("id")
        ids.append(number if _id(number) else None)
        if conclusion != "success":
            continue
        if name == BINARIES_JOB:
            built.add("binaries")
        elif name.startswith(IMAGE_JOBS):
            built.add("images")
    ci.complete(totals, ids, "jobs")
    return sorted(built)


def base_runs(subject: str, commit: str, token: str, *, get: ci.Get) -> list[dict[str, Any]]:
    """The scanned commit's CI on the subject, to classify the integration's failed checks
    against (design decision 9): the latest check run of each name, read with the read-only
    token. Raises Unavailable."""
    if not token:
        raise Unavailable("No read-only token; reading check runs needs one.")
    runs = ci._read_runs(subject, commit, token, get)
    names = Counter(r["name"] for r in runs)
    if any(r["id"] is None and names[r["name"]] > 1 for r in runs):
        raise Unavailable("A check name has several runs, one without an id.")
    return ci.latest_per_name(runs)


def _same_app(run: dict[str, Any], base: dict[str, Any]) -> bool:
    """Whether a check run and the base's run of the same name may be the same check: of the
    same app, where both name one."""
    return run.get("app") is None or base.get("app") is None or run["app"] == base["app"]


# The groups of the integration's failed checks (decision 9): the repair reads the first.
REPAIRABLE = "new or base unknown"
PRE_EXISTING = "pre-existing on the scanned commit"
UNREADABLE = "unreadable"
GROUPS = (REPAIRABLE, PRE_EXISTING, UNREADABLE)


def group_of(failed_check: dict[str, Any]) -> str:
    """The group of a classified failed check: pre-existing, else readable or not."""
    if failed_check["base"] == "pre_existing":
        return PRE_EXISTING
    return REPAIRABLE if failed_check["readable"] else UNREADABLE


def repairable(ci_record: dict[str, Any] | None) -> list[str]:
    """The failed checks the integration's repair gets the output of: readable, and new or
    base unknown."""
    if ci_record is None:
        return []
    return [c["name"] for c in ci_record.get("failed_checks", []) if group_of(c) == REPAIRABLE]


def repair_unknown(integration: dict[str, Any]) -> bool:
    """Whether a run couldn't establish if the integration, as its record has it, needs a repair:
    its CI is neither passed nor failed, or it failed on a check a repair may fix, yet no repair
    is recorded and no search is known to have taken over, as when whether one is under way
    couldn't be read."""
    if not integration["groups"] or "repair" in integration:
        return False
    ci_record = integration.get("ci", {})
    if ci_record.get("state") != "failed":
        return ci_record.get("state") != "passed"
    searching = integration.get("search", {}).get("state", "unknown") != "unknown"
    return bool(repairable(ci_record)) and not searching


def blocking(ci_record: dict[str, Any] | None) -> list[str]:
    """The failed checks that main already fails, which block the release and need the
    maintainer (design decision 9): ADR-0003 has no category for them, so they are listed from
    the CI's classes rather than as escalations."""
    return [
        c["name"] for c in (ci_record or {}).get("failed_checks", []) if c["base"] == "pre_existing"
    ]


def blocking_text(name: str) -> str:
    """How a check main already fails is named, in the record and the report."""
    return f"main fails a check the factory can't fix: {name!r} failed on the scanned commit too"


def classify(
    ci_record: dict[str, Any], base_runs: list[dict[str, Any]] | None, base_reason: str = ""
) -> dict[str, Any]:
    """The `ci` record with each failed check classified (design decision 9): against the
    scanned commit's CI on the subject, `base_runs` (the latest run of each name), as
    `pre_existing` when the same-named check of the same app failed there (`failure` or
    `timed_out`: a cancelled run says nothing of main), `new` when it succeeded there, and
    `base_unknown` otherwise, as every one is when the base's CI couldn't be read (`base_runs`
    None, with `base_reason`); and as readable when it is a GitHub Actions run, whose output
    the system can read."""
    failed = [r for r in ci_record["check_runs"] if r["conclusion"] in FAILED]
    on_base = {r["name"]: r for r in base_runs or []}
    checks = []
    for run in failed:
        base = on_base.get(run["name"])
        if base_runs is None or base is None or not _same_app(run, base):
            kind = "base_unknown"
        elif base["conclusion"] in BASE_FAILED:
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
