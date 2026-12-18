import copy
import json
from pathlib import Path

import pytest

from sdlc import record as scan_record


def validate_record(record, version="3"):
    """Most of these tests describe the rules of version 3, which version 4 keeps; version 4's
    own are at the end, and say so."""
    return scan_record.validate_record(record, version=version)


FIXTURE = Path(__file__).parent / "fixtures" / "records" / "valid.v3.json"
FIXTURE_V2 = Path(__file__).parent / "fixtures" / "records" / "valid.v2.json"
FIXTURE_V1 = Path(__file__).parent / "fixtures" / "records" / "valid.v1.json"
AT = "2026-10-09T09:00:00+00:00"


def section(record, *alerts):
    return {
        "ref": "main",
        "commit": record["subject"]["commit"],
        "is_scanned_commit": True,
        "read_at": AT,
        "alerts": list(alerts),
    }


@pytest.fixture
def record():
    return json.loads(FIXTURE.read_text())


def broken(record, change):
    record = copy.deepcopy(record)
    change(record)
    return validate_record(record)


def test_valid_record_passes(record):
    assert validate_record(record) == []


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "missing commit",
            lambda r: r["subject"].pop("commit"),
            "'commit' is a required property",
        ),
        (
            "abbreviated commit",
            lambda r: r["subject"].update(commit="064aa09"),
            "does not match",
        ),
        (
            "unknown candidate classification",
            lambda r: r["candidates"][0].update(classification="maybe"),
            "is not one of",
        ),
        (
            "held candidate without the rule that holds it",
            lambda r: r["candidates"][1].pop("held_by"),
            "'held_by' is a required property",
        ),
        (
            "failed lookup without a reason",
            lambda r: r["inventory"][2]["lookup"].update(state="unknown"),
            "'reason' is a required property",
        ),
        (
            "nearing end of life without a date",
            lambda r: (
                r["lifecycle"][0].update(state="nearing_end_of_life"),
                r["lifecycle"][0].pop("end_of_life"),
            ),
            "'end_of_life' is a required property",
        ),
        (
            "end of life without a date or a reason",
            lambda r: r["lifecycle"][0].pop("end_of_life"),
            "'reason' is a required property",
        ),
        (
            "lifecycle line without its dependencies",
            lambda r: r["lifecycle"][0].pop("dependencies"),
            "'dependencies' is a required property",
        ),
        (
            "locked entry without why the scan lists it",
            lambda r: r["inventory"][2].update(origin="locked"),
            "'locked_because' is a required property",
        ),
        (
            "declared entry saying why it is locked",
            lambda r: r["inventory"][2].update(locked_because="drift"),
            "should not be valid",
        ),
        (
            "unknown reason for a locked entry",
            lambda r: r["inventory"][2].update(origin="locked", locked_because="habit"),
            "is not one of",
        ),
        (
            "wrong schema version",
            lambda r: r.update(schema_version="2"),
            "'3' was expected",
        ),
        (
            "unexpected field",
            lambda r: r.update(risk="low"),
            "Additional properties are not allowed",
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
            "candidate for an unknown dependency",
            lambda r: r["candidates"][0].update(dependency="nuget:nowhere:Nothing"),
            "unknown dependency id 'nuget:nowhere:Nothing'",
        ),
        (
            "duplicate dependency id",
            lambda r: r["inventory"].append(copy.deepcopy(r["inventory"][2])),
            "duplicate dependency id",
        ),
        (
            "outdated dependency without candidates",
            lambda r: r["inventory"][2]["lookup"].update(state="outdated"),
            "is outdated but has no candidates",
        ),
        (
            "candidates for a dependency that is current",
            lambda r: r["inventory"][0]["lookup"].update(state="current"),
            "has candidates but its lookup is 'current'",
        ),
        (
            "timestamp without a time zone",
            lambda r: r.update(scanned_at="2026-10-08T09:00:00"),
            "has no time zone",
        ),
        (
            "alerts neither read nor listed as unavailable",
            lambda r: r.update(gaps=[]),
            "no gap says why the alerts weren't read",
        ),
        (
            "alerts read and listed as unavailable",
            lambda r: r.update(dependabot_alerts=section(r)),
            "present, but a gap says the alerts weren't read",
        ),
        (
            "a vulnerability citing an alert the record doesn't have",
            lambda r: r["vulnerabilities"][0].update(dependabot_alerts=[3]),
            "alert 3 isn't matched",
        ),
        (
            "an inconsistency declared by an unknown dependency",
            lambda r: r["inconsistencies"].append(
                {
                    "dependency": "Aspire",
                    "declarations": [
                        {
                            "dependency": r["inventory"][0]["id"],
                            "location": r["inventory"][0]["location"],
                            "version": "13.5.4",
                        },
                        {
                            "dependency": "regex:.devcontainer/Dockerfile:Aspire.Cli",
                            "location": {"file": ".devcontainer/Dockerfile", "line": 4},
                            "version": "13.6.1",
                        },
                    ],
                }
            ),
            "unknown dependency id 'regex:.devcontainer/Dockerfile:Aspire.Cli'",
        ),
        (
            "an inconsistency that lists other declarations than were compared",
            lambda r: r["inconsistencies"].append(
                {
                    "dependency": "Aspire",
                    "declarations": [
                        {
                            "dependency": r["inventory"][0]["id"],
                            "location": r["inventory"][0]["location"],
                            "version": "13.5.4",
                        },
                        {
                            "dependency": r["inventory"][0]["id"],
                            "location": r["inventory"][0]["location"],
                            "version": "13.6.1",
                        },
                    ],
                }
            ),
            "its declarations aren't what $.consistency compared",
        ),
        (
            "a compared declaration that isn't in the inventory",
            lambda r: r["consistency"][0]["compared"].append("nuget:nowhere:Nothing"),
            "$.consistency[0].compared[1]: unknown dependency id 'nuget:nowhere:Nothing'",
        ),
        (
            "a lifecycle line used by an unknown dependency",
            lambda r: r["lifecycle"][0].update(
                dependencies=["gomod:nowhere:go"], locations=[{"file": "nowhere"}]
            ),
            "$.lifecycle[0].dependencies[0]: unknown dependency id 'gomod:nowhere:go'",
        ),
        (
            "a lifecycle line located elsewhere than its dependency",
            lambda r: r["lifecycle"][0].update(locations=[{"file": "go.mod", "line": 3}]),
            "$.lifecycle[0].locations[0]: not the location of 'gomod:proxy/go.mod:go'",
        ),
        (
            "a lifecycle line with more dependencies than locations",
            lambda r: r["lifecycle"][0]["dependencies"].append(r["inventory"][0]["id"]),
            "its dependencies and locations don't pair up",
        ),
        (
            "a data source fetched at a time without a time zone",
            lambda r: r["tools"][1].update(fetched_at="2026-10-08T09:00:00"),
            "$.tools[1].fetched_at: '2026-10-08T09:00:00' has no time zone",
        ),
    ],
)
def test_consistency_rejects(record, description, change, expected):
    problems = broken(record, change)
    assert any(expected in p for p in problems), (description, problems)


