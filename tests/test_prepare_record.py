"""The prepare record: the integration, the release PR, escalations, spending, a followed run,
the stage states, the agent's log and tool calls, the status issue and the need issues."""

import copy
import json
from pathlib import Path

import pytest

from sdlc.prepare_record import STAGES, TARGET_FIELDS, UNSETTLED, validate_prepare_record
from sdlc.prepare_report import render

FIXTURE = Path(__file__).parent / "fixtures" / "records" / "prepare.valid.json"
OUTCOMES = [
    "integrated",
    "apply_failed",
    "check_failed",
    "verify_failed",
    "verify_unknown",
    "refusals_unknown",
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
    return validate_prepare_record(record)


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
    integration["releasable"] = {
        "value": True,
        "waits_for": [],
        "stages": [{"stage": stage, "state": "passed"} for stage in STAGES],
    }
    record["release_pr"] = {
        "action": "updated",
        "pr": {"number": 151, "url": "https://github.com/alanta/azure-egress-proxy/pull/151"},
        "head": TIP,
    }
    return record


# The release PR's CI on the subject while its workflow runs await approval.
PENDING_RELEASE_CI = {
    "state": "pending",
    "head": TIP,
    "check_runs": [],
    "awaiting_approval": True,
    "reason": "awaiting approval",
    "failed_checks": [],
}


def test_valid_record_passes(record):
    assert validate(record) == []


def test_the_fixture_has_every_outcome_and_way_of_joining(record):
    assert sorted({u["outcome"] for u in record["units"]}) == sorted(OUTCOMES)
    assert {u.get("joined") for u in record["units"]} == {None, "kept", "built"}
    assert {u["marker"]["state"] for u in record["units"] if "marker" in u} == {"pushed", "found"}


def test_a_releasable_integration_passes(record):
    assert validate(releasable(record)) == []


def carried(record):
    """The fixture after main moved: go-proxy's commits carried onto the new scanned commit,
    checked and verified there, without starting the agent."""
    record["integration"]["found"]["state"] = "moved"
    go = unit(record, "go-proxy")
    actions = unit(record, "actions-minor-patch")
    go["joined"] = "carried"
    go["check"] = copy.deepcopy(actions["check"]) | {
        "compared": [t["dependency"] for t in go["targets"]],
        "changed_paths": go["steps"][0]["changed_files"],
        "review_paths": [".github/workflows/ci.yml", "proxy/Dockerfile"],
    }
    go["verification"] = copy.deepcopy(actions["verification"])
    return record


def test_a_carried_unit_passes(record):
    assert validate(carried(record)) == []


def test_a_kept_units_verification_needs_no_tools_of_this_run(record):
    """A kept change was verified by an earlier run, in an image this run may not have."""
    kept = unit(record, "go-proxy")
    kept["verification"] = unit(record, "actions-minor-patch")["verification"] | {
        "image": "localhost/sdlc-agent:0123456789abcdef@sha256:" + "ab" * 32
    }
    assert not [p for p in validate(record) if p.startswith("$.tools")]


def test_a_carried_unit_is_checked_and_verified_again(record):
    del unit(carried(record), "go-proxy")["verification"]
    assert any("'verification' is a required property" in p for p in validate(record))


def test_a_verification_that_couldnt_run_is_unknown_with_its_reason(record):
    """Unknown is reported as unknown: the unit is left out without a marker, never as
    verify_failed, and its repair isn't remembered."""
    gomod = unit(record, "gomod-minor-patch")
    del gomod["steps"][1]["failed"]
    gomod.update(
        outcome="verify_unknown",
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
            "a unit named after the release branch",
            lambda r: unit(r, "dotnet-major").update(name="release"),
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
            lambda r: unit(r, "actions-minor-patch")["verification"].update(result="failed"),
            "'passed' was expected",
        ),
        (
            "a check_failed unit with a verification",
            lambda r: unit(r, "microsoft").update(
                verification=unit(r, "actions-minor-patch")["verification"]
            ),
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
            lambda r: unit(r, "gomod-minor-patch")["verification"].update(
                image="sdlc-agent:latest"
            ),
            "is not valid under any of the given schemas",
        ),
        (
            "an agent step of this run without its budget",
            lambda r: unit(r, "lifecycle-alpine-3.20")["steps"][0].pop("budget_usd"),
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


def unknown_proxy_log(r):
    verification = unit(r, "docker-minor-patch")["verification"]
    verification.update(refused_hosts=None, reason="The proxy's log couldn't be read.")
    command = verification["commands"][0]
    del command["reason"]
    command.update(state="passed", exit_code=0, duration_s=1.5)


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
            "$.units[0].position: 13, but it is unit 1 in order",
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
            lambda r: unit(r, "actions-minor-patch").update(built_on="9" * 40),
            "$.units[4].built_on: not the integration's state below it",
        ),
        (
            "a kept unit with a step of this run",
            lambda r: unit(r, "go-proxy")["steps"][0].update(
                this_run=True, refused_hosts=[], budget_usd=1.5
            ),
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
            "a verify_failed unit whose verification is unknown",
            unknown_verification,
            "'failed' was expected",
        ),
        (
            "a verify_unknown unit with a marker",
            lambda r: unit(r, "docker-minor-patch").update(
                marker={"state": "pushed", "outcome": "verify_failed", "repair": False}
            ),
            "should not be valid",
        ),
        (
            "a verify_unknown unit whose verification failed",
            lambda r: unit(r, "docker-minor-patch").update(
                verification=unit(r, "gomod-minor-patch")["verification"]
            ),
            "'unknown' was expected",
        ),
        (
            "a refusals_unknown unit with a marker",
            lambda r: unit(r, "lifecycle-golang-1.24").update(
                marker={"state": "pushed", "outcome": "apply_failed", "repair": False}
            ),
            "should not be valid",
        ),
        (
            "a refusals_unknown unit that doesn't say why",
            lambda r: unit(r, "lifecycle-golang-1.24").pop("stopped"),
            "'stopped' is a required property",
        ),
        (
            "a verification in an image the tools don't name",
            lambda r: unit(r, "actions-minor-patch")["verification"].update(
                image="localhost/sdlc-agent:0123456789abcdef@sha256:" + "ab" * 32
            ),
            "$.tools: no python3 named for the image localhost/sdlc-agent:0123456789abcdef",
        ),
        (
            "a tool named twice for its image",
            lambda r: r["tools"].append(r["tools"][1] | {"version": "1.27.5"}),
            "$.tools[6]: go is named twice for its image",
        ),
        (
            "an agent step in an image whose Claude Code isn't named",
            lambda r: r["tools"].pop(0),
            "$.tools: no claude-code named for the image ghcr.io/alanta/sdlc-agent@sha256:",
        ),
        (
            "tools without the interpreter's package",
            lambda r: r["tools"].pop(4),
            "$.tools: no python3.12 named for the image ghcr.io/alanta/sdlc-agent@sha256:",
        ),
        (
            "tools without python3",
            lambda r: r["tools"].pop(3),
            "$.tools: no python3 named for the image ghcr.io/alanta/sdlc-agent@sha256:",
        ),
        (
            "a refusals_unknown unit whose agent step's proxy log was read",
            lambda r: unit(r, "lifecycle-golang-1.24")["steps"][0].update(refused_hosts=[]),
            "yet the last step of this run isn't an agent step that says so",
        ),
        (
            "a refusals_unknown unit whose proxy refused a known host",
            lambda r: unit(r, "lifecycle-golang-1.24")["steps"].insert(
                0,
                unit(r, "lifecycle-golang-1.24")["steps"][0] | {"refused_hosts": ["evil.example"]},
            ),
            "so it is held, not refusals_unknown",
        ),
        (
            "a marked unit whose agent step's proxy log couldn't be read",
            lambda r: unit(r, "lifecycle-alpine-3.20")["steps"][0].update(refused_hosts=None),
            "what the sandbox's proxy refused is unknown, yet the unit is apply_failed",
        ),
        (
            "a step after an agent step whose proxy log couldn't be read",
            lambda r: (
                unit(r, "gomod-minor-patch")["steps"][1].update(refused_hosts=None)
                or unit(r, "gomod-minor-patch")["steps"].append(
                    unit(r, "gomod-minor-patch")["steps"][1] | {"refused_hosts": []}
                )
            ),
            "what the sandbox's proxy refused is unknown, yet the unit took another step",
        ),
        (
            "a verification passed though the proxy's log couldn't be read",
            lambda r: unit(r, "actions-minor-patch")["verification"].update(refused_hosts=None),
            "'passed', but its commands show 'unknown'",
        ),
        (
            "a verification whose result isn't its commands'",
            lambda r: unit(r, "gomod-minor-patch")["repair"]["before"]["verification"].update(
                result="unknown"
            ),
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
            lambda r: r["integration"]["search"]["prefixes"][0].update(result="fails"),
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
                    "category": "supply_chain",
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
            "a review without the modules its check adds transitively",
            lambda r: unit(r, "actions-minor-patch")["check"]["transitive_changes"].append(
                {
                    "dependency": "gosum:.github/workflows/ci.yml:golang.org/x/sync",
                    "name": "golang.org/x/sync",
                    "file": ".github/workflows/ci.yml",
                    "from": None,
                    "to": "v0.10.0",
                }
            ),
            "not the modules its check adds transitively",
        ),
        (
            "a review without the pseudo-version target",
            lambda r: unit(r, "go-proxy")["review"].pop(2),
            "not the unit's pseudo-version targets",
        ),
        (
            "a review without a flagged path",
            lambda r: unit(r, "actions-minor-patch")["review"].pop(),
            "not the paths its check flags",
        ),
        (
            "a held unit without a marker",
            lambda r: unit(r, "security-docker-alpine").pop("marker"),
            "a held unit keeps a marker",
        ),
        (
            "a guard that failed while the branch was pushed",
            lambda r: (guard_failed_but_pushed(r), a_permissions_escalation(r)),
            "$.integration.push: pushed or tried, yet nothing may be pushed",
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
            "CI on the subject for a release PR that was closed",
            lambda r: r.update(
                release_pr={
                    "action": "closed",
                    "pr": r["release_pr"]["pr"],
                    "reason": "gone",
                    "ci": PENDING_RELEASE_CI,
                }
            ),
            "$.release_pr.ci: only an open release PR has CI on the subject",
        ),
        (
            "CI on the subject of another commit than the release PR's head",
            lambda r: releasable(r)["release_pr"].update(
                ci=PENDING_RELEASE_CI | {"head": "9" * 40}
            ),
            "$.release_pr.ci.head: not the release PR's head",
        ),
        (
            "spending that isn't the steps' costs",
            lambda r: r["spending"].update(spent_usd=1.0),
            "$.spending.spent_usd: 1.0, but this run's steps cost",
        ),
        (
            "a step's budget over the step budget",
            lambda r: unit(r, "lifecycle-alpine-3.20")["steps"][0].update(budget_usd=5),
            "agent step 1 had a budget of 5, not 1.50",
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
    check = unit(record, "gomod-minor-patch")["check"]
    raised = {"file": "proxy/go.mod", "directive": "go", "from": "1.25.14", "to": "1.26.0"}
    derived = {
        "dependency": "regex:.github/workflows/release.yml:go",
        "current": "1.25",
        "version": "1.26",
        "raise": {"file": "proxy/go.mod", "from": "1.25.14", "to": "1.26.0"},
    }
    check["compared"].append(derived["dependency"])
    check["derived_targets"].append(derived)
    broken = copy.deepcopy(record)
    assert any("not a go raise the check lists" in p for p in validate(broken))
    check["directive_raises"].append(raised)
    check["needs_review"] = True
    assert validate(record) == []


def integration_repair_kept(record):
    """A releasable integration whose top group is the integration's repair, kept from the
    run that built it."""
    releasable(record)
    actions = copy.deepcopy(unit(record, "actions-minor-patch"))
    kept = unit(record, "actions-minor-patch")
    kept.update(joined="kept")
    kept["steps"][0]["this_run"] = False
    del kept["check"], kept["verification"]
    record["integration"]["groups"].append(
        {"unit": "integration", "top": "8" * 40, "commits": 1, "repair": True}
    )
    record["integration"]["tip"] = "8" * 40
    record["integration"]["ci"]["head"] = "8" * 40
    record["integration"]["dry_run"]["head"] = "8" * 40
    record["release_pr"]["head"] = "8" * 40
    step = copy.deepcopy(unit(record, "go-proxy")["steps"][0]) | {"role": "repair"}
    record["integration"]["repair"] = {
        "state": "passed",
        "joined": "kept",
        "failed_checks": ["Build and test .NET solution"],
        "step": step,
        "check": copy.deepcopy(actions["check"])
        | {"compared": [], "review_paths": [], "needs_review": False},
        "verification": copy.deepcopy(actions["verification"]),
    }
    record["integration"]["repair"]["check"]["changed_paths"] = []
    return record


def test_a_kept_integration_repair_under_green_ci_passes(record):
    assert validate(integration_repair_kept(record)) == []


def test_an_integration_repair_built_this_run_follows_a_failed_ci(record):
    repair = integration_repair_kept(record)["integration"]["repair"]
    repair["joined"] = "built"
    assert "$.integration.repair.joined: built, yet its step is an earlier run's" in validate(
        record
    )
    repair["step"] |= {"this_run": True, "refused_hosts": [], "budget_usd": 1.5}
    assert any("follows a CI that failed" in p for p in validate(record))


def integration_repair_built(record):
    """The fixture's integration, whose CI failed on a readable new check, repaired this run:
    the repair on top of the units, and CI not yet run on it."""
    integration = record["integration"]
    below = integration["tip"]
    integration["ci"]["head"] = below
    record["spending"]["spent_usd"] = record["follow"]["spent_usd"] = 4.4  # with the repair's step
    step = copy.deepcopy(unit(record, "go-proxy")["steps"][0]) | {"role": "repair"}
    step |= {"this_run": True, "refused_hosts": [], "budget_usd": 1.5}
    actions = unit(record, "actions-minor-patch")
    integration["repair"] = {
        "state": "passed",
        "joined": "built",
        "failed_checks": ["Build and test .NET solution"],
        "step": step,
        "check": copy.deepcopy(actions["check"])
        | {"compared": [], "review_paths": [], "needs_review": False, "changed_paths": []},
        "verification": copy.deepcopy(actions["verification"]),
    }
    integration["groups"].append(
        {"unit": "integration", "top": "8" * 40, "commits": 1, "repair": True}
    )
    integration["tip"] = "8" * 40
    integration["dry_run"] = {
        "state": "not_started",
        "dispatched": False,
        "outputs": [],
        "reason": "CI runs again on the repaired tip",
    }
    return record


def test_an_integration_repair_built_this_run_passes(record):
    assert validate(integration_repair_built(record)) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (
            lambda r: r["integration"]["ci"].update(head="9" * 40),
            "the repair on the branch follows the CI of the commit below it",
        ),
        (
            lambda r: r["integration"]["repair"].update(failed_checks=["Lint workflows"]),
            "not readable failed checks that are new or base unknown",
        ),
        (
            lambda r: r["integration"]["repair"].pop("failed_checks"),
            "failed_checks",
        ),
        (
            lambda r: r["integration"]["repair"].pop("verification"),
            "verification",
        ),
        (
            lambda r: r["integration"]["repair"].update(joined="carried"),
            "kept or carried, yet its step is this run's",
        ),
    ],
)
def test_an_integration_repair_built_this_run_is_checked(record, change, problem):
    integration_repair_built(record)
    change(record)
    assert any(problem in p for p in validate(record))


