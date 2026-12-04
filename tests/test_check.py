import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from sdlc import renovate
from sdlc.check import (
    LOCK_DRIFT,
    OTHER_CHANGED,
    TARGET_NOT_REACHED,
    UNKNOWN,
    Entry,
    Inventory,
    Unavailable,
    check,
    compare,
    drift,
    inventory_at,
    lock_entries,
)
from sdlc.prepare_record import schema
from sdlc.subject import SubjectError

FIXTURE = Path(__file__).parents[1] / "fixtures" / "azure-egress-proxy" / "checkout" / "064aa09"
POLICY = Path(__file__).parents[1] / "policies" / "azure-egress-proxy.renovate.json5"
REAL_RUN = renovate.run

PROPS = "Directory.Packages.props"
LOCK = "src/App/packages.lock.json"
HTTP = f"nuget:{PROPS}:Microsoft.Extensions.Http"
CORE = f"nuget:{PROPS}:Azure.Core"
ACTION = "github-actions:.github/workflows/ci.yml:dorny/paths-filter"


def declared(file, name, value, *, manager="nuget", datasource="nuget", **facts):
    facts = {"depName": name, "packageName": name, "datasource": datasource} | facts
    if value is not None:
        facts["currentValue"] = value
    return f"{manager}:{file}:{name}", Entry(datasource, name, file, False, facts)


def locked(file, name, *pins):
    return f"locked:{file}:{name}", Entry("nuget", name, file, True, {"packages": sorted(pins)})


def inventory(*entries, problems=()):
    found = dict(entries)
    return Inventory(found, drift(found), frozenset(problems))


def target(dep_id, current, version):
    return {"dependency": dep_id, "current": current, "version": version}


def base_entries():
    return [
        declared(PROPS, "Microsoft.Extensions.Http", "10.0.12"),
        declared(PROPS, "Azure.Core", "1.62.0"),
        locked(LOCK, "Microsoft.Extensions.Http", ("net10.0", "Direct", "10.0.12")),
        # Drift the base already has: never blamed on the change.
        locked(LOCK, "Azure.Core", ("net10.0", "CentralTransitive", "1.53.0")),
        locked(LOCK, "System.Memory.Data", ("net10.0", "Transitive", "10.0.3")),
        declared(
            ".github/workflows/ci.yml",
            "dorny/paths-filter",
            "v4.0.3",
            manager="github-actions",
            datasource="github-tags",
            currentDigest="ceb8a2b8f2d89434be7ff52d3de7ec3738c5cc9d",
        ),
    ]


def changed(entries, dep_id, entry):
    return [(i, entry if i == dep_id else e) for i, e in entries]


def kinds(failures):
    return [(f["kind"], f.get("dependency")) for f in failures]


def raised_http(entries=None):
    """The base with Microsoft.Extensions.Http at 10.0.13 in its declaration and lock file."""
    entries = changed(
        entries or base_entries(), HTTP, declared(PROPS, "Microsoft.Extensions.Http", "10.0.13")[1]
    )
    return changed(
        entries,
        f"locked:{LOCK}:Microsoft.Extensions.Http",
        locked(LOCK, "Microsoft.Extensions.Http", ("net10.0", "Direct", "10.0.13"))[1],
    )


def test_a_change_that_reaches_its_targets_passes():
    compared, failures = compare(
        inventory(*base_entries()),
        inventory(*raised_http()),
        [target(HTTP, "10.0.12", "10.0.13")],
    )
    assert failures == []
    assert HTTP in compared
    assert f"locked:{LOCK}:System.Memory.Data" in compared


def test_raising_another_dependency_fails_naming_it():
    after = changed(raised_http(), CORE, declared(PROPS, "Azure.Core", "1.63.0")[1])
    _, failures = compare(
        inventory(*base_entries()), inventory(*after), [target(HTTP, "10.0.12", "10.0.13")]
    )
    assert (OTHER_CHANGED, CORE) in kinds(failures)
    blamed = next(f for f in failures if f.get("dependency") == CORE)
    assert "1.62.0 to 1.63.0" in blamed["detail"]


def test_a_locked_package_outside_the_unit_counts_as_another_dependency():
    memory = f"locked:{LOCK}:System.Memory.Data"
    after = changed(
        raised_http(),
        memory,
        locked(LOCK, "System.Memory.Data", ("net10.0", "Transitive", "10.0.4"))[1],
    )
    _, failures = compare(
        inventory(*base_entries()), inventory(*after), [target(HTTP, "10.0.12", "10.0.13")]
    )
    assert kinds(failures) == [(OTHER_CHANGED, memory)]


