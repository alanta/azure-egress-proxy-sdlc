import copy
import json
import subprocess
from datetime import date
from pathlib import Path

import pytest

from sdlc import native, report
from sdlc.policy import NO_POLICY, Policy
from sdlc.selection import NAME_LENGTH, SelectionError, batch_window, branch_name, select

TRIAL = Policy({"source": "trial", "path": "policies/trial.renovate.json5"}, "{}", "{}")
# A day outside the batch window, and one inside it.
OUTSIDE = date(2026, 10, 15)
INSIDE = date(2026, 11, 3)


class Record:
    """A scan record built up by hand, with only what the selection reads."""

    def __init__(self, policy: Policy = TRIAL):
        self.record = {
            "schema_version": "4",
            "scanned_at": "2026-10-15T09:00:00+00:00",
            "policy": policy.source,
            "inventory": [],
            "candidates": [],
            "vulnerabilities": [],
            "lifecycle": [],
            "gaps": [],
        }

    def dependency(
        self, dep_id, current, *, ecosystem="nuget", name=None, state="outdated", **lookup
    ):
        name = name or dep_id.rsplit(":", 1)[-1]
        self.record["inventory"].append(
            {
                "id": dep_id,
                "ecosystem": ecosystem,
                "name": name,
                "current": current,
                "origin": "declared",
                "location": {"file": dep_id.split(":")[1]},
                "lookup": {"state": state, **lookup},
            }
        )
        return self

    def candidate(self, dep_id, update_type, version, *, held_by=None, **fields):
        candidate = {"dependency": dep_id, "update_type": update_type, "version": version}
        if held_by:
            candidate |= {"classification": "held_by_policy", "held_by": held_by}
        else:
            candidate["classification"] = "in_scope"
        self.record["candidates"].append(candidate | fields)
        return self

    def vulnerability(self, dep_id, advisory, fixed, *, reached=True, reached_by=None, **fields):
        """An advisory on a dependency. When a candidate reaches its fix, every in-scope
        candidate added so far does, unless `reached_by` says which."""
        affected = next(d["current"] for d in self.record["inventory"] if d["id"] == dep_id)
        vulnerability = {
            "advisory": advisory,
            "dependency": dep_id,
            "affected_version": affected,
            "fixed_version": fixed,
        }
        if fixed is not None or "last_affected" in fields:
            vulnerability["fix_reached_by_candidate"] = reached
            if reached is True and reached_by is None:
                reached_by = [
                    c["version"]
                    for c in self.record["candidates"]
                    if c["dependency"] == dep_id
                    and c["classification"] == "in_scope"
                    and c["update_type"] != "digest"
                ]
            if reached is not True:
                reached_by = [] if reached is False else None
            if reached_by is not None:
                vulnerability["fix_reached_by"] = reached_by
        vulnerability |= {"source": "osv", "reachability": "unknown"} | fields
        self.record["vulnerabilities"].append(vulnerability)
        return self

    def lifecycle(self, product, line, state, dependencies, **fields):
        locations = [
            next(d["location"] for d in self.record["inventory"] if d["id"] == dep_id)
            for dep_id in dependencies
        ]
        self.record["lifecycle"].append(
            {"product": product, "line": line, "state": state}
            | fields
            | {"dependencies": list(dependencies), "locations": locations}
        )
        return self

    def select(self, today=OUTSIDE, policy=TRIAL, scanned=None):
        return select(copy.deepcopy(self.record), policy, today, scanned=scanned)


def test_the_same_scan_is_selected_the_same_way_twice():
    record = (
        Record()
        .dependency("nuget:Directory.Packages.props:Azure.Core", "1.62.0")
        .candidate("nuget:Directory.Packages.props:Azure.Core", "minor", "1.63.0")
    )
    first = record.select(INSIDE)
    assert record.select(INSIDE) == first
    # The selection goes into the record as it is.
    assert json.loads(json.dumps(first)) == first


def test_the_defaults_and_the_window_are_part_of_the_selection():
    selection = Record().select(OUTSIDE)
    assert selection["date"] == "2026-10-15"
    assert selection["defaults"] == {
        "batch_window": {"first_day": 1, "last_day": 7},
        "minimum_release_age_days": 7,
    }
    assert selection["batch_window"] == {"open": False, "next_opens": "2026-11-01"}
    assert selection["units"] == [] and selection["not_prepared"] == []


@pytest.mark.parametrize(
    ("today", "is_open", "next_opens"),
    [
        (date(2026, 11, 1), True, "2026-12-01"),
        (date(2026, 11, 7), True, "2026-12-01"),
        (date(2026, 11, 8), False, "2026-12-01"),
        (date(2026, 12, 31), False, "2027-01-01"),
    ],
)
def test_the_batch_window_is_the_first_seven_days_of_the_month(today, is_open, next_opens):
    assert batch_window(today) == {"open": is_open, "next_opens": next_opens}


def test_a_record_classified_with_another_policy_is_refused():
    with pytest.raises(SelectionError, match="classified with policy"):
        Record(TRIAL).select(policy=NO_POLICY)


PROPS = "nuget:Directory.Packages.props:"
GO_MOD = "gomod:proxy/go.mod:"
PROXY = {"ecosystem": "go", "directory": "proxy"}
RUNTIME_HOLD = "NuGet packages stay on the .NET runtime's major"


def units(selection, reason=None):
    return {u["name"]: u for u in selection["units"] if reason is None or reason in u["reasons"]}


def targets(unit):
    return {t["dependency"]: t["version"] for t in unit["targets"]}


def reports(selection, kind):
    return [r for r in selection["not_prepared"] if r["kind"] == kind]


def vulnerable(
    dep="Serilog", current="1.2.0", fixed="1.2.3", reached=True, reached_by=None, **candidates
):
    """A NuGet package with an advisory, and its candidates as update type=version."""
    record = Record().dependency(PROPS + dep, current)
    for update_type, version in candidates.items():
        record.candidate(PROPS + dep, update_type, version)
    return record.vulnerability(
        PROPS + dep, "GHSA-1", fixed, reached=reached, reached_by=reached_by
    )


def test_a_reachable_and_an_unreachable_vulnerability_both_get_a_unit():
    record = (
        Record()
        .dependency(GO_MOD + "golang.org/x/net", "v0.58.0", ecosystem="go")
        .candidate(GO_MOD + "golang.org/x/net", "minor", "v0.60.0")
        .vulnerability(GO_MOD + "golang.org/x/net", "GO-1", "v0.60.0", reachability="reachable")
        .dependency(GO_MOD + "golang.org/x/crypto", "v0.55.0", ecosystem="go")
        .candidate(GO_MOD + "golang.org/x/crypto", "minor", "v0.56.0")
        .vulnerability(
            GO_MOD + "golang.org/x/crypto", "GO-2", "v0.56.0", reachability="not_reachable"
        )
    )
    # Both are selected, in the unit of the module they share.
    [unit] = record.select()["units"]
    assert unit["name"] == "go-proxy" and unit["reasons"] == ["security"]
    assert targets(unit) == {
        GO_MOD + "golang.org/x/crypto": "v0.56.0",
        GO_MOD + "golang.org/x/net": "v0.60.0",
    }
    assert [(a["advisory"], a["reachability"]) for a in unit["evidence"]["advisories"]] == [
        ("GO-2", "not_reachable"),
        ("GO-1", "reachable"),
    ]


def test_the_smallest_candidate_that_reaches_the_fix_is_the_target():
    selection = vulnerable(patch="1.2.5", minor="1.4.0").select()
    [unit] = selection["units"]
    assert unit["reasons"] == ["security"]
    assert unit["targets"] == [
        {
            "dependency": PROPS + "Serilog",
            "current": "1.2.0",
            "version": "1.2.5",
            "update_type": "patch",
            "age_days": "unknown",
        }
    ]


def test_a_patch_that_falls_short_of_the_fix_isnt_the_target():
    record = vulnerable(fixed="1.3.0", reached_by=["1.4.0"], patch="1.2.5", minor="1.4.0")
    [unit] = record.select()["units"]
    assert targets(unit) == {PROPS + "Serilog": "1.4.0"}


def test_a_higher_version_affected_again_isnt_the_target():
    # The advisory affects [0, 6.0.5) and [6.1.0, 6.1.2): the scan finds only 7.0.0 outside.
    record = vulnerable(
        current="6.0.1", fixed="6.0.5", reached_by=["7.0.0"], minor="6.1.1", major="7.0.0"
    )
    [unit] = record.select()["units"]
    assert targets(unit) == {PROPS + "Serilog": "7.0.0"}


