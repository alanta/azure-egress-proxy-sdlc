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
    "delivery_failed",
    "already_attempted",
    "deferred",
    "closed_by_maintainer",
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


@pytest.mark.parametrize(
    "closing", [{"state": "not_done"}, {"state": "done", "reason": "x"}, {"state": "maybe"}]
)
def test_closing_says_why_exactly_when_it_wasnt_done(record, closing):
    record.update(closing=closing, closed_prs=[], batch_prs_left_open=[], prs_not_closed=[])
    assert validate_prepare_record(record) != []


@pytest.mark.parametrize(
    ("directive", "old", "new"),
    [
        ("go", "1.25.14", "1.26.0"),
        ("go", "1.9.0", "1.10"),  # Go's order, where a string comparison says otherwise
        ("go", "1.26", "1.26rc1"),
        ("toolchain", None, "go1.26.0"),
        ("toolchain", "go1.26rc2", "go1.26.0"),
    ],
)
def test_a_go_directive_raise_in_gos_order_passes(record, directive, old, new):
    raised = unit(record, "checks_failed")["check"]["directive_raises"][0]
    raised.update(directive=directive, to=new, **{"from": old})
    assert validate_prepare_record(record) == []


def test_a_toolchain_removed_as_go_reaches_it_passes(record):
    # The reproduced case: go mod tidy raises go to 1.24.0 and drops toolchain go1.22.3.
    raises = unit(record, "checks_failed")["check"]["directive_raises"]
    raises[0].update({"from": "1.21.0", "to": "1.24.0"})
    raises.append({"file": "go.mod", "directive": "toolchain", "from": "go1.22.3", "to": None})
    assert validate_prepare_record(record) == []
    # The go raise may come after the removal in the list.
    raises.reverse()
    assert validate_prepare_record(record) == []


@pytest.mark.parametrize(
    ("removed", "go_to", "problem"),
    [
        (
            {"directive": "toolchain", "from": "go1.24.1", "to": None},
            "1.24.0",
            "needs the go directive of 'go.mod' raised to at least the toolchain",
        ),
        (
            {"directive": "toolchain", "from": "go1.24.0", "to": None},
            "1.24",
            "needs the go directive of 'go.mod' raised to at least the toolchain",
        ),
        (
            {"directive": "toolchain", "from": "go1.24.0-custom", "to": None},
            "1.24.0",
            "not a toolchain directive's version in Go's order",
        ),
        (
            {"directive": "toolchain", "from": None, "to": None},
            "1.24.0",
            "None is not of type 'string'",
        ),
    ],
)
def test_a_toolchain_removal_go_doesnt_reach_fails(record, removed, go_to, problem):
    raises = unit(record, "checks_failed")["check"]["directive_raises"]
    raises[0].update({"from": "1.21.0", "to": go_to})
    raises.append({"file": "go.mod"} | removed)
    assert any(problem in p for p in validate_prepare_record(record))


def test_a_removal_needs_a_go_raise_in_the_same_file(record):
    raises = unit(record, "checks_failed")["check"]["directive_raises"]
    raises[0].update(directive="toolchain", to=None, **{"from": "go1.22.3"})
    assert any(
        "needs the go directive of 'go.mod' raised" in p for p in validate_prepare_record(record)
    )


def test_only_a_toolchain_line_may_be_removed(record):
    raises = unit(record, "checks_failed")["check"]["directive_raises"]
    raises[0].update(to=None)
    assert any("None is not of type 'string'" in p for p in validate_prepare_record(record))