def test_a_target_that_isnt_reached_fails():
    _, failures = compare(
        inventory(*base_entries()),
        inventory(*base_entries()),
        [target(HTTP, "10.0.12", "10.0.13")],
    )
    assert kinds(failures) == [(TARGET_NOT_REACHED, HTTP)]


def test_new_lock_drift_fails_and_the_bases_drift_doesnt():
    # The declaration moved, the lock file didn't.
    after = changed(
        base_entries(), HTTP, declared(PROPS, "Microsoft.Extensions.Http", "10.0.13")[1]
    )
    _, failures = compare(
        inventory(*base_entries()), inventory(*after), [target(HTTP, "10.0.12", "10.0.13")]
    )
    assert kinds(failures) == [(LOCK_DRIFT, f"locked:{LOCK}:Microsoft.Extensions.Http")]
    assert failures[0]["file"] == LOCK
    assert "10.0.12" in failures[0]["detail"] and "10.0.13" in failures[0]["detail"]


def test_a_lock_file_following_a_target_to_another_version_fails_on_the_target():
    after = changed(
        raised_http(),
        f"locked:{LOCK}:Microsoft.Extensions.Http",
        locked(LOCK, "Microsoft.Extensions.Http", ("net10.0", "Direct", "10.0.14"))[1],
    )
    _, failures = compare(
        inventory(*base_entries()), inventory(*after), [target(HTTP, "10.0.12", "10.0.13")]
    )
    assert (TARGET_NOT_REACHED, HTTP) in kinds(failures)
    assert all(f["kind"] != OTHER_CHANGED for f in failures)


def test_a_dependency_that_appears_or_disappears_is_a_change():
    added = declared(PROPS, "Serilog", "4.0.0")
    _, failures = compare(
        inventory(*base_entries()),
        inventory(*raised_http(), added),
        [target(HTTP, "10.0.12", "10.0.13")],
    )
    assert kinds(failures) == [(OTHER_CHANGED, added[0])]
    assert "appears" in failures[0]["detail"]

    gone = [(i, e) for i, e in raised_http() if i != ACTION]
    _, failures = compare(
        inventory(*base_entries()), inventory(*gone), [target(HTTP, "10.0.12", "10.0.13")]
    )
    assert kinds(failures) == [(OTHER_CHANGED, ACTION)]
    assert "gone" in failures[0]["detail"]


def test_a_version_next_to_an_unchanged_digest_pin_doesnt_reach_the_target():
    before = base_entries()
    action = dict(before)[ACTION]
    comment_only = Entry(
        action.ecosystem, action.name, action.file, False, action.facts | {"currentValue": "v4.0.4"}
    )
    _, failures = compare(
        inventory(*before),
        inventory(*changed(before, ACTION, comment_only)),
        [target(ACTION, "v4.0.3", "v4.0.4")],
    )
    assert kinds(failures) == [(TARGET_NOT_REACHED, ACTION)]
    assert "still pinned" in failures[0]["detail"]

    repinned = Entry(
        action.ecosystem,
        action.name,
        action.file,
        False,
        action.facts | {"currentValue": "v4.0.4", "currentDigest": "a" * 40},
    )
    _, failures = compare(
        inventory(*before),
        inventory(*changed(before, ACTION, repinned)),
        [target(ACTION, "v4.0.3", "v4.0.4")],
    )
    assert failures == []


def test_a_target_that_changes_more_than_its_version_fails():
    elsewhere = declared(PROPS, "Microsoft.Extensions.Http", "10.0.13")[1]
    elsewhere = Entry(
        elsewhere.ecosystem,
        elsewhere.name,
        elsewhere.file,
        False,
        elsewhere.facts | {"registryUrls": ["https://example.invalid/v3/index.json"]},
    )
    after = changed(raised_http(), HTTP, elsewhere)
    _, failures = compare(
        inventory(*base_entries()), inventory(*after), [target(HTTP, "10.0.12", "10.0.13")]
    )
    assert kinds(failures) == [(TARGET_NOT_REACHED, HTTP)]
    assert "registryUrls" in failures[0]["detail"]


def test_a_target_the_base_doesnt_show_is_unknown():
    _, failures = compare(
        inventory(*base_entries()),
        inventory(*raised_http()),
        [target(HTTP, "10.0.11", "10.0.13")],
    )
    assert [f["kind"] for f in failures] == [UNKNOWN]

    _, failures = compare(
        inventory(*base_entries()),
        inventory(*raised_http()),
        [target(HTTP, "10.0.12", "10.0.13"), target("nuget:other:X", "1", "2")],
    )
    assert UNKNOWN in [f["kind"] for f in failures]