def test_a_held_patch_is_passed_over_for_an_in_scope_minor():
    record = (
        Record()
        .dependency(PROPS + "Serilog", "1.2.0")
        .candidate(PROPS + "Serilog", "patch", "1.2.5", held_by="Patches wait")
        .candidate(PROPS + "Serilog", "minor", "1.4.0")
        # The scan lists in-scope candidates only; listing the held one too shows that the
        # selection doesn't rely on that alone to keep holds winning.
        .vulnerability(PROPS + "Serilog", "GHSA-1", "1.2.3", reached_by=["1.2.5", "1.4.0"])
    )
    [unit] = record.select()["units"]
    assert targets(unit) == {PROPS + "Serilog": "1.4.0"}


def test_a_record_that_doesnt_say_which_candidate_reaches_the_fix_has_no_target():
    record = vulnerable(patch="1.2.5")
    del record.record["vulnerabilities"][0]["fix_reached_by"]
    selection = record.select()
    assert selection["units"] == []
    [unknown] = reports(selection, "not_evaluated")
    assert unknown["detail"].endswith("but not which one, so there is no target.")


def test_a_last_affected_version_is_passed_by_a_higher_candidate_only():
    record = (
        Record()
        .dependency(PROPS + "Serilog", "1.2.0")
        .candidate(PROPS + "Serilog", "patch", "1.2.5")
        .candidate(PROPS + "Serilog", "minor", "1.4.0")
        .vulnerability(
            PROPS + "Serilog", "GHSA-1", None, last_affected="1.2.5", reached_by=["1.4.0"]
        )
    )
    [unit] = record.select()["units"]
    assert targets(unit) == {PROPS + "Serilog": "1.4.0"}
    assert unit["evidence"]["advisories"][0]["last_affected"] == "1.2.5"


def test_the_target_reaches_the_fix_of_every_advisory_on_the_declaration():
    record = vulnerable(patch="1.2.5", minor="1.4.0").vulnerability(
        PROPS + "Serilog", "GHSA-2", "1.3.0", reached_by=["1.4.0"]
    )
    [unit] = record.select()["units"]
    assert targets(unit) == {PROPS + "Serilog": "1.4.0"}
    assert [a["advisory"] for a in unit["evidence"]["advisories"]] == ["GHSA-1", "GHSA-2"]


def test_no_single_candidate_that_fixes_every_advisory_is_reported():
    record = vulnerable(reached_by=["1.2.5"], patch="1.2.5", minor="1.4.0").vulnerability(
        PROPS + "Serilog", "GHSA-2", "1.3.0", reached_by=["1.4.0"]
    )
    selection = record.select()
    assert selection["units"] == []
    [report] = reports(selection, "no_candidate")
    assert report["advisories"] == ["GHSA-1", "GHSA-2"]
    assert report["detail"] == (
        "No single in-scope candidate reaches the fix of every advisory on it "
        "(GHSA-1: 1.2.5; GHSA-2: 1.4.0)."
    )


def test_a_new_fixing_release_is_selected_without_a_minimum_age():
    record = (
        Record()
        .dependency(PROPS + "Serilog", "1.2.0")
        .candidate(PROPS + "Serilog", "patch", "1.2.5", released_at="2026-10-14T22:00:00+00:00")
        .vulnerability(PROPS + "Serilog", "GHSA-1", "1.2.3")
    )
    [unit] = record.select(date(2026, 10, 15))["units"]
    [target] = unit["targets"]
    assert target["version"] == "1.2.5"
    assert target["released_at"] == "2026-10-14T22:00:00+00:00"
    assert target["age_days"] == 1


def test_a_standard_library_vulnerability_selects_the_go_directive():
    record = (
        Record()
        .dependency(GO_MOD + "go", "1.26.2", ecosystem="golang-version")
        .candidate(GO_MOD + "go", "patch", "1.26.9")
        .vulnerability(
            GO_MOD + "go", "GO-2026-6599", "1.26.9", source="govulncheck", reachability="reachable"
        )
    )
    [unit] = record.select()["units"]
    assert unit["name"] == "go-proxy"
    assert unit["subject"] == {"scope": PROXY}
    assert targets(unit) == {GO_MOD + "go": "1.26.9"}
    assert unit["evidence"]["advisories"][0]["source"] == "govulncheck"


def test_a_vulnerable_package_declared_in_two_files_is_one_unit():
    app, tests = "nuget:src/App/App.csproj:Serilog", "nuget:tests/T/T.csproj:serilog"
    record = Record()
    for dep_id in (app, tests):
        record.dependency(dep_id, "1.2.0").candidate(dep_id, "patch", "1.2.5")
        record.vulnerability(dep_id, "GHSA-1", "1.2.3")
    [unit] = record.select()["units"]
    assert targets(unit) == {app: "1.2.5", tests: "1.2.5"}
    assert [a["dependency"] for a in unit["evidence"]["advisories"]] == [app, tests]


def test_only_a_held_candidate_reaches_the_fix():
    record = (
        Record()
        .dependency(PROPS + "Microsoft.Extensions.Http", "10.0.12")
        .candidate(PROPS + "Microsoft.Extensions.Http", "major", "11.0.1", held_by=RUNTIME_HOLD)
        .vulnerability(
            PROPS + "Microsoft.Extensions.Http",
            "GHSA-1",
            "11.0.0",
            reached=False,
            fix_held_by=RUNTIME_HOLD,
        )
    )
    selection = record.select()
    assert selection["units"] == []
    [held] = reports(selection, "fix_held")
    assert held == {
        "kind": "fix_held",
        "reason": "security",
        "dependency": PROPS + "Microsoft.Extensions.Http",
        "advisory": "GHSA-1",
        "held_by": RUNTIME_HOLD,
        "detail": "Vulnerable, fix held by policy: only candidates that rule holds reach the "
        "fixed version 11.0.0.",
    }


def test_an_advisory_without_a_fixed_version_has_no_route():
    record = (
        Record()
        .dependency(GO_MOD + "golang.org/x/crypto", "v0.55.0", ecosystem="go", state="current")
        .vulnerability(GO_MOD + "golang.org/x/crypto", "GO-2026-5932", None)
    )
    selection = record.select()
    assert selection["units"] == []
    [route] = reports(selection, "no_route")
    assert route["advisory"] == "GO-2026-5932"
    assert route["detail"] == (
        "The record gives no fixed version for the advisory: it names none, or the scan "
        "couldn't read one from its ranges."
    )


def test_a_fix_no_candidate_reaches_has_no_candidate():
    record = (
        Record()
        .dependency(PROPS + "Serilog", "1.2.0")
        .candidate(PROPS + "Serilog", "patch", "1.2.5")
        .vulnerability(PROPS + "Serilog", "GHSA-1", "2.0.0", reached=False)
    )
    selection = record.select()
    assert reports(selection, "no_route") == []
    [missing] = reports(selection, "no_candidate")
    assert missing["detail"] == "No candidate reaches the fixed version 2.0.0."


def test_a_fix_only_digest_updates_could_reach_is_not_evaluated():
    record = (
        Record()
        .dependency(PROPS + "Serilog", "1.2.0")
        .candidate(PROPS + "Serilog", "digest", "1.2.0")
        .vulnerability(PROPS + "Serilog", "GHSA-1", "1.2.3", reached="unknown")
    )
    [unknown] = reports(record.select(), "not_evaluated")
    assert unknown["detail"].endswith(
        "its only candidates are digest updates, which the scan doesn't judge against advisories."
    )


def test_a_failed_lookup_is_not_evaluated_with_its_reason():
    reason = "Renovate's lookup with the policy failed: rate limited."
    record = (
        Record()
        .dependency(PROPS + "Serilog", "1.2.0", state="unknown", reason=reason)
        .vulnerability(PROPS + "Serilog", "GHSA-1", "1.2.3", reached="unknown")
    )
    selection = record.select()
    assert selection["units"] == []
    [unknown] = reports(selection, "not_evaluated")
    assert unknown["dependency"] == PROPS + "Serilog" and unknown["advisory"] == "GHSA-1"
    assert unknown["detail"].endswith(f"the lookup of Serilog is unknown. {reason}")


def test_a_source_that_wasnt_read_is_not_evaluated():
    record = Record()
    record.record["gaps"] = [
        {"kind": "unavailable_source", "subject": "osv-scanner", "reason": "It failed."},
        {"kind": "unavailable_source", "subject": "govulncheck: proxy/go.mod", "reason": "Gone."},
        {
            "kind": "unavailable_source",
            "subject": "src/A/packages.lock.json",
            "reason": "OSV-Scanner returned no result for this lock file.",
        },
        {
            "kind": "unavailable_source",
            "subject": "src/A/packages.lock.json: Pkg",
            "reason": "OSV-Scanner found no resolved version.",
        },
        {"kind": "unavailable_source", "subject": "dependabot-alerts", "reason": "No token."},
        # Sources that give no security reason.
        {"kind": "unavailable_source", "subject": "dotnet list package", "reason": "No SDK."},
        {"kind": "unavailable_source", "subject": "go list -m -u", "reason": "No Go."},
        {"kind": "unavailable_source", "subject": "endoflife.date", "reason": "Down."},
        {"kind": "unparseable_source", "subject": "infra/x.yaml", "reason": "Not read."},
    ]
    found = reports(record.select(), "not_evaluated")
    assert sorted((r["source"], r["detail"]) for r in found) == [
        ("dependabot-alerts", "No token."),
        ("govulncheck: proxy/go.mod", "Gone."),
        ("osv-scanner", "It failed."),
        ("src/A/packages.lock.json", "OSV-Scanner returned no result for this lock file."),
        ("src/A/packages.lock.json: Pkg", "OSV-Scanner found no resolved version."),
    ]