def test_a_kept_integration_repair_needs_no_check_or_failed_checks(record):
    repair = integration_repair_kept(record)["integration"]["repair"]
    for key in ("failed_checks", "check", "verification"):
        del repair[key]
    assert validate(record) == []


def test_a_verify_failure_with_an_unread_proxy_log_is_neither_marked_nor_repaired(record):
    gomod = unit(record, "gomod-minor-patch")
    gomod["verification"]["refused_hosts"] = None
    assert any("is unknown, yet it is marked" in p for p in validate(record))
    del gomod["marker"]
    gomod["repair"]["before"]["verification"]["refused_hosts"] = None
    assert any("the failed verification isn't repaired" in p for p in validate(record))


def test_a_held_unit_keeps_the_verification_it_was_held_on(record):
    held = unit(record, "security-docker-alpine")
    held["verification"] = copy.deepcopy(unit(record, "actions-minor-patch")["verification"])
    held["verification"]["refused_hosts"] = ["dl.example.org"]
    assert validate(record) == []


def test_work_waits_for_the_budget_once_too_little_is_left(record):
    """The fixture's agent steps cost $3.20: what is left decides, for a deferred unit and for
    a deferred repair of the integration."""
    record["integration"]["repair"] = {
        "state": "deferred",
        "failed_checks": ["Build and test .NET solution"],
        "detail": "Too little is left of the run's agent cap.",
        "waits_for_budget": True,
    }
    dotnet = unit(record, "dotnet-major")
    dotnet["waits_for_budget"] = True
    enough = "waits_for_budget: yet enough was left for a step"
    assert validate(record) == [
        f"$.units[{dotnet['position'] - 1}].{enough}",
        f"$.integration.repair.{enough}",
    ]
    record["spending"]["cap_usd"] = 3.4
    # The last agent step of the run started with $1.10 left of the lower cap.
    unit(record, "lifecycle-golang-1.24")["steps"][0]["budget_usd"] = 1.1
    assert validate(record) == []


