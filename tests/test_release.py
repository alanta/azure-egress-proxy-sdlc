"""The release PR's title and body (integrated-release, design decision 10; task 8.2)."""

import copy
import json
from pathlib import Path

import pytest

from sdlc import release

RECORDS = Path(__file__).parent / "fixtures" / "records"
TIP = "5555555555555555555555555555555555555555"
X_NET = "gomod:proxy/go.mod:golang.org/x/net"
GO = "gomod:proxy/go.mod:go"
ASPIRE = "nuget:src/AppHost/AppHost.csproj:Aspire.AppHost.Sdk"


def scan():
    """The v4 scan fixture: go-proxy (security on x/net, and lifecycle) and microsoft."""
    return json.loads((RECORDS / "valid.json").read_text())


def target(dependency, current, version, **extra):
    return {"dependency": dependency, "current": current, "version": version, **extra}


def prepared():
    """The v2 prepare fixture made releasable, holding go-proxy and microsoft from the scan
    fixture, with a unit left out and one held."""
    record = json.loads((RECORDS / "prepare.v2.valid.json").read_text())
    selected = {u["name"]: u for u in scan()["selection"]["units"]}
    units = {u["name"]: u for u in record["units"]}
    go_proxy = units["go-proxy"]
    go_proxy["targets"] = [
        {k: t[k] for k in ("dependency", "current", "version")}
        for t in selected["go-proxy"]["targets"]
    ]
    go_proxy["review"] = [{"kind": "breaking"}, {"kind": "agent"}, {"kind": "directive_raise"}]
    microsoft = units["actions-minor-patch"]
    microsoft.update(
        name="microsoft",
        reasons=["batch"],
        breaking=False,
        targets=[target(ASPIRE, "13.5.0", "13.6.1")],
        review=[
            {"kind": "transitive_modules", "modules": ["nuget:Polly", "nuget:Polly.Core"]},
        ],
    )
    integration = record["integration"]
    del integration["search"], integration["repair"]
    integration["ci"] = {
        "state": "passed",
        "head": TIP,
        "check_runs": [{"name": "CI result", "status": "completed", "conclusion": "success"}],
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
    unit = units["npm-minor-patch"]
    unit.update(outcome="already_attempted", steps=[])
    return record


def only(record, *names):
    """The record with only the named units integrated."""
    for u in record["units"]:
        if u["outcome"] == "integrated" and u["name"] not in names:
            u["outcome"] = "deferred"
    return record


def test_a_routine_release_of_one_package():
    record = only(prepared(), "microsoft")
    record["units"][[u["name"] for u in record["units"]].index("microsoft")]["review"] = []
    assert release.title(record, scan()) == "Update Aspire.AppHost.Sdk to 13.6.1"


def test_go_proxys_title_names_go_first_and_counts_the_rest():
    record = only(prepared(), "go-proxy")
    go_proxy = release.released(record)[0]
    go_proxy["targets"] = [
        target(GO, "1.25.14", "1.27.5"),
        target("gomod:proxy/go.mod:github.com/klauspost/compress", "v1.19.2", "v1.20.2"),
        target("gomod:proxy/go.mod:golang.org/x/crypto", "v0.55.0", "v0.58.1"),
        target(X_NET, "v0.58.0", "v0.64.0"),
    ]
    # Derived targets don't count.
    go_proxy["derived_targets"] = [
        {
            "dependency": "dockerfile:proxy/Dockerfile:docker.io/library/golang",
            "current": "1.25-alpine",
            "version": "1.27-alpine",
            "raise": {"file": "proxy/go.mod", "from": "1.25.14", "to": "1.27.5"},
        }
    ]
    assert release.title(record, scan()) == "[needs review] Update Go to 1.27.5 and 3 more"


def test_a_package_in_two_files_counts_once():
    record = only(prepared(), "microsoft")
    unit = release.released(record)[0]
    unit["targets"].append(
        target("nuget:src/Other/Other.csproj:Aspire.AppHost.Sdk", "13.5.0", "13.6.1")
    )
    assert release.title(record, scan()) == "[needs review] Update Aspire.AppHost.Sdk to 13.6.1"


def test_unsafe_characters_are_replaced_and_long_names_cut():
    record = only(prepared(), "microsoft")
    unit = release.released(record)[0]
    unit["review"] = []
    unit["targets"] = [target("npm:package.json:a b`<x>[y](z)" + "n" * 200, "1", "2 3\n")]
    title = release.title(record, scan())
    assert title.startswith("Update a_b__x__y__z_n")
    name = title.removeprefix("Update ").split(" to ")[0]
    assert len(name) == release.NAME_LIMIT
    assert title.endswith(" to 2_3_")
    unit["targets"] += [target(f"npm:package.json:p{i}", "1", "2") for i in range(3)]
    assert len(release.title(record, scan())) <= release.TITLE_LIMIT


def test_the_body_lists_units_reasons_modules_validation_left_out_and_held():
    body = release.body(prepared(), scan())
    assert TIP in body
    assert "**Needs review:**" in body
    assert "- go-proxy: a breaking update; the agent made part of the change; raises a Go " in body
    assert "### go-proxy" in body and "### microsoft" in body
    # The scan's evidence and targets come along: x/net's advisory.
    assert "golang.org/x/net" in body and "Advisory" in body
    assert "- **Made by:** the agent" in body
    assert "- **Local verification:** passed in the run that built it" in body
    assert "## Review: supply chain" in body
    assert "- microsoft: adds 2 modules transitively: nuget:Polly, nuget:Polly.Core" in body
    assert "- **CI on the fork:** passed on " + TIP in body
    assert (
        "[the PR inside the fork](https://github.com/alanta-factory/azure-egress-proxy/pull/3)"
        in body
    )
    assert "- **Release dry run:** passed ([run](https://github.com/" in body
    assert "built binaries and images" in body
    assert "\n\n\n" not in body
    assert "## Left out" in body and "- gomod-minor-patch: left out, verification failed" in body
    assert "## Held for the maintainer" in body
    assert "- supply chain: security-docker-alpine\n" in body
    # The host the proxy refused is what the agent or the build asked for: not in a PR body.
    assert "dl.example.org" not in body


def test_the_body_is_the_same_for_the_same_record():
    assert release.body(prepared(), scan()) == release.body(prepared(), scan())


@pytest.mark.parametrize(
    ("dependency", "said"),
    [
        (X_NET, "no tagged release reaches the fix, so it pins a commit"),
        (GO, "it pins a commit"),
    ],
)
def test_a_pseudo_version_says_why_only_for_a_security_target(dependency, said):
    record = only(prepared(), "go-proxy")
    release.released(record)[0]["review"] = [{"kind": "pseudo_version", "dependency": dependency}]
    body = release.body(record, scan())
    assert f"pseudo-version target {dependency}: {said}" in body
    if dependency == GO:
        assert "no tagged release" not in body


def test_upstream_text_in_the_body_is_escaped():
    record = only(prepared(), "microsoft")
    unit = release.released(record)[0]
    unit["review"] = [{"kind": "transitive_modules", "modules": ["nuget:<img src=x>"]}]
    body = release.body(record, copy.deepcopy(scan()))
    assert "<img" not in body and "&lt;img" in body


def test_a_repaired_integration_needs_review():
    record = only(prepared(), "microsoft")
    release.released(record)[0]["review"] = []
    assert not release.needs_review(record)
    record["integration"]["repair"] = {"state": "passed", "failed_checks": ["CI result"]}
    assert release.title(record, scan()).startswith("[needs review] ")
    assert "- integration: the agent repaired the integration's CI" in release.body(record, scan())