def test_the_report_names_the_native_sources_as_the_scan_does():
    assert report.NATIVE == native.LABELS


def test_an_alert_the_scan_didnt_match_is_not_evaluated():
    record = Record()
    record.record["dependabot_alerts"] = {
        "ref": "main",
        "commit": "e93d7062b075352f151f8e6b5a15f60913e7bd98",
        "is_scanned_commit": False,
        "read_at": "2026-10-15T09:00:00+00:00",
        "alerts": [
            {
                "number": 7,
                "advisory": "GHSA-xxxx",
                "ecosystem": "pip",
                "package": "PyJWT",
                "manifest": "mock-idp/requirements.txt",
                "fixed_version": "2.15.1",
                "result": "unmatched",
            },
            {
                "number": 8,
                "advisory": "GHSA-yyyy",
                "ecosystem": "go",
                "package": "golang.org/x/net",
                "manifest": "proxy/go.mod",
                "fixed_version": "0.60.0",
                "result": "matched",
            },
        ],
    }
    [alert] = reports(record.select(), "not_evaluated")
    assert alert["alert"] == 7 and alert["package"] == "PyJWT"
    assert "main at e93d706, not the scanned commit" in alert["detail"]


GO_LINES = {
    "supported_lines": ["1.26", "1.27"],
    "source": "https://endoflife.date/api/v1/products/go",
}
SETUP_GO = "github-actions:.github/workflows/ci.yml:go"
GOLANG = "dockerfile:proxy/Dockerfile:docker.io/library/golang"


def go_line(state="nearing_end_of_life", **directive_candidates):
    """Go 1.25 in go.mod, with the directive's candidates as update type=version."""
    record = Record().dependency(GO_MOD + "go", "1.25.14", ecosystem="golang-version")
    for update_type, version in directive_candidates.items():
        record.candidate(GO_MOD + "go", update_type, version)
    return record


def test_a_line_nearing_its_end_moves_to_a_supported_line():
    record = go_line(minor="1.27.2").lifecycle(
        "go", "1.25", "nearing_end_of_life", [GO_MOD + "go"], end_of_life="2026-12-01", **GO_LINES
    )
    [unit] = record.select()["units"]
    assert unit["name"] == "go-proxy"
    assert unit["reasons"] == ["lifecycle"]
    assert unit["subject"] == {"scope": PROXY}
    assert targets(unit) == {GO_MOD + "go": "1.27.2"}
    assert unit["evidence"] == {
        "lifecycle": [
            {
                "product": "go",
                "line": "1.25",
                "state": "nearing_end_of_life",
                "end_of_life": "2026-12-01",
                "supported_lines": ["1.26", "1.27"],
                "source": "https://endoflife.date/api/v1/products/go",
            }
        ]
    }


def test_a_patch_on_the_ending_line_doesnt_leave_it():
    record = go_line(patch="1.25.15", minor="1.27.2").lifecycle(
        "go", "1.25", "nearing_end_of_life", [GO_MOD + "go"], **GO_LINES
    )
    [unit] = record.select()["units"]
    assert targets(unit) == {GO_MOD + "go": "1.27.2"}


def test_every_declaration_of_the_line_is_in_its_unit():
    record = (
        go_line(minor="1.27.2")
        .dependency(SETUP_GO, "1.25", ecosystem="github-releases", name="go")
        .candidate(SETUP_GO, "minor", "1.27")
        .dependency(GOLANG, "1.25-alpine", ecosystem="docker")
        .candidate(GOLANG, "minor", "1.27-alpine")
        .lifecycle("go", "1.25", "end_of_life", [GOLANG, SETUP_GO, GO_MOD + "go"], **GO_LINES)
    )
    [unit] = record.select()["units"]
    assert targets(unit) == {GOLANG: "1.27-alpine", SETUP_GO: "1.27", GO_MOD + "go": "1.27.2"}


def test_a_dependency_without_a_supported_target_is_an_early_warning():
    record = (
        go_line(minor="1.27.2")
        .dependency(SETUP_GO, "1.25", ecosystem="github-releases", name="go", state="current")
        .lifecycle("go", "1.25", "nearing_end_of_life", [GO_MOD + "go", SETUP_GO], **GO_LINES)
    )
    selection = record.select()
    [unit] = selection["units"]
    assert targets(unit) == {GO_MOD + "go": "1.27.2"}
    [warning] = reports(selection, "early_warning")
    assert warning == {
        "kind": "early_warning",
        "reason": "lifecycle",
        "dependency": SETUP_GO,
        "lines": [{"product": "go", "line": "1.25"}],
        "detail": "No in-scope candidate is on another supported line of go 1.25 (1.26, 1.27).",
    }


def test_an_early_warning_names_the_rule_that_holds_the_move():
    sdk = "dockerfile:src/Portal/Dockerfile:mcr.microsoft.com/dotnet/sdk"
    hold = ".NET SDK and images stay on the .NET runtime's major"
    record = (
        Record()
        .dependency(sdk, "10.0", ecosystem="docker")
        .candidate(sdk, "major", "11.0", held_by=hold)
        .lifecycle("dotnet", "10", "nearing_end_of_life", [sdk], supported_lines=["10", "11"])
    )
    selection = record.select()
    assert selection["units"] == []
    [warning] = reports(selection, "early_warning")
    assert warning["held_by"] == hold
    assert warning["detail"] == (
        f"No in-scope candidate is on another supported line of dotnet 10 (11). 11.0 would, "
        f"but the policy holds it: {hold}."
    )


def test_an_ending_go_line_carries_the_standard_library_vulnerabilities():
    record = go_line(minor="1.27.2").lifecycle(
        "go", "1.25", "end_of_life", [GO_MOD + "go"], **GO_LINES
    )
    for advisory in ("GO-2026-6599", "GO-2026-6603"):
        record.vulnerability(GO_MOD + "go", advisory, "1.26.9", source="govulncheck")
    selection = record.select()
    [unit] = selection["units"]
    assert unit["name"] == "go-proxy"
    assert unit["reasons"] == ["security", "lifecycle"]
    # 1.27.2 is on a supported line and past 1.26.9.
    assert targets(unit) == {GO_MOD + "go": "1.27.2"}
    assert [a["advisory"] for a in unit["evidence"]["advisories"]] == [
        "GO-2026-6599",
        "GO-2026-6603",
    ]
    assert selection["not_prepared"] == []


def test_the_lifecycle_target_also_reaches_every_fix():
    record = (
        go_line(minor="1.26.3")
        .candidate(GO_MOD + "go", "minor", "1.27.1", basis="advisory_fix")
        .lifecycle("go", "1.25", "end_of_life", [GO_MOD + "go"], **GO_LINES)
        # 1.26.3 leaves the line, but only 1.27.1 is outside the advisory.
        .vulnerability(GO_MOD + "go", "GO-1", "1.27.1", reached_by=["1.27.1"])
    )
    [unit] = record.select()["units"]
    assert unit["reasons"] == ["security", "lifecycle"]
    assert targets(unit) == {GO_MOD + "go": "1.27.1"}


def test_without_a_candidate_that_does_both_the_fix_is_a_unit_of_its_own():
    record = (
        go_line(patch="1.25.15", minor="1.27.2")
        .lifecycle("go", "1.25", "nearing_end_of_life", [GO_MOD + "go"], **GO_LINES)
        .vulnerability(GO_MOD + "go", "GO-1", "1.25.15", reached_by=["1.25.15"])
    )
    selection = record.select()
    [unit] = selection["units"]
    assert unit["name"] == "go-proxy" and unit["reasons"] == ["security"]
    assert targets(unit) == {GO_MOD + "go": "1.25.15"}
    [warning] = reports(selection, "early_warning")
    assert warning["detail"] == (
        "No in-scope candidate that leaves go 1.25 also reaches the fix of every advisory on "
        "it, so its security fix is a unit of its own."
    )


def test_a_security_fix_stays_a_unit_when_its_line_has_no_target():
    record = (
        go_line(patch="1.25.15")
        .lifecycle("go", "1.25", "nearing_end_of_life", [GO_MOD + "go"], **GO_LINES)
        .vulnerability(GO_MOD + "go", "GO-1", "1.25.15")
    )
    selection = record.select()
    [unit] = selection["units"]
    assert unit["reasons"] == ["security"]
    assert targets(unit) == {GO_MOD + "go": "1.25.15"}
    assert [r["kind"] for r in selection["not_prepared"]] == ["early_warning"]