def test_only_a_deferred_repair_waits_for_the_budget(record):
    record["integration"]["repair"] = {
        "state": "not_run",
        "failed_checks": ["Build and test .NET solution"],
        "detail": "The agent couldn't be started.",
        "waits_for_budget": True,
    }
    assert [p.split(":")[0] for p in validate(record)] == ["$.integration.repair.state"]


def test_only_a_unit_without_a_result_waits_for_the_budget(record):
    waiting = unit(record, "dotnet-major") | {"waits_for_budget": True}
    accepted = []
    for outcome in OUTCOMES:
        record["units"][waiting["position"] - 1] = waiting | {"outcome": outcome}
        if not any("is not one of ['deferred'" in p for p in validate(record)):
            accepted.append(outcome)
    assert sorted(accepted) == sorted([*UNSETTLED, "closed_by_maintainer"])


@pytest.mark.parametrize(
    ("closed_by", "targets_read", "refused"),
    [("maintainer", True, True), ("maintainer", False, False), ("unknown", True, False)],
)
def test_a_unit_the_maintainer_is_known_to_have_closed_doesnt_wait_for_the_budget(
    record, closed_by, targets_read, refused
):
    waiting = unit(record, "dotnet-major")
    targets = [{k: t[k] for k in TARGET_FIELDS} for t in waiting["targets"]]
    waiting |= {
        "outcome": "closed_by_maintainer",
        "closed_pr": {"closed_by": closed_by, "targets": targets if targets_read else None},
        "waits_for_budget": True,
    }
    problem = f"$.units[{waiting['position'] - 1}].waits_for_budget: yet the unit has a result"
    problems = validate(record)
    assert any("yet enough was left" in p for p in problems)  # past the schema
    assert (problem in problems) is refused