def with_alerts(record, *alerts):
    record = copy.deepcopy(record)
    record["gaps"] = [g for g in record["gaps"] if g["subject"] != "dependabot-alerts"]
    record["dependabot_alerts"] = section(record, *alerts)
    return record


def alert(number, result, **fields):
    return {
        "number": number,
        "advisory": "GHSA-xxxx-yyyy-zzzz",
        "ecosystem": "go",
        "package": "golang.org/x/crypto",
        "manifest": "proxy/go.mod",
        "fixed_version": None,
        "result": result,
    } | fields


def test_read_alerts_replace_the_gap(record):
    matched = with_alerts(
        record, alert(3, "matched", dependency="gomod:proxy/go.mod:golang.org/x/crypto")
    )
    matched["vulnerabilities"][0]["dependabot_alerts"] = [3]
    assert validate_record(matched) == []
    assert validate_record(with_alerts(record, alert(4, "unmatched"))) == []


@pytest.mark.parametrize(
    ("description", "alerts", "cited", "expected"),
    [
        (
            "a matched alert no vulnerability lists",
            [alert(3, "matched")],
            None,
            "no vulnerability lists it",
        ),
        (
            "a vulnerability citing an unmatched alert",
            [alert(3, "unmatched")],
            [3],
            "isn't matched",
        ),
        (
            "an alert on an unknown dependency",
            [alert(3, "unmatched", dependency="gomod:nowhere:x")],
            None,
            "unknown dependency id 'gomod:nowhere:x'",
        ),
        ("an unknown alert result", [alert(3, "maybe")], None, "is not one of"),
        (
            "the same alert twice",
            [alert(3, "unmatched"), alert(3, "unmatched")],
            None,
            "duplicate alert 3",
        ),
        (
            "a match elsewhere no vulnerability lists",
            [alert(3, "matched_elsewhere")],
            None,
            "no vulnerability lists it",
        ),
    ],
)
def test_alerts_are_checked(record, description, alerts, cited, expected):
    changed = with_alerts(record, *alerts)
    if cited:
        changed["vulnerabilities"][0]["dependabot_alerts"] = cited
    problems = validate_record(changed)
    assert any(expected in p for p in problems), (description, problems)