def test_a_problem_renovate_reports_only_on_the_change_is_unknown():
    _, failures = compare(
        inventory(*base_entries(), problems=["the repository: token required"]),
        inventory(
            *raised_http(),
            problems=["the repository: token required", f"{PROPS}: can't parse"],
        ),
        [target(HTTP, "10.0.12", "10.0.13")],
    )
    assert [(f["kind"], f["detail"]) for f in failures] == [
        (UNKNOWN, f"Renovate reports a problem on the change only: {PROPS}: can't parse")
    ]


def test_drift_is_read_like_the_scans():
    entries = dict(base_entries())
    assert {(d.name, d.locked, d.declared) for d in drift(entries)} == {
        ("Azure.Core", "1.53.0", "1.62.0")
    }


# The check on a git repository, with Renovate replaced by a reader of PackageVersion lines.

PACKAGE = re.compile(r'<PackageVersion Include="([^"]+)" Version="([^"]+)"')


def fake_extract(checkout, *, policy=None, token=None, mode="lookup"):
    assert mode == "extract"
    assert token is None
    path = checkout / PROPS
    deps = [
        {"depName": name, "packageName": name, "datasource": "nuget", "currentValue": value}
        for name, value in PACKAGE.findall(path.read_text() if path.exists() else "")
    ]
    files = {"nuget": [{"packageFile": PROPS, "deps": deps}]} if deps else {}
    return {"repositories": {"local": {"packageFiles": files, "problems": []}}}


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def props(**versions):
    lines = [f'<PackageVersion Include="{n}" Version="{v}" />' for n, v in versions.items()]
    return "<Project>\n" + "\n".join(lines) + "\n</Project>\n"


def lock(**versions):
    packages = {n: {"type": "Direct", "resolved": v} for n, v in versions.items()}
    packages["App.Core"] = {"type": "Project"}
    return json.dumps({"version": 1, "dependencies": {"net10.0": packages}}, indent=2)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repository whose base commit declares and locks two packages, on a unit's branch."""
    monkeypatch.setattr(renovate, "run", fake_extract)
    path = tmp_path / "subject"
    (path / "src/App").mkdir(parents=True)
    (path / ".github/workflows").mkdir(parents=True)
    (path / PROPS).write_text(props(A="1.0.0", B="2.0.0"))
    (path / LOCK).write_text(lock(A="1.0.0", B="2.0.0"))
    (path / ".github/workflows/ci.yml").write_text("on: push\n")
    (path / "deploy.bicep").write_text("param x string\n")
    git(path, "init", "--quiet", "--initial-branch=main")
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "base")
    git(path, "checkout", "--quiet", "-b", "sdlc/unit")
    return path, git(path, "rev-parse", "HEAD").strip()


def commit(path, **files):
    for name, text in files.items():
        (path / name).write_text(text)
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "change")


A = f"nuget:{PROPS}:A"
A_TARGET = [target(A, "1.0.0", "1.1.0")]


def valid(result):
    validator = Draft202012Validator({"$ref": "#/$defs/check", "$defs": schema()["$defs"]})
    return [e.message for e in validator.iter_errors(result)]


def test_check_passes_a_change_that_reaches_its_targets(repo):
    path, base = repo
    commit(path, **{PROPS: props(A="1.1.0", B="2.0.0"), LOCK: lock(A="1.1.0", B="2.0.0")})
    result = check(path, base, A_TARGET, None)
    assert result["result"] == "passed", result["failures"]
    assert result["changed_paths"] == [PROPS, LOCK]
    assert result["needs_review"] is False and result["review_paths"] == []
    assert A in result["compared"] and f"locked:{LOCK}:B" in result["compared"]
    assert valid(result) == []


def test_check_fails_a_change_that_raises_another_dependency(repo):
    path, base = repo
    commit(path, **{PROPS: props(A="1.1.0", B="2.1.0"), LOCK: lock(A="1.1.0", B="2.1.0")})
    result = check(path, base, A_TARGET, None)
    assert result["result"] == "failed"
    assert {f.get("dependency") for f in result["failures"]} == {
        f"nuget:{PROPS}:B",
        f"locked:{LOCK}:B",
    }
    assert valid(result) == []


def test_check_fails_a_change_that_leaves_new_lock_drift(repo):
    path, base = repo
    commit(path, **{PROPS: props(A="1.1.0", B="2.0.0")})
    result = check(path, base, A_TARGET, None)
    assert kinds(result["failures"]) == [(LOCK_DRIFT, f"locked:{LOCK}:A")]


