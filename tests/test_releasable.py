"""Whether the integration is releasable (integrated-release, design decision 10): each
condition alone, and pending and unknown results."""

import copy

import pytest

from sdlc import ci, prepare

STAGES = ("unit", "push", "ci", "dry_run", "release_ci")

TIP = "5" * 40


def releasable_integration():
    """An integration with one unit, its tip on the fork, CI passed and the dry run too."""
    return {
        "tip": TIP,
        "groups": [{"unit": "go-proxy", "top": TIP, "commits": 1, "repair": False}],
        "push": {"state": "not_needed"},
        "ci": {
            "state": "passed",
            "head": TIP,
            "check_runs": [{"name": "Build", "status": "completed", "conclusion": "success"}],
            "failed_checks": [],
        },
        "dry_run": {
            "state": "passed",
            "head": TIP,
            "dispatched": False,
            "outputs": ["binaries", "images"],
            "run": "https://github.com/alanta-factory/demo/actions/runs/7",
        },
    }


def test_an_integration_meeting_every_condition_is_releasable():
    found = prepare.releasable(releasable_integration())
    assert (found["value"], found["waits_for"]) == (True, [])
    assert found["stages"] == [
        {"stage": "unit", "state": "passed"},
        {"stage": "push", "state": "not_needed"},
        {"stage": "ci", "state": "passed"},
        {"stage": "dry_run", "state": "passed"},
    ]


def failed(integration, *checks):
    integration["ci"] |= {
        "state": "failed",
        "failed_checks": [
            {"name": name, "conclusion": "failure", "base": base, "readable": True}
            for name, base in checks
        ],
    }


NO_RUNS = {"state": "unknown", "check_runs": [], "failed_checks": [], "reason": ci.NO_RUNS}
NOT_READ = "The subject's CI on the integration's tip to pass: it is not read on it yet"
NO_UNIT = "A unit on the integration: none joined it this run."


def guard_unknown(integration):
    integration.update(push={"state": "not_attempted"}, guard={"state": "unknown"})


@pytest.mark.parametrize(
    ("change", "waits", "name", "state"),
    [
        (lambda i: i.update(groups=[]), [NO_UNIT], "unit", "not_needed"),
        (
            lambda i: i["groups"].__setitem__(0, i["groups"][0] | {"unit": "integration"}),
            [NO_UNIT],
            "unit",
            "not_needed",
        ),
        (
            lambda i: i.update(push={"state": "refused", "error": "moved"}),
            ["The integration's tip on the fork: its push was refused."],
            "push",
            "failed",
        ),
        (
            lambda i: i.update(push={"state": "not_attempted"}),
            ["The integration's tip on the fork: its push was not attempted."],
            "push",
            "failed",
        ),
        (
            guard_unknown,
            ["The integration's tip on the fork: its push was not attempted."],
            "push",
            "unknown",
        ),
        (
            lambda i: i.update(push={"state": "failed", "error": "no"}),
            ["The integration's tip on the fork: its push was failed."],
            "push",
            "failed",
        ),
        (
            lambda i: i.update(push={"state": "left", "reason": "held back"}),
            ["The integration's tip on the fork: its push was left."],
            "push",
            "failed",
        ),
        (lambda i: i.pop("ci"), [NOT_READ], "ci", "unknown"),
        (lambda i: i["ci"].update(head="9" * 40), [NOT_READ], "ci", "unknown"),
        # Not read on the tip: CI runs on it again once the tip or sdlc/base was pushed.
        (lambda i: i.update(push={"state": "pushed"}) or i.pop("ci"), [NOT_READ], "ci", "pending"),
        (
            lambda i: i.update(base_branch={"state": "pushed"}) or i.pop("ci"),
            [NOT_READ],
            "ci",
            "pending",
        ),
        (
            lambda i: i["ci"].update(state="pending", reason="A workflow run is running."),
            [
                "The subject's CI on the integration's tip to pass: it is pending: A workflow "
                "run is running."
            ],
            "ci",
            "pending",
        ),
        (
            lambda i: i["ci"].update(NO_RUNS),
            [f"The subject's CI on the integration's tip to pass: it is unknown: {ci.NO_RUNS}"],
            "ci",
            "not_started",
        ),
        (
            lambda i: i["ci"].update(state="unknown", reason="No check runs."),
            ["The subject's CI on the integration's tip to pass: it is unknown: No check runs."],
            "ci",
            "unknown",
        ),
        (
            lambda i: failed(i, ("Build", "new"), ("Aikido Security", "base_unknown")),
            ["The subject's CI on the integration's tip failed: Build, Aikido Security"],
            "ci",
            "failed",
        ),
        # A check main fails too blocks the release: the dry run is never dispatched.
        (
            lambda i: failed(i, ("Scan proxy module", "pre_existing")),
            [
                "main fails a check the factory can't fix: 'Scan proxy module' failed on the "
                "scanned commit too, and blocks the release"
            ],
            "ci",
            "failed",
        ),
        (
            lambda i: i["dry_run"].update(state="pending", outputs=[]),
            ["The release dry run on the integration's tip to pass: it is pending"],
            "dry_run",
            "pending",
        ),
        (
            lambda i: i.update(
                dry_run={"state": "pending", "head": TIP, "dispatched": True, "outputs": []}
            ),
            ["The release dry run on the integration's tip to pass: it is pending"],
            "dry_run",
            "not_started",
        ),
        (
            lambda i: i["dry_run"].update(state="not_started", outputs=[], reason="CI pends"),
            ["The release dry run on the integration's tip to pass: it is not started: CI pends"],
            "dry_run",
            "pending",
        ),
        (
            lambda i: i["dry_run"].update(state="unknown", outputs=[], reason="unread"),
            ["The release dry run on the integration's tip to pass: it is unknown: unread"],
            "dry_run",
            "unknown",
        ),
        (
            lambda i: i["dry_run"].update(state="failed", outputs=[]),
            ["The release dry run on the integration's tip to pass: it is failed"],
            "dry_run",
            "failed",
        ),
        (
            lambda i: i["dry_run"].update(head="9" * 40),
            [
                "The release dry run on the integration's tip to pass: it is passed on another "
                "commit"
            ],
            "dry_run",
            "unknown",
        ),
        (
            lambda i: i["dry_run"].update(outputs=[]),
            [
                "The release dry run on the integration's tip to pass: it is passed, naming "
                "nothing it built"
            ],
            "dry_run",
            "unknown",
        ),
    ],
)
def test_each_condition_alone_keeps_it_unreleasable_with_its_stage_state(
    change, waits, name, state
):
    integration = releasable_integration()
    change(integration)
    found = prepare.releasable(integration)
    assert (found["value"], found["waits_for"]) == (False, waits)
    assert next(s for s in found["stages"] if s["stage"] == name)["state"] == state
    assert [s["stage"] for s in found["stages"]] == list(STAGES)[: len(found["stages"])]