def test_an_empty_run_passes(record):
    record.update(units=[], closed_prs=[], batch_prs_left_open=[], prs_not_closed=[])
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
            "delivered unit without its check",
            lambda r: unit(r, "checks_passed").pop("check"),
            "'check' is a required property",
        ),
        (
            "CI state without a PR",
            lambda r: unit(r, "check_failed").update(ci=unit(r, "checks_passed")["ci"]),
            "'pr' is a dependency of 'ci'",
        ),
        (
            "abbreviated CI head",
            lambda r: unit(r, "checks_passed")["ci"].update(head="1111111"),
            "does not match",
        ),
        (
            "agent step without its image",
            lambda r: unit(r, "check_failed")["steps"][0].pop("image"),
            "is not valid under any of the given schemas",
        ),
        (
            "agent image not pinned by digest",
            lambda r: unit(r, "check_failed")["steps"][0].update(image="sdlc-agent:latest"),
            "is not valid under any of the given schemas",
        ),
        (
            "agent step without its Claude Code version",
            lambda r: unit(r, "check_failed")["steps"][0].pop("claude_code_version"),
            "is not valid under any of the given schemas",
        ),
        (
            "agent result that is neither a summary nor an error",
            lambda r: unit(r, "check_failed")["steps"][0].update(result={"turns": 3}),
            "is not valid under any of the given schemas",
        ),
        (
            "step without this_run",
            lambda r: unit(r, "checks_passed")["steps"][0].pop("this_run"),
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


def pushed_branch(record, name):
    targets = unit_named(record, name)["targets"]
    return {
        "name": f"sdlc/{name}",
        "base": record["scan"]["commit"],
        "targets": targets,
        "repair": False,
        "state": "pushed",
    }


def unit_named(record, name):
    return next(u for u in record["units"] if u["name"] == name)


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
            "unchanged delivered branch with a step of this run",
            lambda r: unit(r, "checks_failed")["steps"][1].update(this_run=True),
            "yet this run's change passed",
        ),
        (
            "pushed branch with no step of this run",
            lambda r: unit(r, "checks_passed")["steps"][0].update(this_run=False),
            "yet this run made no change",
        ),
        (
            "pushed branch of a unit that wasn't delivered",
            lambda r: unit(r, "check_failed").update(branch=pushed_branch(r, "serilog")),
            "yet it wasn't delivered",
        ),
        (
            "earlier step after a step of this run",
            lambda r: unit(r, "checks_pending")["steps"].reverse(),
            "an earlier step follows",
        ),
        (
            "a repair with nothing before it",
            lambda r: unit(r, "checks_pending")["steps"].pop(0),
            "nothing before it to repair",
        ),
        (
            "two applies",
            lambda r: unit(r, "checks_failed")["steps"][1].update(role="apply"),
            "more than one apply",
        ),
        (
            "two applier steps",
            lambda r: unit(r, "checks_failed")["steps"].insert(
                1, {"kind": "applier", "this_run": False, "changed_files": []}
            ),
            "more than one apply",
        ),
        (
            "a rebuild that lists earlier steps",
            lambda r: unit(r, "checks_pending")["steps"][1].update(role="apply"),
            "yet it lists earlier steps",
        ),
        (
            "two repairs",
            lambda r: unit(r, "checks_pending")["steps"][0].update(role="repair"),
            "more than one repair",
        ),
        (
            "repair flag without a repair step",
            lambda r: unit(r, "checks_pending")["branch"].update(repair=False),
            "branch.repair: disagrees with the steps",
        ),
        (
            "repair step without the repair flag",
            lambda r: unit(r, "checks_passed")["steps"].append(
                {**unit(r, "checks_pending")["steps"][1], "changed_files": []}
            ),
            "branch.repair: disagrees with the steps",
        ),
        (
            "check failed with no change made this run",
            lambda r: unit(r, "check_failed")["steps"][0].update(this_run=False),
            "yet this run made no change",
        ),
        (
            "no applier yet, yet a step this run",
            lambda r: unit(r, "no_applier_yet")["steps"].append(
                {"kind": "applier", "this_run": True, "changed_files": []}
            ),
            "yet this run took a step",
        ),
        (
            "stopped by a dependency that isn't a target",
            lambda r: unit(r, "no_applier_yet")["stopped"].update(dependency="nuget:Other"),
            "stopped.dependency: not a target",
        ),
        (
            "changed paths that aren't the steps' files",
            lambda r: unit(r, "check_failed")["check"]["changed_paths"].append("go.mod"),
            "no step changed 'go.mod'",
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
            "review_paths: not the changed paths that need review",
        ),
        (
            "review mark that disagrees with its paths",
            lambda r: unit(r, "checks_pending")["check"].update(needs_review=False),
            "disagrees with review_paths",
        ),
        (
            "Go directive raise without the review mark",
            lambda r: unit(r, "checks_failed")["check"].update(needs_review=False),
            "disagrees with review_paths and directive_raises",
        ),
        (
            "Go directive raise that lowers it",
            lambda r: unit(r, "checks_failed")["check"]["directive_raises"][0].update(
                {"from": "1.26.0", "to": "1.26"}
            ),
            "'1.26.0' to '1.26' isn't a raise",
        ),
        (
            "go directive raise from no go line",
            lambda r: unit(r, "checks_failed")["check"]["directive_raises"][0].update(
                {"from": None}
            ),
            "None is not of type 'string'",
        ),
        (
            "raise of a directive Go's tooling doesn't raise",
            lambda r: unit(r, "checks_failed")["check"]["directive_raises"][0].update(
                directive="godebug"
            ),
            "is not one of",
        ),
        (
            "Go directive raise to a version Go doesn't order",
            lambda r: unit(r, "checks_failed")["check"]["directive_raises"][0].update(to="1.26.x"),
            "not a go directive's version in Go's order",
        ),
        (
            "toolchain raise without go in front",
            lambda r: unit(r, "checks_failed")["check"]["directive_raises"][0].update(
                directive="toolchain", to="1.26.0", **{"from": None}
            ),
            "not a toolchain directive's version in Go's order",
        ),
        (
            "Go directive raise of a file that didn't change",
            lambda r: unit(r, "checks_failed")["check"]["directive_raises"][0].update(
                file="proxy/go.mod"
            ),
            "isn't a changed go.mod",
        ),
        (
            "Go directive raise listed twice",
            lambda r: unit(r, "checks_failed")["check"]["directive_raises"].append(
                dict(unit(r, "checks_failed")["check"]["directive_raises"][0])
            ),
            "is listed twice",
        ),
        (
            "closed PR of a selected unit",
            lambda r: r["closed_prs"][0].update(unit="azure-identity"),
            "is a selected unit",
        ),
        (
            "PR left open of a selected unit",
            lambda r: r["prs_not_closed"][0].update(unit="azure-identity"),
            "is a selected unit",
        ),
        (
            "PRs listed when closing wasn't done",
            lambda r: r.update(closing={"state": "not_done", "reason": "no list"}),
            "yet closing says it wasn't done",
        ),
    ],
)
def test_consistency_rejects(record, description, change, expected):
    problems = broken(record, change)
    assert any(expected in p for p in problems), (description, problems)