def test_waiting_for_the_budget_is_absent_rather_than_false(record):
    unit(record, "dotnet-major")["waits_for_budget"] = False
    assert any("True was expected" in p for p in validate(record))


def nothing_may_be_pushed(r):
    r["integration"]["guard"] = {
        "state": "unknown",
        "problems": [{"setting": "default workflow permissions", "detail": "unreadable"}],
    }
    a_permissions_escalation(r)
    r["escalations"][-1]["concerns"] = {"setting": "default workflow permissions"}
    r["integration"]["push"] = {"state": "not_attempted"}
    r["integration"]["base_branch"] = {"state": "not_attempted"}
    for u in r["units"]:
        if u.get("marker", {}).get("state") == "pushed":
            u["marker"] = {**u["marker"], "state": "not_pushed", "detail": "Nothing is pushed."}


def test_a_repair_whose_proxy_log_couldnt_be_read_passes(record):
    """The repair is spent but not remembered: the next run tries the unit again."""
    left = unit(record, "lifecycle-golang-1.24")
    apply = left["steps"][0]
    # The step's $0.90 split over the apply and its repair, so the run's spending is the same.
    left["steps"] = [
        apply | {"refused_hosts": [], "result": apply["result"] | {"cost_usd": 0.8}},
        apply | {"role": "repair", "result": apply["result"] | {"cost_usd": 0.1}},
    ]
    left["repair"] = {
        "state": "not_remembered",
        "trigger": "verification",
        "detail": "What the sandbox's proxy refused the repair is unknown.",
        "before": unit(record, "gomod-minor-patch")["repair"]["before"],
    }
    assert validate(record) == []


def test_a_run_that_may_push_nothing_passes(record):
    nothing_may_be_pushed(record)
    assert validate(record) == []


def first_built_then_kept(r):
    carried(r)["integration"]["found"]["state"] = "same_scan"
    unit(r, "go-proxy")["joined"] = "built"
    unit(r, "go-proxy")["steps"][0].update(this_run=True, refused_hosts=[], budget_usd=1.5)
    unit(r, "actions-minor-patch")["joined"] = "kept"
    unit(r, "actions-minor-patch")["steps"][0]["this_run"] = False


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "a marker pushed when nothing may be pushed",
            lambda r: (
                (nothing_may_be_pushed(r), unit(r, "microsoft")["marker"].pop("detail"))
                and unit(r, "microsoft")["marker"].update(state="pushed")
            ),
            "$.units[6].marker.state: pushed, yet nothing may be pushed this run",
        ),
        (
            "sdlc/trial moved when nothing may be pushed",
            lambda r: (
                nothing_may_be_pushed(r),
                r["integration"]["search"].update(
                    state="testing",
                    testing={"unit": "go-proxy", "commit": "1" * 40, "result": "untested"},
                ),
                r["integration"]["search"].pop("culprit"),
                unit(r, "npm-minor-patch").update(outcome="deferred"),
                unit(r, "npm-minor-patch").pop("marker"),
            ),
            "sdlc/trial moved, yet nothing may be pushed",
        ),
        (
            "a dry run dispatched when nothing may be pushed",
            lambda r: (
                nothing_may_be_pushed(r),
                r["integration"]["dry_run"].update(
                    state="pending", dispatched=True, head=TIP, reason=None
                ),
                r["integration"]["dry_run"].pop("reason"),
            ),
            "dry_run.dispatched: yet nothing may be pushed",
        ),
        (
            "a step after one whose cost couldn't be read",
            lambda r: (
                unit(r, "lifecycle-alpine-3.20")["steps"][0].update(
                    result={"error": "No JSON result."}
                ),
                r["spending"].update(spent_usd=None, reason="A step's cost couldn't be read."),
            ),
            "agent step 2 started after a step whose cost couldn't be read",
        ),
        (
            "a step started under the minimum",
            lambda r: (
                r["spending"].update(cap_usd=1.2),
                unit(r, "lifecycle-alpine-3.20")["steps"][0].update(budget_usd=1.2),
            ),
            "agent step 2 started with 0.30 left, under the minimum",
        ),
        (
            "a kept group above a built one",
            first_built_then_kept,
            "$.units[4].joined: kept, yet it isn't in the bottom of the branch as found",
        ),
        (
            "a carried unit on a branch of the same scanned commit",
            lambda r: carried(r)["integration"]["found"].update(state="same_scan"),
            "carried, yet the branch wasn't found on an earlier commit",
        ),
        (
            "a kept unit on a branch of an earlier scanned commit",
            lambda r: r["integration"]["found"].update(state="moved"),
            "kept, yet it isn't in the bottom of the branch as found",
        ),
        (
            "an integrated unit whose verification met a refused host",
            lambda r: unit(r, "actions-minor-patch")["verification"].update(
                refused_hosts=["dl.example.org"]
            ),
            "integrated, yet the sandbox's proxy refused 'dl.example.org'",
        ),
        (
            "an integrated unit whose verification's proxy log couldn't be read",
            lambda r: unit(r, "actions-minor-patch")["verification"].update(refused_hosts=None),
            "integrated, yet what the sandbox's proxy refused is unknown",
        ),
        (
            "an integrated unit whose agent step's proxy log couldn't be read",
            lambda r: (
                unit(carried(r), "go-proxy")["steps"][0].update(
                    this_run=True, refused_hosts=None, budget_usd=1.5
                ),
                unit(r, "go-proxy").update(joined="built"),
            ),
            "integrated, yet what the sandbox's proxy refused is unknown",
        ),
        (
            "a releasable tip whose release PR's CI failed readably",
            lambda r: releasable(r)["release_pr"].update(
                ci={
                    "state": "failed",
                    "head": TIP,
                    "check_runs": [
                        {
                            "name": "CI result",
                            "status": "completed",
                            "conclusion": "failure",
                            "app": "github-actions",
                        }
                    ],
                    "failed_checks": [
                        {
                            "name": "CI result",
                            "conclusion": "failure",
                            "base": "new",
                            "readable": True,
                        }
                    ],
                    "base": {"state": "read"},
                }
            ),
            "releasable, yet the release PR's CI failed on the tip",
        ),
        (
            "a passed dry run that names nothing it built",
            lambda r: releasable(r)["integration"]["dry_run"].update(outputs=[]),
            "the dry run passed, yet it names nothing it built",
        ),
        (
            "a unit left out built on another state than the one below it",
            lambda r: unit(r, "microsoft").update(built_on="1" * 40),
            "$.units[6].built_on: not the integration's state below it",
        ),
        (
            "a group whose repair disagrees with its steps",
            lambda r: r["integration"]["groups"][0].update(repair=True),
            "'go-proxy''s repair disagrees with its steps",
        ),
    ],
)
def test_consistency_rejects_after_review(record, description, change, expected):
    change(record)
    problems = validate(record)
    assert any(expected in p for p in problems), (description, problems)