def test_version_3_rejects_parity():
    record = json.loads(FIXTURE.read_text())
    record["parity"] = json.loads(FIXTURE_V1.read_text())["parity"]
    problems = validate_record(record)
    assert any("Additional properties are not allowed" in p for p in problems), problems


def test_version_1_record_still_passes_its_own_schema():
    assert validate_record(json.loads(FIXTURE_V1.read_text()), version="1") == []


def test_version_2_record_still_passes_its_own_schema():
    assert validate_record(json.loads(FIXTURE_V2.read_text()), version="2") == []


def test_version_3_rejects_version_2_record():
    problems = validate_record(json.loads(FIXTURE_V2.read_text()))
    assert any("'3' was expected" in p for p in problems), problems


def test_version_2_rejects_version_3_record():
    problems = validate_record(json.loads(FIXTURE.read_text()), version="2")
    assert any("'2' was expected" in p for p in problems), problems


def v3_record():
    return json.loads(FIXTURE.read_text())


def test_version_3_accepts_a_candidate_with_and_without_a_release_date():
    record = v3_record()
    assert "released_at" in record["candidates"][0]
    assert "released_at" not in record["candidates"][1]
    assert validate_record(record, version="3") == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("last Tuesday", "is not an ISO 8601 timestamp"),
        ("2026-13-45T00:00:00+00:00", "is not an ISO 8601 timestamp"),
        ("2026-09-10T03:16:59", "has no time zone"),
        (20260910, "is not of type 'string'"),
    ],
)
def test_version_3_rejects_a_malformed_release_date(value, expected):
    record = v3_record()
    record["candidates"][0]["released_at"] = value
    problems = validate_record(record, version="3")
    assert any(expected in p for p in problems), problems


def test_version_2_has_no_release_date():
    record = json.loads(FIXTURE_V2.read_text())
    record["candidates"][0]["released_at"] = "2026-09-10T03:16:59+00:00"
    problems = validate_record(record, version="2")
    assert any("Additional properties are not allowed" in p for p in problems), problems


def test_version_3_rejects_a_release_date_on_an_advisory_fix():
    record = v3_record()
    candidate = {k: v for k, v in record["candidates"][1].items() if k != "released_at"}
    record["candidates"].append({**candidate, "basis": "advisory_fix"})
    # Its advisory isn't in the fixture, which the semantic checks report either way.
    without = validate_record(record, version="3")
    record["candidates"][-1]["released_at"] = "2026-09-10T03:16:59+00:00"
    added = set(validate_record(record, version="3")) - set(without)
    assert len(added) == 1 and "should not be valid" in added.pop(), added


def test_version_3_accepts_a_candidate_with_and_without_a_group():
    record = v3_record()
    assert record["candidates"][0]["group"] == "microsoft"
    assert "group" not in record["candidates"][1]
    assert validate_record(record, version="3") == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [("", "should be non-empty"), (None, "is not of type 'string'")],
)
def test_version_3_rejects_a_malformed_group(value, expected):
    record = v3_record()
    record["candidates"][0]["group"] = value
    problems = validate_record(record, version="3")
    assert any(expected in p for p in problems), problems


def test_version_2_has_no_group():
    record = json.loads(FIXTURE_V2.read_text())
    record["candidates"][0]["group"] = "microsoft"
    problems = validate_record(record, version="2")
    assert any("Additional properties are not allowed" in p for p in problems), problems


def test_version_3_requires_the_selection():
    record = v3_record()
    del record["selection"]
    assert any("'selection' is a required property" in p for p in validate_record(record))