def test_a_failed_lookup_on_an_ending_line_is_not_evaluated():
    reason = "Renovate's lookup without the policy's holds failed: timeout."
    record = (
        Record()
        .dependency(
            GO_MOD + "go", "1.25.14", ecosystem="golang-version", state="unknown", reason=reason
        )
        .lifecycle("go", "1.25", "end_of_life", [GO_MOD + "go"], **GO_LINES)
    )
    selection = record.select()
    assert selection["units"] == []
    [unknown] = reports(selection, "not_evaluated")
    assert unknown["dependency"] == GO_MOD + "go" and unknown["reason"] == "lifecycle"
    assert unknown["detail"].endswith(f"the lookup of go is unknown. {reason}")


def test_a_candidate_whose_line_cant_be_read_is_not_evaluated():
    record = go_line(minor="1.27rc1").lifecycle(
        "go", "1.25", "end_of_life", [GO_MOD + "go"], **GO_LINES
    )
    [unknown] = reports(record.select(), "not_evaluated")
    assert unknown["detail"] == (
        "The go 1.25 line of candidate 1.27rc1 can't be read from the record."
    )


def test_a_line_of_unknown_state_is_not_evaluated():
    record = (
        Record()
        .dependency(GOLANG, "1.25-alpine", ecosystem="docker")
        .lifecycle(
            "alpine-linux",
            "alpine",
            "unknown",
            [GOLANG],
            reason="'alpine' names no release: it follows whichever one the image was last "
            "built on.",
        )
    )
    [unknown] = reports(record.select(), "not_evaluated")
    assert unknown == {
        "kind": "not_evaluated",
        "reason": "lifecycle",
        "product": "alpine-linux",
        "line": "alpine",
        "dependencies": [GOLANG],
        "detail": "'alpine' names no release: it follows whichever one the image was last "
        "built on.",
    }


ALPINE_LINES = {"supported_lines": ["3.21", "3.22"]}


def two_ending_lines(image_candidate):
    """Go 1.25 and Alpine 3.20 past their end, with an image on both and go.mod on Go."""
    return (
        go_line(minor="1.27.2")
        .dependency(GOLANG, "1.25-alpine3.20", ecosystem="docker")
        .candidate(GOLANG, "minor", image_candidate)
        .lifecycle("alpine-linux", "3.20", "end_of_life", [GOLANG], **ALPINE_LINES)
        .lifecycle("go", "1.25", "end_of_life", [GOLANG, GO_MOD + "go"], **GO_LINES)
    )


def test_a_dependency_on_two_ending_lines():
    selection = two_ending_lines("1.27-alpine3.22").select()
    [unit] = selection["units"]
    # The image stays with the other declarations of the Go toolchain.
    assert unit["name"] == "go-proxy"
    assert unit["reasons"] == ["lifecycle"]
    assert targets(unit) == {GOLANG: "1.27-alpine3.22", GO_MOD + "go": "1.27.2"}
    assert [(e["product"], e["line"]) for e in unit["evidence"]["lifecycle"]] == [
        ("alpine-linux", "3.20"),
        ("go", "1.25"),
    ]
    assert selection["not_prepared"] == []


def test_a_candidate_that_leaves_only_one_of_two_ending_lines_isnt_the_target():
    selection = two_ending_lines("1.27-alpine3.20").select()
    [unit] = selection["units"]
    assert targets(unit) == {GO_MOD + "go": "1.27.2"}
    [warning] = reports(selection, "early_warning")
    assert warning["dependency"] == GOLANG
    assert warning["lines"] == [{"product": "alpine-linux", "line": "3.20"}]
    assert warning["detail"] == (
        "No in-scope candidate is on another supported line of alpine-linux 3.20 (3.21, 3.22)."
    )


THIRD = date(2026, 11, 3)
DAYS_BEFORE_THIRD = {20: "2026-10-14T08:00:00+00:00", 2: "2026-11-01T08:00:00+00:00"}
AZURE_CORE = PROPS + "Azure.Core"


def outdated(dep_id=AZURE_CORE, current="1.62.0", *candidates, **fields):
    """A dependency with candidates given as (update type, version, extra fields)."""
    record = Record().dependency(dep_id, current, **fields)
    for update_type, version, extra in candidates:
        record.candidate(dep_id, update_type, version, **extra)
    return record


def test_a_scan_inside_the_window_batches_an_old_enough_candidate():
    released = DAYS_BEFORE_THIRD[20]
    record = outdated(AZURE_CORE, "1.62.0", ("minor", "1.63.0", {"released_at": released}))
    [unit] = record.select(THIRD)["units"]
    assert unit["reasons"] == ["batch"]
    assert unit["targets"] == [
        {
            "dependency": AZURE_CORE,
            "current": "1.62.0",
            "version": "1.63.0",
            "update_type": "minor",
            "released_at": released,
            "age_days": 20,
        }
    ]
    assert unit["evidence"] == {
        "batch_window": {"first_day": 1, "last_day": 7},
        "minimum_release_age_days": 7,
    }


def test_a_candidates_commit_sha_goes_into_the_target():
    dep_id = "github-actions:.github/workflows/ci.yml:actions/upload-artifact"
    record = outdated(dep_id, "v7", ("digest", "v7", {"digest": "a" * 40}))
    [unit] = record.select(THIRD)["units"]
    assert (unit["targets"][0]["version"], unit["targets"][0]["digest"]) == ("v7", "a" * 40)


def test_a_scan_outside_the_window_batches_nothing():
    record = outdated(AZURE_CORE, "1.62.0", ("minor", "1.63.0", {}))
    selection = record.select(date(2026, 11, 15))
    assert selection["units"] == [] and selection["not_prepared"] == []
    assert selection["batch_window"] == {"open": False, "next_opens": "2026-12-01"}


def test_a_candidate_exactly_the_minimum_age_is_old_enough():
    record = outdated(
        AZURE_CORE, "1.62.0", ("minor", "1.63.0", {"released_at": "2026-10-27T23:59:59+00:00"})
    )
    [unit] = record.select(THIRD)["units"]
    assert unit["targets"][0]["age_days"] == 7


def test_a_too_young_newest_candidate_waits_for_the_next_window():
    record = outdated(
        AZURE_CORE,
        "1.62.0",
        # The patch would be old enough, but the newest candidate decides.
        ("patch", "1.62.1", {"released_at": DAYS_BEFORE_THIRD[20]}),
        ("minor", "1.63.0", {"released_at": DAYS_BEFORE_THIRD[2]}),
    )
    selection = record.select(THIRD)
    assert selection["units"] == []
    assert selection["not_prepared"] == [
        {
            "kind": "waiting",
            "reason": "batch",
            "dependency": AZURE_CORE,
            "version": "1.63.0",
            "update_type": "minor",
            "released_at": DAYS_BEFORE_THIRD[2],
            "age_days": 2,
            "old_enough_on": "2026-11-08",
            "detail": "1.63.0 is 2 days old, younger than the minimum of 7 days, so it waits "
            "for the next window, which opens on 2026-12-01.",
        }
    ]


def test_a_release_date_after_the_scan_waits_too():
    record = outdated(
        AZURE_CORE, "1.62.0", ("minor", "1.63.0", {"released_at": "2026-11-05T00:00:00+00:00"})
    )
    [waiting] = reports(record.select(THIRD), "waiting")
    assert waiting["age_days"] == -2
    assert waiting["detail"] == (
        "1.63.0's release date, 2026-11-05, is after the scan's date, so it waits for the next "
        "window, which opens on 2026-12-01."
    )


def test_another_date_moves_the_window_but_doesnt_age_a_release():
    # Selected as on the third, from a scan on 25 October: the window is open, but ages are
    # measured against the scan's date, the earlier one. On it, the release of 1 November
    # lies a week ahead, so it waits; the one of 14 October is 11 days old, and is batched.
    scanned = date(2026, 10, 25)
    young = outdated(
        AZURE_CORE, "1.62.0", ("minor", "1.63.0", {"released_at": DAYS_BEFORE_THIRD[2]})
    )
    selection = young.select(THIRD, scanned=scanned)
    assert selection["date"] == "2026-11-03" and selection["batch_window"]["open"]
    assert selection["units"] == []
    [waiting] = reports(selection, "waiting")
    assert waiting["age_days"] == -7
    old = outdated(
        AZURE_CORE, "1.62.0", ("minor", "1.63.0", {"released_at": DAYS_BEFORE_THIRD[20]})
    )
    [unit] = old.select(THIRD, scanned=scanned)["units"]
    assert unit["targets"][0]["age_days"] == 11
    # A date before the scan's measures against itself.
    [unit] = old.select(THIRD, scanned=date(2026, 11, 20))["units"]
    assert unit["targets"][0]["age_days"] == 20