def test_the_fork_owner_is_compared_without_case(record):
    record["fork"]["repository"] = "Alanta-SDLC-Bot/azure-egress-proxy"
    assert validate_prepare_record(record) == []


def test_an_errored_agent_step_records_the_error(record):
    unit(record, "check_failed")["steps"][0]["result"] = {"error": "no JSON result: exit 137"}
    assert validate_prepare_record(record) == []


def test_a_repaired_unit_lists_the_earlier_apply_and_this_runs_repair(record):
    steps = unit(record, "checks_pending")["steps"]
    assert [(s["role"], s["this_run"]) for s in steps] == [("apply", False), ("repair", True)]
    assert unit(record, "checks_pending")["branch"]["repair"] is True


def unrepaired(r):
    """The checks_failed unit as delivered before any repair: its applier step only."""
    failed = unit(r, "checks_failed")
    failed["branch"]["repair"] = False
    failed["steps"].pop()
    failed["check"]["changed_paths"] = ["go.mod", "go.sum"]
    return failed


def repair_step(record, **changes):
    step = {**unit(record, "checks_pending")["steps"][1], "changed_files": ["go.sum"]}
    return step | changes


TRIED = {"failed_checks": [{"name": "test", "conclusion": "failure"}], "output": "unavailable"}


def failed_repair(r, **changes):
    """This run's repair of the unrepaired unit failed its check; its marker was pushed."""
    failed = unrepaired(r)
    failed["steps"].append(repair_step(r, failed="check_failed", changed_files=[]))
    failed["branch"] |= {"repair": True, "state": "marked"}
    failed["marker"] = {"state": "pushed"}
    failed["repair"] = {
        "state": "failed",
        "detail": "the repaired change failed its check",
        "check": failed["check"]
        | {
            "result": "failed",
            "failures": [
                {
                    "kind": "other_dependency_changed",
                    "dependency": "go:golang.org/x/net",
                    "detail": "v0.30.0 became v0.31.0",
                }
            ],
        },
        **TRIED,
    } | changes
    return failed


def test_a_failed_repair_is_remembered_on_top_of_the_delivered_change(record):
    assert broken(record, failed_repair) == []


def test_a_repair_that_may_be_transient_leaves_the_branch_as_delivered(record):
    def transient(r):
        failed = unrepaired(r)
        failed["steps"].append(repair_step(r, changed_files=[]))
        failed["repair"] = {"state": "not_remembered", "detail": "the sandbox failed", **TRIED}

    assert broken(record, transient) == []


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "an outcome other than the failed CI",
            lambda r: failed_repair(r).update(
                outcome="checks_unknown",
                ci={"state": "unknown", "head": "1" * 40, "check_runs": [], "reason": "x"},
            ),
            "outcome: not what its failed attempt says",
        ),
        (
            "no marker said",
            lambda r: failed_repair(r).pop("marker"),
            "marker: only and always for a failed attempt of this run",
        ),
        (
            "a step that didn't fail",
            lambda r: failed_repair(r)["steps"][-1].pop("failed"),
            "it failed, yet its step doesn't say so",
        ),
        (
            "other failed checks than CI shows",
            lambda r: failed_repair(r, failed_checks=[{"name": "build", "conclusion": "failure"}]),
            "not the failed checks CI shows",
        ),
        (
            "a second repair",
            lambda r: unit(r, "checks_failed")["steps"].append(repair_step(r)),
            "more than one repair",
        ),
        (
            "a repair the record doesn't explain",
            lambda r: unit(r, "checks_pending").pop("repair"),
            "this run repaired the change, yet says nothing of it",
        ),
        (
            "a repair said to have run, without its step",
            lambda r: unrepaired(r).update(
                repair={"state": "not_remembered", "detail": "x", **TRIED}
            ),
            "but this run's steps say otherwise",
        ),
        (
            "a deferred repair on a branch that has one",
            lambda r: unit(r, "checks_failed").update(repair={"state": "deferred", "detail": "x"}),
            "no repair was made, yet the steps list one",
        ),
        (
            "a passed repair that wasn't pushed",
            lambda r: unit(r, "checks_pending")["delivery"].update(push="not_needed"),
            "the repaired change wasn't pushed or tried",
        ),
        (
            "a repair of a unit that wasn't delivered",
            lambda r: unit(r, "deferred").update(repair={"state": "deferred", "detail": "x"}),
            "only a delivered change is repaired",
        ),
    ],
)
def test_consistency_rejects_a_repair(record, description, change, expected):
    assert any(expected in p for p in broken(record, change)), description