def test_a_sandbox_that_didnt_start_has_no_image(record):
    gomod = unit(record, "gomod-minor-patch")
    test_a_verification_that_couldnt_run_is_unknown_with_its_reason(record)
    gomod["verification"]["image"] = None
    assert validate(record) == []


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v.pop("reason"),
        lambda v: v.update(refused_hosts=[]),
        lambda v: v.update(go=[{"module": "proxy", "version": "go1.27.4"}]),
        lambda v: v["commands"].append(
            {
                "name": "go version",
                "command": ["go", "version"],
                "directory": "proxy",
                "state": "passed",
                "exit_code": 0,
                "duration_s": 1,
            }
        ),
    ],
)
def test_no_image_is_only_a_sandbox_that_didnt_start(record, change):
    gomod = unit(record, "gomod-minor-patch")
    test_a_verification_that_couldnt_run_is_unknown_with_its_reason(record)
    gomod["verification"]["image"] = None
    change(gomod["verification"])
    assert any("only when the sandbox didn't start" in p for p in validate(record))


def test_a_passed_dry_run_names_its_run(record):
    releasable(record)["integration"]["dry_run"].pop("run")
    assert any("'run' is a required property" in p for p in validate(record))


def test_a_proxy_log_that_couldnt_be_read_makes_verification_unknown(record):
    """null is unknown, never "nothing refused": the verification is unknown, with its reason."""
    unknown_proxy_log(record)
    assert validate(record) == []


def test_the_appliers_step_lists_the_derived_targets_it_moved(record):
    """Decision 5: the step lists them; the check works out its own."""
    derived = {
        "dependency": "dockerfile:proxy/Dockerfile:docker.io/library/golang",
        "current": "1.25-alpine",
        "version": "1.26-alpine",
        "raise": {"file": "proxy/go.mod", "from": "1.25.14", "to": "1.26.0"},
    }
    step = unit(record, "gomod-minor-patch")["steps"][0]
    step["derived_targets"] = [derived]
    assert validate(record) == []
    step["derived_targets"] = []
    assert any("is not valid under any of the given schemas" in p for p in validate(record))


def test_a_guard_failing_right_before_the_release_push_keeps_earlier_pushes_valid(record):
    found = releasable(record)
    found["integration"]["push"] = {"state": "not_needed"}
    problem = {"setting": "workflow .github/workflows/new.yml", "detail": "it would run"}
    found["integration"]["guard"] = {"state": "failed", "problems": [problem], "rechecked": True}
    found["escalations"].append(
        {
            "category": "permissions",
            "concerns": {"setting": problem["setting"]},
            "reason": "A setting of the fork's guard isn't met.",
            "evidence": [problem["detail"]],
            "holds": "pushes",
        }
    )
    found["release_pr"] = {
        "action": "none",
        "reason": "Nothing is pushed while the guard isn't met.",
    }
    assert validate(found) == []
    # Not read again: the push happened with the guard failing.
    del found["integration"]["guard"]["rechecked"]
    assert any("$.integration.push" in p for p in validate(found))
    # A release PR opened or updated once the guard failed never passes.
    found["integration"]["guard"]["rechecked"] = True
    found["release_pr"] = {
        "action": "updated",
        "pr": {"number": 151, "url": "https://github.com/alanta/azure-egress-proxy/pull/151"},
        "head": found["integration"]["tip"],
    }
    assert any("$.release_pr.action" in p for p in validate(found))


CRYPTO = "gomod:proxy/go.mod:golang.org/x/crypto"
RAISED = {
    "dependency": CRYPTO,
    "planned": "v0.58.1-0.20261009181718-2f1f834330b2",
    "version": "v0.60.0",
    "required_by": {"dependency": "gomod:proxy/go.mod:golang.org/x/net", "version": "v0.64.0"},
}
RAISED_REVIEW = {"kind": "raised_target", "dependency": CRYPTO, "version": "v0.60.0"}


def raised_unit(record):
    """actions-minor-patch, given the targets of #78 to raise one by another."""
    actions = unit(record, "actions-minor-patch")
    actions["targets"] += [
        {"dependency": CRYPTO, "current": "v0.55.0", "version": RAISED["planned"]},
        {
            "dependency": RAISED["required_by"]["dependency"],
            "current": "v0.58.0",
            "version": "v0.64.0",
        },
    ]
    actions["check"]["compared"] += [CRYPTO, RAISED["required_by"]["dependency"]]
    return actions


def test_a_target_gos_version_selection_raised_is_listed_for_review(record):
    actions = raised_unit(record)
    actions["check"]["raised_targets"] = [RAISED]
    actions["review"].insert(0, RAISED_REVIEW)
    assert validate(record) == []


@pytest.mark.parametrize(
    "change, expected",
    [
        (
            lambda u: u["check"].update(raised_targets=[RAISED]),
            "not the raises and pins its check found",
        ),
        (lambda u: u["review"].append(RAISED_REVIEW), "not the raises and pins its check found"),
        (
            lambda u: (
                u["check"].update(raised_targets=[RAISED]),
                u["review"].append(RAISED_REVIEW | {"version": "v0.61.0"}),
            ),
            "not the raises and pins its check found",
        ),
        (lambda u: u["review"].append({"kind": "raised_target", "dependency": CRYPTO}), "version"),
        (lambda u: u["review"].append({"kind": "breaking", "version": "v1.0.0"}), "version"),
        (lambda u: u["check"].update(raised_targets=[]), "raised_targets"),
        (
            lambda u: (
                u["check"].update(raised_targets=[RAISED | {"planned": "v0.59.0"}]),
                u["review"].append(RAISED_REVIEW),
            ),
            "not a target raised for the cause it names",
        ),
        (
            lambda u: (
                u["check"].update(
                    raised_targets=[
                        RAISED | {"required_by": {"dependency": CRYPTO, "version": "v0.60.0"}}
                    ]
                ),
                u["review"].append(RAISED_REVIEW),
            ),
            "not a target raised for the cause it names",
        ),
    ],
)
def test_a_raised_target_is_listed_exactly_when_the_check_found_it(record, change, expected):
    change(raised_unit(record))
    problems = validate(record)
    assert any(expected in p for p in problems), problems