def test_a_candidate_old_enough_later_in_this_window_doesnt_wait_for_the_next():
    record = outdated(
        AZURE_CORE, "1.62.0", ("minor", "1.63.0", {"released_at": "2026-10-29T08:00:00+00:00"})
    )
    [waiting] = reports(record.select(THIRD), "waiting")
    assert waiting["age_days"] == 5 and waiting["old_enough_on"] == "2026-11-05"
    assert waiting["detail"] == (
        "1.63.0 is 5 days old, younger than the minimum of 7 days. It is old enough on "
        "2026-11-05, still inside this window."
    )


def test_a_one_day_old_candidate_is_one_day_old():
    record = outdated(
        AZURE_CORE, "1.62.0", ("minor", "1.63.0", {"released_at": "2026-11-02T08:00:00+00:00"})
    )
    [waiting] = reports(record.select(THIRD), "waiting")
    assert waiting["detail"].startswith("1.63.0 is 1 day old,")


def test_a_candidate_without_a_release_date_is_batched_with_its_age_unknown():
    record = outdated(AZURE_CORE, "1.62.0", ("minor", "1.63.0", {}))
    [unit] = record.select(THIRD)["units"]
    [target] = unit["targets"]
    assert target["age_days"] == "unknown" and "released_at" not in target


def test_the_newest_in_scope_candidate_is_batched_not_a_held_one():
    record = outdated(
        PROPS + "Microsoft.OpenApi",
        "2.12.2",
        ("minor", "2.13.0", {}),
        ("major", "3.10.2", {"held_by": "Microsoft.OpenApi stays on 2.x"}),
    )
    [unit] = record.select(THIRD)["units"]
    assert targets(unit) == {PROPS + "Microsoft.OpenApi": "2.13.0"}


def test_a_dependency_with_a_security_unit_is_left_out_of_the_batch():
    record = vulnerable(patch="1.2.5", minor="1.4.0")
    selection = record.select(THIRD)
    assert [u["reasons"] for u in selection["units"]] == [["security"]]
    assert targets(selection["units"][0]) == {PROPS + "Serilog": "1.2.5"}


def test_a_dependency_with_a_lifecycle_unit_is_left_out_of_the_batch():
    record = go_line(minor="1.27.2").lifecycle(
        "go", "1.25", "end_of_life", [GO_MOD + "go"], **GO_LINES
    )
    assert [u["reasons"] for u in record.select(THIRD)["units"]] == [["lifecycle"]]


def test_two_go_modules_in_one_group_are_one_unit():
    azcore, azblob = GO_MOD + "azcore", GO_MOD + "azblob"
    record = (
        Record()
        .dependency(azcore, "v1.23.1", ecosystem="go")
        .candidate(azcore, "minor", "v1.24.0", group="gomod-minor-patch")
        .dependency(azblob, "v1.8.1", ecosystem="go")
        .candidate(azblob, "patch", "v1.8.2", group="gomod-minor-patch")
    )
    [unit] = record.select(THIRD)["units"]
    assert unit["name"] == "gomod-minor-patch"
    assert unit["subject"] == {"group": "gomod-minor-patch"}
    assert targets(unit) == {azcore: "v1.24.0", azblob: "v1.8.2"}


def test_a_major_outside_every_group_is_a_unit_of_its_own():
    record = (
        outdated(PROPS + "Serilog", "4.3.0", ("major", "5.0.0", {}))
        .dependency(AZURE_CORE, "1.62.0")
        .candidate(AZURE_CORE, "minor", "1.63.0", group="nuget-minor-patch")
    )
    found = units(record.select(THIRD))
    assert set(found) == {"nuget-serilog", "nuget-minor-patch"}
    assert targets(found["nuget-serilog"]) == {PROPS + "Serilog": "5.0.0"}
    assert found["nuget-serilog"]["subject"] == {"ecosystem": "nuget", "name": "Serilog"}


def test_an_ungrouped_package_in_two_files_is_one_unit():
    feature = "ghcr.io/devcontainers/features/docker-in-docker"
    ids = [
        f"devcontainer:.devcontainer/devcontainer.json:{feature}",
        f"devcontainer:.devcontainer/worktree/devcontainer.json:{feature}",
    ]
    record = Record()
    for dep_id in ids:
        record.dependency(dep_id, "2", ecosystem="docker", name=feature)
        record.candidate(dep_id, "major", "4")
    [unit] = record.select(THIRD)["units"]
    assert unit["name"] == "docker-ghcr.io-devcontainers-features-docker-in-docker"
    assert targets(unit) == dict.fromkeys(ids, "4")


def test_a_later_scan_with_newer_targets_keeps_the_unit_names():
    def scan(go, net, azcore):
        return (
            go_line(minor=go)
            .lifecycle("go", "1.25", "end_of_life", [GO_MOD + "go"], **GO_LINES)
            .dependency(GO_MOD + "golang.org/x/net", "v0.58.0", ecosystem="go")
            .candidate(GO_MOD + "golang.org/x/net", "minor", net)
            .vulnerability(GO_MOD + "golang.org/x/net", "GO-1", "v0.60.0")
            .dependency(GO_MOD + "azcore", "v1.23.1", ecosystem="go")
            .candidate(GO_MOD + "azcore", "patch", azcore, group="gomod-minor-patch")
            .select(THIRD)
        )

    earlier = scan("1.27.2", "v0.60.0", "v1.23.3")
    later = scan("1.27.5", "v0.62.0", "v1.23.4")
    assert [u["name"] for u in earlier["units"]] == ["go-proxy", "gomod-minor-patch"]
    assert [u["name"] for u in later["units"]] == [u["name"] for u in earlier["units"]]
    assert [u["targets"] for u in later["units"]] != [u["targets"] for u in earlier["units"]]


def test_a_security_fix_that_needs_a_major_is_breaking():
    [unit] = vulnerable(fixed="2.0.0", reached_by=["2.0.1"], major="2.0.1").select()["units"]
    assert unit["breaking"] is True


def test_a_security_fix_in_a_patch_is_routine():
    [unit] = vulnerable(patch="1.2.5").select()["units"]
    assert unit["breaking"] is False


def test_a_batch_of_minor_and_patch_updates_is_routine():
    record = (
        outdated(AZURE_CORE, "1.62.0", ("minor", "1.63.0", {"group": "nuget-minor-patch"}))
        .dependency(PROPS + "Scalar.AspNetCore", "2.17.9")
        .candidate(PROPS + "Scalar.AspNetCore", "patch", "2.17.14", group="nuget-minor-patch")
    )
    [unit] = record.select(THIRD)["units"]
    assert unit["breaking"] is False


def test_a_batched_major_is_breaking():
    [unit] = outdated(PROPS + "Serilog", "4.3.0", ("major", "5.0.0", {})).select(THIRD)["units"]
    assert unit["breaking"] is True


def test_a_lifecycle_move_is_breaking_whatever_its_update_type():
    record = go_line(minor="1.27.2").lifecycle(
        "go", "1.25", "end_of_life", [GO_MOD + "go"], **GO_LINES
    )
    [unit] = record.select()["units"]
    assert unit["targets"][0]["update_type"] == "minor"
    assert unit["breaking"] is True


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("security-go-golang.org/x/net", "security-go-golang.org-x-net"),
        ("nuget-Microsoft.Extensions.Http", "nuget-microsoft.extensions.http"),
        ("docker-mcr.microsoft.com/dotnet/sdk", "docker-mcr.microsoft.com-dotnet-sdk"),
        ("Weekly updates: NuGet & Go", "weekly-updates-nuget-go"),
        ("..a..b..", "a-b"),
        ("-leading_and_trailing.", "leading_and_trailing"),
        ("group@{1}~^:?*[\\", "group-1"),
        ("cache.lock", "cache-lock"),
        ("nuget-x.lock", "nuget-x-lock"),
        ("Ünïcode-naïve", "n-code-na-ve"),
    ],
)
def test_names_are_safe_for_branches(text, expected):
    assert branch_name(text) == expected
    check = subprocess.run(
        ["git", "check-ref-format", "--branch", f"sdlc/{expected}"], capture_output=True
    )
    assert check.returncode == 0, check.stderr


def test_a_long_or_empty_name_stays_distinct():
    long = "docker-" + "a" * 200
    other = "docker-" + "a" * 199 + "b"
    assert len(branch_name(long)) == NAME_LENGTH
    assert branch_name(long) != branch_name(other)
    assert branch_name(long) == branch_name(long)
    assert len(branch_name("💥")) == 8


def test_units_whose_names_collide_both_get_a_suffix():
    record = (
        outdated(PROPS + "Serilog", "4.3.0", ("major", "5.0.0", {}))
        .dependency(AZURE_CORE, "1.62.0")
        .candidate(AZURE_CORE, "minor", "1.63.0", group="NuGet Serilog")
    )
    found = record.select(THIRD)["units"]
    names = [u["name"] for u in found]
    assert len(set(names)) == 2
    assert all(
        n.startswith("nuget-serilog-") and len(n) == len("nuget-serilog-") + 8 for n in names
    )
    assert all(u["name_collision"] is True for u in found)
    # The same units get the same names in every scan.
    assert [u["name"] for u in record.select(THIRD)["units"]] == names