def test_versions_1_and_2_have_no_selection():
    for version, path in (("1", FIXTURE_V1), ("2", FIXTURE_V2)):
        record = json.loads(path.read_text())
        record["selection"] = v3_record()["selection"]
        problems = validate_record(record, version=version)
        assert any("Additional properties are not allowed" in p for p in problems), problems


def test_the_fixture_selection_has_every_kind_of_part():
    selection = v3_record()["selection"]
    assert [u["reasons"] for u in selection["units"]] == [["security"], ["lifecycle"], ["batch"]]
    assert {r["kind"] for r in selection["not_prepared"]} == {
        "no_route",
        "not_evaluated",
        "waiting",
    }


UNIT = ("selection", "units", 0)
TARGET = ("selection", "units", 0, "targets", 0)
REPORT = ("selection", "not_prepared", 0)


def at(record, path):
    for key in path:
        record = record[key]
    return record


@pytest.mark.parametrize(
    ("description", "path", "change", "expected"),
    [
        ("a reason that doesn't exist", UNIT, {"reasons": ["urgent"]}, "is not one of"),
        ("no reason", UNIT, {"reasons": []}, "should be non-empty"),
        ("an unknown field on a unit", UNIT, {"owner": "me"}, "Additional properties"),
        ("a breaking mark that isn't boolean", UNIT, {"breaking": "yes"}, "is not of type"),
        ("a unit without a target", UNIT, {"targets": []}, "should be non-empty"),
        ("an update type that doesn't exist", TARGET, {"update_type": "huge"}, "is not one of"),
        ("an age that isn't a number", TARGET, {"age_days": "old"}, "is not valid under"),
        ("an age on a date-less target", TARGET, {"age_days": 3}, "'unknown' was expected"),
        (
            "a malformed release date",
            TARGET,
            {"released_at": "2026-09", "age_days": 3},
            "is not an ISO",
        ),
        ("a report of a kind that doesn't exist", REPORT, {"kind": "stuck"}, "is not one of"),
        ("a report without its reason", REPORT, {"detail": ""}, "should be non-empty"),
        ("a report of the wrong reason", REPORT, {"reason": "batch"}, "'security' was expected"),
        ("an unknown field on a report", REPORT, {"owner": "me"}, "Additional properties"),
        (
            "a malformed date",
            ("selection",),
            {"date": "5 October"},
            "is not a 'date'",
        ),
        (
            "a window that is neither open nor closed",
            ("selection", "batch_window"),
            {"open": "maybe"},
            "is not of type 'boolean'",
        ),
        (
            "a negative minimum release age",
            ("selection", "defaults"),
            {"minimum_release_age_days": -1},
            "less than the minimum",
        ),
    ],
)
def test_a_malformed_selection_fails_the_schema(description, path, change, expected):
    record = v3_record()
    at(record, path).update(change)
    problems = validate_record(record)
    assert problems and any(expected in p for p in problems), (description, problems)


def test_a_unit_needs_the_evidence_of_each_of_its_reasons():
    for index, evidence in ((0, "advisories"), (1, "lifecycle"), (2, "batch_window")):
        record = v3_record()
        del record["selection"]["units"][index]["evidence"][evidence]
        assert validate_record(record), evidence
    record = v3_record()
    record["selection"]["units"][0]["evidence"]["lifecycle"] = [
        {"product": "go", "line": "1.25", "state": "end_of_life"}
    ]
    assert validate_record(record)