def test_a_change_to_a_workflow_needs_review_whatever_the_check_says(repo):
    path, base = repo
    commit(
        path,
        **{
            PROPS: props(A="1.1.0", B="2.0.0"),
            LOCK: lock(A="1.1.0", B="2.0.0"),
            ".github/workflows/ci.yml": "on: pull_request\n",
        },
    )
    result = check(path, base, A_TARGET, None)
    assert result["result"] == "passed"
    assert result["needs_review"] is True
    assert result["review_paths"] == [".github/workflows/ci.yml"]

    git(path, "reset", "--quiet", "--hard", base)
    commit(path, **{".github/workflows/ci.yml": "on: pull_request\n"})
    result = check(path, base, A_TARGET, None)
    assert result["result"] == "failed"
    assert result["needs_review"] is True


def test_a_file_moved_into_infra_lists_both_paths_and_needs_review(repo):
    path, base = repo
    commit(path, **{PROPS: props(A="1.1.0", B="2.0.0"), LOCK: lock(A="1.1.0", B="2.0.0")})
    (path / "infra").mkdir()
    git(path, "mv", "deploy.bicep", "infra/deploy.bicep")
    git(path, "commit", "--quiet", "-m", "move")
    result = check(path, base, A_TARGET, None)
    assert "deploy.bicep" in result["changed_paths"]
    assert "infra/deploy.bicep" in result["changed_paths"]
    assert result["review_paths"] == ["infra/deploy.bicep"]
    assert result["needs_review"] is True


def test_an_inventory_source_that_fails_makes_the_check_unknown(repo, monkeypatch):
    path, base = repo
    commit(path, **{PROPS: props(A="1.1.0", B="2.0.0"), LOCK: lock(A="1.1.0", B="2.0.0")})

    def broken(*args, **kwargs):
        raise renovate.RenovateError("Renovate failed (1): out of memory")

    monkeypatch.setattr(renovate, "run", broken)
    result = check(path, base, A_TARGET, None)
    assert result["result"] == "failed"
    assert result["compared"] == []
    assert [f["kind"] for f in result["failures"]] == [UNKNOWN]
    assert "out of memory" in result["failures"][0]["detail"]
    assert result["changed_paths"] == [PROPS, LOCK]
    assert valid(result) == []


def test_a_missing_container_runtime_makes_the_check_unknown(repo, monkeypatch):
    path, base = repo
    commit(path, **{PROPS: props(A="1.1.0", B="2.0.0"), LOCK: lock(A="1.1.0", B="2.0.0")})
    monkeypatch.setattr(renovate, "run", REAL_RUN)
    monkeypatch.setenv("SDLC_CONTAINER_RUNTIME", "no-such-container-runtime")
    result = check(path, base, A_TARGET, None)
    assert [f["kind"] for f in result["failures"]] == [UNKNOWN]


def test_an_unreadable_lock_file_makes_the_check_unknown(repo):
    path, base = repo
    commit(path, **{PROPS: props(A="1.1.0", B="2.0.0"), LOCK: "{ not json"})
    result = check(path, base, A_TARGET, None)
    assert [f["kind"] for f in result["failures"]] == [UNKNOWN]
    assert LOCK in result["failures"][0]["detail"]


def test_a_lock_file_through_a_symlink_isnt_read(repo, tmp_path):
    path, base = repo
    outside = tmp_path / "outside.json"
    outside.write_text(lock(A="9.9.9"))
    (path / LOCK).unlink()
    (path / LOCK).symlink_to(outside)
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "link")
    result = check(path, base, A_TARGET, None)
    assert [f["kind"] for f in result["failures"]] == [UNKNOWN]
    assert "symlink" in result["failures"][0]["detail"]


def test_only_committed_files_count(repo):
    path, base = repo
    commit(path, **{PROPS: props(A="1.1.0", B="2.0.0"), LOCK: lock(A="1.1.0", B="2.0.0")})
    (path / PROPS).write_text(props(A="1.1.0", B="3.0.0"))
    assert check(path, base, A_TARGET, None)["result"] == "passed"


def test_a_change_not_built_on_the_base_is_unknown(repo):
    path, base = repo
    git(path, "checkout", "--quiet", "--orphan", "other")
    commit(path, **{PROPS: props(A="1.1.0", B="2.0.0"), LOCK: lock(A="1.1.0", B="2.0.0")})
    result = check(path, base, A_TARGET, None)
    assert [f["kind"] for f in result["failures"]] == [UNKNOWN]
    assert "isn't built on" in result["failures"][0]["detail"]


def test_commits_git_cant_read_raise(repo):
    path, _ = repo
    with pytest.raises(SubjectError):
        check(path, "0" * 40, A_TARGET, None)