def test_a_line_that_cant_be_read_doesnt_stop_a_candidate_that_stays_on_another():
    # 1.25.1-alpine stays on Go 1.25, so its Alpine line, which a bare -alpine doesn't name,
    # doesn't matter: it can't be the target either way.
    record = (
        Record()
        .dependency(GOLANG, "1.25-alpine3.20", ecosystem="docker")
        .candidate(GOLANG, "patch", "1.25.1-alpine")
        .candidate(GOLANG, "minor", "1.27-alpine3.22")
        .lifecycle("alpine-linux", "3.20", "end_of_life", [GOLANG], **ALPINE_LINES)
        .lifecycle("go", "1.25", "end_of_life", [GOLANG], **GO_LINES)
    )
    selection = record.select()
    [unit] = selection["units"]
    assert targets(unit) == {GOLANG: "1.27-alpine3.22"}
    assert selection["not_prepared"] == []


def test_a_candidate_that_leaves_every_line_but_one_whose_line_cant_be_read_is_not_evaluated():
    record = (
        Record()
        .dependency(GOLANG, "1.25-alpine3.20", ecosystem="docker")
        .candidate(GOLANG, "minor", "1.27-alpine")
        .lifecycle("alpine-linux", "3.20", "end_of_life", [GOLANG], **ALPINE_LINES)
        .lifecycle("go", "1.25", "end_of_life", [GOLANG], **GO_LINES)
    )
    selection = record.select()
    assert selection["units"] == []
    [unknown] = reports(selection, "not_evaluated")
    assert unknown["detail"] == (
        "The alpine-linux 3.20 line of candidate 1.27-alpine can't be read from the record."
    )


def two_lines_with_a_fix(fixed_by):
    """The Go image on Go 1.25 and Alpine 3.20, with an advisory that `fixed_by` reaches."""
    return (
        Record()
        .dependency(GOLANG, "1.25-alpine3.20", ecosystem="docker")
        .candidate(GOLANG, "minor", "1.27-alpine3.22")
        .candidate(GOLANG, "minor", "1.27-alpine3.20", basis="advisory_fix")
        .lifecycle("alpine-linux", "3.20", "end_of_life", [GOLANG], **ALPINE_LINES)
        .lifecycle("go", "1.25", "end_of_life", [GOLANG], **GO_LINES)
        .vulnerability(GOLANG, "GHSA-1", "1.27", reached_by=[fixed_by])
    )


def test_a_dependency_on_two_ending_lines_carries_its_security_fix():
    [unit] = two_lines_with_a_fix("1.27-alpine3.22").select()["units"]
    assert unit["reasons"] == ["lifecycle", "security"]
    assert targets(unit) == {GOLANG: "1.27-alpine3.22"}
    assert [(e["product"], e["line"]) for e in unit["evidence"]["lifecycle"]] == [
        ("alpine-linux", "3.20"),
        ("go", "1.25"),
    ]


def test_a_fix_that_leaves_only_one_of_two_lines_is_a_unit_of_its_own():
    # 1.27-alpine3.22 leaves both lines, but only 1.27-alpine3.20, which stays on Alpine
    # 3.20, reaches the fix: no candidate does both.
    selection = two_lines_with_a_fix("1.27-alpine3.20").select()
    [unit] = selection["units"]
    assert unit["reasons"] == ["security"]
    assert targets(unit) == {GOLANG: "1.27-alpine3.20"}
    [warning] = reports(selection, "early_warning")
    assert warning["detail"] == (
        "No in-scope candidate that leaves alpine-linux 3.20 and go 1.25 also reaches the fix "
        "of every advisory on it, so its security fix is a unit of its own."
    )


def test_a_dependency_whose_fix_is_held_stays_in_the_batch_and_its_unit_names_it():
    hold = "Microsoft.OpenApi stays on 2.x"
    record = (
        Record()
        .dependency(PROPS + "Microsoft.OpenApi", "2.12.2")
        .candidate(PROPS + "Microsoft.OpenApi", "minor", "2.13.0", group="nuget-minor-patch")
        .candidate(PROPS + "Microsoft.OpenApi", "major", "3.10.2", held_by=hold)
        .vulnerability(
            PROPS + "Microsoft.OpenApi", "GHSA-1", "3.0.0", reached=False, fix_held_by=hold
        )
    )
    selection = record.select(THIRD)
    [unit] = selection["units"]
    assert unit["reasons"] == ["batch"]
    assert targets(unit) == {PROPS + "Microsoft.OpenApi": "2.13.0"}
    assert unit["evidence"]["open_security_reports"] == [
        {
            "kind": "fix_held",
            "dependency": PROPS + "Microsoft.OpenApi",
            "advisory": "GHSA-1",
            "held_by": hold,
        }
    ]
    assert [r["kind"] for r in selection["not_prepared"]] == ["fix_held"]


def test_a_batch_unit_names_only_its_own_dependencies_open_reports():
    record = (
        vulnerable(fixed="9.0.0", reached="unknown", patch="1.2.5")
        .dependency(AZURE_CORE, "1.62.0")
        .candidate(AZURE_CORE, "minor", "1.63.0")
    )
    found = units(record.select(THIRD))
    assert "open_security_reports" not in found["nuget-azure.core"]["evidence"]
    [named] = found["nuget-serilog"]["evidence"]["open_security_reports"]
    assert named == {"kind": "not_evaluated", "dependency": PROPS + "Serilog", "advisory": "GHSA-1"}


def test_a_version_that_cant_be_ordered_comes_after_those_that_can():
    record = (
        Record()
        .dependency(PROPS + "Serilog", "1.2.0")
        .candidate(PROPS + "Serilog", "minor", "stable-1.4")
        .candidate(PROPS + "Serilog", "minor", "1.4.0", basis="advisory_fix")
        .vulnerability(PROPS + "Serilog", "GHSA-1", "1.2.3")
    )
    [unit] = record.select(THIRD)["units"]
    # Smallest for a fix: the version the order knows, before the one it doesn't.
    assert targets(unit) == {PROPS + "Serilog": "1.4.0"}
    del record.record["vulnerabilities"][0]
    [unit] = record.select(THIRD)["units"]
    # Newest for the batch: still the version the order knows.
    assert targets(unit) == {PROPS + "Serilog": "1.4.0"}


SCAN_E93D706 = (
    Path(__file__).parents[1]
    / "fixtures"
    / "azure-egress-proxy"
    / "runs"
    / "e93d706-20261213T071159Z"
    / "record.json"
)


def test_the_units_of_e93d706_merge_per_module():
    record = json.loads(SCAN_E93D706.read_text())
    earlier = record["selection"]["units"]
    selection = select(
        copy.deepcopy(record), Policy(record["policy"], "{}", "{}"), date(2026, 12, 13)
    )

    def union(prefix):
        return sorted(
            (t for u in earlier if u["name"].startswith(prefix) for t in u["targets"]),
            key=lambda t: t["dependency"],
        )

    go, nuget = selection["units"]
    # The three Go security units and the Go 1.25 lifecycle unit share proxy/go.mod.
    assert go["name"] == "go-proxy"
    assert set(go["reasons"]) == {"security", "lifecycle"}
    assert go["subject"] == {"scope": PROXY}
    assert go["scopes"] == [PROXY]
    # The same targets as before, with x/crypto's, the only one that reaches its fix, now
    # marked as the pseudo-version it is.
    crypto = GO_MOD + "golang.org/x/crypto"
    assert [t["dependency"] for t in go["targets"] if t.get("pseudo_version")] == [crypto]
    assert [{k: v for k, v in t.items() if k != "pseudo_version"} for t in go["targets"]] == (
        union(("security-go-", "lifecycle-go-"))
    )
    assert go["breaking"] is True
    assert go["evidence"]["advisories"] == sorted(
        (
            a
            for u in earlier
            if u["name"].startswith(("security-go-", "lifecycle-go-"))
            for a in u["evidence"]["advisories"]
        ),
        key=lambda a: (a["dependency"], a["advisory"]),
    )
    # The five NuGet security units are all under the root's Directory.Packages.props.
    assert nuget["name"] == "nuget-root"
    assert nuget["reasons"] == ["security"]
    assert nuget["scopes"] == [{"ecosystem": "nuget", "directory": "."}]
    assert nuget["targets"] == union("security-nuget-")
    assert nuget["breaking"] is False


def go_vulnerability():
    return (
        Record()
        .dependency(GO_MOD + "golang.org/x/net", "v0.58.0", ecosystem="go")
        .candidate(GO_MOD + "golang.org/x/net", "minor", "v0.60.0")
        .vulnerability(GO_MOD + "golang.org/x/net", "GO-1", "v0.60.0")
    )


