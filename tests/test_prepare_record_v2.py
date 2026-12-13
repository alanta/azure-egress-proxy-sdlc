"""Version 2 of the prepare record: the integration, the release PR, escalations, spending."""

import copy
import json
from pathlib import Path

import pytest

from sdlc.prepare_record import validate_prepare_record

FIXTURE = Path(__file__).parent / "fixtures" / "records" / "prepare.v2.valid.json"
FIXTURE_V1 = Path(__file__).parent / "fixtures" / "records" / "prepare.valid.json"
OUTCOMES = [
    "integrated",
    "apply_failed",
    "check_failed",
    "verify_failed",
    "ci_failed",
    "no_applier_yet",
    "already_attempted",
    "deferred",
    "held",
    "closed_by_maintainer",
]
TIP = "5" * 40


@pytest.fixture
def record():
    return json.loads(FIXTURE.read_text())


def validate(record):
    return validate_prepare_record(record, version="2")


def unit(record, name):
    return next(u for u in record["units"] if u["name"] == name)


def releasable(record):
    """The fixture's integration once CI and the dry run passed on its tip, with the
    culprit's marker found by the next run."""
    integration = record["integration"]
    del integration["search"], integration["repair"]
    culprit = unit(record, "npm-minor-patch")
    culprit.update(outcome="already_attempted", steps=[])
    culprit["marker"]["state"] = "found"
    integration["ci"] = {
        "state": "passed",
        "head": TIP,
        "check_runs": [
            {"name": "CI result", "status": "completed", "conclusion": "success"},
            {"name": "Proxy image", "status": "completed", "conclusion": "skipped"},
        ],
        "failed_checks": [],
    }
    integration["dry_run"] = {
        "state": "passed",
        "head": TIP,
        "dispatched": False,
        "run": "https://github.com/alanta-factory/azure-egress-proxy/actions/runs/49166236782",
        "outputs": ["binaries", "images"],
    }
    integration["releasable"] = {"value": True, "waits_for": []}
    record["release_pr"] = {
        "action": "updated",
        "pr": {"number": 151, "url": "https://github.com/alanta/azure-egress-proxy/pull/151"},
        "head": TIP,
    }
    return record


def test_valid_record_passes(record):
    assert validate(record) == []


def test_the_fixture_has_every_outcome_and_way_of_joining(record):
    assert sorted({u["outcome"] for u in record["units"]}) == sorted(OUTCOMES)
    assert {u.get("joined") for u in record["units"]} == {None, "kept", "built"}


def test_a_releasable_integration_passes(record):
    assert validate(releasable(record)) == []


def test_a_carried_unit_passes(record):
    go = unit(record, "go-proxy")
    go["joined"] = "carried"
    for step in go["steps"]:
        step["this_run"] = False
        del step["refused_hosts"], step["budget_usd"]
    record["spending"]["spent_usd"] = 2.3
    assert validate(record) == []


def test_version_1_stays_readable_and_the_versions_refuse_each_other(record):
    v1 = json.loads(FIXTURE_V1.read_text())
    assert validate_prepare_record(v1, version="1") == []
    assert any("'1' was expected" in p for p in validate_prepare_record(record, version="1"))
    assert any("'2' was expected" in p for p in validate(v1))


def test_a_verification_that_couldnt_run_is_unknown_with_its_reason(record):
    gomod = unit(record, "gomod-minor-patch")
    gomod.update(
        verification={
            "result": "unknown",
            "image": gomod["verification"]["image"],
            "commands": [],
            "go": [],
            "refused_hosts": None,
            "reason": "The verification container didn't start.",
        },
        repair={**gomod["repair"], "state": "not_remembered"},
    )
    del gomod["marker"]
    assert validate(record) == []


def held_without_its_escalation(r):
    r["escalations"] = [e for e in r["escalations"] if e["category"] != "supply_chain"]


def verify_failed_without_verification(r):
    del unit(r, "gomod-minor-patch")["verification"]


def ci_failed_without_search(r):
    del r["integration"]["search"]


def not_releasable(r, change):
    releasable(r)
    change(r["integration"])


