"""Whether the integration is releasable (integrated-release, design decision 10): each
condition alone, and pending and unknown results."""

import copy

import pytest

from sdlc import prepare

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
    assert prepare.releasable(releasable_integration()) == {"value": True, "waits_for": []}


def failed(integration, *checks):
    integration["ci"] |= {
        "state": "failed",
        "failed_checks": [
            {"name": name, "conclusion": "failure", "base": base, "readable": True}
            for name, base in checks
        ],
    }


@pytest.mark.parametrize(
    ("change", "waits"),
    [
        (
            lambda i: i.update(groups=[]),
            ["A unit on the integration: none joined it this run."],
        ),
        (
            lambda i: i["groups"].__setitem__(0, i["groups"][0] | {"unit": "integration"}),
            ["A unit on the integration: none joined it this run."],
        ),
        (
            lambda i: i.update(push={"state": "refused", "error": "moved"}),
            ["The integration's tip on the fork: its push was refused."],
        ),
        (
            lambda i: i.pop("ci"),
            ["The subject's CI on the integration's tip to pass: it is not read on it yet"],
        ),
        (
            lambda i: i["ci"].update(head="9" * 40),
            ["The subject's CI on the integration's tip to pass: it is not read on it yet"],
        ),
        (
            lambda i: i["ci"].update(state="pending", reason="A workflow run is running."),
            [
                "The subject's CI on the integration's tip to pass: it is pending: A workflow "
                "run is running."
            ],
        ),
        (
            lambda i: i["ci"].update(state="unknown", reason="No check runs."),
            ["The subject's CI on the integration's tip to pass: it is unknown: No check runs."],
        ),
        (
            lambda i: failed(i, ("Build", "new"), ("Aikido Security", "base_unknown")),
            ["The subject's CI on the integration's tip failed: Build, Aikido Security"],
        ),
        (
            lambda i: failed(i, ("Scan proxy module", "pre_existing")),
            [
                "main fails a check the factory can't fix: 'Scan proxy module' failed on the "
                "scanned commit too, and blocks the release"
            ],
        ),
        (
            lambda i: i["dry_run"].update(state="pending", outputs=[]),
            ["The release dry run on the integration's tip to pass: it is pending"],
        ),
        (
            lambda i: i["dry_run"].update(state="unknown", outputs=[], reason="unread"),
            ["The release dry run on the integration's tip to pass: it is unknown: unread"],
        ),
        (
            lambda i: i["dry_run"].update(state="failed", outputs=[]),
            ["The release dry run on the integration's tip to pass: it is failed"],
        ),
        (
            lambda i: i["dry_run"].update(head="9" * 40),
            [
                "The release dry run on the integration's tip to pass: it is passed on another "
                "commit"
            ],
        ),
        (
            lambda i: i["dry_run"].update(outputs=[]),
            [
                "The release dry run on the integration's tip to pass: it is passed, naming "
                "nothing it built"
            ],
        ),
        (
            lambda i: i.update(push={"state": "not_attempted"}),
            ["The integration's tip on the fork: its push was not attempted."],
        ),
        (
            lambda i: i.update(push={"state": "failed", "error": "no"}),
            ["The integration's tip on the fork: its push was failed."],
        ),
    ],
)
def test_each_condition_alone_keeps_it_unreleasable(change, waits):
    integration = releasable_integration()
    change(integration)
    assert prepare.releasable(integration) == {"value": False, "waits_for": waits}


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
    assert prepare.releasable(releasable_integration(), release_ci) == {
        "value": False,
        "waits_for": ["The release PR's CI on the subject failed on the integration's tip: Build"],
    }
    # Unreadable alone, or on another commit, it is the maintainer's.
    release_ci["failed_checks"].pop(0)
    assert prepare.releasable(releasable_integration(), release_ci)["value"] is True
    release_ci["failed_checks"][0]["readable"] = True
    release_ci["head"] = "9" * 40
    assert prepare.releasable(releasable_integration(), release_ci)["value"] is True