@pytest.mark.parametrize(
    "repair",
    [
        {"state": "passed", "detail": "x", **TRIED},
        {"state": "passed"},
        {"state": "failed", "detail": "x"},
        {"state": "deferred", "detail": "x", **TRIED},
        {"state": "not_run"},
        {
            "state": "failed",
            "detail": "x",
            "output": "maybe",
            "failed_checks": TRIED["failed_checks"],
        },
        {
            "state": "passed",
            "output": "read",
            "failed_checks": [{"name": "x", "conclusion": "success"}],
        },
    ],
)
def test_schema_rejects_a_repair(record, repair):
    assert broken(record, lambda r: unit(r, "checks_pending").update(repair=repair)) != []


@pytest.mark.parametrize("outcome", ["apply_failed", "check_failed"])
def test_a_failed_rebuild_leaves_an_older_branch_and_its_pr(record, outcome):
    stale = unit(record, outcome)
    stale["branch"] = {
        "name": f"sdlc/{stale['name']}",
        "base": "2" * 40,
        "targets": [{**stale["targets"][0], "version": "0.0.1"}],
        "repair": False,
        "state": "unchanged",
    }
    stale["pr"] = {"number": 7, "url": "https://github.com/alanta/azure-egress-proxy/pull/7"}
    if "marker" in stale:  # an agent attempt keeps the PR's change, and pushes no marker
        stale["marker"] = {"state": "not_pushed", "detail": "the unit has an open PR"}
    assert validate_prepare_record(record) == []


def failed_attempt(record):
    return unit(record, "check_failed")


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "a failed attempt without its marker",
            lambda r: failed_attempt(r).pop("marker"),
            "marker: only and always for a failed attempt of this run",
        ),
        (
            "a marker without a failed attempt",
            lambda r: unit(r, "apply_failed").update(marker={"state": "failed", "detail": "x"}),
            "marker: only and always for a failed attempt of this run",
        ),
        (
            "a failed attempt whose outcome disagrees",
            lambda r: failed_attempt(r)["steps"][0].update(failed="refused"),
            "outcome: not what its failed attempt says",
        ),
        (
            "a marked branch whose marker wasn't pushed",
            lambda r: failed_attempt(r).update(marker={"state": "failed", "detail": "x"}),
            "marked only and always when its marker is pushed",
        ),
        (
            "a marker on another commit",
            lambda r: failed_attempt(r)["branch"].update(base="2" * 40),
            "a marker is pushed on the scanned commit and targets",
        ),
        (
            "a failed attempt before another step",
            lambda r: unit(r, "checks_pending")["steps"][0].update(failed="refused"),
            "a failed attempt isn't the last step",
        ),
        (
            "already attempted without a marker",
            lambda r: unit(r, "already_attempted")["steps"][0].pop("failed"),
            "already attempted, yet it keeps no marker",
        ),
        (
            "already attempted on another commit",
            lambda r: unit(r, "already_attempted")["branch"].update(base="2" * 40),
            "already attempted, yet it keeps no marker",
        ),
        (
            "a deferred unit with a step of this run",
            lambda r: unit(r, "deferred")["steps"].append(failed_attempt(r)["steps"][0]),
            "it is deferred, yet this run took a step",
        ),
    ],
)
def test_consistency_rejects_a_failed_attempt(record, description, change, expected):
    problems = broken(record, change)
    assert any(expected in p for p in problems), problems


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda r: failed_attempt(r)["steps"][0].update(failed="it broke"), "failed"),
        (lambda r: unit(r, "apply_failed")["stopped"].update(detail="x" * 1001), "detail"),
        (lambda r: failed_attempt(r).update(marker={"state": "not_pushed"}), "marker"),
        (lambda r: unit(r, "deferred").update(check=failed_attempt(r)["check"]), ""),
    ],
)
def test_schema_rejects_a_failed_attempt(record, change, expected):
    problems = broken(record, change)
    assert problems and any(expected in p for p in problems), problems


