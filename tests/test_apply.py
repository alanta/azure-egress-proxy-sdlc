import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from sdlc.apply import APPLY_FAILED, NO_APPLIER_YET, Applied, Stopped, apply_unit
from sdlc.branch import _valid, parse

FIXTURE = Path(__file__).parents[1] / "fixtures" / "azure-egress-proxy" / "checkout" / "064aa09"
AT = "2026-10-12T12:13:45+00:00"


def runtime_works() -> bool:
    runtime = os.environ.get("SDLC_CONTAINER_RUNTIME", "docker")
    if shutil.which(runtime) is None:
        return False
    return subprocess.run([runtime, "info"], capture_output=True, check=False).returncode == 0


containers = pytest.mark.skipif(not runtime_works(), reason="no container runtime available")


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def subject(tmp_path):
    """A disposable checkout of the fixture copy of the subject, and its commit."""
    path = tmp_path / "subject"
    shutil.copytree(FIXTURE, path)
    git(path, "init", "--quiet", "--initial-branch=main")
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "064aa09")
    git(path, "checkout", "--quiet", "-b", "sdlc/unit")
    return path, git(path, "rev-parse", "HEAD").strip()


def entry(dep_id, file, line=None, *, ecosystem="docker", origin="declared", current="x"):
    location = {"file": file} | ({"line": line} if line else {})
    found = {
        "id": dep_id,
        "ecosystem": ecosystem,
        "name": dep_id.rsplit(":", 1)[-1],
        "current": current,
        "origin": origin,
        "location": location,
        "lookup": {"state": "outdated", "datasource": ecosystem, "looked_up_at": AT},
    }
    if origin == "locked":
        found["locked_because"] = "vulnerability"
    return found


def target(dep_id, current, version, update_type="minor"):
    return {
        "dependency": dep_id,
        "current": current,
        "version": version,
        "update_type": update_type,
        "age_days": "unknown",
    }


GOLANG_IMAGE = "dockerfile:proxy/Dockerfile:docker.io/library/golang"
PATHS_FILTER = "github-actions:.github/workflows/ci.yml:dorny/paths-filter"
X_NET = "gomod:proxy/go.mod:golang.org/x/net"
HTTP = "nuget:Directory.Packages.props:Microsoft.Extensions.Http"
LOCKED = "locked:src/EgressProxy.Client/packages.lock.json:Azure.Core"

INVENTORY = [
    entry(GOLANG_IMAGE, "proxy/Dockerfile", 5),
    entry(PATHS_FILTER, ".github/workflows/ci.yml", 35, ecosystem="github-tags"),
    entry(X_NET, "proxy/go.mod", 47, ecosystem="go"),
    entry(HTTP, "Directory.Packages.props", 24, ecosystem="nuget"),
    entry(LOCKED, "src/EgressProxy.Client/packages.lock.json", 60, origin="locked"),
]
DOCKERFILE_TAG = target(GOLANG_IMAGE, "1.25-alpine", "1.27-alpine")


def unit(*targets):
    return {"name": "unit", "breaking": False, "targets": list(targets)}


def changed_lines(path, base):
    """The lines the commit on top of the base removed and added, per file."""
    diff = git(path, "diff", "--unified=0", base, "HEAD")
    return [
        line
        for line in diff.splitlines()
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]


def untouched(path, base):
    return git(path, "rev-parse", "HEAD").strip() == base and not git(
        path, "status", "--porcelain", "--ignored"
    )


def test_a_dockerfile_tag_changes_on_its_line_and_nowhere_else(subject):
    path, base = subject
    result = apply_unit(path, unit(DOCKERFILE_TAG), INVENTORY, base)

    assert isinstance(result, Applied)
    assert result.step == {
        "kind": "applier",
        "this_run": True,
        "changed_files": ["proxy/Dockerfile"],
    }
    assert changed_lines(path, base) == [
        "-FROM --platform=$BUILDPLATFORM docker.io/library/golang:1.25-alpine AS build",
        "+FROM --platform=$BUILDPLATFORM docker.io/library/golang:1.27-alpine AS build",
    ]
    trailers = parse(git(path, "log", "-1", "--format=%B"))
    assert trailers["base"] == base
    assert trailers["step"] == {"kind": "applier"}


@pytest.mark.parametrize(
    ("pinned", "why"),
    [
        # The action's line pins a commit SHA; its version is only a comment.
        (target(PATHS_FILTER, "v4.0.3", "v4.1.0"), "pinned by digest on its line"),
        (target(GOLANG_IMAGE, "1.25-alpine", "1.25-alpine", "digest"), "pinned by digest"),
        (target(GOLANG_IMAGE, "1.25-alpine", "1.25-alpine@sha256:" + "a" * 64), "by digest"),
        (target(LOCKED, "1.53.0", "1.54.0"), "has no declaration line"),
    ],
)
def test_a_target_without_an_applier_stops_the_whole_unit_before_any_change(subject, pinned, why):
    path, base = subject
    # The Dockerfile tag alone would apply; the unit isn't applied in part.
    result = apply_unit(path, unit(DOCKERFILE_TAG, pinned), INVENTORY, base)

    assert isinstance(result, Stopped)
    assert result.outcome == NO_APPLIER_YET
    assert result.stopped["dependency"] == pinned["dependency"]
    assert why in result.stopped["detail"]
    assert _valid(result.stopped, "stopped")
    assert untouched(path, base)


def test_no_applier_wins_over_a_failure_whatever_the_order(subject):
    path, base = subject
    result = apply_unit(
        path,
        unit(
            target(GOLANG_IMAGE, "1.24-alpine", "1.27-alpine"),
            target(PATHS_FILTER, "v4.0.3", "v4.1.0"),
        ),
        INVENTORY,
        base,
    )
    assert result.outcome == NO_APPLIER_YET
    assert result.stopped["dependency"] == PATHS_FILTER