def test_the_report_says_which_target_go_raised_and_why(record):
    from sdlc.prepare_report import render

    test_a_target_gos_version_selection_raised_is_listed_for_review(record)
    out = render(record)
    assert (
        "raised past target by Go's version selection: "
        f"{CRYPTO} v0.58.1-0.20261009181718-2f1f834330b2 → v0.60.0, which "
        "gomod:proxy/go.mod:golang.org/x/net at v0.64.0 requires"
    ) in out
    assert (
        f"{CRYPTO} went past its target to v0.60.0: Go's version selection raised it, since "
        "another target requires that version"
    ) in out


APPHOST_LOCK = "src/AppHost/packages.lock.json"
ASPIRE_HOSTING = f"locked:{APPHOST_LOCK}:Aspire.Hosting"
MESSAGEPACK = f"locked:{APPHOST_LOCK}:MessagePack"
HTTP_DRIFT = f"locked:{APPHOST_LOCK}:Microsoft.Extensions.Http"
BCL = "locked:src/ControlPlane/packages.lock.json:Microsoft.Bcl.Cryptography"
BCL_TESTS = "locked:src/ControlPlane.Tests/packages.lock.json:Microsoft.Bcl.Cryptography"
SDK = "nuget:src/AppHost/AppHost.csproj:Aspire.AppHost.Sdk"
HTTP = "nuget:Directory.Packages.props:Microsoft.Extensions.Http"
PROJECTS = [
    "src/ControlPlane.Tests/ControlPlane.Tests.csproj",
    "src/ControlPlane/ControlPlane.csproj",
]
SDK_RAISE = {"dependency": SDK, "current": "13.5.4", "version": "13.6.5", "sets": [ASPIRE_HOSTING]}
FORCED = {"file": APPHOST_LOCK, "package": "Aspire.Hosting.AppHost", "version": "10.0.14"}
FORCED_RAISE = {
    "dependency": HTTP,
    "current": "10.0.12",
    "version": "10.0.14",
    "required_by": FORCED,
}
PIN = {
    "dependency": "nuget:Directory.Packages.props:Microsoft.Bcl.Cryptography",
    "version": "10.0.16",
    "projects": PROJECTS,
    "central": "Directory.Packages.props",
}
REQUIRED = {
    "dependency": MESSAGEPACK,
    "planned": "2.5.303",
    "version": "2.5.307",
    "required_by": {"file": APPHOST_LOCK, "package": "Aspire.Hosting", "version": "2.5.307"},
}
SUPERSEDED = {
    "dependency": HTTP_DRIFT,
    "planned": "10.0.12",
    "version": "10.0.14",
    "superseded_by": {"dependency": HTTP, "version": "10.0.14"},
}


def nuget_unit(record):
    """actions-minor-patch, given the nuget-root targets of the subject at 33eb4ad, reached
    through an SDK raise, the central raise it forces, a pin, and two targets ending above
    their plan: one required by another package, one superseded by the forced raise."""
    actions = unit(record, "actions-minor-patch")
    actions["targets"] += [
        {"dependency": ASPIRE_HOSTING, "current": "13.5.4", "version": "13.6.5"},
        {"dependency": MESSAGEPACK, "current": "2.5.302", "version": "2.5.303"},
        {"dependency": HTTP_DRIFT, "current": "10.0.11", "version": "10.0.12"},
        {"dependency": BCL, "current": "10.0.11", "version": "10.0.16"},
        {"dependency": BCL_TESTS, "current": "10.0.11", "version": "10.0.16"},
    ]
    changed = [
        "Directory.Packages.props",
        "src/AppHost/AppHost.csproj",
        APPHOST_LOCK,
        *PROJECTS,
        "src/ControlPlane.Tests/packages.lock.json",
        "src/ControlPlane/packages.lock.json",
    ]
    actions["steps"][0]["changed_files"] += changed
    check = actions["check"]
    check["compared"] += [t["dependency"] for t in actions["targets"][1:]] + [SDK, HTTP]
    check["changed_paths"] += changed
    check["derived_targets"] = copy.deepcopy([SDK_RAISE, FORCED_RAISE])
    check["pins"] = copy.deepcopy([PIN])
    check["raised_targets"] = copy.deepcopy([REQUIRED, SUPERSEDED])
    actions["review"] += [
        {"kind": "sdk_raise", "dependency": SDK, "version": "13.6.5"},
        {"kind": "forced_raise", "dependency": HTTP, "version": "10.0.14", "required_by": FORCED},
        {"kind": "raised_target", "dependency": MESSAGEPACK, "version": "2.5.307"},
        {
            "kind": "pin",
            "dependency": PIN["dependency"],
            "version": "10.0.16",
            "projects": PROJECTS,
        },
    ]
    return actions


def test_a_nuget_change_with_an_sdk_raise_a_forced_raise_and_a_pin_passes(record):
    nuget_unit(record)
    assert validate(record) == []


def test_the_report_says_each_raise_and_pin_with_its_cause(record):
    nuget_unit(record)
    out = render(record)
    assert (
        "- Needs review: path (.github/workflows/ci.yml); raises the MSBuild SDK "
        "Aspire.AppHost.Sdk to 13.6.5; raises the central version of Microsoft.Extensions.Http "
        f"to 10.0.14, required by Aspire.Hosting.AppHost in {APPHOST_LOCK}; {MESSAGEPACK} went "
        "past its target to 2.5.307: NuGet's resolution raised it, since another package of its "
        "lock file requires that version; pins Microsoft.Bcl.Cryptography 10.0.16 in "
        f"{PROJECTS[0]} and {PROJECTS[1]}"
    ) in out
    assert (
        f"  - raised past target by NuGet's resolution: {MESSAGEPACK} 2.5.303 \u2192 2.5.307, "
        f"the minimum Aspire.Hosting requires in {APPHOST_LOCK}"
    ) in out
    assert (
        f"  - raised past target, superseded by {HTTP}'s move to 10.0.14: {HTTP_DRIFT} "
        "10.0.12 \u2192 10.0.14"
    ) in out
    assert (
        f"  - pin: {PIN['dependency']} at 10.0.16 in {PROJECTS[0]} and {PROJECTS[1]}, declared "
        "in Directory.Packages.props"
    ) in out
    assert (
        "  - needs review: .github/workflows/ci.yml; the MSBuild SDK raise; the forced raise; "
        "the raised target; the pin"
    ) in out
    assert (
        f"  - derived target: {SDK} 13.5.4 to 13.6.5, the MSBuild SDK raise that sets "
        f"{ASPIRE_HOSTING}"
    ) in out
    assert (
        f"  - derived target: {HTTP} 10.0.12 to 10.0.14, the minimum Aspire.Hosting.AppHost "
        f"requires in {APPHOST_LOCK}"
    ) in out


