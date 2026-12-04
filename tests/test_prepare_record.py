import copy
import json
from pathlib import Path

import pytest

from sdlc.prepare_record import validate_prepare_record

FIXTURE = Path(__file__).parent / "fixtures" / "records" / "prepare.valid.json"
OUTCOMES = [
    "checks_passed",
    "checks_failed",
    "checks_pending",
    "checks_unknown",
    "apply_failed",
    "check_failed",
    "no_applier_yet",
]


@pytest.fixture
def record():
    return json.loads(FIXTURE.read_text())


def unit(record, outcome):
    return next(u for u in record["units"] if u["outcome"] == outcome)


def broken(record, change):
    record = copy.deepcopy(record)
    change(record)
    return validate_prepare_record(record)


def test_valid_record_passes(record):
    assert validate_prepare_record(record) == []


def test_the_fixture_has_every_outcome(record):
    assert sorted(u["outcome"] for u in record["units"]) == sorted(OUTCOMES)


@pytest.mark.parametrize("outcome", OUTCOMES)
def test_a_record_with_each_outcome_passes(record, outcome):
    record["units"] = [unit(record, outcome)]
    assert validate_prepare_record(record) == []


def test_an_empty_run_passes(record):
    record.update(units=[], closed_prs=[], batch_prs_left_open=[])
    assert validate_prepare_record(record) == []


@pytest.mark.parametrize("outcome", ["apply_failed", "check_failed", "no_applier_yet"])
def test_a_unit_that_wasnt_delivered_needs_no_pr(record, outcome):
    assert "pr" not in unit(record, outcome)
    assert validate_prepare_record(record) == []


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "unknown outcome",
            lambda r: unit(r, "checks_passed").update(outcome="merged"),
            "is not one of",
        ),
        *[
            (
                f"{outcome} without a PR link",
                lambda r, outcome=outcome: unit(r, outcome).pop("pr"),
                "'pr' is a required property",
            )
            for outcome in OUTCOMES[:4]
        ],
        (
            "delivered unit without its CI state",
            lambda r: unit(r, "checks_passed").pop("ci"),
            "'ci' is a required property",
        ),
        (
            "outcome that isn't the CI state",
            lambda r: unit(r, "checks_passed")["ci"].update(state="pending", check_runs=[]),
            "'passed' was expected",
        ),
        (
            "unknown CI state without a reason",
            lambda r: unit(r, "checks_unknown")["ci"].pop("reason"),
            "'reason' is a required property",
        ),
        (
            "known CI state with a reason",
            lambda r: unit(r, "checks_passed")["ci"].update(reason="why"),
            "should not be valid",
        ),
        (
            "delivered unit whose check failed",
            lambda r: unit(r, "checks_passed")["check"].update(
                result="failed",
                failures=[{"kind": "lock_drift", "file": "go.sum", "detail": "drift"}],
            ),
            "'passed' was expected",
        ),
        (
            "unit that wasn't delivered and doesn't say why",
            lambda r: unit(r, "apply_failed").pop("stopped"),
            "'stopped' is a required property",
        ),
        (
            "no applier yet without the target that stopped it",
            lambda r: unit(r, "no_applier_yet")["stopped"].pop("dependency"),
            "'dependency' is a required property",
        ),
        (
            "check failed without the check",
            lambda r: unit(r, "check_failed").pop("check"),
            "'check' is a required property",
        ),
        (
            "failed check without failures",
            lambda r: unit(r, "check_failed")["check"].update(failures=[]),
            "should be non-empty",
        ),
        (
            "failure that names no dependency",
            lambda r: unit(r, "check_failed")["check"]["failures"][0].pop("dependency"),
            "'dependency' is a required property",
        ),
        (
            "agent step without its model",
            lambda r: unit(r, "check_failed")["steps"][0].pop("model"),
            "is not valid under any of the given schemas",
        ),
        (
            "agent step with a malformed prompt hash",
            lambda r: unit(r, "check_failed")["steps"][0].update(prompt_sha256="abc"),
            "is not valid under any of the given schemas",
        ),
        (
            "abbreviated scanned commit",
            lambda r: r["scan"].update(commit="064aa09"),
            "does not match",
        ),
    ],
)
def test_schema_rejects(record, description, change, expected):
    problems = broken(record, change)
    assert any(expected in p for p in problems), (description, problems)


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "timestamp without a zone",
            lambda r: r.update(prepared_at="2026-12-04T09:30:00"),
            "has no time zone",
        ),
        (
            "fork not owned by the machine account",
            lambda r: r["fork"].update(repository="someone/azure-egress-proxy"),
            "not owned by the machine account",
        ),
        (
            "PR link to another repository",
            lambda r: unit(r, "checks_passed")["pr"].update(
                url="https://github.com/someone/else/pull/101"
            ),
            "not PR 101 of alanta/azure-egress-proxy",
        ),
        (
            "duplicate unit name",
            lambda r: unit(r, "apply_failed").update(name="azure-identity"),
            "duplicate unit name",
        ),
        (
            "branch not named after its unit",
            lambda r: unit(r, "checks_passed")["branch"].update(name="sdlc/other"),
            "not sdlc/azure-identity",
        ),
        (
            "branch built on another commit",
            lambda r: unit(r, "checks_passed")["branch"].update(base="0" * 40),
            "not the scanned commit",
        ),
        (
            "branch with other targets",
            lambda r: unit(r, "checks_passed")["branch"]["targets"][0].update(version="9.9.9"),
            "not the unit's targets",
        ),
        (
            "pushed branch without a check",
            lambda r: unit(r, "checks_passed").pop("check"),
            "pushed without a check",
        ),
        (
            "unchanged branch with steps",
            lambda r: unit(r, "checks_failed")["steps"].append(
                {"kind": "applier", "changed_files": ["go.mod"]}
            ),
            "the run made a change",
        ),
        (
            "target the check didn't compare",
            lambda r: unit(r, "checks_passed")["check"].update(compared=[]),
            "wasn't compared",
        ),
        (
            "other dependency blamed that is a target",
            lambda r: unit(r, "check_failed")["check"]["failures"][0].update(
                dependency="nuget:Serilog"
            ),
            "is a target of the unit",
        ),
        (
            "workflow change without the review mark",
            lambda r: unit(r, "checks_pending")["check"].update(
                needs_review=False, review_paths=[]
            ),
            "review_paths: not the changed paths under",
        ),
        (
            "review mark that disagrees with its paths",
            lambda r: unit(r, "checks_pending")["check"].update(needs_review=False),
            "disagrees with review_paths",
        ),
        (
            "closed PR of a selected unit",
            lambda r: r["closed_prs"][0].update(unit="azure-identity"),
            "is a selected unit",
        ),
    ],
)
def test_consistency_rejects(record, description, change, expected):
    problems = broken(record, change)
    assert any(expected in p for p in problems), (description, problems)