def ci_failed_on_the_tip(integration):
    integration["ci"]["check_runs"][0]["conclusion"] = "failure"
    integration["ci"]["state"] = "failed"
    integration["ci"]["failed_checks"] = [
        {"name": "CI result", "conclusion": "failure", "base": "new", "readable": False}
    ]
    integration["ci"]["base"] = {"state": "read"}


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "a held unit without its escalation",
            held_without_its_escalation,
            "it is held, yet no escalation holds it",
        ),
        (
            "a verify_failed unit without a verification",
            verify_failed_without_verification,
            "'verification' is a required property",
        ),
        (
            "a ci_failed unit without the search that found it",
            ci_failed_without_search,
            "'npm-minor-patch' is left out for CI, yet no search found it",
        ),
        (
            "a releasable integration whose CI failed",
            lambda r: not_releasable(r, ci_failed_on_the_tip),
            "releasable, yet CI didn't pass on the tip",
        ),
        (
            "a releasable integration whose CI is of another commit",
            lambda r: not_releasable(r, lambda i: i["ci"].update(head="9" * 40)),
            "releasable, yet CI didn't pass on the tip",
        ),
        (
            "a releasable integration whose dry run is pending",
            lambda r: not_releasable(r, lambda i: i["dry_run"].update(state="pending")),
            "releasable, yet the dry run didn't pass on the tip",
        ),
        (
            "a releasable integration whose dry run is of another commit",
            lambda r: not_releasable(r, lambda i: i["dry_run"].update(head="9" * 40)),
            "releasable, yet the dry run didn't pass on the tip",
        ),
        (
            "a releasable integration without a unit",
            lambda r: not_releasable(
                r,
                lambda i: (
                    i.update(groups=[], tip=r["scan"]["commit"]),
                    i["ci"].update(head=r["scan"]["commit"]),
                    i["dry_run"].update(head=r["scan"]["commit"]),
                    [
                        (
                            u.update(outcome="deferred", stopped={"detail": "x"}),
                            u.pop("joined"),
                            u.pop("review"),
                        )
                        for u in r["units"]
                        if "joined" in u
                    ],
                ),
            ),
            "releasable, yet no unit is on the branch",
        ),
    ],
)
def test_the_rules_of_decision_14(record, description, change, expected):
    change(record)
    problems = validate(record)
    assert any(expected in p for p in problems), (description, problems)


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "a unit named integration",
            lambda r: unit(r, "dotnet-major").update(name="integration"),
            "should not be valid",
        ),
        (
            "an integrated unit without how it joined",
            lambda r: unit(r, "go-proxy").pop("joined"),
            "'joined' is a required property",
        ),
        (
            "a unit left out with how it joined",
            lambda r: unit(r, "dotnet-major").update(joined="kept"),
            "should not be valid",
        ),
        (
            "a built unit whose verification failed",
            lambda r: unit(r, "go-proxy")["verification"].update(result="failed"),
            "'passed' was expected",
        ),
        (
            "a check_failed unit with a verification",
            lambda r: unit(r, "microsoft").update(verification=unit(r, "go-proxy")["verification"]),
            "should not be valid",
        ),
        (
            "a ci_failed unit without a marker",
            lambda r: unit(r, "npm-minor-patch").pop("marker"),
            "'marker' is a required property",
        ),
        (
            "an already attempted unit whose marker is this run's",
            lambda r: unit(r, "pypi-minor-patch")["marker"].update(state="pushed"),
            "'found' was expected",
        ),
        (
            "a failed command without its excerpt",
            lambda r: unit(r, "gomod-minor-patch")["verification"]["commands"][0].pop("excerpt"),
            "'excerpt' is a required property",
        ),
        (
            "a failed command with exit code 0",
            lambda r: unit(r, "gomod-minor-patch")["verification"]["commands"][0].update(
                exit_code=0
            ),
            "should not be valid",
        ),
        (
            "an excerpt longer than 8,000 characters",
            lambda r: unit(r, "gomod-minor-patch")["verification"]["commands"][0].update(
                excerpt="x" * 8001
            ),
            "is too long",
        ),
        (
            "a verification image not pinned by digest",
            lambda r: unit(r, "go-proxy")["verification"].update(image="sdlc-agent:latest"),
            "does not match",
        ),
        (
            "an agent step of this run without its budget",
            lambda r: unit(r, "go-proxy")["steps"][0].pop("budget_usd"),
            "is not valid under any of the given schemas",
        ),
        (
            "a releasable integration that says what it waits for",
            lambda r: r["integration"]["releasable"].update(value=True),
            "is expected to be empty",
        ),
        (
            "a held escalation that concerns a setting",
            lambda r: r["escalations"][0].update(concerns={"setting": "x"}),
            "'unit' is a required property",
        ),
        (
            "a permissions escalation that holds a unit",
            lambda r: r["escalations"][0].update(
                category="permissions", concerns={"setting": "deploy.yml"}
            ),
            "'pushes' was expected",
        ),
        (
            "a release PR opened without its PR",
            lambda r: r.update(release_pr={"action": "opened", "head": TIP}),
            "'pr' is a required property",
        ),
        (
            "unknown spending without its reason",
            lambda r: r["spending"].update(spent_usd=None),
            "'reason' is a required property",
        ),
        (
            "a search found without its culprit",
            lambda r: r["integration"]["search"].pop("culprit"),
            "'culprit' is a required property",
        ),
        (
            "a group of a unit with a bad name",
            lambda r: r["integration"]["groups"][0].update(unit="Go Proxy"),
            "is not valid under any of the given schemas",
        ),
    ],
)
def test_schema_rejects(record, description, change, expected):
    change(record)
    problems = validate(record)
    assert any(expected in p for p in problems), (description, problems)