def test_a_report_needs_what_its_kind_is_about():
    for index, missing in ((0, "advisory"), (2, "old_enough_on")):
        record = v3_record()
        del record["selection"]["not_prepared"][index][missing]
        assert validate_record(record), missing


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "a target outside the inventory",
            lambda s: s["units"][0]["targets"][0].update(dependency="nuget:nowhere:Nothing"),
            "$.selection.units[0].targets[0].dependency: unknown dependency id",
        ),
        (
            "a target version that isn't a candidate",
            lambda s: s["units"][0]["targets"][0].update(version="v9.9.9"),
            "'v9.9.9' isn't an in-scope candidate",
        ),
        (
            "a target version nobody holds back but the policy does",
            lambda s: s["units"][0]["targets"][0].update(
                dependency="nuget:Directory.Packages.props:Microsoft.OpenApi", version="3.10.2"
            ),
            "isn't an in-scope candidate",
        ),
        (
            "a target that moves from the wrong version",
            lambda s: s["units"][0]["targets"][0].update(current="v0.1.0"),
            "not the current version",
        ),
        (
            "a target with the wrong update type",
            lambda s: s["units"][0]["targets"][0].update(update_type="major"),
            "not the update type of the candidate",
        ),
        (
            "two units with one name",
            lambda s: s["units"][1].update(name=s["units"][0]["name"]),
            "duplicate unit name",
        ),
        (
            "another date than the scan's",
            lambda s: s.update(date="2026-10-06"),
            "isn't the scan's date 2026-10-05",
        ),
        (
            "a report about a dependency outside the inventory",
            lambda s: s["not_prepared"][2].update(dependency="nuget:nowhere:Nothing"),
            "unknown dependency id",
        ),
        (
            "an advisory on a dependency outside the inventory",
            lambda s: s["units"][0]["evidence"]["advisories"][0].update(dependency="nowhere"),
            "unknown dependency id",
        ),
    ],
)
def test_the_selection_only_names_what_the_record_has(description, change, expected):
    record = v3_record()
    change(record["selection"])
    problems = validate_record(record)
    assert any(expected in p for p in problems), (description, problems)


def with_open_report(record, *, named=True, reported=True):
    """The fixture with a held fix on the batch unit's dependency."""
    batch = record["selection"]["units"][2]
    dep_id = batch["targets"][0]["dependency"]
    reference = {
        "kind": "fix_held",
        "dependency": dep_id,
        "advisory": "GHSA-held",
        "held_by": "Aspire stays on 13.x",
    }
    if reported:
        record["selection"]["not_prepared"].insert(
            0, reference | {"reason": "security", "detail": "Vulnerable, fix held by policy."}
        )
    if named:
        batch["evidence"]["open_security_reports"] = [reference]
    return record


def test_a_batch_unit_names_the_open_security_reports_of_its_dependencies():
    assert validate_record(with_open_report(v3_record())) == []


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "a named report that isn't in not_prepared",
            lambda r: with_open_report(r, reported=False),
            "open_security_reports[0]: no security report in not_prepared",
        ),
        (
            "a report its unit doesn't name",
            lambda r: with_open_report(r, named=False),
            "open_security_reports: doesn't name $.selection.not_prepared[0]",
        ),
        (
            "a named report about another dependency",
            lambda r: with_open_report(r)["selection"]["units"][2]["evidence"][
                "open_security_reports"
            ][0].update(dependency="nuget:Directory.Packages.props:Microsoft.OpenApi"),
            "open_security_reports[0]: no security report",
        ),
    ],
)
def test_open_security_reports_are_checked(description, change, expected):
    record = v3_record()
    change(record)
    problems = validate_record(record)
    assert any(expected in p for p in problems), (description, problems)


def test_only_a_batch_unit_names_open_security_reports():
    record = with_open_report(v3_record())
    reports = record["selection"]["units"][2]["evidence"].pop("open_security_reports")
    record["selection"]["units"][1]["evidence"]["open_security_reports"] = reports
    assert any("should not be valid" in p for p in validate_record(record))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"fix_reached_by_candidate": "unknown", "fix_reached_by": []}, "should not be valid"),
        ({"fix_reached_by": []}, "should not be valid"),
    ],
)
def test_fix_reached_by_is_absent_when_reach_is_unknown_or_not_judged(change, expected):
    record = v3_record()
    # The fixture's advisory names no fixed version, so the scan judged no candidate against it.
    record["vulnerabilities"][0] |= change
    problems = validate_record(record)
    assert any(expected in p for p in problems), problems


def test_a_unit_is_breaking_exactly_when_it_moves_a_lifecycle_or_a_major():
    for index, wrong in ((0, True), (1, False)):
        record = v3_record()
        record["selection"]["units"][index]["breaking"] = wrong
        assert any(".breaking:" in p for p in validate_record(record)), index
    record = v3_record()
    record["selection"]["units"][0]["targets"][0]["update_type"] = "major"
    record["candidates"][-1]["update_type"] = "major"
    problems = validate_record(record)
    assert any("$.selection.units[0].breaking" in p for p in problems), problems
    record["selection"]["units"][0]["breaking"] = True
    assert validate_record(record) == []