def _review(kind):
    def change(u):
        u["review"] = [r for r in u["review"] if r["kind"] != kind]

    return change


@pytest.mark.parametrize(
    "change, expected",
    [
        (
            lambda u: u["check"]["derived_targets"][1].update(sets=[ASPIRE_HOSTING]),
            "is valid under each of {'required': ['required_by']}, {'required': ['sets']}",
        ),
        (
            lambda u: u["check"]["derived_targets"][1].pop("required_by"),
            "derived_targets[1]: {'dependency': 'nuget:Directory.Packages.props:Microsoft."
            "Extensions.Http', 'current': '10.0.12', 'version': '10.0.14'} is not valid under any "
            "of the given schemas",
        ),
        (
            lambda u: u["check"]["derived_targets"][0].update(sets=[MESSAGEPACK, ASPIRE_HOSTING]),
            "derived_targets[0].sets: not sorted",
        ),
        (
            # A forced raise, but no SDK raise of the change forces it.
            lambda u: u["check"]["derived_targets"].pop(0),
            "derived_targets[0].required_by: not in a lock file an SDK raise reaches",
        ),
        (
            # A forced raise in a lock file where the SDK raise reaches no target.
            lambda u: u["check"]["derived_targets"][1]["required_by"].update(
                file="src/ControlPlane/packages.lock.json"
            ),
            "derived_targets[1].required_by: not in a lock file an SDK raise reaches",
        ),
        (
            lambda u: u["check"]["derived_targets"][0].update(sets=[HTTP]),
            "sets: not a NuGet SDK's raise of locked targets of the unit",
        ),
        (
            # A target of the unit, but not a locked one.
            lambda u: u["check"]["derived_targets"][0].update(sets=[u["targets"][0]["dependency"]]),
            "sets: not a NuGet SDK's raise of locked targets of the unit",
        ),
        (
            lambda u: u["check"]["derived_targets"][0].update(dependency="regex:global.json:sdk"),
            "derived_targets[0].sets: not a NuGet SDK's raise of locked targets of the unit",
        ),
        (
            lambda u: u["check"]["derived_targets"][1].update(version="10.0.15"),
            "required_by: not the minimum a NuGet declaration rose to",
        ),
        (
            lambda u: u["check"]["derived_targets"][1].update(dependency="regex:a.props:Http"),
            "derived_targets[1].required_by: not the minimum a NuGet declaration rose to",
        ),
        (
            # A go raise the check lists, given for a NuGet declaration.
            lambda u: (
                u["check"]["directive_raises"].append(
                    {"file": "proxy/go.mod", "directive": "go", "from": "1.25.14", "to": "1.26.0"}
                ),
                u["check"]["derived_targets"][1].pop("required_by"),
                u["check"]["derived_targets"][1].update(
                    {"raise": {"file": "proxy/go.mod", "from": "1.25.14", "to": "1.26.0"}}
                ),
            ),
            "derived_targets[1].raise: not a go raise the check lists of a Go declaration",
        ),
        (lambda u: u["check"]["pins"][0].update(projects=PROJECTS[::-1]), "projects: not sorted"),
        (
            lambda u: u["check"]["pins"][0].update(central="src/Directory.Packages.props"),
            "not a declaration in its central file",
        ),
        (lambda u: u["check"].update(pins=[]), "pins"),
        (
            lambda u: u["check"]["pins"][0].update(version="10.0.15"),
            "pins[0].projects[0]: its lock file has no target of the unit at the pin",
        ),
        (
            lambda u: u["check"]["pins"][0].update(
                dependency="nuget:Directory.Packages.props:MessagePack"
            ),
            "pins[0].projects[0]: its lock file has no target of the unit at the pin",
        ),
        (
            # The package is a target in the other project's lock file only.
            lambda u: u["targets"].remove(
                {"dependency": BCL_TESTS, "current": "10.0.11", "version": "10.0.16"}
            ),
            "pins[0].projects[0]: its lock file has no target of the unit at the pin",
        ),
        (
            # A superseding declaration of another package.
            lambda u: u["check"]["raised_targets"][1].update(
                version="13.6.5", superseded_by={"dependency": SDK, "version": "13.6.5"}
            ),
            "raised_targets[1]: not a target raised for the cause it names",
        ),
        (
            # A Go module target's cause, given for a locked target.
            lambda u: u["check"]["raised_targets"][0].update(
                required_by={"dependency": HTTP_DRIFT, "version": "10.0.12"}
            ),
            "raised_targets[0]: not a target raised for the cause it names",
        ),
        (
            lambda u: u["check"]["raised_targets"][0].update(
                superseded_by=SUPERSEDED["superseded_by"]
            ),
            "raised_targets[0]",
        ),
        (
            lambda u: u["check"]["raised_targets"][0]["required_by"].update(package="MessagePack"),
            "not a target raised for the cause it names",
        ),
        (
            lambda u: u["check"]["raised_targets"][0]["required_by"].update(version="2.5.306"),
            "not a target raised for the cause it names",
        ),
        (
            lambda u: u["check"]["raised_targets"][1]["superseded_by"].update(version="10.0.15"),
            "not a target raised for the cause it names",
        ),
        (_review("sdk_raise"), "not the raises and pins its check found"),
        (_review("forced_raise"), "not the raises and pins its check found"),
        (_review("pin"), "not the raises and pins its check found"),
        (
            lambda u: u["review"].append(
                {"kind": "raised_target", "dependency": HTTP_DRIFT, "version": "10.0.14"}
            ),
            "not the raises and pins its check found",
        ),
        (
            lambda u: u["review"].append({"kind": "pin", "dependency": SDK, "version": "1"}),
            "projects",
        ),
        (
            lambda u: u["review"].append(
                {"kind": "sdk_raise", "dependency": SDK, "version": "13.6.5", "projects": PROJECTS}
            ),
            "projects",
        ),
    ],
)
def test_a_nuget_change_is_held_to_what_its_check_found(record, change, expected):
    change(nuget_unit(record))
    problems = validate(record)
    assert any(expected in p for p in problems), problems