def unknown_verification(r):
    verification = unit(r, "gomod-minor-patch")["verification"]
    command = verification["commands"][0]
    del command["excerpt"]
    command.update(state="unknown", exit_code=None, reason="The time limit was reached.")
    verification["result"] = "unknown"


def guard_failed_but_pushed(r):
    r["integration"]["guard"] = {
        "state": "failed",
        "problems": [{"setting": "deploy.yml", "detail": "active"}],
    }


def a_permissions_escalation(r):
    r["escalations"].append(
        {
            "category": "permissions",
            "concerns": {"setting": "deploy.yml"},
            "reason": "deploy.yml is active on the fork.",
            "evidence": ["state: active"],
            "holds": "pushes",
        }
    )


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "positions out of order",
            lambda r: r["units"].reverse(),
            "$.units[0].position: 11, but it is unit 1 in order",
        ),
        (
            "groups that aren't the integrated units",
            lambda r: r["integration"]["groups"].reverse(),
            "$.integration.groups: not the integrated units in order",
        ),
        (
            "a tip that isn't the top group",
            lambda r: r["integration"].update(tip="9" * 40),
            "$.integration.tip: not the top of its last group",
        ),
        (
            "a unit built on another commit than the group below it",
            lambda r: unit(r, "go-proxy").update(built_on="9" * 40),
            "$.units[0].built_on: not the group below it",
        ),
        (
            "a kept unit with a step of this run",
            lambda r: unit(r, "actions-minor-patch")["steps"][0].update(this_run=True),
            "it was kept, yet this run took a step",
        ),
        (
            "a deferred unit with a marker",
            lambda r: unit(r, "dotnet-major").update(
                marker={"state": "pushed", "outcome": "apply_failed", "repair": False}
            ),
            "this run's marker, yet the unit is deferred",
        ),
        (
            "a marker that remembers another outcome",
            lambda r: unit(r, "microsoft")["marker"].update(outcome="apply_failed"),
            "'apply_failed', but the unit is check_failed",
        ),
        (
            "a marker that doesn't say a repair was spent",
            lambda r: unit(r, "gomod-minor-patch")["marker"].update(repair=False),
            "$.units[5].marker.repair: disagrees with the steps",
        ),
        (
            "a marker for an unknown verification",
            unknown_verification,
            "an unknown verification leaves no marker",
        ),
        (
            "a verification whose result isn't its commands'",
            lambda r: unit(r, "gomod-minor-patch")["verification"].update(result="unknown"),
            "'unknown', but its commands show 'failed'",
        ),
        (
            "a repair whose state isn't the unit's outcome",
            lambda r: unit(r, "gomod-minor-patch")["repair"].update(state="deferred"),
            "'deferred', yet the unit is verify_failed",
        ),
        (
            "a repair for a verification after a failed check",
            lambda r: unit(r, "gomod-minor-patch")["repair"]["before"]["check"].update(
                result="failed",
                failures=[{"kind": "unknown", "detail": "x"}],
            ),
            "follows a passed check and a verification that failed",
        ),
        (
            "a ci_failed unit the search didn't blame",
            lambda r: r["integration"]["search"].update(culprit="go-proxy"),
            "the units left out for CI are ['npm-minor-patch']",
        ),
        (
            "a culprit that isn't the first failing prefix",
            lambda r: r["integration"]["search"]["prefixes"][1].update(result="fails"),
            "not the top of the first failing prefix",
        ),
        (
            "a marker that names a check the search didn't look for",
            lambda r: unit(r, "npm-minor-patch")["marker"].update(checks=["Lint"]),
            "not among the checks the search looked for",
        ),
        (
            "a search for a pre-existing failure",
            lambda r: r["integration"]["ci"]["failed_checks"][0].update(base="pre_existing"),
            "a pre-existing failure starts no search",
        ),
        (
            "failed checks that aren't the failed runs",
            lambda r: r["integration"]["ci"]["failed_checks"].pop(),
            "$.integration.ci.failed_checks: not the failed check runs",
        ),
        (
            "another app's check called readable",
            lambda r: r["integration"]["ci"]["check_runs"][0].update(app="aikido"),
            "only a GitHub Actions check run is readable",
        ),
        (
            "a classified check without the base's CI",
            lambda r: r["integration"]["ci"].update(
                base={"state": "unknown", "reason": "unreadable"}
            ),
            "the base's CI wasn't read, so it is base_unknown",
        ),
        (
            "an integration repair given an unreadable check",
            lambda r: (
                r["integration"]["ci"]["failed_checks"][0].update(readable=False)
                or r["integration"]["ci"]["check_runs"][0].update(app="aikido")
            ),
            "not readable failed checks that are new or base unknown",
        ),
        (
            "an escalation that holds an integrated unit",
            lambda r: r["escalations"].append(
                {
                    "category": "spending",
                    "concerns": {"unit": "go-proxy"},
                    "reason": "x",
                    "evidence": [],
                    "holds": "unit",
                }
            ),
            "it holds 'go-proxy', which is integrated",
        ),
        (
            "a unit that needs review without its escalation",
            lambda r: r["escalations"].pop(),
            "needs review, yet no review escalation lists it",
        ),
        (
            "a review without the agent's step",
            lambda r: unit(r, "go-proxy")["review"].pop(1),
            "agent is listed exactly when it holds",
        ),
        (
            "a review without the pseudo-version target",
            lambda r: unit(r, "go-proxy")["review"].pop(2),
            "not the unit's pseudo-version targets",
        ),
        (
            "a review without a flagged path",
            lambda r: unit(r, "go-proxy")["review"].pop(),
            "not the paths its check flags",
        ),
        (
            "a held unit for supply chain without a marker",
            lambda r: unit(r, "security-docker-alpine").pop("marker"),
            "a unit held for supply chain keeps a marker",
        ),
        (
            "a guard that failed while the branch was pushed",
            lambda r: (guard_failed_but_pushed(r), a_permissions_escalation(r)),
            "$.integration.push: the guard isn't met, yet it was pushed or tried",
        ),
        (
            "a guard that failed without its escalation",
            lambda r: (
                guard_failed_but_pushed(r),
                r["integration"]["push"].update(state="not_attempted"),
                r["integration"]["base_branch"].update(state="not_attempted"),
            ),
            "'deploy.yml' isn't escalated as permissions",
        ),
        (
            "a release PR updated while the integration isn't releasable",
            lambda r: r["release_pr"].update(action="updated", head=TIP),
            "$.release_pr.action: the integration isn't releasable",
        ),
        (
            "a release PR on another commit than the tip",
            lambda r: releasable(r)["release_pr"].update(head="9" * 40),
            "$.release_pr.head: not the integration's tip",
        ),
        (
            "spending that isn't the steps' costs",
            lambda r: r["spending"].update(spent_usd=1.0),
            "$.spending.spent_usd: 1.0, but this run's steps cost",
        ),
        (
            "a step's budget over the step budget",
            lambda r: unit(r, "go-proxy")["steps"][0].update(budget_usd=5),
            "a step's budget of 5 is over the step budget",
        ),
        (
            "a fork PR of the subject",
            lambda r: r["integration"]["fork_pr"]["pr"].update(
                url="https://github.com/alanta/azure-egress-proxy/pull/3"
            ),
            "not PR 3 of alanta-factory/azure-egress-proxy",
        ),
        (
            "a derived target failure of a dependency the check didn't derive",
            lambda r: unit(r, "microsoft")["check"]["failures"].append(
                {"kind": "derived_target_not_reached", "dependency": "x", "detail": "behind"}
            ),
            "'x' isn't a derived target",
        ),
        (
            "an added declaration that is a target",
            lambda r: unit(r, "microsoft")["check"]["failures"][0].update(
                dependency="nuget:src/AppHost/AppHost.csproj:Aspire.AppHost.Sdk"
            ),
            "is a target of the unit",
        ),
    ],
)
def test_consistency_rejects(record, description, change, expected):
    change(record)
    problems = validate(record)
    assert any(expected in p for p in problems), (description, problems)


def test_a_derived_target_follows_a_go_raise_the_check_lists(record):
    check = unit(record, "go-proxy")["check"]
    raised = {"file": "proxy/go.mod", "directive": "go", "from": "1.25.14", "to": "1.26.0"}
    derived = {
        "dependency": "regex:.github/workflows/release.yml:go",
        "current": "1.25",
        "version": "1.26",
        "raise": {"file": "proxy/go.mod", "from": "1.25.14", "to": "1.26.0"},
    }
    check["compared"].append(derived["dependency"])
    check["derived_targets"].append(derived)
    unit(record, "go-proxy")["review"].append({"kind": "directive_raise"})
    broken = copy.deepcopy(record)
    assert any("not a go raise the check lists" in p for p in validate(broken))
    check["directive_raises"].append(raised)
    check["needs_review"] = True
    assert validate(record) == []