def test_a_dependency_is_the_target_of_one_unit_only():
    record = v3_record()
    record["selection"]["units"][2]["targets"].append(
        dict(record["selection"]["units"][0]["targets"][0])
    )
    problems = validate_record(record)
    assert any("is already a target of $.selection.units[0]" in p for p in problems), problems


def test_a_security_unit_cites_real_advisories_whose_fix_its_target_reaches():
    record = v3_record()
    record["selection"]["units"][0]["evidence"]["advisories"][0]["advisory"] = "GO-0000-0000"
    problems = validate_record(record)
    assert any("no such advisory on" in p for p in problems), problems

    record = v3_record()
    target = record["selection"]["units"][0]["targets"][0]
    record["candidates"].append(
        {
            "dependency": target["dependency"],
            "update_type": "patch",
            "version": "v0.40.1",
            "classification": "in_scope",
        }
    )
    target.update(version="v0.40.1", update_type="patch")
    problems = validate_record(record)
    assert any("isn't among the candidates that reach the advisory's fix" in p for p in problems)


@pytest.mark.parametrize(
    "name",
    ["Upper", "-lead", "trail-", "a..b", "with space", "a/b", "x.lock", "", "a" * 101],
)
def test_a_unit_name_must_be_safe_as_a_branch_name(name):
    record = v3_record()
    record["selection"]["units"][0]["name"] = name
    assert validate_record(record), name


def test_every_name_the_selection_makes_passes_the_schema():
    from sdlc.selection import branch_name

    record = v3_record()
    for text in ("Aspire.AppHost.Sdk", "a..b", "x.lock", "--x--", "A/B c", "z" * 300, "é"):
        record["selection"]["units"][0]["name"] = branch_name(text)
        problems = [p for p in validate_record(record) if ".name" in p]
        assert problems == [], (text, problems)


FIXTURE_V4 = Path(__file__).parent / "fixtures" / "records" / "valid.json"
GO_PROXY = {"ecosystem": "go", "directory": "proxy"}


def v4_record_text():
    return FIXTURE_V4.read_text()


def v4_record():
    return json.loads(v4_record_text())


def test_version_4_record_passes_its_own_schema():
    assert validate_record(v4_record(), version="4") == []


def test_version_4_record_has_scopes_positions_and_a_merged_unit():
    units = v4_record()["selection"]["units"]
    assert [(u["name"], u["position"]) for u in units] == [("go-proxy", 1), ("microsoft", 2)]
    assert units[0]["reasons"] == ["security", "lifecycle"]
    assert units[0]["subject"] == {"scope": GO_PROXY}
    assert units[1]["scopes"] == [{"ecosystem": "nuget", "directory": "."}]


def test_a_selection_for_another_date_says_it_was_given():
    record = v4_record()
    scanned = record["scanned_at"][:10]
    record["selection"]["date"] = "2027-01-04"
    assert any(f"isn't the scan's date {scanned}" in p for p in validate_record(record, "4"))
    record["selection"]["date_source"] = "option"
    assert validate_record(record, version="4") == []


def test_versions_3_and_4_refuse_each_others_records():
    assert any("'3' was expected" in p for p in validate_record(v4_record(), version="3"))
    assert any("'4' was expected" in p for p in validate_record(v3_record(), version="4"))


def test_version_3_has_no_scopes_positions_or_pseudo_versions():
    record = v3_record()
    unit = record["selection"]["units"][0]
    unit.update(position=1, scopes=[GO_PROXY])
    unit["targets"][0]["pseudo_version"] = True
    problems = validate_record(record, version="3")
    assert any("Additional properties are not allowed" in p for p in problems), problems


PSEUDO = "v0.45.1-0.20261009181718-2f1f834330b2"


def pseudo_version_record():
    """The v4 record with x/net's fix reached only by a pseudo-version, its target."""
    text = v4_record_text().replace('"v0.45.0"', f'"{PSEUDO}"')
    record = json.loads(text)
    [target] = [
        t
        for t in record["selection"]["units"][0]["targets"]
        if t["dependency"].endswith("golang.org/x/net")
    ]
    assert target["version"] == PSEUDO
    return record, target


def test_version_4_accepts_a_pseudo_version_target():
    record, target = pseudo_version_record()
    target["pseudo_version"] = True
    assert validate_record(record, version="4") == []