def test_a_value_not_on_its_recorded_line_fails_without_any_change(subject):
    path, base = subject
    moved = [*INVENTORY[1:], entry(GOLANG_IMAGE, "proxy/Dockerfile", 6)]
    # x/net's own line is fine, but nothing is written while the image's line is wrong.
    result = apply_unit(
        path, unit(target(X_NET, "v0.58.0", "v0.60.0"), DOCKERFILE_TAG), moved, base
    )

    assert isinstance(result, Stopped)
    assert result.outcome == APPLY_FAILED
    assert result.stopped == {
        "detail": "1.25-alpine isn't on line 6 of proxy/Dockerfile",
        "dependency": GOLANG_IMAGE,
        "file": "proxy/Dockerfile",
        "line": 6,
    }
    assert _valid(result.stopped, "stopped")
    assert untouched(path, base)


def test_a_value_that_is_only_part_of_a_longer_one_is_not_found(subject):
    path, base = subject
    result = apply_unit(path, unit(target(GOLANG_IMAGE, "25-alpine", "27-alpine")), INVENTORY, base)
    assert result.outcome == APPLY_FAILED
    assert "isn't on line 5" in result.stopped["detail"]
    assert untouched(path, base)


def test_a_value_twice_on_its_line_is_ambiguous(subject):
    path, base = subject
    dockerfile = path / "proxy" / "Dockerfile"
    lines = dockerfile.read_text().split("\n")
    lines[4] += "  # 1.25-alpine"
    dockerfile.write_text("\n".join(lines))
    git(path, "commit", "--quiet", "-am", "twice")
    base = git(path, "rev-parse", "HEAD").strip()

    result = apply_unit(path, unit(DOCKERFILE_TAG), INVENTORY, base)
    assert result.outcome == APPLY_FAILED
    assert "appears 2 times on line 5" in result.stopped["detail"]
    assert untouched(path, base)


@pytest.mark.parametrize(
    "file", ["../outside", "/etc/hostname", "proxy/../../outside", "linked/Dockerfile"]
)
def test_a_path_outside_the_checkout_is_refused(subject, file):
    path, base = subject
    (path / "linked").symlink_to(path / "proxy")
    git(path, "add", "linked")
    git(path, "commit", "--quiet", "-m", "link")
    base = git(path, "rev-parse", "HEAD").strip()

    inventory = [entry(GOLANG_IMAGE, file, 5)]
    result = apply_unit(path, unit(DOCKERFILE_TAG), inventory, base)
    assert result.outcome == APPLY_FAILED
    assert untouched(path, base)


@pytest.mark.parametrize("version", ['1.27"\nRUN curl evil', "1.27 AS x", "$(id)", ""])
def test_a_version_that_isnt_one_is_never_written(subject, version):
    path, base = subject
    bad = target(GOLANG_IMAGE, "1.25-alpine", "1.27-alpine") | {"version": version}
    result = apply_unit(path, unit(bad), INVENTORY, base)
    assert result.outcome == APPLY_FAILED
    assert untouched(path, base)


def test_a_dependency_missing_from_the_inventory_fails(subject):
    path, base = subject
    result = apply_unit(path, unit(target("dockerfile:nowhere", "1", "2")), INVENTORY, base)
    assert result.outcome == APPLY_FAILED
    assert result.stopped["dependency"] == "dockerfile:nowhere"


@containers
def test_a_central_nuget_version_regenerates_the_lock_files(subject):
    path, base = subject
    result = apply_unit(path, unit(target(HTTP, "10.0.12", "10.0.13", "patch")), INVENTORY, base)

    assert isinstance(result, Applied), result
    assert result.step["changed_files"] == [
        "Directory.Packages.props",
        "src/EgressProxy.Client/packages.lock.json",
    ]
    lock = json.loads((path / "src/EgressProxy.Client/packages.lock.json").read_text())
    http = lock["dependencies"]["net10.0"]["Microsoft.Extensions.Http"]
    assert (http["requested"], http["resolved"]) == ("[10.0.13, )", "10.0.13")
    props = changed_lines(path, base)
    assert '-    <PackageVersion Include="Microsoft.Extensions.Http" Version="10.0.12" />' in props
    assert '+    <PackageVersion Include="Microsoft.Extensions.Http" Version="10.0.13" />' in props
    assert not git(path, "status", "--porcelain")


@containers
def test_a_go_module_updates_go_mod_and_go_sum(subject):
    path, base = subject
    result = apply_unit(path, unit(target(X_NET, "v0.58.0", "v0.60.0")), INVENTORY, base)

    assert isinstance(result, Applied), result
    assert result.step["changed_files"] == ["proxy/go.mod", "proxy/go.sum"]
    go_mod = (path / "proxy/go.mod").read_text()
    assert "\tgolang.org/x/net v0.60.0 // indirect\n" in go_mod
    assert "golang.org/x/net v0.60.0 h1:" in (path / "proxy/go.sum").read_text()
    assert not git(path, "status", "--porcelain")


@containers
def test_a_failing_refresh_fails_the_unit_with_the_tools_reason_and_changes_nothing(subject):
    path, base = subject
    result = apply_unit(path, unit(target(X_NET, "v0.58.0", "v0.999.0")), INVENTORY, base)

    assert isinstance(result, Stopped)
    assert result.outcome == APPLY_FAILED
    assert result.stopped["detail"].startswith("go mod tidy in proxy failed: exit ")
    assert "v0.999.0" in result.stopped["detail"]
    assert (result.stopped["file"], result.stopped["line"]) == ("proxy/go.mod", 47)
    assert untouched(path, base)