def run(status, conclusion=None, app=None):
    return {"name": "build", "status": status, "conclusion": conclusion} | (
        {"app": app} if app else {}
    )


SCANNER = "aikido-pr-checks"


@pytest.mark.parametrize(
    ("state", "runs"),
    [
        ("passed", [run("completed", "success"), run("completed", "skipped")]),
        ("passed", [run("completed", "neutral"), run("completed", "success")]),
        ("failed", [run("completed", "failure"), run("in_progress")]),
        ("failed", [run("completed", "timed_out")]),
        ("failed", [run("completed", "cancelled")]),
        ("pending", [run("completed", "success"), run("queued")]),
        ("unknown", []),
        ("unknown", [run("completed", "neutral"), run("completed", "skipped")]),
        ("pending", [run("completed", "action_required")]),
        ("pending", [run("completed", "success"), run("completed", "action_required")]),
        ("unknown", [run("completed", "stale"), run("completed", "success")]),
        ("unknown", [run("completed", "stale"), run("queued")]),
        ("failed", [run("completed", "startup_failure"), run("completed", "stale")]),
        ("failed", [run("completed", "failure"), run("completed", "action_required")]),
    ],
)
def test_the_ci_state_follows_the_check_runs(record, state, runs):
    delivered = unit(record, "checks_passed")
    ci = delivered["ci"]
    delivered["outcome"] = f"checks_{state}"
    ci.update(state=state, check_runs=runs)
    if state == "unknown":
        ci["reason"] = "no check runs yet"
    if state == "failed":
        delivered["repair"] = {"state": "deferred", "detail": "not given"}
    assert validate_prepare_record(record) == []


@pytest.mark.parametrize(
    ("state", "runs", "expected"),
    [
        ("passed", [], "the check runs show 'unknown'"),
        ("pending", [], "the check runs show 'unknown'"),
        ("passed", [run("in_progress")], "the check runs show 'pending'"),
        ("passed", [run("completed", "failure")], "the check runs show 'failed'"),
        ("pending", [run("completed", "failure"), run("queued")], "show 'failed'"),
        ("pending", [run("completed", "success")], "the check runs show 'passed'"),
        ("failed", [run("completed", "success")], "the check runs show 'passed'"),
        ("unknown", [run("completed", "success")], "the check runs show 'passed'"),
        ("passed", [run("completed", "skipped")], "the check runs show 'unknown'"),
        ("passed", [run("completed", "neutral")], "the check runs show 'unknown'"),
        ("passed", [run("completed", "action_required")], "the check runs show 'pending'"),
        ("failed", [run("completed", "action_required")], "the check runs show 'pending'"),
        ("passed", [run("completed", "stale")], "the check runs show 'unknown'"),
        ("pending", [run("completed", "stale"), run("queued")], "show 'unknown'"),
        ("passed", [run("completed")], "exactly when it is completed"),
        ("pending", [run("queued", "success")], "exactly when it is completed"),
    ],
)
def test_a_ci_state_that_disagrees_with_its_check_runs_is_rejected(record, state, runs, expected):
    ci = unit(record, "checks_passed")["ci"]
    unit(record, "checks_passed")["outcome"] = f"checks_{state}"
    ci.update(state=state, check_runs=runs)
    if state == "unknown":
        ci["reason"] = "unreadable"
    problems = validate_prepare_record(record)
    assert any(expected in p for p in problems), problems