def test_version_4_wants_a_pseudo_version_target_marked():
    record, _ = pseudo_version_record()
    assert validate_record(record, version="4") == [
        "$.selection.units[0].targets[1]: a Go pseudo-version, but not marked as one"
    ]


@pytest.mark.parametrize("ecosystem", ["nuget", "docker", "golang-version"])
def test_version_4_marks_only_a_go_modules_pseudo_version(ecosystem):
    record, target = pseudo_version_record()
    target["pseudo_version"] = True
    for entry in record["inventory"]:
        if entry["id"] == target["dependency"]:
            entry["ecosystem"] = ecosystem
    assert validate_record(record, version="4") == [
        "$.selection.units[0].targets[1].pseudo_version: not a Go module's pseudo-version"
    ]


def test_version_4_marks_no_tagged_release_as_a_pseudo_version():
    record = v4_record()
    record["selection"]["units"][0]["targets"][1]["pseudo_version"] = True
    assert validate_record(record, version="4") == [
        "$.selection.units[0].targets[1].pseudo_version: not a Go module's pseudo-version"
    ]


def test_version_4_accepts_a_lifecycle_unit_named_after_its_scope():
    record = v4_record()
    unit = record["selection"]["units"][0]
    unit["reasons"] = ["lifecycle"]
    del unit["evidence"]["advisories"]
    unit["targets"] = [t for t in unit["targets"] if t["dependency"].endswith(":go")]
    assert validate_record(record, version="4") == []


V4_UNIT = ("selection", "units", 0)
V4_BATCH = ("selection", "units", 1)


@pytest.mark.parametrize(
    ("description", "path", "change", "expected"),
    [
        ("a unit without a position", V4_UNIT, {"position": None}, "is not of type 'integer'"),
        ("a position of 0", V4_UNIT, {"position": 0}, "less than the minimum"),
        ("a unit without scopes", V4_UNIT, {"scopes": None}, "is not of type 'array'"),
        (
            "a scope of another ecosystem",
            V4_UNIT,
            {"scopes": [{"ecosystem": "docker", "directory": "proxy"}]},
            "is not one of",
        ),
        (
            "a scope outside the repository",
            V4_UNIT,
            {"scopes": [{"ecosystem": "go", "directory": "../proxy"}]},
            "does not match",
        ),
        (
            "a scope with a trailing slash",
            V4_UNIT,
            {"scopes": [{"ecosystem": "go", "directory": "proxy/"}]},
            "does not match",
        ),
        (
            "the root as an empty directory",
            V4_UNIT,
            {"scopes": [{"ecosystem": "go", "directory": ""}]},
            "should be non-empty",
        ),
        ("the integration's name", V4_UNIT, {"name": "integration"}, "should not be valid"),
        ("the base branch's name", V4_UNIT, {"name": "base"}, "should not be valid"),
        ("the trial branch's name", V4_UNIT, {"name": "trial"}, "should not be valid"),
        ("the release branch's name", V4_UNIT, {"name": "release"}, "should not be valid"),
        (
            "a batch unit named after a scope",
            V4_BATCH,
            {"subject": {"scope": GO_PROXY}},
            "should not be valid",
        ),
        (
            "a security unit named after a group",
            V4_UNIT,
            {"subject": {"group": "go"}},
            "should not be valid",
        ),
    ],
)
def test_a_malformed_version_4_selection_fails_the_schema(description, path, change, expected):
    record = v4_record()
    at(record, path).update(change)
    problems = validate_record(record, version="4")
    assert problems and any(expected in p for p in problems), (description, problems)


@pytest.mark.parametrize("value", [False, "yes", None])
def test_a_pseudo_version_mark_is_only_ever_true(value):
    record = v4_record()
    record["selection"]["units"][0]["targets"][0]["pseudo_version"] = value
    assert validate_record(record, version="4")


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "positions out of order",
            lambda units: (units[0].update(position=2), units[1].update(position=1)),
            "$.selection.units[0].position: 2, but it is unit 1 in order",
        ),
        (
            "a position counted from 0",
            lambda units: units[1].update(position=3),
            "$.selection.units[1].position: 3, but it is unit 2 in order",
        ),
        (
            "a batch unit before a security unit",
            lambda units: (
                units.reverse(),
                units[0].update(position=1),
                units[1].update(position=2),
            ),
            "$.selection.units[1]: comes after $.selection.units[0], but its most urgent reason "
            "and name come first",
        ),
        (
            "scopes out of order",
            lambda units: units[0].update(scopes=[GO_PROXY, {"ecosystem": "go", "directory": "."}]),
            "$.selection.units[0].scopes: not sorted",
        ),
    ],
)
def test_version_4_checks_the_order_and_the_scopes(description, change, expected):
    record = v4_record()
    change(record["selection"]["units"])
    problems = validate_record(record, version="4")
    assert any(expected in p for p in problems), (description, problems)