def test_a_change_needs_review_for_its_moves_beyond_its_plan_alone(record):
    actions = nuget_unit(record)
    ci = ".github/workflows/ci.yml"
    actions["steps"][0]["changed_files"].remove(ci)
    actions["check"]["changed_paths"].remove(ci)
    actions["check"]["review_paths"] = []
    actions["review"] = [r for r in actions["review"] if r["kind"] != "path"]
    assert validate(record) == []
    actions["check"]["needs_review"] = False
    assert any(".needs_review: disagrees" in p for p in validate(record))


def test_a_record_without_the_closing_sections_is_valid(record):
    for section in ("closing", "closed_prs", "prs_not_closed"):
        del record[section]
    assert validate(record) == []
    assert "Unit PRs not closed" not in render(record)


def test_an_earlier_record_whose_closing_wasnt_done_still_reads_as_written(record):
    record["closing"] = {"state": "not_done", "reason": "Not closed yet."}
    record["closed_prs"] = record["prs_not_closed"] = []
    assert validate(record) == []
    assert "Unit PRs not closed: Not closed yet." in render(record)
    record["closed_prs"] = [{"unit": "gone", "pr": record["release_pr"]["pr"], "reason": "gone"}]
    assert "$.closed_prs: PRs are listed, yet closing says it wasn't done" in validate(record)


def agent_step(record):
    return next(
        s for u in record["units"] for s in u["steps"] if s["kind"] == "agent" and s["this_run"]
    )


def test_a_record_with_every_new_part_filled_is_valid(record):
    assert agent_step(record)["log"].startswith("logs/")
    assert {"follow", "status_issue", "needs"} <= record.keys()
    assert validate(record) == []


def test_the_new_parts_other_than_the_stages_may_be_left_out(record):
    for part in ("follow", "status_issue", "needs"):
        del record[part]
    for unit in record["units"]:
        for step in unit["steps"]:
            step.pop("log", None)
            step.pop("tool_calls", None)
    assert validate(record) == []


@pytest.mark.parametrize(
    ("change", "where"),
    [
        (lambda r: agent_step(r).update(log="runs/x.log"), "log"),
        (lambda r: agent_step(r).update(log="/var/logs/x.log"), "log"),
        (lambda r: agent_step(r).update(log="logs/../x.log"), "log"),
        (lambda r: agent_step(r).update(log="logs/..x.log"), "log"),
        (lambda r: agent_step(r).update(log="logs/a/b.log"), "log"),
        (lambda r: agent_step(r).update(tool_calls={"<b>x</b>": 1}), "tool_calls"),
        (lambda r: agent_step(r).update(tool_calls={"Bash": 0}), "tool_calls"),
        (lambda r: r["follow"].update(stop="gave_up"), "follow"),
        (lambda r: r["follow"].update({"pass": 0}), "follow"),
        (lambda r: r["follow"].pop("spent_usd"), "follow"),
        (lambda r: r["follow"].pop("stop") and r["follow"].pop("stage"), "follow"),
        (lambda r: r["follow"].pop("stage"), "follow"),
        (lambda r: r["follow"].update(stop="release_pr", stage="ci"), "follow"),
        (lambda r: r["follow"].update(stop="nothing_to_release"), "follow"),
        (lambda r: r["needs"].update(state="skipped"), "needs"),
        (lambda r: r["integration"]["releasable"]["stages"][0].update(state="done"), "stages"),
        (lambda r: r["integration"]["releasable"]["stages"][0].update(stage="build"), "stages"),
        (lambda r: r["integration"]["releasable"].pop("stages"), "releasable"),
        (lambda r: r["status_issue"].update(state="reopened"), "status_issue"),
        (lambda r: r["status_issue"].update(state="failed"), "status_issue"),
        (lambda r: r["status_issue"].update(reason="why"), "status_issue"),
        (lambda r: r["needs"]["needs"][0].update(key="not a hash"), "needs"),
        (lambda r: r["needs"]["needs"][0].update(category="other"), "needs"),
        (lambda r: r["needs"]["needs"][0].update(action="reopened"), "needs"),
    ],
)
def test_a_new_part_outside_its_schema_is_refused(record, change, where):
    change(record)
    problems = validate(record)
    assert any(where in p for p in problems), problems


def test_an_earlier_step_has_no_log(record):
    earlier = next(
        s for u in record["units"] for s in u["steps"] if s["kind"] == "agent" and not s["this_run"]
    )
    earlier["log"] = "logs/go-proxy-apply.log"
    assert validate(record)


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s.__setitem__(slice(2, 4), [s[3], s[2]]),  # out of order
        lambda s: s.__setitem__(2, s[3]),  # twice
        lambda s: s.pop(2),  # one skipped
        lambda s: s.pop(0),  # not from the first
    ],
)
def test_the_stages_are_those_checked_in_order(record, change):
    change(record["integration"]["releasable"]["stages"])
    assert validate(record) == [
        "$.integration.releasable.stages: not the stages in the order they are checked"
    ]


def test_each_need_is_listed_once_with_its_own_issue(record):
    needs = record["needs"]["needs"]
    needs[1]["key"] = needs[0]["key"]
    assert validate(record) == ["$.needs.needs: a need is listed twice"]
    needs[1]["key"], needs[1]["issue"] = "b" * 64, needs[0]["issue"]
    assert validate(record) == ["$.needs.needs: two needs name the same issue"]


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (
            lambda r: r["spending"].update(cap_usd=r["follow"]["cap_usd"] + 1),
            "$.spending.cap_usd: more than the run's cap",
        ),
        (
            lambda r: r["follow"].update(spent_usd=r["spending"]["spent_usd"] - 0.1),
            "$.spending.spent_usd: more than the run spent so far",
        ),
        (
            lambda r: r["follow"].update({"pass": 1, "spent_usd": r["follow"]["spent_usd"] + 1}),
            "$.follow: the first pass's spending isn't the run's so far",
        ),
    ],
)
def test_a_pass_spends_within_the_run(record, change, problem):
    change(record)
    assert validate(record) == [problem]