@pytest.mark.parametrize(
    ("state", "runs"),
    [
        ("pending", []),
        ("pending", [run("completed", "success")]),
        ("pending", [run("completed", "failure", SCANNER)]),
        ("pending", [run("completed", "failure", SCANNER), run("queued")]),
        ("failed", [run("completed", "failure")]),  # no app known: the subject's own
        ("failed", [run("completed", "failure", "github-actions")]),
        ("failed", [run("completed", "failure", SCANNER), run("completed", "timed_out")]),
        ("unknown", [run("completed", "stale")]),
        ("unknown", [run("completed", "stale"), run("completed", "failure", SCANNER)]),
    ],
)
def test_ci_awaiting_approval_follows_its_flag_and_says_so(record, state, runs):
    delivered = unit(record, "checks_passed")
    delivered["outcome"] = f"checks_{state}"
    delivered["ci"].update(
        state=state, check_runs=runs, awaiting_approval=True, reason="CI awaits approval"
    )
    if any(r["conclusion"] in ("failure", "timed_out") for r in runs) and state != "unknown":
        delivered["repair"] = {"state": "deferred", "detail": "CI awaits approval"}
    assert validate_prepare_record(record) == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            {"state": "pending", "check_runs": [], "reason": "CI awaits approval"},
            "should not be valid under {'required': ['reason']}",
        ),
        ({"state": "pending", "check_runs": [], "awaiting_approval": True}, "'reason' is a req"),
        (
            {"state": "passed", "awaiting_approval": True, "reason": "CI awaits approval"},
            "the check runs show 'pending'",
        ),
        (
            {"state": "pending", "awaiting_approval": False, "reason": "x"},
            "True was expected",
        ),
        (
            {
                "state": "failed",
                "check_runs": [run("completed", "failure", SCANNER)],
                "awaiting_approval": True,
                "reason": "CI awaits approval",
            },
            "the check runs show 'pending'",
        ),
    ],
    ids=[
        "pending-without-flag",
        "flag-without-reason",
        "passed-with-flag",
        "flag-false",
        "failed-with-flag",
    ],
)
def test_ci_awaiting_approval_needs_its_flag_and_reason(record, change, expected):
    delivered = unit(record, "checks_passed")
    delivered["outcome"] = f"checks_{change['state']}"
    delivered["ci"].update(change)
    problems = validate_prepare_record(record)
    assert any(expected in p for p in problems), problems


FAILED_SCAN = run("completed", "failure", SCANNER)


def test_a_repair_deferred_while_ci_awaits_approval_may_leave_the_unit_pending(record):
    pending = unit(record, "checks_passed")
    pending["outcome"] = "checks_pending"
    pending["ci"].update(
        state="pending",
        check_runs=[FAILED_SCAN],
        awaiting_approval=True,
        reason="CI awaits approval",
    )
    pending["repair"] = {"state": "deferred", "detail": "CI awaits approval"}
    assert validate_prepare_record(record) == []


@pytest.mark.parametrize(
    ("ci", "state"),
    [
        ({"check_runs": []}, "deferred"),  # nothing awaits approval
        ({"check_runs": [], "awaiting_approval": True}, "deferred"),  # nothing failed
        ({"check_runs": [FAILED_SCAN], "awaiting_approval": True}, "not_run"),
    ],
    ids=["not-awaiting", "nothing-failed", "not-deferred"],
)
def test_a_pending_unit_has_no_repair_but_one_deferred_for_approval(record, ci, state):
    pending = unit(record, "checks_passed")
    pending["outcome"] = "checks_pending"
    runs = ci["check_runs"] or [{"name": "build", "status": "queued", "conclusion": None}]
    reason = {"reason": "CI awaits approval"} if ci.get("awaiting_approval") else {}
    pending["ci"].update(ci | {"state": "pending", "check_runs": runs} | reason)
    pending["repair"] = {"state": state, "detail": "x"}
    problems = validate_prepare_record(record)
    assert any("the repair left the change whose CI failed" in p for p in problems), problems


def test_a_kept_unit_awaiting_approval_with_a_failed_scan_must_record_the_deferral(record):
    pending = unit(record, "checks_passed")
    pending["outcome"] = "checks_pending"
    pending["delivery"]["push"] = "not_needed"
    pending["ci"].update(
        state="pending",
        check_runs=[FAILED_SCAN],
        awaiting_approval=True,
        reason="CI awaits approval",
    )
    problems = validate_prepare_record(record)
    assert any("isn't recorded as deferred" in p for p in problems), problems


def test_a_step_may_undo_an_earlier_steps_change(record):
    pending = unit(record, "checks_pending")
    pending["steps"][1]["changed_files"].append("go.sum")
    pending["check"]["changed_paths"].remove("go.sum")
    assert validate_prepare_record(record) == []


def test_a_check_that_failed_as_unknown_may_have_compared_nothing(record):
    unit(record, "check_failed")["check"].update(
        compared=[],
        failures=[{"kind": "unknown", "detail": "Renovate's extract couldn't run: exit 1"}],
    )
    assert validate_prepare_record(record) == []


def test_a_check_that_failed_otherwise_still_compares_every_target(record):
    unit(record, "check_failed")["check"].update(compared=[])
    assert any("wasn't compared" in p for p in validate_prepare_record(record))