def split_go_proxy(units):
    """The Go module's two targets as two units, as if they hadn't merged."""
    first, *rest = units
    net = copy.deepcopy(first) | {"name": "go-proxy-net", "reasons": ["security"]}
    first["targets"] = first["targets"][:1]
    net["targets"] = net["targets"][1:]
    net["evidence"].pop("lifecycle")
    units[:] = [first, net, *rest]
    for i, unit in enumerate(units):
        unit["position"] = i + 1


def unscoped_security_unit(units):
    """The Go unit on the distroless image instead, which has no scope, still named after one."""
    units[0]["reasons"] = ["security"]
    units[0]["targets"] = [
        {
            "dependency": "docker:proxy/Dockerfile:gcr.io/distroless/static-debian12",
            "current": "nonroot",
            "version": "nonroot",
            "update_type": "digest",
            "age_days": "unknown",
        }
    ]
    units[0]["scopes"] = []
    units[0]["evidence"].pop("lifecycle")


@pytest.mark.parametrize(
    ("description", "change", "expected"),
    [
        (
            "scopes that aren't its targets'",
            lambda units: units[1].update(scopes=[]),
            "$.selection.units[1].scopes: not the scopes of its targets",
        ),
        (
            "two security units in one module",
            split_go_proxy,
            "$.selection.units[1]: shares the scope 'go-proxy' with $.selection.units[0]",
        ),
        (
            "a unit without a scope named after one",
            unscoped_security_unit,
            "$.selection.units[0].subject: only a security or lifecycle unit with a scope",
        ),
        (
            "a subject that isn't its first scope",
            lambda units: units[0].update(subject={"scope": {"ecosystem": "go", "directory": "."}}),
            "$.selection.units[0].subject: not its first scope",
        ),
        (
            "a unit not named after its scope",
            lambda units: units[0].update(name="go-module"),
            "$.selection.units[0].name: not the name of its first scope",
        ),
    ],
)
def test_version_4_checks_that_units_merge_per_scope(description, change, expected):
    record = v4_record()
    change(record["selection"]["units"])
    problems = validate_record(record, version="4")
    assert any(expected in p for p in problems), (description, problems)


def test_a_unit_with_a_colliding_name_may_have_another_name_than_its_scope():
    record = v4_record()
    record["selection"]["units"][0] |= {"name": "go-proxy-1a2b3c4d", "name_collision": True}
    assert validate_record(record, version="4") == []


def test_a_central_package_file_the_scan_couldnt_read_still_scopes_its_packages():
    record = v4_record()
    for entry in record["inventory"]:
        if entry["location"]["file"] == "Directory.Packages.props":
            entry["location"]["file"] = "src/Directory.Packages.props"
    # The batch unit's package is under src/, and src/'s central file is no longer in the
    # inventory: without it, the package is scoped to its own project's directory.
    unit = record["selection"]["units"][1]
    unit["scopes"] = [{"ecosystem": "nuget", "directory": "src"}]
    assert validate_record(record, version="4") == []
    record["inventory"] = [
        e for e in record["inventory"] if e["location"]["file"] != "src/Directory.Packages.props"
    ]
    record["candidates"] = [
        c for c in record["candidates"] if "Directory.Packages" not in c["dependency"]
    ]
    selection = record["selection"]
    selection["not_prepared"] = [
        r for r in selection["not_prepared"] if "Directory.Packages" not in r.get("dependency", "")
    ]
    problems = validate_record(record, version="4")
    assert any("units[1].scopes: not the scopes of its targets" in p for p in problems), problems
    record["gaps"].append(
        {
            "kind": "unparseable_source",
            "subject": "src/Directory.Packages.props",
            "reason": "Renovate couldn't read it.",
        }
    )
    assert validate_record(record, version="4") == []