def test_the_forks_ci_awaiting_approval_says_so():
    integration = releasable_integration()
    integration["ci"] |= {"state": "pending", "awaiting_approval": True, "reason": "approve"}
    found = prepare.releasable(integration)
    assert found["stages"][2] == {"stage": "ci", "state": "pending", "awaiting_approval": True}


def test_a_blocking_failure_is_listed_with_a_new_one_and_the_dry_run():
    integration = releasable_integration()
    failed(integration, ("Scan proxy module", "pre_existing"), ("Build", "new"))
    integration["dry_run"] = {"state": "not_started", "dispatched": False, "outputs": []}
    integration["dry_run"]["reason"] = "CI hasn't passed"
    waits = prepare.releasable(copy.deepcopy(integration))["waits_for"]
    assert len(waits) == 3 and "blocks the release" in waits[0]
    assert waits[1].endswith("failed: Build") and "not started: CI hasn't passed" in waits[2]


def test_a_readable_failure_on_the_release_prs_ci_for_the_tip_counts_against_it():
    release_ci = {
        "state": "failed",
        "head": TIP,
        "check_runs": [],
        "failed_checks": [
            {"name": "Build", "conclusion": "failure", "base": "new", "readable": True},
            {"name": "Aikido Security", "conclusion": "failure", "base": "new", "readable": False},
        ],
    }
    found = prepare.releasable(releasable_integration(), release_ci)
    assert (found["value"], found["waits_for"]) == (
        False,
        ["The release PR's CI on the subject failed on the integration's tip: Build"],
    )
    # Unreadable alone, or on another commit, it is the maintainer's.
    release_ci["failed_checks"].pop(0)
    assert prepare.releasable(releasable_integration(), release_ci)["value"] is True
    release_ci["failed_checks"][0]["readable"] = True
    release_ci["head"] = "9" * 40
    assert prepare.releasable(releasable_integration(), release_ci)["value"] is True


def test_no_stage_is_checked_after_a_missing_unit_or_a_push_that_failed():
    integration = releasable_integration()
    integration["groups"] = []
    assert [s["stage"] for s in prepare.releasable(integration)["stages"]] == ["unit"]
    integration = releasable_integration()
    integration["push"] = {"state": "failed", "error": "no"}
    assert [s["stage"] for s in prepare.releasable(integration)["stages"]] == ["unit", "push"]


def release_ci(**fields):
    return {"state": "passed", "head": TIP, "check_runs": [], "failed_checks": []} | fields


@pytest.mark.parametrize(
    ("read", "state", "value"),
    [
        (release_ci(), {"state": "passed"}, True),
        (release_ci(state="pending", reason="running"), {"state": "pending"}, True),
        (
            release_ci(state="pending", awaiting_approval=True, reason="approve"),
            {"state": "pending", "awaiting_approval": True},
            True,
        ),
        (release_ci(**NO_RUNS), {"state": "not_started"}, True),
        (release_ci(state="unknown", reason="unread"), {"state": "unknown"}, True),
        (
            release_ci(
                state="failed",
                failed_checks=[
                    {"name": "Build", "conclusion": "failure", "base": "new", "readable": True}
                ],
            ),
            {"state": "failed"},
            False,
        ),
        # Unreadable, it fails the stage, but the release is the maintainer's to judge.
        (
            release_ci(
                state="failed",
                failed_checks=[
                    {"name": "Aikido", "conclusion": "failure", "base": "new", "readable": False}
                ],
            ),
            {"state": "failed"},
            True,
        ),
    ],
)
def test_the_release_prs_ci_on_the_tip_has_its_stage_state(read, state, value):
    found = prepare.releasable(releasable_integration(), read)
    assert found["stages"][-1] == {"stage": "release_ci"} | state
    assert found["value"] is value


def test_the_release_prs_ci_on_another_commit_is_no_stage():
    found = prepare.releasable(releasable_integration(), release_ci(head="9" * 40))
    assert [s["stage"] for s in found["stages"]][-1] == "dry_run"