def test_a_base_inventory_made_once_is_used(repo, monkeypatch):
    path, base = repo
    made = inventory_at(path, base, None)
    commit(path, **{PROPS: props(A="1.1.0", B="2.0.0"), LOCK: lock(A="1.1.0", B="2.0.0")})
    calls = []
    monkeypatch.setattr(
        renovate, "run", lambda checkout, **kw: calls.append(1) or fake_extract(checkout, **kw)
    )
    assert check(path, base, A_TARGET, None, base_inventory=made)["result"] == "passed"
    assert len(calls) == 1


def test_lock_entries_skip_projects_and_join_frameworks(tmp_path):
    (tmp_path / "src/App").mkdir(parents=True)
    (tmp_path / LOCK).write_text(
        json.dumps(
            {
                "version": 2,
                "dependencies": {
                    "net10.0": {"A": {"type": "Direct", "resolved": "1.0.0"}},
                    "net9.0": {"a": {"type": "Direct", "resolved": "0.9.0"}},
                    "net8.0": {"Core": {"type": "Project"}},
                },
            }
        )
    )
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "add", "--all")
    found = lock_entries(tmp_path)
    assert list(found) == [f"locked:{LOCK}:A"]
    assert found[f"locked:{LOCK}:A"].versions == {"1.0.0", "0.9.0"}

    (tmp_path / LOCK).write_text(json.dumps({"dependencies": {"net10.0": {"A": {}}}}))
    with pytest.raises(Unavailable):
        lock_entries(tmp_path)


# The real extract, under the container runtime, on the fixture copy of the subject.


def runtime_works() -> bool:
    runtime = os.environ.get("SDLC_CONTAINER_RUNTIME", "docker")
    if shutil.which(runtime) is None:
        return False
    return subprocess.run([runtime, "info"], capture_output=True, check=False).returncode == 0


containers = pytest.mark.skipif(not runtime_works(), reason="no container runtime available")

GOLANG = "dockerfile:proxy/Dockerfile:docker.io/library/golang"
XUNIT = "nuget:Directory.Packages.props:xunit"
FIXTURE_HTTP = "nuget:Directory.Packages.props:Microsoft.Extensions.Http"


@pytest.fixture
def fixture_repo(tmp_path):
    path = tmp_path / "subject"
    shutil.copytree(FIXTURE, path)
    (path / "manifest.json").unlink()
    git(path, "init", "--quiet", "--initial-branch=main")
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "064aa09")
    git(path, "checkout", "--quiet", "-b", "sdlc/unit")
    return path, git(path, "rev-parse", "HEAD").strip()


def replace(path, file, old, new):
    text = (path / file).read_text()
    assert text.count(old) == 1
    (path / file).write_text(text.replace(old, new))


@containers
def test_the_real_extract_checks_changes_to_the_fixture(fixture_repo):
    path, base = fixture_repo
    policy = POLICY.read_text()
    made = inventory_at(path, base, policy)
    assert made.entries[GOLANG].facts["currentValue"] == "1.25-alpine"
    assert "locked:src/EgressProxy.Client/packages.lock.json:Azure.Core" in made.entries
    golang = [target(GOLANG, "1.25-alpine", "1.26-alpine")]

    # The fixture's own drift (Azure.Core locked at 1.53.0) isn't the change's.
    replace(path, "proxy/Dockerfile", "golang:1.25-alpine", "golang:1.26-alpine")
    git(path, "commit", "--quiet", "-am", "golang")
    result = check(path, base, golang, policy, base_inventory=made)
    assert result["result"] == "passed", result["failures"]
    assert GOLANG in result["compared"]
    assert result["changed_paths"] == ["proxy/Dockerfile"]

    replace(path, PROPS, 'Include="xunit" Version="2.9.3"', 'Include="xunit" Version="2.9.4"')
    git(path, "commit", "--quiet", "-am", "xunit too")
    result = check(path, base, golang, policy, base_inventory=made)
    assert kinds(result["failures"]) == [(OTHER_CHANGED, XUNIT)]

    git(path, "reset", "--quiet", "--hard", base)
    replace(
        path,
        PROPS,
        'Include="Microsoft.Extensions.Http" Version="10.0.12"',
        'Include="Microsoft.Extensions.Http" Version="10.0.13"',
    )
    git(path, "commit", "--quiet", "-am", "no lock refresh")
    result = check(
        path, base, [target(FIXTURE_HTTP, "10.0.12", "10.0.13")], policy, base_inventory=made
    )
    assert kinds(result["failures"]) == [
        (LOCK_DRIFT, "locked:src/EgressProxy.Client/packages.lock.json:Microsoft.Extensions.Http")
    ]