def test_a_batch_unit_in_the_same_module_stays_apart():
    record = (
        go_vulnerability()
        .dependency(GO_MOD + "azcore", "v1.23.1", ecosystem="go")
        .candidate(GO_MOD + "azcore", "patch", "v1.23.3", group="gomod-minor-patch")
    )
    security, batch = record.select(THIRD)["units"]
    assert (security["name"], security["reasons"]) == ("go-proxy", ["security"])
    assert targets(security) == {GO_MOD + "golang.org/x/net": "v0.60.0"}
    assert (batch["name"], batch["reasons"]) == ("gomod-minor-patch", ["batch"])
    assert targets(batch) == {GO_MOD + "azcore": "v1.23.3"}
    # The batch unit is in the module all the same, but not named after it.
    assert batch["scopes"] == [PROXY]
    assert "scope" not in batch["subject"]


def test_units_without_a_scope_arent_merged():
    alpine = "dockerfile:proxy/Dockerfile:docker.io/library/alpine"
    nginx = "dockerfile:proxy/Dockerfile:docker.io/library/nginx"
    record = (
        Record()
        .dependency(alpine, "3.22.1", ecosystem="docker")
        .candidate(alpine, "patch", "3.22.2")
        .vulnerability(alpine, "CVE-1", "3.22.2")
        .dependency(nginx, "1.29.0", ecosystem="docker")
        .candidate(nginx, "patch", "1.29.1")
        .vulnerability(nginx, "CVE-2", "1.29.1")
    )
    units = record.select()["units"]
    assert [u["name"] for u in units] == [
        "security-docker-docker.io-library-alpine",
        "security-docker-docker.io-library-nginx",
    ]
    assert [u["scopes"] for u in units] == [[], []]
    assert [targets(u) for u in units] == [{alpine: "3.22.2"}, {nginx: "1.29.1"}]


def test_nuget_files_without_a_central_file_are_scoped_to_their_own_directory():
    tool = "nuget:src/Tool/Tool.csproj:Serilog"
    record = (
        Record()
        .dependency(tool, "1.2.3")
        .candidate(tool, "patch", "1.2.5")
        .vulnerability(tool, "GHSA-1", "1.2.5")
    )
    [unit] = record.select()["units"]
    assert unit["scopes"] == [{"ecosystem": "nuget", "directory": "src/Tool"}]
    assert unit["name"] == branch_name("nuget-src/Tool")


def test_a_modules_unit_keeps_its_name_when_a_lifecycle_reason_joins():
    [before] = go_vulnerability().select()["units"]
    record = (
        go_vulnerability()
        .dependency(GO_MOD + "go", "1.25.14", ecosystem="golang-version")
        .candidate(GO_MOD + "go", "minor", "1.27.2")
        .lifecycle("go", "1.25", "end_of_life", [GO_MOD + "go"], **GO_LINES)
    )
    [after] = record.select()["units"]
    assert before["name"] == after["name"] == "go-proxy"
    assert (before["reasons"], after["reasons"]) == (["security"], ["security", "lifecycle"])
    assert targets(after) == {GO_MOD + "golang.org/x/net": "v0.60.0", GO_MOD + "go": "1.27.2"}


def test_the_same_inputs_give_the_same_merged_units():
    record = json.loads(SCAN_E93D706.read_text())
    policy = Policy(record["policy"], "{}", "{}")
    first = select(copy.deepcopy(record), policy, date(2026, 12, 13))
    assert select(copy.deepcopy(record), policy, date(2026, 12, 13)) == first
    # Nor does the order the scan wrote its entries in change them.
    shuffled = copy.deepcopy(record)
    for key in ("inventory", "candidates", "vulnerabilities", "lifecycle"):
        shuffled[key].reverse()
    assert select(shuffled, policy, date(2026, 12, 13))["units"] == first["units"]


def test_e93d706s_module_unit_carries_the_go_line():
    record = json.loads(SCAN_E93D706.read_text())
    selection = select(record, Policy(record["policy"], "{}", "{}"), date(2026, 12, 13))
    go = selection["units"][0]
    assert [(e["product"], e["line"]) for e in go["evidence"]["lifecycle"]] == [("go", "1.25")]


def test_an_image_next_to_a_module_isnt_part_of_its_unit():
    alpine = "dockerfile:proxy/Dockerfile:docker.io/library/alpine"
    record = (
        go_vulnerability()
        .dependency(alpine, "3.22.1", ecosystem="docker")
        .candidate(alpine, "patch", "3.22.2")
        .vulnerability(alpine, "CVE-1", "3.22.2")
    )
    units = record.select()["units"]
    assert [(u["name"], u["scopes"]) for u in units] == [
        ("go-proxy", [PROXY]),
        ("security-docker-docker.io-library-alpine", []),
    ]


def nuget_vulnerability(record, dep_id, advisory="GHSA-1"):
    return (
        record.dependency(dep_id, "1.2.3")
        .candidate(dep_id, "patch", "1.2.5")
        .vulnerability(dep_id, advisory, "1.2.5")
    )


def test_the_nearest_central_package_file_is_the_scope():
    record = Record()
    nuget_vulnerability(record, "nuget:Directory.Packages.props:Serilog")
    nuget_vulnerability(record, "nuget:src/Directory.Packages.props:Polly")
    nuget_vulnerability(record, "locked:src/App/packages.lock.json:MessagePack")
    units = record.select()["units"]
    assert [(u["name"], targets(u)) for u in units] == [
        ("nuget-root", {"nuget:Directory.Packages.props:Serilog": "1.2.5"}),
        (
            "nuget-src",
            {
                "locked:src/App/packages.lock.json:MessagePack": "1.2.5",
                "nuget:src/Directory.Packages.props:Polly": "1.2.5",
            },
        ),
    ]


def test_a_central_package_file_is_found_whatever_its_case():
    record = Record()
    nuget_vulnerability(record, "nuget:directory.packages.props:Serilog")
    nuget_vulnerability(record, "nuget:src/App/App.csproj:Polly")
    [unit] = record.select()["units"]
    assert unit["name"] == "nuget-root"
    assert len(unit["targets"]) == 2


def test_a_central_package_file_the_scan_couldnt_read_is_still_the_scope():
    record = Record()
    nuget_vulnerability(record, "nuget:src/App/App.csproj:Polly")
    nuget_vulnerability(record, "nuget:src/Tool/Tool.csproj:Serilog")
    assert [u["name"] for u in record.select()["units"]] == ["nuget-src-app", "nuget-src-tool"]
    record.record["gaps"].append(
        {"kind": "unparseable_source", "subject": "Directory.Packages.props", "reason": "Bad XML."}
    )
    assert [u["name"] for u in record.select()["units"]] == ["nuget-root"]


def test_a_nuget_package_outside_a_nuget_file_has_no_scope():
    aspire = "regex:.devcontainer/Dockerfile:Aspire.Cli"
    record = nuget_vulnerability(Record(), aspire)
    [unit] = record.select()["units"]
    assert unit["name"] == "security-nuget-aspire.cli"
    assert unit["scopes"] == []


def test_only_a_go_mods_own_entries_are_in_its_module():
    # A custom manager could find a version in a go.mod comment.
    record = (
        Record()
        .dependency("regex:proxy/go.mod:tool", "1.0.0", ecosystem="github-releases")
        .candidate("regex:proxy/go.mod:tool", "patch", "1.0.1")
        .vulnerability("regex:proxy/go.mod:tool", "GHSA-1", "1.0.1")
    )
    [unit] = record.select()["units"]
    assert unit["scopes"] == []


def test_a_file_outside_the_repository_has_no_scope():
    for file in ("/abs/App.csproj", "../App.csproj", "/go.mod"):
        record = nuget_vulnerability(Record(), f"nuget:{file}:Polly")
        record.record["inventory"][0]["location"]["file"] = file
        [unit] = record.select()["units"]
        assert unit["scopes"] == [], file


def test_a_merged_unit_is_breaking_when_one_part_needs_a_major():
    record = (
        go_vulnerability()
        .dependency(GO_MOD + "golang.org/x/crypto", "v0.40.0", ecosystem="go")
        .candidate(GO_MOD + "golang.org/x/crypto", "major", "v1.0.0")
        .vulnerability(GO_MOD + "golang.org/x/crypto", "GO-2", "v1.0.0")
    )
    [unit] = record.select()["units"]
    assert unit["name"] == "go-proxy" and unit["breaking"] is True


def test_a_module_keeps_its_name_when_a_batch_unit_takes_the_same_one():
    record = Record()
    nuget_vulnerability(record, "nuget:tools/Tools.csproj:Serilog")
    record.dependency("nuget:other/Other.csproj:Tools", "1.0.0").candidate(
        "nuget:other/Other.csproj:Tools", "minor", "1.1.0", released_at=DAYS_BEFORE_THIRD[20]
    )
    units = record.select(THIRD)["units"]
    assert [u["reasons"] for u in units] == [["security"], ["batch"]]
    assert units[0]["name"] == "nuget-tools" and "name_collision" not in units[0]
    assert units[1]["name"].startswith("nuget-tools-") and units[1]["name_collision"] is True


