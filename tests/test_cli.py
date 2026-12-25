import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sdlc import verify_policy
from sdlc.cli import main
from sdlc.coverage import gaps as coverage_gaps
from sdlc.record import validate_record
from sdlc.report import text


def test_no_command_prints_usage_and_fails(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == 2
    assert "usage: sdlc" in capsys.readouterr().err


def test_scan_help_describes_the_command(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["scan", "--help"])
    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    assert "--repo" in out
    assert "Read-only" in out


def test_scan_requires_a_repository(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["scan"])
    assert exit_info.value.code == 2
    assert "--repo" in capsys.readouterr().err


def test_scan_of_an_unknown_ref_fails_without_a_record(monkeypatch, capsys):
    from sdlc import cli
    from sdlc.subject import SubjectError

    def unknown(repository, ref):
        raise SubjectError(f"{repository} has no branch or tag named {ref!r}")

    monkeypatch.setattr(cli, "resolve", unknown)
    assert main(["scan", "--repo", "alanta/demo", "--ref", "nope"]) == 1
    assert "no branch or tag named 'nope'; no record written" in capsys.readouterr().err


# A day inside the update window (days 1-7 of the month), so the scans select the same units
# whenever the tests run.
SCAN_DAY = datetime(2026, 10, 5, 9, 0, tzinfo=UTC)


def _pinned_datetime(now):
    """`datetime` as the CLI sees it, with `now()` fixed."""

    class Pinned(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    return Pinned


@pytest.fixture
def offline_scan(monkeypatch, tmp_path):
    """Run `scan` against an empty checkout, with Renovate and the native queries faked."""
    from contextlib import contextmanager

    from sdlc import cli, coverage, govulncheck, lifecycle, native, osv, renovate
    from sdlc.subject import Revision

    @contextmanager
    def fake_checkout(revision, **options):
        (tmp_path / "checkout").mkdir(exist_ok=True)
        yield tmp_path / "checkout"

    def nuget(*updates):
        dep = {
            "depName": "Microsoft.Extensions.Http",
            "packageName": "Microsoft.Extensions.Http",
            "datasource": "nuget",
            "currentValue": "10.0.12",
            "updates": [{"updateType": t, "newValue": v} for v, t in updates],
        }
        files = {"nuget": [{"packageFile": "Directory.Packages.props", "deps": [dep]}]}
        return {"repositories": {"local": {"packageFiles": files}}}

    runs = []

    def fake_run(path, *, policy=None, token=None):
        runs.append(policy)
        return nuget(("10.0.13", "patch"), ("11.0.1", "major"))

    monkeypatch.setattr(cli, "resolve", lambda repo, ref: Revision(repo, ref, "a" * 40))
    monkeypatch.setattr(cli, "checkout", fake_checkout)
    monkeypatch.setattr(cli, "datetime", _pinned_datetime(SCAN_DAY))
    monkeypatch.setattr(renovate, "run", fake_run)
    monkeypatch.setattr(renovate, "validate", lambda text: [])
    # The fake checkout isn't a git repository, and coverage lists the files git tracks.
    monkeypatch.setattr(coverage, "gaps", lambda path, report: [])
    monkeypatch.setattr(native, "dotnet_updates", lambda path: [])
    monkeypatch.setattr(native, "go_updates", lambda path: [])
    monkeypatch.setattr(osv, "lock_files", lambda path: [])
    monkeypatch.setattr(osv, "run", lambda path, files: {"results": []})
    monkeypatch.setattr(govulncheck, "scan", lambda path: [])
    # Without a token the alerts aren't requested, so the scan stays offline.
    monkeypatch.delenv("SDLC_GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(lifecycle._OPENER, "open", endoflife)
    # The outputs go to the default runs/, here.
    monkeypatch.chdir(tmp_path)
    return runs


FIXTURES = Path(__file__).parents[1] / "fixtures"


class _Answer:
    status = 200

    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def endoflife(request, timeout):
    """endoflife.date as captured, so no scan in these tests reaches it."""
    product = request.full_url.rsplit("/", 1)[1]
    return _Answer((FIXTURES / "endoflife" / f"{product}.json").read_bytes())


def written(tmp_path):
    """The record and report of the one scan written to the default run directory."""
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    assert directory.relative_to(tmp_path / "runs").parts[:3] == ("alanta", "demo", "a" * 40)
    record = json.loads((directory / "record.json").read_text())
    assert validate_record(record) == []
    return record, (directory / "report.md").read_text()


def test_scan_names_the_trial_policy_and_what_it_holds(offline_scan, tmp_path, capsys):
    trial = tmp_path / "trial.renovate.json5"
    trial.write_text(
        '{packageRules: [{description: "Runtime majors wait", '
        'matchPackageNames: ["Microsoft.Extensions.*"], matchUpdateTypes: ["major"], '
        "enabled: false}]}"
    )
    assert main(["scan", "--repo", "alanta/demo", "--trial-policy", str(trial)]) == 0
    out = capsys.readouterr().out
    assert f"policy: trial file {trial}" in out
    assert "2 update candidates (1 in scope, 1 held by policy)" in out
    record, report = written(tmp_path)
    assert record["policy"] == {"source": "trial", "path": str(trial)}
    assert [c for c in record["candidates"] if c["classification"] == "held_by_policy"] == [
        {
            "dependency": "nuget:Directory.Packages.props:Microsoft.Extensions.Http",
            "update_type": "major",
            "version": "11.0.1",
            "classification": "held_by_policy",
            "held_by": "Runtime majors wait",
        }
    ]
    assert f"| Update policy | trial file {text(str(trial))}, supplied for this scan |" in report
    assert (
        "| Microsoft.Extensions.Http | Directory.Packages.props | 10.0.12 | major | 11.0.1 | "
        "Runtime majors wait |"
    ) in report
    # With and without the hold.
    assert len(offline_scan) == 2


def test_scan_without_a_policy_says_so(offline_scan, tmp_path, capsys):
    assert main(["scan", "--repo", "alanta/demo"]) == 0
    out = capsys.readouterr().out
    assert "policy: none found, so every candidate is in scope" in out
    assert "2 update candidates (2 in scope, 0 held by policy)" in out
    record, report = written(tmp_path)
    assert record["policy"] == {"source": "none"}
    assert "| Update policy | none found, so every candidate is in scope |" in report
    assert offline_scan == [None]


def test_scan_with_an_invalid_policy_fails_before_renovate_runs(offline_scan, tmp_path, capsys):
    trial = tmp_path / "trial.renovate.json5"
    trial.write_text('{packageRules: [{matchPackageNames: ["x"], enabled: false}]}')
    assert main(["scan", "--repo", "alanta/demo", "--trial-policy", str(trial)]) == 1
    err = capsys.readouterr().err
    assert "has no description to name it by; no record written" in err
    assert offline_scan == []
    assert not (tmp_path / "runs").exists()


def test_scan_without_osv_scanner_reports_vulnerabilities_as_unknown(
    offline_scan, monkeypatch, tmp_path, capsys
):
    from sdlc import osv

    def broken(path, files):
        raise osv.OsvError("OSV-Scanner failed (127): could not reach api.osv.dev")

    monkeypatch.setattr(osv, "run", broken)
    assert main(["scan", "--repo", "alanta/demo"]) == 0
    assert "vulnerabilities: unknown, OSV-Scanner didn't run" in capsys.readouterr().out
    record, report = written(tmp_path)
    reason = "OSV-Scanner failed (127): could not reach api.osv.dev"
    assert {"kind": "unavailable_source", "subject": "osv-scanner", "reason": reason} in (
        record["gaps"]
    )
    assert f"## Vulnerabilities\n\n**Unknown.** OSV-Scanner didn't run: {reason}" in report
    assert "- **Reachable vulnerabilities:** unknown, OSV-Scanner didn't run" in report
    assert "vulnerabilities unknown" in report
    assert "0 advisories" not in report


def test_a_malformed_lock_file_is_unparseable_and_the_scan_carries_on(
    offline_scan, monkeypatch, tmp_path, capsys
):
    from sdlc import coverage

    checkout = tmp_path / "checkout"
    lock = checkout / "src" / "A" / "packages.lock.json"
    lock.parent.mkdir(parents=True)
    malformed = '{"version": 1, "dependencies": {'
    lock.write_text(malformed)
    # A git repository, so the real coverage check can list the files the checkout tracks.
    subprocess.run(["git", "init", "--quiet"], cwd=checkout, check=True)
    subprocess.run(["git", "add", "."], cwd=checkout, check=True)
    monkeypatch.setattr(coverage, "gaps", coverage_gaps)

    assert main(["scan", "--repo", "alanta/demo"]) == 0
    assert "2 update candidates (2 in scope, 0 held by policy)" in capsys.readouterr().out
    record, report = written(tmp_path)
    with pytest.raises(json.JSONDecodeError) as error:
        json.loads(malformed)
    reason = f"Not valid JSON: {error.value}."
    assert {
        "kind": "unparseable_source",
        "subject": "src/A/packages.lock.json",
        "reason": reason,
    } in record["gaps"]
    assert f"| unparseable source | src/A/packages.lock.json | {text(reason)} |" in report
    # The rest of the scan went on: Renovate's entry, its candidates and the other sections.
    assert [d["name"] for d in record["inventory"]] == ["Microsoft.Extensions.Http"]
    assert len(record["candidates"]) == 2
    assert all(heading in report for heading in ("## Vulnerabilities", "## Declared versions"))


def test_scan_without_govulncheck_reports_a_gap_and_carries_on(offline_scan, monkeypatch, tmp_path):
    from sdlc import govulncheck

    failed = govulncheck.Run("proxy/go.mod", "go1.25.14", None, "toolchain download failed")
    monkeypatch.setattr(govulncheck, "scan", lambda path: [failed])
    assert main(["scan", "--repo", "alanta/demo"]) == 0
    record, report = written(tmp_path)
    [gap] = [g for g in record["gaps"] if g["subject"] == "govulncheck: proxy/go.mod"]
    assert gap["reason"].endswith("toolchain download failed")
    assert "| unavailable source | govulncheck: proxy/go.mod | govulncheck didn't run" in report
    assert "Reachability, from govulncheck for Go: 0 reachable, 0 unknown, 0 not reachable." in (
        report
    )


def test_scan_without_a_token_lists_the_alerts_as_unavailable(offline_scan, tmp_path):
    assert main(["scan", "--repo", "alanta/demo"]) == 0
    record, report = written(tmp_path)
    assert "dependabot_alerts" not in record
    [gap] = [g for g in record["gaps"] if g["subject"] == "dependabot-alerts"]
    assert gap["reason"].startswith("No token in SDLC_GITHUB_TOKEN")
    assert (
        f"### Dependabot alerts\n\n**Unavailable:** {text(gap['reason'])} Nothing is known"
    ) in report


@pytest.mark.parametrize(
    ("head", "about"),
    [
        (
            "b" * 40,
            "Read at 2026-10-09T09:00:00+00:00. They describe the default branch as Dependabot "
            "last analysed it: main at bbbbbbb, **not** the scanned commit aaaaaaa: a "
            "difference between them and the scan may be the branch's, not a miss of the scan.",
        ),
        (
            "a" * 40,
            "Read at 2026-10-09T09:00:00+00:00. They describe the default branch as Dependabot "
            "last analysed it: main at aaaaaaa, the scanned commit.",
        ),
    ],
)
def test_scan_compares_the_alerts_and_says_which_commit_they_describe(
    offline_scan, monkeypatch, tmp_path, head, about
):
    from sdlc import dependabot, osv

    package = {"ecosystem": "nuget", "name": "Microsoft.Extensions.Http"}

    def alert(number, ghsa, fixed):
        return {
            "number": number,
            "dependency": {"package": package, "manifest_path": "Directory.Packages.props"},
            "security_advisory": {"ghsa_id": ghsa, "cve_id": None, "identifiers": []},
            "security_vulnerability": {
                "vulnerable_version_range": "< 10.0.13",
                "first_patched_version": {"identifier": fixed},
            },
        }

    def read(repository, token):
        assert token == "a-token"  # noqa: S105 - the fake set below
        return dependabot.Alerts(
            "main",
            head,
            "2026-10-09T09:00:00+00:00",
            [alert(7, "GHSA-1", "10.0.13"), alert(8, "GHSA-2", None)],
        )

    vulnerable = {
        "package": {
            "ecosystem": "NuGet",
            "name": "Microsoft.Extensions.Http",
            "version": "10.0.12",
        },
        "vulnerabilities": [
            {
                "id": "GHSA-1",
                "affected": [
                    {
                        "package": {"ecosystem": "NuGet", "name": "Microsoft.Extensions.Http"},
                        "ranges": [
                            {
                                "type": "ECOSYSTEM",
                                "events": [{"introduced": "0"}, {"fixed": "10.0.13"}],
                            }
                        ],
                    }
                ],
            }
        ],
    }
    output = {
        "results": [{"source": {"path": "/src/x/packages.lock.json"}, "packages": [vulnerable]}]
    }
    monkeypatch.setenv("SDLC_GITHUB_TOKEN", "a-token")
    monkeypatch.setattr(dependabot, "read", read)
    monkeypatch.setattr(osv, "lock_files", lambda path: ["x/packages.lock.json"])
    monkeypatch.setattr(osv, "run", lambda path, files: output)
    assert main(["scan", "--repo", "alanta/demo"]) == 0
    record, report = written(tmp_path)
    assert [v["dependabot_alerts"] for v in record["vulnerabilities"]] == [[7]]
    assert (
        "| GHSA-1 | Microsoft.Extensions.Http 10.0.12 | Directory.Packages.props | unknown | "
        "fixed in 10.0.13 | yes | osv | #7 |"
    ) in report
    assert about in report
    assert (
        "2 open alerts: 1 match the scan's advisories in the same file, 0 only in another "
        "file, 1 don't. 0 of the scan's 1 advisory have no open alert."
    ) in report
    assert (
        "| #8 | GHSA-2 | Microsoft.Extensions.Http | Directory.Packages.props | "
        "no fixed version | unmatched |"
    ) in report
    assert all(g["subject"] != "dependabot-alerts" for g in record["gaps"])


def test_a_lookup_failing_in_one_run_makes_it_unknown_and_the_scan_carries_on(
    offline_scan, monkeypatch, tmp_path, capsys
):
    from sdlc import renovate

    def fake_run(path, *, policy=None, token=None):
        dep = {
            "depName": "Microsoft.Extensions.Http",
            "packageName": "Microsoft.Extensions.Http",
            "datasource": "nuget",
            "currentValue": "10.0.12",
            "updates": [{"updateType": "patch", "newValue": "10.0.13"}],
        }
        if "Runtime majors wait" in (policy or ""):  # the run with the policy's holds
            dep |= {"updates": [], "warnings": [{"message": "Failed to look up: no-result"}]}
        files = {"nuget": [{"packageFile": "Directory.Packages.props", "deps": [dep]}]}
        return {"repositories": {"local": {"packageFiles": files}}}

    monkeypatch.setattr(renovate, "run", fake_run)
    trial = tmp_path / "trial.renovate.json5"
    trial.write_text(
        '{packageRules: [{description: "Runtime majors wait", '
        'matchPackageNames: ["Microsoft.Extensions.*"], matchUpdateTypes: ["major"], '
        "enabled: false}]}"
    )
    assert main(["scan", "--repo", "alanta/demo", "--trial-policy", str(trial)]) == 0
    captured = capsys.readouterr()
    assert "1 dependencies (1 unknown), 0 update candidates" in captured.out
    assert "can't be classified; no record written" not in captured.err
    record, report = written(tmp_path)
    assert record["inventory"][0]["lookup"]["state"] == "unknown"
    assert "| unknown | Microsoft.Extensions.Http | Directory.Packages.props | 10.0.12 |" in report
    assert "  - 1 lookup failed, listed under Not looked up\n" in report


def test_scan_reports_an_inconsistent_go_toolchain(offline_scan, monkeypatch, tmp_path, capsys):
    from sdlc import renovate

    def fake_run(path, *, policy=None, token=None):
        (path / "go.mod").write_text("module example.com/m\n\ngo 1.25.14\n")
        files = {
            "gomod": [
                {
                    "packageFile": "go.mod",
                    "deps": [
                        {
                            "depName": "go",
                            "datasource": "golang-version",
                            "depType": "golang",
                            "currentValue": "1.25.14",
                        }
                    ],
                }
            ],
            "dockerfile": [
                {
                    "packageFile": "Dockerfile",
                    "deps": [
                        {
                            "depName": "golang",
                            "datasource": "docker",
                            "currentValue": "1.27-alpine",
                        }
                    ],
                }
            ],
        }
        return {"repositories": {"local": {"packageFiles": files}}}

    monkeypatch.setattr(renovate, "run", fake_run)
    assert main(["scan", "--repo", "alanta/demo"]) == 0
    assert "inconsistent declarations: 1" in capsys.readouterr().out
    record, report = written(tmp_path)
    assert [i["dependency"] for i in record["inconsistencies"]] == ["Go toolchain"]
    assert "- **Inconsistent declarations:** 1 of 3 logical dependencies: Go toolchain\n" in report
    assert "| Dockerfile | golang 1.27-alpine | 1.27 |\n" in report
    assert "| go.mod:3 | go 1.25.14 | 1.25.14 |\n" in report
    assert (
        "| Go toolchain | inconsistent | golang 1.27-alpine (Dockerfile), go 1.25.14 (go.mod:3)"
        in (report)
    )


def lifecycle_scan(monkeypatch, answer):
    """A scan of a go.mod on Go 1.25.14, with endoflife.date answered by `answer`."""
    from sdlc import lifecycle, renovate

    dep = {
        "depName": "go",
        "datasource": "golang-version",
        "depType": "golang",
        "currentValue": "1.25.14",
    }
    report = {
        "repositories": {
            "local": {"packageFiles": {"gomod": [{"packageFile": "go.mod", "deps": [dep]}]}}
        }
    }
    monkeypatch.setattr(renovate, "run", lambda path, *, policy=None, token=None: report)
    monkeypatch.setattr(lifecycle._OPENER, "open", answer)
    return main(["scan", "--repo", "alanta/demo"])


def test_scan_reports_the_lines_past_their_end_of_life(offline_scan, monkeypatch, tmp_path):
    assert lifecycle_scan(monkeypatch, endoflife) == 0
    record, report = written(tmp_path)
    assert [t["url"] for t in record["tools"] if t["name"] == "endoflife.date"] == [
        "https://endoflife.date/api/v1/products/go"
    ]
    assert "From endoflife.date, read at " in report
    assert (
        "- **End of life:** 1 line in use:\n"
        "  - go 1.25: ended 2026-08-19; still supported: 1.26, 1.27 (go.mod)\n"
    ) in report
    assert "| end of life | go | 1.25 | 2026-08-19 | 1.26, 1.27 | go.mod |" in report


def test_scan_with_endoflife_date_unreachable_reports_unknown(offline_scan, monkeypatch, tmp_path):
    import urllib.error

    def unreachable(request, timeout):
        raise urllib.error.URLError("Name or service not known")

    assert lifecycle_scan(monkeypatch, unreachable) == 0
    record, report = written(tmp_path)
    reason = "endoflife.date couldn't be reached: Name or service not known."
    assert {"kind": "unavailable_source", "subject": "endoflife.date", "reason": reason} in (
        record["gaps"]
    )
    assert "Nothing was read from endoflife.date." in report
    assert f"| unknown | go | 1.25 | unknown: {reason} |  | go.mod |" in report
    assert "- **End of life:** none found, but 1 line is unknown\n" in report


def test_a_record_failing_its_schema_fails_the_scan_without_a_report(
    offline_scan, monkeypatch, tmp_path, capsys
):
    from sdlc import native

    # A cross-check from a tool the schema doesn't know.
    disagreement = {
        "source": "maven",
        "name": "x",
        "location": "pom.xml",
        "current": "1",
        "native_latest": "2",
        "scan_candidates": [],
    }
    monkeypatch.setattr(native, "cross_check", lambda *args: [disagreement])
    assert main(["scan", "--repo", "alanta/demo"]) == 1
    out, err = capsys.readouterr()
    assert "error: the record fails its schema, so no report was written:" in err
    assert "$.cross_checks[0].source: 'maven' is not one of ['dotnet', 'go']" in err
    assert "the invalid record is kept as runs/alanta/demo/" in err
    assert "report:" not in out
    assert not list(tmp_path.rglob("report.md"))
    assert not list(tmp_path.rglob("record.json"))
    [kept] = tmp_path.rglob("*.invalid.json")
    # Beside where the run directory would be, never in one.
    assert kept.parent.name == "a" * 40
    assert not [p for p in kept.parent.iterdir() if p.is_dir()]
    assert json.loads(kept.read_text())["cross_checks"] == [disagreement]


TRIAL_POLICY = Path(__file__).parents[1] / "policies" / "azure-egress-proxy.renovate.json5"
COMMIT_064AA09 = "064aa099ecf7ffea9664b89df29f7d89d6859358"


@pytest.fixture
def scan_064aa09(offline_scan, monkeypatch, tmp_path, capsys):
    """The whole scan on the evidence captured at 064aa09, with its tools and APIs faked.

    Returns a function that runs it with extra arguments, and gives the record, the report
    and what the scan printed. With the trial policy, both of Renovate's runs answer with its
    report under that policy: the report without it was captured on another day, when the
    registries offered other versions.
    """
    import gzip

    from sdlc import cli, dependabot, govulncheck, native, osv, renovate
    from sdlc.subject import Revision

    evidence = FIXTURES / "azure-egress-proxy"

    def read(*path):
        return (evidence.joinpath(*path)).read_text()

    report = json.loads(read("renovate", "064aa09", "report-with-scan-config.json"))
    with_trial = json.loads(read("renovate", "064aa09", "report-with-trial-policy.json"))
    scanned = json.loads(read("osv", "064aa09", "osv-scanner.json"))
    with gzip.open(evidence / "govulncheck" / "064aa09" / "govulncheck.json.gz") as f:
        run = govulncheck.Run(
            "proxy/go.mod", "go1.25.14", govulncheck.parse(f.read().decode(), "go1.25.14")
        )

    def renovate_run(path, *, policy=None, token=None):
        return report if policy is None else with_trial

    monkeypatch.setenv("SDLC_GITHUB_TOKEN", "a-token")
    monkeypatch.setattr(cli, "resolve", lambda repo, ref: Revision(repo, ref, COMMIT_064AA09))
    monkeypatch.setattr(renovate, "run", renovate_run)
    monkeypatch.setattr(
        native,
        "dotnet_updates",
        lambda path: native.parse_dotnet(
            json.loads(read("native", "064aa09", "dotnet-list-package.json")), Path("/src")
        ),
    )
    monkeypatch.setattr(
        native,
        "go_updates",
        lambda path: native.parse_go(read("native", "064aa09", "go-list-m-u.json"), "proxy/go.mod"),
    )
    monkeypatch.setattr(
        osv,
        "lock_files",
        lambda path: [r["source"]["path"].removeprefix("/src/") for r in scanned["results"]],
    )
    monkeypatch.setattr(osv, "run", lambda path, files: scanned)
    monkeypatch.setattr(govulncheck, "scan", lambda path: [run])
    alerts = json.loads(read("dependabot-alerts", "open.json"))
    monkeypatch.setattr(
        dependabot,
        "read",
        lambda repository, token: dependabot.Alerts(
            "main", "e93d7062b075352f151f8e6b5a15f60913e7bd98", "2026-10-09T09:00:00+00:00", alerts
        ),
    )

    def scan(*args):
        assert main(["scan", "--repo", "alanta/azure-egress-proxy", *args]) == 0
        out = capsys.readouterr().out
        [directory] = (tmp_path / "runs").glob("*/*/*/*")
        assert directory.relative_to(tmp_path / "runs").parts[:3] == (
            "alanta",
            "azure-egress-proxy",
            COMMIT_064AA09,
        )
        assert f"record: runs/alanta/azure-egress-proxy/{COMMIT_064AA09}/" in out
        record = json.loads((directory / "record.json").read_text())
        assert validate_record(record) == []
        return record, (directory / "report.md").read_text(), out

    return scan


def test_an_offline_scan_of_064aa09_writes_a_record_and_a_report_from_it(scan_064aa09):
    record, rendered, _ = scan_064aa09()

    # Everything the record lists shows in the report.
    for dep in record["inventory"]:
        assert f"| {text(dep['name'])} |" in rendered, dep["id"]
    for v in record["vulnerabilities"]:
        assert f"| {text(v['advisory'])}" in rendered
    for gap in record["gaps"]:
        assert f"| {text(gap['subject'])} | {text(gap['reason'])} |" in rendered

    # What a maintainer of 064aa09 needs to see first.
    summary = rendered.split("\n## Summary\n", 1)[1].split("\n## ", 1)[0]
    assert "- **End of life:**" in summary and "  - go 1.25: ended " in summary
    assert "- **Reachable vulnerabilities:**" in summary
    assert (
        "| Microsoft.Extensions.Http | src/AppHost/packages.lock.json | 10.0.11 | patch | 10.0.12 |"
    ) in rendered
    # The alerts describe main at e93d706, not the scanned commit.
    assert "main at e93d706, **not** the scanned commit 064aa09" in rendered
    assert "| govulncheck | v1.8.0 |" in rendered
    assert "| osv-scanner | 2.7.1 |" in rendered


def test_a_scan_records_the_selection_it_made_on_its_own_date(scan_064aa09):
    from sdlc import policy
    from sdlc.selection import select

    record, rendered, out = scan_064aa09("--trial-policy", str(TRIAL_POLICY))
    selection = record["selection"]
    trial = policy.load(Path("."), TRIAL_POLICY, validate=lambda text: [])
    without = {k: v for k, v in record.items() if k != "selection"}
    scanned = datetime.fromisoformat(record["scanned_at"]).astimezone(UTC).date()
    assert selection["date"] == scanned.isoformat()
    assert selection == select(without, trial, scanned)
    assert selection["units"] and any(u["breaking"] for u in selection["units"])
    assert "would prepare: " in out
    assert "## Would prepare" in rendered


def test_a_selection_failing_the_schema_fails_the_scan_without_a_report(
    scan_064aa09, monkeypatch, tmp_path, capsys
):
    from sdlc import cli

    real = cli.selection.select

    def malformed(*args, **kw):
        selection = real(*args, **kw)
        selection["units"][0]["reasons"] = ["urgent"]
        return selection

    monkeypatch.setattr(cli.selection, "select", malformed)
    assert main(["scan", "--repo", "alanta/azure-egress-proxy"]) == 1
    err = capsys.readouterr().err
    assert "error: the record fails its schema, so no report was written:" in err
    assert "$.selection.units[0].reasons[0]: 'urgent' is not one of" in err
    assert not list(tmp_path.rglob("report.md"))
    [kept] = tmp_path.rglob("*.invalid.json")
    assert json.loads(kept.read_text())["selection"]["units"][0]["reasons"] == ["urgent"]


def test_an_inconsistent_record_is_kept_with_its_problems_and_never_selected_from(
    scan_064aa09, monkeypatch, tmp_path, capsys
):
    from sdlc import cli

    def never(*args):
        raise AssertionError("the selection was made from an inconsistent record")

    real = cli.read_alerts

    def inconsistent(*args):
        alerts, vulnerabilities = real(*args)
        vulnerabilities[0]["dependency"] = "nuget:nowhere:Nothing"
        return alerts, vulnerabilities

    monkeypatch.setattr(cli, "read_alerts", inconsistent)
    monkeypatch.setattr(cli.selection, "select", never)
    assert main(["scan", "--repo", "alanta/azure-egress-proxy"]) == 1
    err = capsys.readouterr().err
    assert "unknown dependency id 'nuget:nowhere:Nothing'" in err
    assert "the invalid record is kept as runs/alanta/azure-egress-proxy/" in err
    [kept] = tmp_path.rglob("*.invalid.json")
    assert "selection" not in json.loads(kept.read_text())
    assert not list(tmp_path.rglob("report.md"))


def test_a_selection_that_crashes_keeps_the_record_without_one(
    scan_064aa09, monkeypatch, tmp_path, capsys
):
    from sdlc import cli

    def crash(*args, **kw):
        raise KeyError("fix_reached_by")

    monkeypatch.setattr(cli.selection, "select", crash)
    assert main(["scan", "--repo", "alanta/azure-egress-proxy"]) == 1
    err = capsys.readouterr().err
    assert "$.selection: it couldn't be made: KeyError('fix_reached_by')" in err
    [kept] = tmp_path.rglob("*.invalid.json")
    assert "selection" not in json.loads(kept.read_text())
    assert not list(tmp_path.rglob("report.md"))


def test_a_scan_records_the_trial_policys_groups_on_its_candidates(scan_064aa09):
    record, _, _ = scan_064aa09("--trial-policy", str(TRIAL_POLICY))
    groups = {
        (c["dependency"], c["version"]): c.get("group")
        for c in record["candidates"]
        if c.get("basis") != "advisory_fix"
    }
    # The Microsoft and Aspire packages have a group of their own, after the NuGet one.
    assert groups[("nuget:src/AppHost/AppHost.csproj:Aspire.AppHost.Sdk", "13.6.1")] == "microsoft"
    assert groups[("nuget:Directory.Packages.props:Azure.Core", "1.63.0")] == "nuget-minor-patch"
    assert groups[("gomod:proxy/go.mod:go", "1.27.2")] == "gomod-minor-patch"
    assert groups[("dockerfile:mock-idp/Dockerfile:python", "3.14-alpine")] == (
        "docker-minor-patch"
    )
    # Majors are in no group, held or not, and the record leaves the group out.
    majors = [c for c in record["candidates"] if c["update_type"] == "major"]
    assert majors and all("group" not in c for c in majors)
    held = [c for c in majors if c["classification"] == "held_by_policy"]
    assert {c["held_by"] for c in held} == {".NET SDK and images stay on the .NET runtime's major"}
    # Lock drift and the advisories' fixes are grouped by the same rules.
    fixes = [c for c in record["candidates"] if c.get("basis") == "advisory_fix"]
    assert fixes and {c.get("group") for c in fixes} == {"gomod-minor-patch"}
    assert {c.get("group") for c in record["candidates"]} == {
        None,
        "actions-minor-patch",
        "docker-minor-patch",
        "gomod-minor-patch",
        "microsoft",
        "nuget-minor-patch",
    }


def test_the_selection_of_064aa09_moves_go_off_its_ended_line(scan_064aa09):
    """Go 1.25 is past its end of life at 064aa09, with standard library vulnerabilities on
    the go directive: one breaking unit for the proxy module carries both, with the module's
    other security fixes, and the batch, inside its window, follows the trial policy's groups."""
    from datetime import date

    from sdlc import policy
    from sdlc.selection import select

    record, _, _ = scan_064aa09("--trial-policy", str(TRIAL_POLICY))
    trial = policy.load(Path("."), TRIAL_POLICY, validate=lambda text: [])

    outside = select(record, trial, date(2026, 10, 12))
    found = {u["name"]: u for u in outside["units"]}
    assert set(found) == {"go-proxy"}
    go = found["go-proxy"]
    assert go["reasons"] == ["security", "lifecycle"] and go["breaking"] is True
    assert go["scopes"] == [{"ecosystem": "go", "directory": "proxy"}]
    targets = {t["dependency"]: t["version"] for t in go["targets"]}
    assert {
        "dockerfile:proxy/Dockerfile:docker.io/library/golang": "1.27-alpine",
        "github-actions:.github/workflows/ci.yml:go": "1.27",
        "github-actions:.github/workflows/release.yml:go": "1.27",
        "gomod:proxy/go.mod:go": "1.27.2",
    }.items() <= targets.items()
    assert {"gomod:proxy/go.mod:golang.org/x/crypto", "gomod:proxy/go.mod:golang.org/x/net"} < set(
        targets
    )
    standard_library = {
        v["advisory"]
        for v in record["vulnerabilities"]
        if v["dependency"] == "gomod:proxy/go.mod:go"
    }
    assert standard_library < {a["advisory"] for a in go["evidence"]["advisories"]}
    assert all(not u["name"].startswith("security-golang-version") for u in outside["units"])

    inside = select(record, trial, date(2026, 11, 3))
    batched = {u["name"] for u in inside["units"] if u["reasons"] == ["batch"]}
    assert {
        "actions-minor-patch",
        "docker-minor-patch",
        "gomod-minor-patch",
        "microsoft",
        "nuget-minor-patch",
    } <= batched
    assert "docker-ghcr.io-devcontainers-features-docker-in-docker" in batched


def test_out_chooses_where_the_run_directories_go(offline_scan, tmp_path, capsys):
    assert main(["scan", "--repo", "alanta/demo", "--out", str(tmp_path / "elsewhere")]) == 0
    [directory] = (tmp_path / "elsewhere").glob("alanta/demo/*/*")
    assert sorted(p.name for p in directory.iterdir()) == ["record.json", "report.md"]
    assert f"report: {directory / 'report.md'}" in capsys.readouterr().out
    assert not (tmp_path / "runs").exists()


def test_a_report_that_fails_to_render_keeps_the_valid_record_and_fails(
    offline_scan, monkeypatch, tmp_path, capsys
):
    from sdlc import report

    def broken(record):
        raise KeyError("a renderer bug")

    monkeypatch.setattr(report, "render", broken)
    assert main(["scan", "--repo", "alanta/demo"]) == 1
    out, err = capsys.readouterr()
    assert "error: rendering the report failed: KeyError('a renderer bug'); no report" in err
    assert "Traceback" in err
    assert "the valid record is kept as runs/alanta/demo/" in err
    assert "report:" not in out
    assert not list(tmp_path.rglob("report.md")) and not list(tmp_path.rglob("record.json"))
    [kept] = tmp_path.rglob("*.unrendered.json")
    assert validate_record(json.loads(kept.read_text())) == []


def test_validation_problems_are_printed_even_when_the_record_cant_be_kept(
    offline_scan, monkeypatch, tmp_path, capsys
):
    from sdlc import native

    disagreement = {
        "source": "maven",
        "name": "x",
        "location": "pom.xml",
        "current": "1",
        "native_latest": "2",
        "scan_candidates": [],
    }
    monkeypatch.setattr(native, "cross_check", lambda *args: [disagreement])
    (tmp_path / "runs").write_text("a file where the runs should go")
    assert main(["scan", "--repo", "alanta/demo"]) == 1
    err = capsys.readouterr().err
    assert "$.cross_checks[0].source: 'maven' is not one of ['dotnet', 'go']" in err
    assert "the invalid record couldn't be kept either: " in err


TOKENS = ("SDLC_GITHUB_TOKEN", "SDLC_MACHINE_TOKEN", "SDLC_CLAUDE_TOKEN")
# The fixture's only unit is breaking, and needs the agent (`prepare_tokens`).
DEFER_AGENT = ("--max-agent-units", "0")
UNREACHED = {"state": "not_done", "reason": "GitHub isn't reached in this test."}
NOT_KEPT = {"status_issue": UNREACHED, "needs": UNREACHED | {"needs": []}}


@pytest.fixture
def prepare_tokens(offline_scan, monkeypatch):
    from sdlc import (
        closed,
        deliver,
        dependabot,
        fork_guard,
        integration_branch,
        marker,
        prepare,
        status_issue,
    )
    from sdlc.apply import NO_APPLIER_YET, Stopped

    def unavailable(repository, token):
        raise dependabot.Unavailable("not read in this test")

    monkeypatch.setattr(dependabot, "read", unavailable)
    # No PR of a unit was closed: GitHub isn't reached in these tests, and a listing that
    # fails would leave every unit alone (tests/test_closed.py).
    monkeypatch.setattr(closed, "respected", lambda *args: None)
    # The fake checkout isn't a git repository: the subject declares no verification checks.
    monkeypatch.setattr(verify_policy, "load_at", lambda *args: verify_policy.NO_POLICY)
    # Nor does it have a commit to build a change on: the applier has no plan for the unit.
    monkeypatch.setattr(prepare, "_start", lambda *args: None)
    no_plan = Stopped(NO_APPLIER_YET, {"detail": "no plan in this test"})
    monkeypatch.setattr(prepare, "apply_unit", lambda *args, **options: no_plan)
    # The fork has no integration branch and no markers, and its guard is met: GitHub isn't
    # reached in these tests.
    monkeypatch.setattr(integration_branch, "read", lambda *args: None)
    monkeypatch.setattr(marker, "read", lambda *args: None)
    monkeypatch.setattr(deliver, "verify", lambda fork, token, send: fork)
    identity = ("alanta-factory", "4242+alanta-factory@users.noreply.github.com")
    monkeypatch.setattr(deliver, "identity", lambda fork, token, send: identity)
    monkeypatch.setattr(fork_guard, "check", lambda fork, token, send, workflows=None: [])
    monkeypatch.setattr(fork_guard, "pushed", lambda checkout, commit, workflows: [])
    # The status issue isn't kept: GitHub isn't reached in these tests.
    monkeypatch.setattr(status_issue, "keep", lambda *args, **kwargs: NOT_KEPT)
    for name in TOKENS:
        monkeypatch.setenv(name, "secret-" + name)


def test_prepare_with_a_trial_verification_policy_gives_it_to_the_run(
    prepare_tokens, monkeypatch, tmp_path
):
    from sdlc import cli

    seen = []
    real = cli.preparing.prepare_units

    def prepare_units(path, run, entries):
        seen.append(run)
        return real(path, run, entries=entries)

    monkeypatch.setattr(cli.preparing, "prepare_units", prepare_units)
    trial = Path(__file__).parents[1] / "policies" / "azure-egress-proxy.verify.json5"
    argv = ["prepare", "--repo", "alanta/demo", "--trial-verify", str(trial), *DEFER_AGENT]
    assert main(argv) == 0
    [run] = seen
    assert run.verification_policy.source == {"source": "trial", "path": str(trial)}
    assert [c.name for c in run.verification_policy.checks] == ["Go toolchain consistency"]
    # The record names the trial file, not the directory it was in.
    [prepared] = Path.cwd().rglob("prepare.json")
    assert json.loads(prepared.read_text())["verification_policy"] == {
        "source": "trial",
        "path": "azure-egress-proxy.verify.json5",
    }


def test_prepare_with_a_bad_trial_verification_policy_scans_nothing(
    prepare_tokens, tmp_path, capsys
):
    trial = tmp_path / "verify.json5"
    trial.write_text('{checks: [], schedule: "daily"}')
    assert main(["prepare", "--repo", "alanta/demo", "--trial-verify", str(trial)]) == 1
    err = capsys.readouterr().err
    assert "unknown keys: ['schedule']" in err
    assert "nothing was scanned or written" in err
    assert not (tmp_path / "runs").exists()


def test_prepare_with_a_bad_subject_verification_policy_applies_nothing(
    prepare_tokens, monkeypatch, tmp_path, capsys
):
    from sdlc import cli

    def bad(checkout, commit):
        raise verify_policy.VerifyPolicyError(
            f"verification policy {verify_policy.POLICY_PATH} at {commit}, check 1 has "
            "unknown keys: ['shell']"
        )

    applied = []
    monkeypatch.setattr(verify_policy, "load_at", bad)
    monkeypatch.setattr(cli.preparing, "prepare_units", lambda *args, **kw: applied.append(1))
    assert main(["prepare", "--repo", "alanta/demo"]) == 1
    assert applied == []
    assert "unknown keys: ['shell']" in capsys.readouterr().err
    assert not list(tmp_path.rglob("prepare.json"))


def test_prepare_writes_its_record_next_to_the_scan(prepare_tokens, monkeypatch, tmp_path):
    from sdlc.prepare import AGENT_NOT_GIVEN
    from sdlc.prepare_record import validate_prepare_record

    assert main(["prepare", "--repo", "alanta/demo", "--agent-unit", "another-unit"]) == 0
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    prepared = json.loads((directory / "prepare.json").read_text())
    assert prepared["schema_version"] == "3"
    assert validate_prepare_record(prepared) == []
    assert prepared["verification_policy"] == {"source": "none"}
    # Nothing joined: the integration is the scanned commit, and the fork has nothing to replace.
    integration = prepared["integration"]
    assert integration["tip"] == integration["scanned"] == "a" * 40
    assert integration["found"] == {"state": "absent"}
    assert integration["guard"] == {"state": "passed", "problems": []}
    assert integration["push"] == {"state": "not_needed"}
    assert integration["releasable"]["value"] is False
    assert prepared["spending"]["spent_usd"] == 0
    assert prepared["scan"] == {"path": "record.json", "commit": "a" * 40}
    # The fixture's only unit is breaking, and this run gives the agent another one.
    [unit] = prepared["units"]
    assert unit["breaking"] and unit["outcome"] == "deferred"
    assert unit["stopped"]["detail"] == AGENT_NOT_GIVEN
    assert prepared["fork"] == {
        "account": "alanta-factory",
        "repository": "alanta-factory/demo",
        "commit_identity": {
            "name": "alanta-factory",
            "email": "4242+alanta-factory@users.noreply.github.com",
        },
    }
    assert (directory / "record.json").exists()
    report = (directory / "prepare.md").read_text()
    assert "alanta/demo" in report and "deferred" in report


def test_prepare_without_follow_makes_one_pass(prepare_tokens, monkeypatch, tmp_path):
    from sdlc import cli

    passes = []
    real = cli.preparing.prepare_units

    def prepare_units(path, run, entries):
        passes.append(run)
        return real(path, run, entries=entries)

    monkeypatch.setattr(cli.preparing, "prepare_units", prepare_units)
    monkeypatch.setattr(cli, "follow", lambda *args, **kwargs: pytest.fail("it followed"))
    assert main(["prepare", "--repo", "alanta/demo", *DEFER_AGENT]) == 0
    assert len(passes) == 1
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    assert "follow" not in json.loads((directory / "prepare.json").read_text())


def test_prepare_with_follow_records_how_it_went(prepare_tokens, monkeypatch, tmp_path):
    from sdlc import cli

    given = []
    real = cli.follow

    def follow(*args, **kwargs):
        given.append(kwargs["timeout"])
        return real(*args, **kwargs)

    monkeypatch.setattr(cli, "follow", follow)
    argv = ["prepare", "--repo", "alanta/demo", "--follow", "--follow-timeout", "30"]
    assert main([*argv, *DEFER_AGENT]) == 0
    assert given == [30 * 60]
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    prepared = json.loads((directory / "prepare.json").read_text())
    # GitHub isn't reached in these tests, so the release PR fails: it stops after one pass.
    assert prepared["release_pr"]["action"] == "failed"
    followed = prepared["follow"]
    assert (followed["pass"], followed["stop"], followed["stage"]) == (1, "failed", "release_ci")
    # Each pass keeps its own record, and the last is also prepare.json, with the status
    # issue, which is kept once, after the last pass.
    assert json.loads((directory / "prepare.pass-1.json").read_text()) | NOT_KEPT == prepared


def test_a_followed_prepare_stopped_by_an_unexpected_error_fails(
    prepare_tokens, monkeypatch, tmp_path, capsys
):
    from sdlc import closed

    def broken(*args):
        raise RuntimeError("nothing expected this")

    monkeypatch.setattr(closed, "respected", broken)
    assert main(["prepare", "--repo", "alanta/demo", "--follow", *DEFER_AGENT]) == 1
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    prepared = json.loads((directory / "prepare.json").read_text())
    assert prepared["follow"]["stop"] == "unexpected"
    assert "an unexpected error stopped" in capsys.readouterr().err


def test_a_followed_pass_whose_record_fails_stops_the_run(
    prepare_tokens, monkeypatch, tmp_path, capsys
):
    from sdlc.prepare import records

    monkeypatch.setattr(records, "validate_prepare_record", lambda *args: ["$.units: wrong"])
    assert main(["prepare", "--repo", "alanta/demo", "--follow", *DEFER_AGENT]) == 1
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    assert (directory / "prepare.pass-1.invalid.json").exists()
    assert not (directory / "prepare.json").exists()
    err = capsys.readouterr().err
    assert "pass 1's prepare record couldn't be written; no prepare record written" in err


@pytest.mark.parametrize("value", ["0", "-5", "1.5", "soon"])
def test_prepare_refuses_a_follow_timeout_that_isnt_minutes(prepare_tokens, value):
    with pytest.raises(SystemExit):
        main(["prepare", "--repo", "alanta/demo", "--follow", "--follow-timeout", value])


def test_prepare_selects_for_the_date_it_is_given(prepare_tokens, tmp_path):
    argv = ["prepare", "--repo", "alanta/demo", "--date", "2027-01-04", *DEFER_AGENT]
    assert main(argv) == 0
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    scanned = json.loads((directory / "record.json").read_text())
    prepared = json.loads((directory / "prepare.json").read_text())
    # Selection was made for the date given, and the prepare record says it came from --date.
    assert scanned["selection"]["date"] == "2027-01-04"
    assert scanned["selection"]["date_source"] == "option"
    assert "on 2027-01-04 (UTC, given with --date)" in (directory / "report.md").read_text()
    assert scanned["selection"]["batch_window"]["open"] is True
    assert prepared["date"] == {"value": "2027-01-04", "source": "option"}
    assert "for 2027-01-04 (option)" in (directory / "prepare.md").read_text()


def test_prepare_selects_for_the_scans_date_by_default(prepare_tokens, tmp_path):
    assert main(["prepare", "--repo", "alanta/demo", *DEFER_AGENT]) == 0
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    prepared = json.loads((directory / "prepare.json").read_text())
    assert prepared["date"] == {"value": SCAN_DAY.date().isoformat(), "source": "scan"}


@pytest.mark.parametrize("value", ["2027-1-4", "2027-02-30", "04-01-2027", "tomorrow"])
def test_prepare_refuses_a_date_that_isnt_one(prepare_tokens, tmp_path, value):
    with pytest.raises(SystemExit):
        main(["prepare", "--repo", "alanta/demo", "--date", value])
    assert not (tmp_path / "runs").exists()


def test_prepare_gives_the_agent_no_unit_beyond_its_maximum(prepare_tokens, tmp_path):
    assert main(["prepare", "--repo", "alanta/demo", "--max-agent-units", "0"]) == 0
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    [unit] = json.loads((directory / "prepare.json").read_text())["units"]
    assert unit["outcome"] == "deferred"
    assert "as many units as it may (0)" in unit["stopped"]["detail"]


def test_prepare_refuses_a_maximum_that_isnt_a_count(prepare_tokens, capsys):
    with pytest.raises(SystemExit):
        main(["prepare", "--repo", "alanta/demo", "--max-agent-units", "-1"])


def test_prepare_takes_the_fork_account_from_the_environment(prepare_tokens, monkeypatch, tmp_path):
    monkeypatch.setenv("SDLC_FORK_ACCOUNT", "someone-else")
    assert main(["prepare", "--repo", "alanta/demo", *DEFER_AGENT]) == 0
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    fork = json.loads((directory / "prepare.json").read_text())["fork"]
    assert fork["repository"] == "someone-else/demo"


@pytest.mark.parametrize("missing", TOKENS)
def test_prepare_without_a_token_fails_before_writing_anything(
    prepare_tokens, monkeypatch, tmp_path, capsys, missing
):
    monkeypatch.delenv(missing)
    assert main(["prepare", "--repo", "alanta/demo"]) == 1
    err = capsys.readouterr().err
    assert missing in err
    assert "secret-" not in err
    assert not (tmp_path / "runs").exists()


def test_prepare_with_a_blank_token_counts_it_as_missing(prepare_tokens, monkeypatch, capsys):
    monkeypatch.setenv("SDLC_CLAUDE_TOKEN", "  ")
    assert main(["prepare", "--repo", "alanta/demo"]) == 1
    assert "SDLC_CLAUDE_TOKEN" in capsys.readouterr().err


def test_prepare_rejects_a_bad_fork_account_before_scanning(prepare_tokens, tmp_path, capsys):
    assert main(["prepare", "--repo", "alanta/demo", "--fork-account", "a/b"]) == 1
    assert "not a GitHub account name" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()


def test_a_failed_scan_inside_prepare_writes_no_prepare_record(
    prepare_tokens, monkeypatch, tmp_path
):
    from sdlc import cli
    from sdlc.subject import SubjectError

    def unknown(repository, ref):
        raise SubjectError("no such ref")

    monkeypatch.setattr(cli, "resolve", unknown)
    assert main(["prepare", "--repo", "alanta/demo"]) == 1
    assert not list(tmp_path.rglob("prepare.json"))


def test_prepare_never_writes_or_prints_a_token(prepare_tokens, tmp_path, capsys):
    assert main(["prepare", "--repo", "alanta/demo", *DEFER_AGENT]) == 0
    captured = capsys.readouterr()
    for name in TOKENS:
        assert "secret-" + name not in captured.out + captured.err
        for path in tmp_path.rglob("*"):
            if path.is_file():
                assert ("secret-" + name).encode() not in path.read_bytes()


def test_scan_runs_without_the_machine_and_claude_tokens(offline_scan, monkeypatch):
    monkeypatch.delenv("SDLC_MACHINE_TOKEN", raising=False)
    monkeypatch.delenv("SDLC_CLAUDE_TOKEN", raising=False)
    assert main(["scan", "--repo", "alanta/demo"]) == 0


def _wrapper():
    import importlib.util

    path = Path(__file__).parents[1] / "scripts" / "with-github-token.py"
    spec = importlib.util.spec_from_file_location("with_github_token", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "argv",
    [["--with"], ["--with", ""], ["--with=machine", "true"], ["--with", "bogus", "true"]],
)
def test_wrapper_rejects_a_bad_with(monkeypatch, argv):
    wrapper = _wrapper()
    monkeypatch.setattr("sys.argv", ["with-github-token.py", *argv])
    ran = []
    monkeypatch.setattr("os.execvpe", lambda *a: ran.append(a))
    with pytest.raises(SystemExit):
        wrapper.main()
    assert not ran


def test_wrapper_sets_the_requested_tokens_for_the_child_only(monkeypatch):
    wrapper = _wrapper()
    monkeypatch.setattr("sys.argv", ["w", "--with", "machine,claude", "true"])
    monkeypatch.setenv("SDLC_GITHUB_TOKEN", "r")
    monkeypatch.delenv("SDLC_MACHINE_TOKEN", raising=False)
    monkeypatch.delenv("SDLC_CLAUDE_TOKEN", raising=False)
    monkeypatch.setattr(wrapper, "token_from_keyring", lambda label: "from " + label)
    ran = []
    monkeypatch.setattr("os.execvpe", lambda *a: ran.append(a))
    wrapper.main()
    [(file, args, env)] = ran
    assert (file, args) == ("true", ["true"])
    assert env["SDLC_MACHINE_TOKEN"].endswith("machine account token")
    assert env["SDLC_CLAUDE_TOKEN"].endswith("claude token")
    assert "SDLC_MACHINE_TOKEN" not in __import__("os").environ


def test_an_error_the_run_didnt_expect_writes_no_record(prepare_tokens, monkeypatch, capsys):
    from sdlc import cli

    def broken(path, run, entries):
        entries.append({"name": "first"})
        raise RuntimeError(f"broken with secret-{cli.MACHINE_TOKEN_ENV}")

    monkeypatch.setattr(cli.preparing, "prepare_units", broken)
    assert main(["prepare", "--repo", "alanta/demo"]) == 1
    err = capsys.readouterr().err
    assert "no prepare record written" in err
    assert "secret-" not in err
    assert not list(Path.cwd().rglob("prepare.json"))


@pytest.mark.parametrize("follow", [(), ("--follow",)])
def test_prepare_keeps_its_standard_output_and_reports_progress_on_standard_error(
    prepare_tokens, tmp_path, capsys, follow
):
    assert main(["prepare", "--repo", "alanta/demo", *follow, *DEFER_AGENT]) == 0
    out, err = capsys.readouterr()
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    prepared = json.loads((directory / "prepare.json").read_text())
    [unit] = prepared["units"]
    relative = directory.relative_to(tmp_path)
    # The scan's lines, then each unit's outcome, the status issue's result and the run's
    # record, once, however many passes it made.
    assert out.split("\n", out.count("\n") - 5)[-1] == (
        f"{unit['name']}: {unit['outcome']}\n"
        "status issue: not done: GitHub isn't reached in this test.\n"
        "need issues: not done: GitHub isn't reached in this test.\n"
        f"prepare record: {relative / 'prepare.json'}\n"
        f"prepare report: {relative / 'prepare.md'}\n"
    )
    progress = (directory / "progress.log").read_text().splitlines()
    assert progress and all(re.fullmatch(r"\d\d:\d\d:\d\dZ .+", line) for line in progress)
    assert [line for line in err.splitlines() if line in progress] == progress
    assert any(line.endswith(f"Z {unit['name']}: {unit['outcome']}") for line in progress)
    assert "secret-" not in err + out + "\n".join(progress)


def test_prepare_keeps_the_status_issue_from_its_valid_record(
    prepare_tokens, monkeypatch, tmp_path, capsys
):
    from sdlc import cli, status_issue
    from sdlc.prepare.records import Records
    from sdlc.prepare_record import validate_prepare_record

    given = []
    attempts = {"nuget-root": {"name": "nuget-root", "outcome": "apply_failed"}}
    monkeypatch.setattr(cli, "Records", lambda *args: Records(*args, attempts=attempts))

    def keep(record, background, token, tokens, send):
        # The record given passed validation, and says the issue isn't kept yet.
        assert validate_prepare_record(record) == []
        given.append((record["status_issue"]["state"], background, token, tokens))
        failed = {"state": "failed", "reason": "GitHub answered 403."}
        return {"status_issue": failed, "needs": {"state": "done", "needs": []}}

    monkeypatch.setattr(status_issue, "keep", keep)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_REPOSITORY", "alanta/factory")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    assert main(["prepare", "--repo", "alanta/demo", *DEFER_AGENT]) == 0
    [(state, background, token, tokens)] = given
    assert state == "not_done"
    assert token == "secret-SDLC_MACHINE_TOKEN"  # noqa: S105 - a fake
    assert set(tokens) == {"secret-" + name for name in TOKENS}
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    prepared = json.loads((directory / "prepare.json").read_text())
    # What the need issues say beyond the record: the scan's record, the run's attempts
    # and the run's page.
    assert background.scan == json.loads((directory / "record.json").read_text())
    assert background.attempts == attempts != {}
    assert background.run_url == "https://github.com/alanta/factory/actions/runs/42"
    # A failure is recorded, and changes no outcome and not the exit code.
    assert prepared["status_issue"] == {"state": "failed", "reason": "GitHub answered 403."}
    assert [u["outcome"] for u in prepared["units"]] == ["deferred"]
    assert "status issue: failed: GitHub answered 403." in capsys.readouterr().out


def test_prepare_with_no_status_issue_skips_it(prepare_tokens, monkeypatch, tmp_path, capsys):
    from sdlc import status_issue

    monkeypatch.setattr(status_issue, "keep", lambda *args, **kwargs: pytest.fail("kept"))
    assert main(["prepare", "--repo", "alanta/demo", "--no-status-issue", *DEFER_AGENT]) == 0
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    prepared = json.loads((directory / "prepare.json").read_text())
    assert prepared["status_issue"] == {"state": "skipped"}
    assert prepared["needs"] == {"state": "skipped", "needs": []}
    out = capsys.readouterr().out
    assert "status issue: skipped (--no-status-issue)" in out
    assert "need issues: skipped (--no-status-issue)" in out


def test_prepare_keeps_no_status_issue_for_an_invalid_record(prepare_tokens, monkeypatch, tmp_path):
    from sdlc import status_issue
    from sdlc.prepare import records

    monkeypatch.setattr(status_issue, "keep", lambda *args, **kwargs: pytest.fail("kept"))
    monkeypatch.setattr(records, "validate_prepare_record", lambda *args: ["$.units: wrong"])
    assert main(["prepare", "--repo", "alanta/demo", *DEFER_AGENT]) == 1
    [directory] = (tmp_path / "runs").glob("*/*/*/*")
    assert (directory / "prepare.invalid.json").exists()