def moved(record):
    return unit(record, "checks_passed")["check"]["transitive_changes"]


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "check without its transitive changes",
            lambda r: unit(r, "checks_passed")["check"].pop("transitive_changes"),
            "'transitive_changes' is a required property",
        ),
        (
            "change from nothing to nothing",
            lambda r: moved(r)[0].update(**{"from": None, "to": None}),
            "should not be valid",
        ),
        (
            "change that didn't move",
            lambda r: moved(r)[0].update(to=moved(r)[0]["from"]),
            "it didn't move",
        ),
        ("change listed twice", lambda r: moved(r).append(dict(moved(r)[0])), "listed twice"),
        (
            "change to a target",
            lambda r: moved(r)[0].update(dependency="nuget:Azure.Identity"),
            "is a target of the unit",
        ),
        (
            "change in a file that didn't change",
            lambda r: moved(r)[0].update(file="go.sum"),
            "isn't a changed path",
        ),
    ],
)
def test_transitive_changes_are_checked(record, description, change, expected):
    problems = broken(record, change)
    assert any(expected in p for p in problems), (description, problems)


def test_a_transitive_package_that_appeared_has_no_from(record):
    moved(record)[0]["from"] = None
    assert validate_prepare_record(record) == []


def delivered(record):
    return unit(record, "checks_passed")


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "a delivered unit without its delivery",
            lambda r: delivered(r).pop("delivery"),
            "'delivery' is a required property",
        ),
        (
            "a delivered unit whose push failed",
            lambda r: delivered(r).update(
                delivery={"push": "failed", "pr": "not_attempted", "error": "refused"}
            ),
            "'failed' is not one of",
        ),
        (
            "a delivered unit whose PR failed",
            lambda r: delivered(r).update(
                delivery={"push": "pushed", "pr": "failed", "error": "refused"}
            ),
            "is not one of",
        ),
        (
            "a failed delivery without its error",
            lambda r: unit(r, "delivery_failed")["delivery"].pop("error"),
            "'error' is a required property",
        ),
        (
            "an error on a delivery that didn't fail",
            lambda r: delivered(r)["delivery"].update(error="nothing went wrong"),
            "should not be valid",
        ),
        (
            "a PR after a failed push",
            lambda r: unit(r, "delivery_failed").update(
                delivery={"push": "failed", "pr": "opened", "error": "refused"}
            ),
            "'not_attempted' was expected",
        ),
        (
            "no PR attempted after a push that worked",
            lambda r: unit(r, "delivery_failed").update(
                delivery={"push": "pushed", "pr": "not_attempted"}
            ),
            "should not be valid",
        ),
        (
            "a failed delivery where nothing failed",
            lambda r: unit(r, "delivery_failed").update(
                delivery={"push": "pushed", "pr": "opened"}
            ),
            "is not valid under any of the given schemas",
        ),
        (
            "a delivery for a unit whose check failed",
            lambda r: unit(r, "check_failed").update(delivery={"push": "pushed", "pr": "opened"}),
            "should not be valid",
        ),
        (
            "an unknown push state",
            lambda r: delivered(r)["delivery"].update(push="forced"),
            "is not one of",
        ),
    ],
)
def test_schema_rejects_a_delivery(record, description, change, expected):
    problems = broken(record, change)
    assert any(expected in p for p in problems), (description, problems)


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "a push the branch doesn't show",
            lambda r: delivered(r)["branch"].update(state="unchanged"),
            "delivery.push: 'pushed', but the branch says otherwise",
        ),
        (
            "an unneeded push of a branch this run pushed",
            lambda r: delivered(r)["delivery"].update(push="not_needed"),
            "delivery.push: 'not_needed', but the branch says otherwise",
        ),
        (
            "an unneeded push after a change this run made",
            lambda r: unit(r, "checks_failed")["steps"][1].update(this_run=True),
            "no push was needed, yet this run made a change",
        ),
    ],
)
def test_consistency_rejects_a_delivery(record, description, change, expected):
    problems = broken(record, change)
    assert any(expected in p for p in problems), (description, problems)


def test_a_pushed_branch_whose_pr_failed_is_a_failed_delivery(record):
    failed = unit(record, "delivery_failed")
    assert failed["branch"]["state"] == "pushed"
    assert failed["delivery"] == {
        "push": "pushed",
        "pr": "failed",
        "error": failed["stopped"]["detail"],
    }
    assert validate_prepare_record(record) == []


def test_a_failed_push_keeps_the_forks_branch_unchanged(record):
    failed = unit(record, "delivery_failed")
    failed["delivery"] = {"push": "failed", "pr": "not_attempted", "error": "refused"}
    assert any("but the branch says otherwise" in p for p in validate_prepare_record(record))
    failed["branch"]["state"] = "unchanged"
    assert validate_prepare_record(record) == []
    failed.pop("branch")
    assert validate_prepare_record(record) == []