def test_a_lifecycle_unit_carrying_a_security_fix_ranks_as_security():
    nginx = "dockerfile:Dockerfile:docker.io/library/nginx"
    record = two_lines_with_a_fix("1.27-alpine3.22")
    record.dependency(nginx, "1.29.0", ecosystem="docker").candidate(nginx, "patch", "1.29.1")
    record.vulnerability(nginx, "CVE-2", "1.29.1")
    units = record.select()["units"]
    assert [(u["name"], u["reasons"]) for u in units] == [
        ("lifecycle-alpine-linux-3.20", ["lifecycle", "security"]),
        ("security-docker-docker.io-library-nginx", ["security"]),
    ]


CRYPTO = GO_MOD + "golang.org/x/crypto"
CRYPTO_COMMIT = "v0.58.1-0.20261009181718-2f1f834330b2"


def crypto_fix(*versions):
    """x/crypto at v0.55.0, with a fix that each of the minor candidates reaches."""
    record = Record().dependency(CRYPTO, "v0.55.0", ecosystem="go")
    for version in versions:
        record.candidate(CRYPTO, "minor", version)
    return record.vulnerability(CRYPTO, "GO-1", "v0.58.1-0.20261009181718-2f1f834330b2")


def test_a_tagged_release_that_reaches_the_fix_comes_before_a_pseudo_version():
    [unit] = crypto_fix(CRYPTO_COMMIT, "v0.59.0").select()["units"]
    [target] = unit["targets"]
    assert target["version"] == "v0.59.0"
    assert "pseudo_version" not in target


def test_a_pseudo_version_is_the_target_when_only_it_reaches_the_fix():
    [unit] = crypto_fix(CRYPTO_COMMIT).select()["units"]
    [target] = unit["targets"]
    assert target["version"] == CRYPTO_COMMIT
    assert target["pseudo_version"] is True


def test_the_smallest_of_two_pseudo_versions_is_the_target():
    later = "v0.58.1-0.20261101000000-abcdef123456"
    [unit] = crypto_fix(later, CRYPTO_COMMIT).select()["units"]
    assert targets(unit) == {CRYPTO: CRYPTO_COMMIT}


@pytest.mark.parametrize(
    ("dep_id", "ecosystem"),
    [
        ("dockerfile:proxy/Dockerfile:docker.io/library/tool", "docker"),
        (PROPS + "Tool", "nuget"),
    ],
)
def test_a_version_that_only_looks_like_a_pseudo_version_is_ordered_as_any_other(dep_id, ecosystem):
    commit = "v1.0.1-0.20261009181718-2f1f834330b2"
    record = (
        Record()
        .dependency(dep_id, "v1.0.0", ecosystem=ecosystem)
        .candidate(dep_id, "patch", commit)
        .candidate(dep_id, "minor", "v1.1.0")
        .vulnerability(dep_id, "GHSA-1", commit)
    )
    [unit] = record.select()["units"]
    [target] = unit["targets"]
    # The smallest update, as for any version that isn't a Go module's.
    assert target["version"] == commit
    assert "pseudo_version" not in target


def test_a_tagged_minor_comes_before_a_pseudo_version_patch():
    record = (
        Record()
        .dependency(CRYPTO, "v0.58.0", ecosystem="go")
        .candidate(CRYPTO, "patch", CRYPTO_COMMIT)
        .candidate(CRYPTO, "minor", "v0.59.0")
        .vulnerability(CRYPTO, "GO-1", CRYPTO_COMMIT)
    )
    [unit] = record.select()["units"]
    assert targets(unit) == {CRYPTO: "v0.59.0"}


def test_a_pseudo_version_target_stays_marked_in_a_merged_unit():
    record = (
        crypto_fix(CRYPTO_COMMIT)
        .dependency(GO_MOD + "go", "1.25.14", ecosystem="golang-version")
        .candidate(GO_MOD + "go", "minor", "1.27.2")
        .lifecycle("go", "1.25", "end_of_life", [GO_MOD + "go"], **GO_LINES)
    )
    [unit] = record.select()["units"]
    assert unit["name"] == "go-proxy"
    assert {t["dependency"]: t.get("pseudo_version") for t in unit["targets"]} == {
        GO_MOD + "go": None,
        CRYPTO: True,
    }


def test_a_batch_target_that_pins_a_commit_is_marked_too():
    # A reviewer should see a commit pin whatever the reason; only a security target's
    # needs-review reason says no tagged release reaches the fix.
    record = (
        Record()
        .dependency(CRYPTO, "v0.55.0", ecosystem="go")
        .candidate(
            CRYPTO,
            "minor",
            CRYPTO_COMMIT,
            group="gomod-minor-patch",
            released_at=DAYS_BEFORE_THIRD[20],
        )
    )
    [unit] = record.select(THIRD)["units"]
    assert unit["reasons"] == ["batch"]
    [target] = unit["targets"]
    assert target["pseudo_version"] is True


def every_reason():
    """Security, lifecycle and batch units, added in no particular order: neither in the
    order of their names nor in that of their dependencies' ids."""
    nginx = "dockerfile:Dockerfile:docker.io/library/nginx"
    alpine = "dockerfile:Dockerfile:docker.io/library/alpine"
    record = (
        go_line(minor="1.27.2")
        .lifecycle("go", "1.25", "end_of_life", [GO_MOD + "go"], **GO_LINES)
        .dependency(PROPS + "Azure.Core", "1.62.0")
        .candidate(PROPS + "Azure.Core", "minor", "1.63.0", group="nuget-minor-patch")
        .dependency(GO_MOD + "azcore", "v1.23.1", ecosystem="go")
        .candidate(GO_MOD + "azcore", "patch", "v1.23.3", group="gomod-minor-patch")
        .dependency(".github/workflows/ci.yml:actions/checkout", "v5", ecosystem="github-tags")
        .candidate(
            ".github/workflows/ci.yml:actions/checkout", "major", "v6", group="zz-actions-major"
        )
        .dependency(nginx, "1.29.0", ecosystem="docker")
        .candidate(nginx, "patch", "1.29.1")
        .vulnerability(nginx, "CVE-2", "1.29.1")
        .dependency(alpine, "3.22.1", ecosystem="docker")
        .candidate(alpine, "patch", "3.22.2")
        .vulnerability(alpine, "CVE-1", "3.22.2")
    )
    return record


def test_units_are_ordered_by_their_most_urgent_reason_then_by_name():
    units = every_reason().select(THIRD)["units"]
    assert [(u["position"], u["name"], u["reasons"]) for u in units] == [
        (1, "security-docker-docker.io-library-alpine", ["security"]),
        (2, "security-docker-docker.io-library-nginx", ["security"]),
        (3, "go-proxy", ["lifecycle"]),
        (4, "gomod-minor-patch", ["batch"]),
        (5, "nuget-minor-patch", ["batch"]),
        (6, "zz-actions-major", ["batch"]),
    ]


def test_the_same_selection_gives_the_same_order():
    record = every_reason()
    first = record.select(THIRD)
    for key in ("inventory", "candidates", "vulnerabilities", "lifecycle"):
        record.record[key].reverse()
    assert record.select(THIRD)["units"] == first["units"]


@pytest.mark.parametrize(
    ("group", "name", "kept_for"),
    [
        ("integration", "integration", "the integration branch and its repair"),
        ("Integration", "integration", "the integration branch and its repair"),
        ("base", "base", "the fork's copy of the scanned commit"),
        ("trial", "trial", "the branch that tests a prefix of the integration"),
        ("Release", "release", "the release PR's branch"),
    ],
)
def test_a_policy_group_with_a_reserved_name_is_reported_not_prepared(group, name, kept_for):
    record = (
        Record()
        .dependency(PROPS + "Azure.Core", "1.62.0")
        .candidate(
            PROPS + "Azure.Core", "minor", "1.63.0", group=group, released_at=DAYS_BEFORE_THIRD[20]
        )
        .dependency(PROPS + "Polly", "8.6.0")
        .candidate(
            PROPS + "Polly", "minor", "8.7.0", group=group, released_at=DAYS_BEFORE_THIRD[20]
        )
    )
    selection = record.select(THIRD)
    assert selection["units"] == []
    [reported] = reports(selection, "reserved_name")
    assert reported == {
        "kind": "reserved_name",
        "reason": "batch",
        "dependencies": [PROPS + "Azure.Core", PROPS + "Polly"],
        "detail": f"The policy's group {group} would be a unit named {name}, a name reserved "
        f"for {kept_for}, sdlc/{name}, so it can't be prepared. Rename the group in the policy.",
    }