def test_failed_ci_is_repaired_or_says_why_not(record):
    problems = broken(record, unrepaired)
    assert any("its CI failed, yet no repair was attempted" in p for p in problems)
    for state in ("deferred", "not_run"):
        why = {"state": state, "detail": "the run gives the agent only the units it names"}
        assert broken(record, lambda r, why=why: unrepaired(r).update(repair=why)) == []


def test_failed_ci_after_an_earlier_repair_is_reported_as_failed(record):
    # The fixture's checks_failed unit carries an earlier repair: no further one is made.
    assert unit(record, "checks_failed")["steps"][-1]["role"] == "repair"
    assert validate_prepare_record(record) == []

    def marked(r):
        failed = unit(r, "checks_failed")
        failed["steps"][-1] |= {"failed": "refused", "changed_files": []}
        failed["check"]["changed_paths"] = ["go.mod", "go.sum"]

    assert broken(record, marked) == []


def kept_and_failed(r, **branch):
    """The checks_failed unit's branch, checked again this run and failed."""
    kept = unit(r, "checks_failed")
    kept["outcome"] = "check_failed"
    kept["stopped"] = {"detail": "the fork's branch carries a repair and failed its check"}
    kept["check"] |= {
        "result": "failed",
        "failures": [{"kind": "unknown", "detail": "no inventory"}],
    }
    kept["branch"] |= branch
    for key in ("pr", "ci", "delivery"):
        del kept[key]


def test_a_kept_branch_that_fails_its_check_again_is_recorded_as_kept(record):
    assert broken(record, kept_and_failed) == []
    problems = broken(record, lambda r: kept_and_failed(r, base="0" * 40))
    assert any("yet this run made no change and kept no branch" in p for p in problems)


@pytest.mark.parametrize("push", ["read_failed", "refused"])
def test_a_branch_not_read_or_refused_is_a_failed_delivery_without_a_pr(record, push):
    def failed(r):
        u = unit(r, "delivery_failed")
        del u["branch"]
        u["delivery"] = {"push": push, "pr": "not_attempted", "error": "the fork said no"}

    assert broken(record, failed) == []
    problems = broken(
        record,
        lambda r: (failed(r), unit(r, "delivery_failed")["delivery"].update(pr="opened")),
    )
    assert problems


def closed_unit(record):
    return unit(record, "closed_by_maintainer")


@pytest.mark.parametrize(
    "change",
    [
        lambda u: u["closed_pr"].update(closed_by="unknown"),
        lambda u: u["closed_pr"].update(targets=None),
        lambda u: u["closed_pr"].update(closed_by="unknown", targets=None),
        lambda u: u.update(closed_pr={"closed_by": "unknown", "targets": None}),
    ],
    ids=["closer-unknown", "targets-unknown", "both-unknown", "not-listed"],
)
def test_a_closed_pr_respected_for_what_isnt_known_passes(record, change):
    change(closed_unit(record))
    assert validate_prepare_record(record) == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda u: u["closed_pr"].update(closed_by="system"), "is not one of"),
        (lambda u: u.pop("closed_pr"), "'closed_pr' is a required property"),
        (lambda u: u.pop("stopped"), "'stopped' is a required property"),
        (
            lambda u: u.update(pr={"number": 31, "url": u["closed_pr"]["pr"]["url"]}),
            "should not be valid",
        ),
        (
            lambda u: u.update(
                branch={
                    "name": "sdlc/polly",
                    "base": "0" * 40,
                    "targets": u["targets"],
                    "repair": False,
                    "state": "unchanged",
                }
            ),
            "should not be valid",
        ),
        (lambda u: u.update(outcome="deferred"), "should not be valid"),
        (
            lambda u: u["steps"].append(
                {"kind": "applier", "this_run": True, "changed_files": ["a"]}
            ),
            "",
        ),
    ],
)
def test_schema_rejects_a_closed_pr(record, change, expected):
    change(closed_unit(record))
    problems = validate_prepare_record(record)
    assert problems and any(expected in p for p in problems)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            lambda u: u["closed_pr"]["targets"][0].update(version="9.0.0"),
            "not the unit's, yet the closed PR is respected",
        ),
        (
            lambda u: u["closed_pr"].pop("pr"),
            "no PR is named, yet who closed it or its targets are known",
        ),
        (
            lambda u: u.update(closed_pr={"closed_by": "unknown", "targets": u["targets"]}),
            "no PR is named, yet who closed it or its targets are known",
        ),
        (
            lambda u: u["closed_pr"]["pr"].update(url="https://github.com/alanta/other/pull/31"),
            "not PR 31 of alanta/azure-egress-proxy",
        ),
    ],
)
def test_consistency_rejects_a_closed_pr(record, change, expected):
    change(closed_unit(record))
    assert any(expected in p for p in validate_prepare_record(record))
