import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_check import nuget_extract

from sdlc import derive, nuget_apply, renovate
from sdlc.apply import (
    APPLY_FAILED,
    NO_APPLIER_YET,
    Applied,
    Stopped,
    _derived_stop,
    _Stop,
    lines,
)
from sdlc.apply import apply_unit as apply_with
from sdlc.branch import BranchError, _valid, parse
from sdlc.check import check
from sdlc.native import DOTNET_IMAGE, NativeError
from sdlc.subject import SubjectError

FIXTURE = Path(__file__).parents[1] / "fixtures" / "azure-egress-proxy" / "checkout" / "064aa09"
AT = "2026-10-12T12:13:45+00:00"


def runtime_works() -> bool:
    runtime = os.environ.get("SDLC_CONTAINER_RUNTIME", "docker")
    if shutil.which(runtime) is None:
        return False
    return subprocess.run([runtime, "info"], capture_output=True, check=False).returncode == 0


_runtime = pytest.mark.skipif(not runtime_works(), reason="no container runtime available")


def containers(test):
    """A test that runs containers, building or pulling their images: `-m image` selects it."""
    return pytest.mark.image(_runtime(test))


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
    location = {"file": file} | ({"line": line} if line is not None else {})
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


def apply_unit(checkout, unit, inventory, base, *, toolchains=()):
    """The applier, by default with no Go toolchain declarations to derive targets for."""
    listed = None if toolchains is None else list(toolchains)
    return apply_with(checkout, unit, inventory, base, toolchains=listed)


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
AZURE_CORE = "nuget:Directory.Packages.props:Azure.Core"

INVENTORY = [
    entry(GOLANG_IMAGE, "proxy/Dockerfile", 5),
    entry(PATHS_FILTER, ".github/workflows/ci.yml", 35, ecosystem="github-tags"),
    entry(X_NET, "proxy/go.mod", 47, ecosystem="go"),
    entry(HTTP, "Directory.Packages.props", 24, ecosystem="nuget"),
    entry(LOCKED, "src/EgressProxy.Client/packages.lock.json", 60, origin="locked"),
    entry(AZURE_CORE, "Directory.Packages.props", 10, ecosystem="nuget", current="1.62.0"),
]
DOCKERFILE_TAG = target(GOLANG_IMAGE, "1.25-alpine", "1.27-alpine")


def unit(*targets):
    return {"name": "unit", "reasons": ["batch"], "breaking": False, "targets": list(targets)}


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
        # A target its lock file doesn't lock can't be planned.
        (
            target("locked:src/EgressProxy.Client/packages.lock.json:Not.Locked", "1", "2"),
            "doesn't lock Not.Locked",
        ),
    ],
)
def test_a_target_without_an_applier_stops_the_whole_unit_before_any_change(subject, pinned, why):
    path, base = subject
    # The Dockerfile tag alone would apply; the unit isn't applied in part.
    result = apply_unit(path, unit(DOCKERFILE_TAG, pinned), INVENTORY, base)

    assert isinstance(result, Stopped)
    assert isinstance(result, Stopped) and result.outcome == NO_APPLIER_YET
    assert result.stopped["dependency"] == pinned["dependency"]
    assert why in result.stopped["detail"]
    assert _valid(result.stopped, "stopped")
    assert untouched(path, base)


# Actions pinned by commit SHA, with their version in a comment.
OLD_SHA, NEW_SHA = "1f40c72289eff860ee54a304f1438e3cff362e0a", "b" * 40
WORKFLOW = ".github/workflows/ci.yml"
QEMU = f"github-actions:{WORKFLOW}:docker/setup-qemu-action"
SETUP_GO_ACTION = f"github-actions:{WORKFLOW}:actions/setup-go"
CODEQL = f"github-actions:{WORKFLOW}:github/codeql-action"
QEMU_LINE = f"        uses: docker/setup-qemu-action@{OLD_SHA} # v4.3.0"
QEMU_RAISE = target(QEMU, "v4.3.0", "v4.4.0") | {"digest": NEW_SHA}


def action_checkout(small, line, dep_id=QEMU):
    """A checkout with a workflow whose second line is the action's, its commit and the
    action's inventory."""
    path, base = small({WORKFLOW: f"steps:\n{line}\n      # still v4.3.0 here\n".encode()})
    return path, base, [entry(dep_id, WORKFLOW, 2, ecosystem="github-tags")]


@pytest.mark.parametrize(
    ("line", "update", "after"),
    [
        (QEMU_LINE, QEMU_RAISE, f"        uses: docker/setup-qemu-action@{NEW_SHA} # v4.4.0"),
        # The scan names the repository, the line a path in it.
        (
            f"      - uses: github/codeql-action/init@{OLD_SHA} # v4.3.0",
            QEMU_RAISE | {"dependency": CODEQL},
            f"      - uses: github/codeql-action/init@{NEW_SHA} # v4.4.0",
        ),
        # A major tag that moved: only the SHA changes.
        (
            f"      - uses: actions/setup-go@{OLD_SHA} # v7",
            target(SETUP_GO_ACTION, "v7", "v7", "digest") | {"digest": NEW_SHA},
            f"      - uses: actions/setup-go@{NEW_SHA} # v7",
        ),
    ],
)
def test_a_pinned_action_changes_its_sha_and_version_and_nothing_else(small, line, update, after):
    path, base, found = action_checkout(small, line, update["dependency"])
    result = apply_unit(path, unit(update), found, base)
    assert isinstance(result, Applied), result
    assert changed_lines(path, base) == [f"-{line}", f"+{after}"]


@pytest.mark.parametrize(
    ("line", "update"),
    [
        # As when the fix version comes only from an advisory.
        (QEMU_LINE, target(QEMU, "v4.3.0", "v4.4.0")),
        (QEMU_LINE.removesuffix(" # v4.3.0"), QEMU_RAISE),
        ("        uses: docker/setup-qemu-action@v4.3.0", QEMU_RAISE),
    ],
)
def test_a_pinned_action_without_a_sha_or_a_version_comment_has_no_applier(small, line, update):
    path, base, found = action_checkout(small, line)
    result = apply_unit(path, unit(update), found, base)
    assert isinstance(result, Stopped) and result.outcome == NO_APPLIER_YET
    assert result.stopped["dependency"] == QEMU
    assert result.stopped["line"] == 2
    assert untouched(path, base)


@pytest.mark.parametrize(
    ("line", "why"),
    [
        (QEMU_LINE.replace("v4.3.0", "v4.2.0"), "v4.3.0 isn't on line 2"),
        (f"{QEMU_LINE}, v4.3.0", "v4.3.0 appears 2 times"),
        (f"{QEMU_LINE} {OLD_SHA}", f"{OLD_SHA} appears 2 times"),
    ],
)
def test_a_pinned_action_whose_line_isnt_as_recorded_fails(small, line, why):
    path, base, found = action_checkout(small, line)
    result = apply_unit(path, unit(QEMU_RAISE), found, base)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert why in result.stopped["detail"]
    assert untouched(path, base)


def test_a_unit_mixes_pinned_actions_and_a_tag(subject):
    path, base = subject
    setup_go = target(SETUP_GO_ACTION, "v7", "v7", "digest") | {"digest": "c" * 40}
    paths_filter = target(PATHS_FILTER, "v4.0.3", "v4.1.0") | {"digest": NEW_SHA}
    found = [*INVENTORY, entry(SETUP_GO_ACTION, WORKFLOW, 81, ecosystem="github-tags")]
    result = apply_unit(path, unit(setup_go, DOCKERFILE_TAG, paths_filter), found, base)

    assert isinstance(result, Applied), result
    assert result.step["changed_files"] == [WORKFLOW, "proxy/Dockerfile"]
    assert changed_lines(path, base) == [
        "-        uses: dorny/paths-filter@ceb8a2b8f2d89434be7ff52d3de7ec3738c5cc9d # v4.0.3",
        f"+        uses: dorny/paths-filter@{NEW_SHA} # v4.1.0",
        "-        uses: actions/setup-go@b7ad1dad31e06c5925ef5d2fc7ad053ef454303e # v7",
        f"+        uses: actions/setup-go@{'c' * 40} # v7",
        "-FROM --platform=$BUILDPLATFORM docker.io/library/golang:1.25-alpine AS build",
        "+FROM --platform=$BUILDPLATFORM docker.io/library/golang:1.27-alpine AS build",
    ]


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
    assert isinstance(result, Stopped) and result.outcome == NO_APPLIER_YET
    assert result.stopped["dependency"] == PATHS_FILTER


def test_a_value_not_on_its_recorded_line_fails_without_any_change(subject):
    path, base = subject
    moved = [*INVENTORY[1:], entry(GOLANG_IMAGE, "proxy/Dockerfile", 6)]
    # x/net's own line is fine, but nothing is written while the image's line is wrong.
    result = apply_unit(
        path, unit(target(X_NET, "v0.58.0", "v0.60.0"), DOCKERFILE_TAG), moved, base
    )

    assert isinstance(result, Stopped)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert result.stopped == {
        "detail": "line 6 of proxy/Dockerfile doesn't name docker.io/library/golang",
        "dependency": GOLANG_IMAGE,
        "file": "proxy/Dockerfile",
        "line": 6,
    }
    assert _valid(result.stopped, "stopped")
    assert untouched(path, base)


def test_a_value_that_is_only_part_of_a_longer_one_is_not_found(subject):
    path, base = subject
    result = apply_unit(path, unit(target(GOLANG_IMAGE, "25-alpine", "27-alpine")), INVENTORY, base)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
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
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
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
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert untouched(path, base)


@pytest.mark.parametrize("version", ['1.27"\nRUN curl evil', "1.27 AS x", "$(id)", ""])
def test_a_version_that_isnt_one_is_never_written(subject, version):
    path, base = subject
    bad = target(GOLANG_IMAGE, "1.25-alpine", "1.27-alpine") | {"version": version}
    result = apply_unit(path, unit(bad), INVENTORY, base)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert untouched(path, base)


def test_a_dependency_missing_from_the_inventory_fails(subject):
    path, base = subject
    result = apply_unit(path, unit(target("dockerfile:nowhere", "1", "2")), INVENTORY, base)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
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
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert result.stopped["detail"].startswith("go mod tidy in proxy failed: exit ")
    assert "v0.999.0" in result.stopped["detail"]
    assert (result.stopped["file"], result.stopped["line"]) == ("proxy/go.mod", 47)
    assert untouched(path, base)


@pytest.fixture
def small(tmp_path):
    """A disposable checkout of a repository with the given files, and its commit."""

    def make(files):
        path = tmp_path / "small"
        path.mkdir()
        for name, data in files.items():
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            (path / name).write_bytes(data)
        git(path, "init", "--quiet", "--initial-branch=main")
        git(path, "add", "--all")
        git(path, "commit", "--quiet", "-m", "first")
        return path, git(path, "rev-parse", "HEAD").strip()

    return make


def test_lines_are_numbered_as_the_scan_numbers_them():
    text = "a\rb\fc\r\nd\ne"
    assert [line.rstrip("\r\n\f") for line in lines(text)] == text.splitlines()
    assert "".join(lines(text)) == text


@pytest.mark.parametrize("separator", [b"\r", b"\x0c"])
def test_a_lone_line_break_counts_like_the_scan_counts_it(small, separator):
    path, base = small({"Dockerfile": b"# a" + separator + b"b\nFROM golang:1.25-alpine\n"})
    inventory = [entry("dockerfile:Dockerfile:golang", "Dockerfile", 3)]
    result = apply_unit(
        path,
        unit(target("dockerfile:Dockerfile:golang", "1.25-alpine", "1.27-alpine")),
        inventory,
        base,
    )
    assert isinstance(result, Applied), result
    assert (
        path / "Dockerfile"
    ).read_bytes() == b"# a" + separator + b"b\nFROM golang:1.27-alpine\n"


def test_a_line_that_doesnt_name_the_dependency_is_not_edited(subject):
    path, base = subject
    # Line 22 holds Microsoft.AspNetCore.OpenApi, at the same 10.0.12.
    moved = [entry(HTTP, "Directory.Packages.props", 22, ecosystem="nuget")]
    result = apply_unit(path, unit(target(HTTP, "10.0.12", "10.0.13", "patch")), moved, base)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert result.stopped["detail"] == (
        "line 22 of Directory.Packages.props doesn't name Microsoft.Extensions.Http"
    )
    assert untouched(path, base)


def test_crlf_line_endings_are_kept(small):
    path, base = small({"Dockerfile": b"FROM golang:1.25-alpine\r\nRUN true\r\n"})
    dep = "dockerfile:Dockerfile:golang"
    result = apply_unit(
        path, unit(target(dep, "1.25-alpine", "1.27-alpine")), [entry(dep, "Dockerfile", 1)], base
    )
    assert isinstance(result, Applied), result
    assert (path / "Dockerfile").read_bytes() == b"FROM golang:1.27-alpine\r\nRUN true\r\n"


def test_two_targets_in_one_file_and_on_one_line(small):
    path, base = small({"images.txt": b"alpha:1.0 beta:2.0\ngamma:1.0\n"})
    inventory = [
        entry("i:alpha", "images.txt", 1),
        entry("i:beta", "images.txt", 1),
        entry("i:gamma", "images.txt", 2),
    ]
    targets = [
        target("i:alpha", "1.0", "1.1"),
        target("i:beta", "2.0", "2.1"),
        target("i:gamma", "1.0", "1.2"),
    ]
    result = apply_unit(path, unit(*targets), inventory, base)
    assert isinstance(result, Applied), result
    assert (path / "images.txt").read_bytes() == b"alpha:1.1 beta:2.1\ngamma:1.2\n"


def test_a_line_before_the_first_is_refused(subject):
    path, base = subject
    result = apply_unit(
        path, unit(DOCKERFILE_TAG), [entry(GOLANG_IMAGE, "proxy/Dockerfile", 0)], base
    )
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert untouched(path, base)


def test_a_central_version_without_a_solution_above_it_fails(small):
    props = b'<Project>\n  <PackageVersion Include="Azure.Core" Version="1.0.0" />\n</Project>\n'
    path, base = small({"Directory.Packages.props": props})
    dep = "nuget:Directory.Packages.props:Azure.Core"
    inventory = [entry(dep, "Directory.Packages.props", 2, ecosystem="nuget")]
    result = apply_unit(path, unit(target(dep, "1.0.0", "1.1.0")), inventory, base)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert result.stopped["detail"] == "no solution at or above Directory.Packages.props to restore"
    assert untouched(path, base)


def test_a_runtime_that_cant_start_fails_the_unit(subject, monkeypatch):
    monkeypatch.setenv("SDLC_CONTAINER_RUNTIME", "/nonexistent/runtime")
    path, base = subject
    result = apply_unit(path, unit(target(X_NET, "v0.58.0", "v0.60.0")), INVENTORY, base)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert result.stopped["detail"].startswith("go mod tidy in proxy couldn't start: ")
    assert untouched(path, base)


def test_a_failed_commit_resets_the_checkout(subject, monkeypatch):
    def refuse(*args, **kwargs):
        raise BranchError("can't commit the step: refused")

    monkeypatch.setattr("sdlc.apply.commit_step", refuse)
    path, base = subject
    result = apply_unit(path, unit(DOCKERFILE_TAG), INVENTORY, base)
    assert isinstance(result, Stopped) and result.stopped == {
        "detail": "can't commit the step: refused",
        "dependency": GOLANG_IMAGE,
        "file": "proxy/Dockerfile",
    }
    assert untouched(path, base)


def test_an_interrupt_resets_the_checkout_and_is_raised_again(subject, monkeypatch):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr("sdlc.apply.commit_step", interrupt)
    path, base = subject
    with pytest.raises(KeyboardInterrupt):
        apply_unit(path, unit(DOCKERFILE_TAG), INVENTORY, base)
    assert untouched(path, base)


def test_a_reset_that_fails_is_a_branch_error(subject, monkeypatch):
    def refuse(*args, **kwargs):
        raise BranchError("refused")

    def broken_git(*args, **kwargs):
        raise SubjectError("git reset failed: broken")

    monkeypatch.setattr("sdlc.apply.commit_step", refuse)
    monkeypatch.setattr("sdlc.apply._git", broken_git)
    path, base = subject
    with pytest.raises(BranchError, match="can't reset the checkout"):
        apply_unit(path, unit(DOCKERFILE_TAG), INVENTORY, base)


@containers
def test_a_go_module_at_the_root_is_tidied_there(small):
    path, base = small({"go.mod": b"module example.com/m\n\ngo 1.25\n"})
    inventory = [entry("gomod:go.mod:go", "go.mod", 3, ecosystem="golang-version")]
    result = apply_unit(path, unit(target("gomod:go.mod:go", "1.25", "1.26")), inventory, base)
    assert isinstance(result, Applied), result
    assert result.step["changed_files"] == ["go.mod"]
    assert (path / "go.mod").read_text() == "module example.com/m\n\ngo 1.26\n"


def test_a_build_arg_names_its_package_with_other_separators(small):
    dockerfile = b"FROM golang:1.25-alpine\nARG ASPIRE_CLI_VERSION=13.5.4\n"
    path, base = small({"Dockerfile": dockerfile})
    aspire, image = "regex:Dockerfile:Aspire.Cli", "dockerfile:Dockerfile:golang"
    inventory = [entry(aspire, "Dockerfile", 2, ecosystem="nuget"), entry(image, "Dockerfile", 1)]
    batch = unit(target(aspire, "13.5.4", "13.6.0"), target(image, "1.25-alpine", "1.27-alpine"))
    result = apply_unit(path, batch, inventory, base)
    assert isinstance(result, Applied), result
    assert (path / "Dockerfile").read_bytes() == (
        b"FROM golang:1.27-alpine\nARG ASPIRE_CLI_VERSION=13.6.0\n"
    )


def test_a_line_naming_a_similar_key_is_still_not_the_dependency(subject):
    path, base = subject
    sdk = "github-actions:.github/workflows/ci.yml:dotnet-sdk"
    inventory = [entry(sdk, ".github/workflows/ci.yml", 108, ecosystem="dotnet-version")]
    result = apply_unit(path, unit(target(sdk, "10.0.x", "11.0.x")), inventory, base)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert (
        result.stopped["detail"] == "line 108 of .github/workflows/ci.yml doesn't name dotnet-sdk"
    )
    assert untouched(path, base)


# Derived toolchain targets: the declarations of the Go line a go directive raise leaves.
CI_GO = "github-actions:.github/workflows/ci.yml:go"
RELEASE_GO = "github-actions:.github/workflows/release.yml:go"
LINT_GO = "github-actions:.github/workflows/lint.yml:go"
PROXY_GO = "gomod:proxy/go.mod:go"
TOOL = "gomod:tools/go.mod:example.com/tool"
SETUP_GO = "      - uses: actions/setup-go@b7ad1dad31e06c5925ef5d2fc7ad053ef454303e # v7\n"
X_NET_RAISE = target(X_NET, "v0.58.0", "v0.60.0")


def workflow(version):
    steps = f"{SETUP_GO}        with:\n          go-version: '{version}'\n"
    return f"on: push\njobs:\n  go:\n    steps:\n{steps}"


@pytest.fixture
def toolchain(subject):
    """The fixture subject with a second workflow on the 1.25 line and one on 1.24, and the
    scan's inventory and Go toolchain declarations of it."""
    path, _ = subject
    (path / ".github/workflows/release.yml").write_text(workflow("1.25"))
    (path / ".github/workflows/lint.yml").write_text(workflow("1.24"))
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "workflows")
    found = [
        *INVENTORY,
        entry(CI_GO, ".github/workflows/ci.yml", 85, ecosystem="github-releases", current="1.25"),
        entry(RELEASE_GO, ".github/workflows/release.yml", 7, ecosystem="github-releases"),
        entry(LINT_GO, ".github/workflows/lint.yml", 7, ecosystem="github-releases"),
        entry(PROXY_GO, "proxy/go.mod", 3, ecosystem="golang-version", current="1.25.14"),
    ]
    found[0] = found[0] | {"current": "1.25-alpine"}
    found[-3] = found[-3] | {"current": "1.25"}
    found[-2] = found[-2] | {"current": "1.24"}
    scan = {
        "inventory": found,
        "consistency": [
            {
                "dependency": "Go toolchain",
                "compared": [GOLANG_IMAGE, CI_GO, RELEASE_GO, LINT_GO, PROXY_GO],
            }
        ],
    }
    return path, git(path, "rev-parse", "HEAD").strip(), found, derive.record_declarations(scan)


def fake_tidy(monkeypatch, **raised):
    """go mod tidy that only writes the go directive it is given for each module."""
    calls = []

    def tidy(image, workdir, checkout, env, *command):
        module = workdir.removeprefix("/src").strip("/") or "."
        calls.append((module, command))
        go_mod = checkout / module / "go.mod"
        text = go_mod.read_text()
        old = next(line for line in text.splitlines() if line.startswith("go "))
        go_mod.write_text(text.replace(old, f"go {raised[module.replace('/', '_')]}", 1))
        return ""

    monkeypatch.setattr("sdlc.apply.container", tidy)
    return calls


def test_a_go_raise_moves_the_declarations_of_the_old_line_and_nothing_else(toolchain, monkeypatch):
    path, base, found, toolchains = toolchain
    fake_tidy(monkeypatch, proxy="1.26.0")
    result = apply_unit(path, unit(X_NET_RAISE), found, base, toolchains=toolchains)

    assert isinstance(result, Applied), result
    raised = {"file": "proxy/go.mod", "from": "1.25.14", "to": "1.26.0"}
    assert result.derived == [
        {"dependency": GOLANG_IMAGE, "current": "1.25-alpine", "version": "1.26-alpine"}
        | {"raise": raised},
        {"dependency": CI_GO, "current": "1.25", "version": "1.26", "raise": raised},
        {"dependency": RELEASE_GO, "current": "1.25", "version": "1.26", "raise": raised},
    ]
    assert result.step["changed_files"] == [
        ".github/workflows/ci.yml",
        ".github/workflows/release.yml",
        "proxy/Dockerfile",
        "proxy/go.mod",
    ]
    assert changed_lines(path, base) == [
        "-          go-version: '1.25'",
        "+          go-version: '1.26'",
        "-          go-version: '1.25'",
        "+          go-version: '1.26'",
        "-FROM --platform=$BUILDPLATFORM docker.io/library/golang:1.25-alpine AS build",
        "+FROM --platform=$BUILDPLATFORM docker.io/library/golang:1.26-alpine AS build",
        "-go 1.25.14",
        "+go 1.26.0",
        "-\tgolang.org/x/net v0.58.0 // indirect",
        "+\tgolang.org/x/net v0.60.0 // indirect",
    ]
    # One applier step, whose targets are the unit's own; the comments are left alone.
    trailers = parse(git(path, "log", "-1", "--format=%B"))
    assert trailers["step"] == {"kind": "applier"}
    assert [t["dependency"] for t in trailers["targets"]] == [X_NET]
    assert "the 1.25 line" in (path / ".github/workflows/ci.yml").read_text()


def test_no_raise_derives_nothing(toolchain, monkeypatch):
    path, base, found, toolchains = toolchain
    fake_tidy(monkeypatch, proxy="1.25.14")
    result = apply_unit(path, unit(X_NET_RAISE), found, base, toolchains=toolchains)
    assert isinstance(result, Applied) and result.derived == []
    assert result.step["changed_files"] == ["proxy/go.mod"]


def test_a_target_that_moves_the_go_directive_derives_nothing(toolchain, monkeypatch):
    path, base, found, toolchains = toolchain
    fake_tidy(monkeypatch, proxy="1.26.0")
    result = apply_unit(
        path, unit(target(PROXY_GO, "1.25.14", "1.26.0")), found, base, toolchains=toolchains
    )
    assert isinstance(result, Applied) and result.derived == []


def test_a_derived_declaration_pinned_by_digest_stops_the_unit(toolchain, monkeypatch):
    path, base, found, toolchains = toolchain
    pinned = "golang:1.25-alpine@sha256:" + "a" * 64
    text = (path / "proxy/Dockerfile").read_text().replace("golang:1.25-alpine", pinned)
    (path / "proxy/Dockerfile").write_text(text)
    git(path, "commit", "--quiet", "-am", "pinned")
    base = git(path, "rev-parse", "HEAD").strip()
    fake_tidy(monkeypatch, proxy="1.26.0")

    result = apply_unit(path, unit(X_NET_RAISE), found, base, toolchains=toolchains)
    assert result == Stopped(
        NO_APPLIER_YET,
        {
            "detail": "derived from the go directive raise in proxy/go.mod: "
            f"{GOLANG_IMAGE} is pinned by digest on its line",
            "dependency": X_NET,
            "file": "proxy/Dockerfile",
            "line": 5,
        },
    )
    assert untouched(path, base)


def test_raises_to_different_lines_stop_the_unit(toolchain, monkeypatch):
    path, base, found, toolchains = toolchain
    (path / "tools").mkdir()
    (path / "tools/go.mod").write_text(
        "module example.com/tools\n\ngo 1.25.0\n\nrequire example.com/tool v1.0.0\n"
    )
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "tools")
    base = git(path, "rev-parse", "HEAD").strip()
    found = [*found, entry(TOOL, "tools/go.mod", 5, ecosystem="go")]
    calls = fake_tidy(monkeypatch, proxy="1.26.0", tools="1.27.0")

    result = apply_unit(
        path,
        unit(X_NET_RAISE, target(TOOL, "v1.0.0", "v1.1.0")),
        found,
        base,
        toolchains=toolchains,
    )
    assert [module for module, _ in calls] == ["proxy", "tools"]
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert result.stopped == {
        "detail": "the derived targets of the go directive raise can't be decided: the go "
        "directives are raised to different Go lines: proxy/go.mod to 1.26.0, tools/go.mod to "
        "1.27.0",
        "dependency": X_NET,
        "file": "proxy/go.mod",
    }
    assert untouched(path, base)


def test_a_derived_line_that_doesnt_hold_its_value_stops_the_unit(toolchain, monkeypatch):
    path, base, found, toolchains = toolchain
    # The scan recorded release.yml's go-version on line 7; the line moved since.
    (path / ".github/workflows/release.yml").write_text("# moved\n" + workflow("1.25"))
    git(path, "commit", "--quiet", "-am", "moved")
    base = git(path, "rev-parse", "HEAD").strip()
    fake_tidy(monkeypatch, proxy="1.26.0")

    result = apply_unit(path, unit(X_NET_RAISE), found, base, toolchains=toolchains)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert result.stopped["detail"].startswith("derived from the go directive raise in proxy/")
    assert result.stopped["file"] == ".github/workflows/release.yml"
    assert result.stopped["dependency"] == X_NET  # the target whose module was raised
    assert untouched(path, base)


@containers
def test_the_real_tidy_raise_moves_the_toolchain(toolchain):
    path, base, found, toolchains = toolchain
    result = apply_unit(path, unit(X_NET_RAISE), found, base, toolchains=toolchains)
    assert isinstance(result, Applied), result
    assert "go 1.26.0\n" in (path / "proxy/go.mod").read_text()
    assert [(d["dependency"], d["version"]) for d in result.derived] == [
        (GOLANG_IMAGE, "1.26-alpine"),
        (CI_GO, "1.26"),
        (RELEASE_GO, "1.26"),
    ]
    assert "go-version: '1.24'" in (path / ".github/workflows/lint.yml").read_text()


def test_a_toolchain_target_written_before_go_doesnt_hide_the_go_raise(small, monkeypatch):
    """Renovate names both version directives `go`: with toolchain written first, the target
    `gomod:go.mod:go` is the toolchain, and tidy's go raise still derives targets."""
    path, base = small(
        {
            "go.mod": b"module example.com/m\n\ntoolchain go1.25.1\ngo 1.25.0\n",
            "Dockerfile": b"FROM golang:1.25-alpine\n",
        }
    )
    found = [
        entry("gomod:go.mod:go", "go.mod", 3, ecosystem="golang-version", current="go1.25.1"),
        entry("dockerfile:Dockerfile:golang", "Dockerfile", 1, current="1.25-alpine"),
    ]
    toolchains = [derive.Declaration("dockerfile:Dockerfile:golang", "Dockerfile", "1.25-alpine")]
    fake_tidy(monkeypatch, **{".": "1.26.0"})
    result = apply_unit(
        path,
        unit(target("gomod:go.mod:go", "go1.25.1", "go1.25.2")),
        found,
        base,
        toolchains=toolchains,
    )
    assert isinstance(result, Applied), result
    assert [d["version"] for d in result.derived] == ["1.26-alpine"]
    assert (path / "Dockerfile").read_text() == "FROM golang:1.26-alpine\n"


def test_no_applier_wins_over_a_failing_derived_target(toolchain, monkeypatch):
    path, base, found, toolchains = toolchain
    # The image, which sorts first, is no longer on its recorded line, and release.yml's
    # go-version, which sorts last, is pinned to a commit on its line.
    dockerfile = path / "proxy/Dockerfile"
    dockerfile.write_text("# moved\n" + dockerfile.read_text())
    release = path / ".github/workflows/release.yml"
    release.write_text(release.read_text().replace("'1.25'", "'1.25' # " + "b" * 40))
    git(path, "commit", "--quiet", "-am", "moved and pinned")
    base = git(path, "rev-parse", "HEAD").strip()
    fake_tidy(monkeypatch, proxy="1.26.0")
    result = apply_unit(path, unit(X_NET_RAISE), found, base, toolchains=toolchains)
    assert isinstance(result, Stopped) and result.outcome == NO_APPLIER_YET, result
    assert result.stopped["file"] == ".github/workflows/release.yml"
    assert untouched(path, base)


def test_a_go_raise_whose_toolchain_declarations_are_unknown_stops_the_unit(toolchain, monkeypatch):
    path, base, found, _ = toolchain
    fake_tidy(monkeypatch, proxy="1.26.0")
    result = apply_unit(path, unit(X_NET_RAISE), found, base, toolchains=None)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert "couldn't be read in the commit it builds on" in result.stopped["detail"]
    assert result.stopped["dependency"] == X_NET
    assert untouched(path, base)
    # Without a raise, they aren't needed.
    fake_tidy(monkeypatch, proxy="1.25.14")
    assert isinstance(apply_unit(path, unit(X_NET_RAISE), found, base, toolchains=None), Applied)


@pytest.mark.parametrize(
    "go, setting",
    [("1.25.14", "local"), ("1.27.4", "local"), ("1.27.5", "go1.27.5"), ("1.28", "go1.28.0")],
)
def test_go_mod_tidy_runs_with_the_go_the_go_mod_asks_for(toolchain, monkeypatch, go, setting):
    # A base an earlier unit raised past the image's Go, as go-proxy raised it to 1.27.5.
    path, _, found, toolchains = toolchain
    go_mod = path / "proxy/go.mod"
    go_mod.write_text(go_mod.read_text().replace("go 1.25.14", f"go {go}", 1))
    git(path, "commit", "--quiet", "--all", "--allow-empty", "-m", "raised")
    base = git(path, "rev-parse", "HEAD").strip()
    found = [e | {"current": go} if e["id"] == PROXY_GO else e for e in found]
    settings = []

    def tidy(image, workdir, checkout, env, *command):
        settings.append(env["GOTOOLCHAIN"])
        return ""

    monkeypatch.setattr("sdlc.apply.container", tidy)
    result = apply_unit(path, unit(X_NET_RAISE), found, base, toolchains=toolchains)
    assert isinstance(result, Applied), result
    assert settings == [setting]


def test_a_go_directive_that_isnt_a_go_version_stops_go_mod_tidy(toolchain, monkeypatch):
    path, _, found, toolchains = toolchain
    go_mod = path / "proxy/go.mod"
    go_mod.write_text(go_mod.read_text().replace("go 1.25.14", "go 1.27.x", 1))
    git(path, "commit", "--quiet", "--all", "-m", "odd")
    base = git(path, "rev-parse", "HEAD").strip()
    monkeypatch.setattr("sdlc.apply.container", lambda *a: pytest.fail("ran go mod tidy"))
    result = apply_unit(path, unit(X_NET_RAISE), found, base, toolchains=toolchains)
    assert isinstance(result, Stopped) and result.outcome == "apply_failed"
    assert "isn't a Go version" in result.stopped["detail"]
    assert git(path, "status", "--porcelain") == ""


APPHOST_LOCK = "src/AppHost/packages.lock.json"
ASPIRE_HOSTING = f"locked:{APPHOST_LOCK}:Aspire.Hosting"
SDK_RAISE = {
    "dependency": "nuget:src/AppHost/AppHost.csproj:Aspire.AppHost.Sdk",
    "current": "13.5.4",
    "version": "13.6.5",
    "sets": [ASPIRE_HOSTING, f"locked:{APPHOST_LOCK}:Aspire.Hosting.AppHost"],
}
FORCED_RAISE = {
    "dependency": "nuget:Directory.Packages.props:Microsoft.Extensions.Http",
    "current": "10.0.12",
    "version": "10.0.14",
    "required_by": {
        "file": APPHOST_LOCK,
        "package": "Aspire.Hosting.AppHost",
        "version": "10.0.14",
    },
}


def test_an_sdk_raises_stop_names_the_first_target_it_sets():
    # The unit's targets are locked-only, so none of them is a line edit.
    where = {"file": "src/AppHost/AppHost.csproj", "line": 3}
    stop = _Stop(APPLY_FAILED, "no line to edit", SDK_RAISE, **where)
    assert _derived_stop(stop, SDK_RAISE, []).result.stopped == {
        "detail": f"derived from the MSBuild SDK raise for {ASPIRE_HOSTING}: no line to edit",
        "dependency": ASPIRE_HOSTING,
        **where,
    }


# The unit nuget-root of the subject at 33eb4ad: the Aspire SDK sets the Aspire packages, and its
# raise forces the central version of Microsoft.Extensions.Http up.
TRANSITIVE = Path(__file__).parents[1] / "fixtures/azure-egress-proxy/nuget-transitive/33eb4ad"
APPHOST = "src/AppHost/AppHost.csproj"
PROPS = "Directory.Packages.props"
SDK = SDK_RAISE["dependency"]
ASSETS = "src/AppHost/obj/project.assets.json"
ASPIRE = [
    target(f"locked:{APPHOST_LOCK}:{package}", "13.5.4", "13.6.5")
    for package in ("Aspire.Hosting.AppHost", "Aspire.Dashboard.Sdk.linux-x64", "Aspire.Hosting")
]
SETS = sorted(t["dependency"] for t in ASPIRE)
ASPIRE_SDK_RAISE = {"dependency": SDK, "current": "13.5.4", "version": "13.6.5", "sets": SETS}
TESTS_LOCK = "src/ControlPlane.Tests/packages.lock.json"
RESTORE = ("dotnet", "restore", "/src/AzureEgressProxy.slnx", "--force-evaluate")
NU1109 = json.loads((TRANSITIVE / "nu1109.project.assets.json").read_text())
# What restore writes after raising the SDK and Microsoft.Extensions.Http.
RAISED = {
    lock: (TRANSITIVE / "raised" / lock).read_bytes() for lock in (APPHOST_LOCK, TESTS_LOCK)
} | {ASSETS: b'{"version": 4, "logs": []}'}


def assets(*logs):
    """The AppHost's assets file with the given logs."""
    return {ASSETS: json.dumps(NU1109 | {"logs": list(logs)}).encode()}


def nu1109(**fields):
    """The log of NU1109 restore wrote after raising the SDK alone, with fields changed."""
    return NU1109["logs"][0] | fields


def downgrade(old, new):
    """NU1109's message, with a version or name in it changed."""
    return NU1109["logs"][0]["message"].replace(old, new)


# A lock file in which no package records a minimum for Microsoft.Extensions.Http.
NO_HTTP_LOCK = b'{"version": 2, "dependencies": {"net10.0": {}}}'
FAILS_WITH_NU1109 = (assets(nu1109()), "exit 1: error NU1109: Detected package downgrade")
RESTORED = (RAISED, None)


@pytest.fixture
def aspire(tmp_path):
    """A disposable checkout of the subject at 33eb4ad, whose restore output git ignores, its
    commit, and the scan's NuGet declarations of it: the AppHost's SDK and the central versions."""
    path = tmp_path / "subject"
    shutil.copytree(TRANSITIVE / "base", path)
    (path / ".gitignore").write_text("obj/\n")
    git(path, "init", "--quiet", "--initial-branch=main")
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "33eb4ad")
    git(path, "checkout", "--quiet", "-b", "sdlc/unit")
    found = [entry(SDK, APPHOST, 1, ecosystem="nuget", current="13.5.4")]
    for number, line in enumerate((path / PROPS).read_text().splitlines(), start=1):
        declared = re.search(r'<PackageVersion Include="([^"]+)" Version="([^"]+)"', line)
        if declared:
            name, version = declared.groups()
            found.append(entry(f"nuget:{PROPS}:{name}", PROPS, number, ecosystem="nuget"))
            found[-1]["current"] = version
    return path, git(path, "rev-parse", "HEAD").strip(), found


def fake_restore(monkeypatch, *runs):
    """dotnet restore whose nth call writes the files of the nth run into the checkout, then
    fails with its message, if it has one. Returns the calls."""
    calls = []

    def restore(image, workdir, checkout, env, *command):
        calls.append((image, workdir, env, command))
        written, failure = runs[len(calls) - 1]
        for name, data in written.items():
            (checkout / name).parent.mkdir(parents=True, exist_ok=True)
            (checkout / name).write_bytes(data)
        if failure:
            raise NativeError(failure)
        return ""

    monkeypatch.setattr("sdlc.nuget_apply.container", restore)
    return calls


def test_the_aspire_sdk_sets_the_aspire_packages(aspire, monkeypatch):
    path, base, found = aspire
    calls = fake_restore(monkeypatch, ({APPHOST_LOCK: RAISED[APPHOST_LOCK]}, None))
    result = apply_unit(path, unit(*ASPIRE), found, base)

    assert isinstance(result, Applied), result
    assert result.derived == [ASPIRE_SDK_RAISE]
    assert _valid(result.derived, "derived_targets")
    assert changed_lines(path, base)[:2] == [
        '-<Project Sdk="Aspire.AppHost.Sdk/13.5.4">',
        '+<Project Sdk="Aspire.AppHost.Sdk/13.6.5">',
    ]
    assert result.step["changed_files"] == [APPHOST, APPHOST_LOCK]
    assert [(image, workdir, command) for image, workdir, _, command in calls] == [
        (DOTNET_IMAGE, "/src", RESTORE)
    ]
    assert calls[0][2]["DOTNET_CLI_UI_LANGUAGE"] == "en"
    # One applier step, whose targets are the unit's own.
    trailers = parse(git(path, "log", "-1", "--format=%B"))
    assert sorted(t["dependency"] for t in trailers["targets"]) == SETS


def test_aspire_needs_a_newer_microsoft_extensions_http(aspire, monkeypatch):
    path, base, found = aspire
    calls = fake_restore(monkeypatch, FAILS_WITH_NU1109, RESTORED)
    result = apply_unit(path, unit(*ASPIRE), found, base)

    assert isinstance(result, Applied), result
    assert result.derived == [ASPIRE_SDK_RAISE, FORCED_RAISE]
    assert _valid(result.derived, "derived_targets")
    assert len(calls) == 2
    for file in (PROPS, APPHOST):
        assert (path / file).read_bytes() == (TRANSITIVE / "raised" / file).read_bytes()
    assert result.step["changed_files"] == sorted([PROPS, APPHOST, APPHOST_LOCK, TESTS_LOCK])
    assert not git(path, "status", "--porcelain")


@pytest.mark.parametrize(
    "runs, said",
    [
        (
            [
                (
                    assets(nu1109(code="NU1101", message="Unable to find package X.")),
                    "exit 1: NU1101",
                )
            ],
            "failed, and src/AppHost/obj/project.assets.json records an error other than "
            "NU1109: NU1101: exit 1: NU1101",
        ),
        (
            [FAILS_WITH_NU1109, FAILS_WITH_NU1109],
            "failed again after raising Microsoft.Extensions.Http to 10.0.14: exit 1",
        ),
        (
            [
                (
                    assets(
                        nu1109(
                            message="Detected package downgrade: Microsoft.Extensions.Http from "
                        )
                    ),
                    "x",
                )
            ],
            "doesn't read as its package's downgrade",
        ),
        (
            [(assets(nu1109(message=downgrade("10.0.14", "11.0.0"))), "x")],
            "restore needs Microsoft.Extensions.Http at 11.0.0, which isn't a raise from 10.0.12",
        ),
        (
            [(assets(nu1109(level="Warning")), "exit 1: error")],
            "src/AppHost/obj/project.assets.json records no error",
        ),
        ([({}, "exit 1")], f"{ASSETS} can't be read"),
        ([({ASSETS: b"{"}, "exit 1")], f"{ASSETS} isn't JSON"),
        ([({ASSETS: b'{"logs": {}}'}, "exit 1")], f"{ASSETS} has no list of logs"),
        (
            [(assets(nu1109(message=downgrade("10.0.12", "10.0.11"))), "x")],
            "restore says Microsoft.Extensions.Http is centrally defined at 10.0.11, not 10.0.12",
        ),
        (
            [(assets(nu1109(message=downgrade("Http", "Hosting"))), "x")],
            "doesn't read as its package's downgrade",
        ),
        (
            [
                (
                    assets(
                        nu1109(
                            libraryId="Aspire.Hosting",
                            message="Detected package downgrade: Aspire.Hosting from 13.6.5 to "
                            "centrally defined 13.5.4.",
                        )
                    ),
                    "x",
                )
            ],
            f"names Aspire.Hosting, which {PROPS} doesn't declare",
        ),
        (
            [
                (
                    assets(nu1109(), nu1109(message=downgrade("10.0.14", "10.0.13"))),
                    "x",
                )
            ],
            "restore asks Microsoft.Extensions.Http at 10.0.14 and 10.0.13",
        ),
        (
            [FAILS_WITH_NU1109, (RAISED | {APPHOST_LOCK: NO_HTTP_LOCK}, None)],
            "the highest minimum its SDK raises' locks record is none",
        ),
        (
            [FAILS_WITH_NU1109, (RAISED | {APPHOST_LOCK: b"{}"}, None)],
            "Microsoft.Extensions.Http in Directory.Packages.props was raised to 10.0.14, as "
            f"restore asked, and {APPHOST_LOCK} can't be read: it has no dependencies by framework",
        ),
        (
            [
                FAILS_WITH_NU1109,
                (RAISED | {APPHOST_LOCK: (TRANSITIVE / "base" / APPHOST_LOCK).read_bytes()}, None),
            ],
            f"the highest minimum its SDK raises' locks record is 10.0.11, in {APPHOST_LOCK}",
        ),
    ],
)
def test_restore_fails_for_another_reason(aspire, monkeypatch, runs, said):
    path, base, found = aspire
    calls = fake_restore(monkeypatch, *runs)
    result = apply_unit(path, unit(*ASPIRE), found, base)

    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED, result
    assert said in result.stopped["detail"]
    assert result.stopped["dependency"] == SETS[0]
    assert _valid(result.stopped, "stopped")
    assert len(calls) == len(runs)
    assert untouched(path, base)


def test_a_failing_restore_message_is_cut_to_what_the_record_holds(aspire, monkeypatch):
    path, base, found = aspire
    fake_restore(monkeypatch, (assets(nu1109(code="NU1101")), "exit 1: " + "x" * 2000))
    result = apply_unit(path, unit(*ASPIRE), found, base)
    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert _valid(result.stopped, "stopped")


def test_an_undecidable_unit_has_no_applier_yet_and_touches_nothing(aspire, monkeypatch):
    path, base, found = aspire
    monkeypatch.setattr("sdlc.nuget_apply.container", lambda *a: pytest.fail("ran restore"))
    targets = [*ASPIRE[:2], ASPIRE[2] | {"version": "13.6.4"}]
    result = apply_unit(path, unit(*targets), found, base)

    assert result == Stopped(
        NO_APPLIER_YET,
        {
            "detail": f"{SETS[0]} is set by Aspire.AppHost.Sdk with other targets, which "
            "move to different versions (13.6.4, 13.6.5)",
            "dependency": SETS[0],
        },
    )
    assert untouched(path, base)


CONTROLPLANE = "src/ControlPlane/ControlPlane.csproj"
CONTROLPLANE_TESTS = "src/ControlPlane.Tests/ControlPlane.Tests.csproj"
CONTROLPLANE_LOCK = "src/ControlPlane/packages.lock.json"
BCL_PACKAGE = "Microsoft.Bcl.Cryptography"
BCL = [
    target(f"locked:{lock}:{BCL_PACKAGE}", "10.0.2", "10.0.16")
    for lock in (TESTS_LOCK, CONTROLPLANE_LOCK)
]
# The targets are pinned by project, by path: ControlPlane.Tests sorts first.
BCL_IDS = [t["dependency"] for t in BCL]
MESSAGEPACK = target(f"locked:{APPHOST_LOCK}:MessagePack", "2.5.302", "2.5.303")
BCL_VERSION = '    <PackageVersion Include="Microsoft.Bcl.Cryptography" Version="10.0.16" />\n'


def pinned(*files):
    """The files as dotnet add and restore wrote them after the SDK step (`raised/`)."""
    return {file: (TRANSITIVE / "pinned" / file).read_bytes() for file in files}


def add(project):
    """dotnet add's command that pins Microsoft.Bcl.Cryptography in the project."""
    return ("dotnet", "add", f"/src/{project}", "package", "Microsoft.Bcl.Cryptography")


ADD = (*add(CONTROLPLANE), "--version", "10.0.16")
ADD_TESTS = (*add(CONTROLPLANE_TESTS), "--version", "10.0.16")
# What the two dotnet adds write after the SDK step, and the restore after them: the first adds
# the central version too.
PINNED = (
    (pinned(PROPS, CONTROLPLANE_TESTS, TESTS_LOCK), None),
    (pinned(CONTROLPLANE, CONTROLPLANE_LOCK), None),
    ({}, None),
)


def with_pin(props):
    """The central file with Bcl.Cryptography's version added in order, as dotnet add adds it."""
    http = props.index('    <PackageVersion Include="Microsoft.Extensions.Http"')
    return props[:http] + BCL_VERSION + props[http:]


def test_a_transitive_package_with_a_fix(aspire, monkeypatch):
    path, base, found = aspire
    first = pinned(CONTROLPLANE_TESTS, TESTS_LOCK) | {
        PROPS: with_pin((path / PROPS).read_text()).encode()
    }
    calls = fake_restore(monkeypatch, (first, None), *PINNED[1:])
    result = apply_unit(path, unit(*BCL), found, base)

    assert isinstance(result, Applied), result
    assert result.derived == []
    assert calls == [(DOTNET_IMAGE, "/src", nuget_apply.ENV, c) for c in (ADD_TESTS, ADD, RESTORE)]
    assert changed_lines(path, base)[:1] == ["+" + BCL_VERSION.rstrip("\n")]
    for project in (CONTROLPLANE, CONTROLPLANE_TESTS):
        assert (path / project).read_bytes() == pinned(project)[project]
    assert result.step["changed_files"] == sorted(
        [PROPS, CONTROLPLANE, CONTROLPLANE_LOCK, CONTROLPLANE_TESTS, TESTS_LOCK]
    )


@containers
def test_the_real_dotnet_add_pins_the_package_in_both_projects(aspire):
    path, base, found = aspire
    props = (path / PROPS).read_text()
    result = apply_unit(path, unit(*BCL), found, base)

    assert isinstance(result, Applied), result
    assert (path / PROPS).read_text() == with_pin(props)
    for project in (CONTROLPLANE, CONTROLPLANE_TESTS):
        assert (path / project).read_bytes() == pinned(project)[project]
    for lock in (CONTROLPLANE_LOCK, TESTS_LOCK):
        locked = json.loads((path / lock).read_text())["dependencies"]["net10.0"][BCL_PACKAGE]
        assert (locked["type"], locked["requested"], locked["resolved"]) == (
            "Direct",
            "[10.0.16, )",
            "10.0.16",
        )
    assert not git(path, "status", "--porcelain")


def test_the_sdk_raise_already_fixed_it(aspire, monkeypatch):
    path, base, found = aspire
    calls = fake_restore(monkeypatch, FAILS_WITH_NU1109, RESTORED)
    result = apply_unit(path, unit(*ASPIRE, MESSAGEPACK), found, base)

    assert isinstance(result, Applied), result
    assert [command for *_, command in calls] == [RESTORE, RESTORE]
    assert result.derived == [ASPIRE_SDK_RAISE, FORCED_RAISE]


def commit(path, edit):
    """Commit an edit of the checkout's files, as the base of the unit."""
    edit(path)
    git(path, "commit", "--quiet", "--allow-empty", "-am", "edited")
    return git(path, "rev-parse", "HEAD").strip()


def replace(file, old, new):
    def edit(path):
        (path / file).write_text((path / file).read_text().replace(old, new, 1))

    return edit


CPM = "    <ManagePackageVersionsCentrally>true</ManagePackageVersionsCentrally>\n"
HTTP_VERSION = '    <PackageVersion Include="Microsoft.Extensions.Http" '
REFERENCE = '    <PackageReference Include="xunit" />\n'
BCL_DECLARED = entry(f"nuget:{PROPS}:Microsoft.Bcl.Cryptography", PROPS, 28, current="10.0.2")


SAME = ("10.0.16", "10.0.16")
OWN_CPM = "    <ManagePackageVersionsCentrally>false</ManagePackageVersionsCentrally>\n"
PACKABLE = "    <IsPackable>false</IsPackable>\n"


@pytest.mark.parametrize(
    "edit, declared, versions, said",
    [
        (replace(PROPS, CPM, ""), [], SAME, f"{PROPS} doesn't set ManagePackageVersionsCentrally"),
        (
            replace(PROPS, CPM, CPM.replace(">true<", "> true <")),
            [],
            SAME,
            f"{PROPS} doesn't set ManagePackageVersionsCentrally",
        ),
        (
            lambda path: git(path, "rm", "--quiet", PROPS),
            "Directory.Build.props",
            SAME,
            f"which no {PROPS} governs, so it isn't under central management",
        ),
        (
            lambda path: git(path, "rm", "--quiet", PROPS),
            [],
            SAME,
            f"{PROPS}, which the inventory declares, isn't in the commit",
        ),
        (
            replace(PROPS, "<Project>", "<!DOCTYPE p>\n<Project>"),
            [],
            SAME,
            f"{PROPS} or the project can't be read safely: a DTD or an entity declaration",
        ),
        (
            replace(PROPS, HTTP_VERSION, BCL_VERSION.replace("10.0.16", "10.0.2") + HTTP_VERSION),
            [],
            SAME,
            f"{PROPS} already gives Microsoft.Bcl.Cryptography a version",
        ),
        (
            replace(CONTROLPLANE_TESTS, PACKABLE, PACKABLE + OWN_CPM),
            [],
            SAME,
            "which sets ManagePackageVersionsCentrally itself",
        ),
        (
            replace(
                CONTROLPLANE_TESTS,
                REFERENCE,
                REFERENCE + '    <PackageReference Update="*" PrivateAssets="all" />\n',
            ),
            [],
            SAME,
            "which may reference Microsoft.Bcl.Cryptography already",
        ),
        (
            replace(PROPS, HTTP_VERSION, BCL_VERSION.replace("10.0.16", "10.0.2") + HTTP_VERSION),
            [BCL_DECLARED],
            SAME,
            f"is named by a declaration for {CONTROLPLANE_TESTS}, but {TESTS_LOCK} locks it as "
            "Transitive",
        ),
        (
            lambda path: None,
            [],
            ("10.0.16", "10.0.17"),
            f"Microsoft.Bcl.Cryptography is pinned at 10.0.16, 10.0.17 under {PROPS}",
        ),
        (
            lambda path: None,
            [],
            ("v10.0.16", "v10.0.16"),
            f"'{BCL_PACKAGE}' at 'v10.0.16' isn't a package and version the applier pins",
        ),
    ],
)
def test_a_pin_the_applier_cant_add_has_no_applier_yet(
    aspire, monkeypatch, edit, declared, versions, said
):
    path, _, found = aspire
    base = commit(path, edit)
    if isinstance(declared, str):
        # The versions the central file gave, declared in another file the projects import.
        moved = {"file": declared, "line": 1}
        found = [e if e["id"] == SDK else e | {"location": moved} for e in found]
    else:
        found = [*found, *declared]
    monkeypatch.setattr("sdlc.nuget_apply.container", lambda *a: pytest.fail("ran dotnet"))
    targets = [t | {"version": v} for t, v in zip(BCL, versions, strict=True)]
    result = apply_unit(path, unit(*targets), found, base)

    assert isinstance(result, Stopped) and result.outcome == NO_APPLIER_YET, result
    assert said in result.stopped["detail"]
    assert result.stopped["dependency"] == BCL_IDS[0]
    assert untouched(path, base)


def test_a_package_that_doesnt_look_like_one_never_reaches_dotnet_add(aspire, monkeypatch):
    path, _, found = aspire

    def lock_it(path):
        data = json.loads((path / CONTROLPLANE_LOCK).read_text())
        package = {"type": "Transitive", "resolved": "1.0.0", "contentHash": "x"}
        data["dependencies"]["net10.0"]["--source=x"] = package
        (path / CONTROLPLANE_LOCK).write_text(json.dumps(data))

    base = commit(path, lock_it)
    monkeypatch.setattr("sdlc.nuget_apply.container", lambda *a: pytest.fail("ran dotnet"))
    odd = target(f"locked:{CONTROLPLANE_LOCK}:--source=x", "1.0.0", "1.0.1")
    result = apply_unit(path, unit(odd), found, base)

    assert isinstance(result, Stopped) and result.outcome == NO_APPLIER_YET, result
    assert "'--source=x' at '1.0.1' isn't a package and version" in result.stopped["detail"]
    assert untouched(path, base)


def cut(lock, package, version=None):
    """The lock file without the package, or with it resolved at another version."""
    data = json.loads(lock)
    packages = data["dependencies"]["net10.0"]
    if version is None:
        del packages[package]
    else:
        packages[package]["resolved"] = version
    return json.dumps(data).encode()


AFTER_SDK_STEP = [FAILS_WITH_NU1109, RESTORED]


@pytest.mark.parametrize(
    "runs, version, said, file",
    [
        (
            [({}, "exit 1: error NU1101: Unable to find package")],
            "10.0.16",
            f"dotnet add {CONTROLPLANE_TESTS} package {BCL_PACKAGE} --version 10.0.16 failed: "
            "exit 1: error NU1101: Unable to find package",
            CONTROLPLANE_TESTS,
        ),
        (
            [*PINNED[:2], ({}, "exit 1: boom")],
            "10.0.16",
            "dotnet restore AzureEgressProxy.slnx failed: exit 1: boom",
            CONTROLPLANE_TESTS,
        ),
        (
            [
                *AFTER_SDK_STEP[:1],
                (RESTORED[0] | {TESTS_LOCK: cut(RAISED[TESTS_LOCK], BCL_PACKAGE)}, None),
            ],
            "10.0.16",
            f"{TESTS_LOCK} no longer locks {BCL_PACKAGE}",
            TESTS_LOCK,
        ),
        (
            [
                *AFTER_SDK_STEP[:1],
                (RESTORED[0] | {TESTS_LOCK: cut(RAISED[TESTS_LOCK], BCL_PACKAGE, "11.0.0")}, None),
            ],
            "10.0.16",
            f"locks {BCL_PACKAGE} at 11.0.0, which isn't a version in the major of its target "
            "10.0.16 or a lower one",
            TESTS_LOCK,
        ),
        (
            [
                *AFTER_SDK_STEP[:1],
                (RESTORED[0] | {TESTS_LOCK: cut(RAISED[TESTS_LOCK], BCL_PACKAGE, "latest")}, None),
            ],
            "10.0.16",
            f"locks {BCL_PACKAGE} at latest, which isn't a version in the major of its target",
            TESTS_LOCK,
        ),
    ],
)
def test_a_pin_that_fails_fails_the_unit_and_changes_nothing(
    aspire, monkeypatch, runs, version, said, file
):
    path, base, found = aspire
    calls = fake_restore(monkeypatch, *runs)
    targets = [t | {"version": version} for t in BCL]
    sdk_step = [*ASPIRE] if runs[:1] == AFTER_SDK_STEP[:1] else []
    result = apply_unit(path, unit(*sdk_step, *targets), found, base)

    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED, result
    assert said in result.stopped["detail"]
    assert (result.stopped["dependency"], result.stopped["file"]) == (BCL_IDS[0], file)
    assert _valid(result.stopped, "stopped")
    assert len(calls) == len(runs)
    assert untouched(path, base)


def test_a_target_its_lock_file_resolves_in_a_lower_major_is_pinned(aspire, monkeypatch):
    path, _, found = aspire

    def locking(version):
        data = json.loads((path / CONTROLPLANE_LOCK).read_text())
        package = {"type": "Transitive", "resolved": version, "contentHash": "x"}
        data["dependencies"]["net10.0"]["YamlDotNet"] = package
        return json.dumps(data)

    base = commit(path, lambda path: (path / CONTROLPLANE_LOCK).write_text(locking("16.3.0")))
    calls = fake_restore(
        monkeypatch, ({CONTROLPLANE_LOCK: locking("18.1.2").encode()}, None), ({}, None)
    )
    yaml = target(f"locked:{CONTROLPLANE_LOCK}:YamlDotNet", "16.3.0", "18.1.2", "major")
    result = apply_unit(path, unit(yaml), found, base)

    assert isinstance(result, Applied), result
    added = ("dotnet", "add", f"/src/{CONTROLPLANE}", "package", "YamlDotNet")
    assert [command for *_, command in calls] == [(*added, "--version", "18.1.2"), RESTORE]


def test_lock_drift_is_reached_by_restore(aspire, monkeypatch):
    path, base, found = aspire
    calls = fake_restore(monkeypatch, ({APPHOST_LOCK: RAISED[APPHOST_LOCK]}, None))
    drift = target(f"locked:{APPHOST_LOCK}:Microsoft.Extensions.Http", "10.0.12", "10.0.14")
    result = apply_unit(path, unit(drift), found, base)

    assert isinstance(result, Applied), result
    assert result.derived == []
    assert [command for *_, command in calls] == [RESTORE]
    assert result.step["changed_files"] == [APPHOST_LOCK]


@pytest.mark.parametrize("failure", [None, "exit 1: boom"])
def test_a_line_target_restores_as_before(subject, monkeypatch, failure):
    path, base = subject
    # An NU1109 in the assets file is restore's to report: only an SDK raise reads it.
    written = {"src/EgressProxy.Client/obj/project.assets.json": json.dumps(NU1109).encode()}
    calls = fake_restore(monkeypatch, (written, failure))
    result = apply_unit(path, unit(target(HTTP, "10.0.12", "10.0.13", "patch")), INVENTORY, base)

    assert calls == [(DOTNET_IMAGE, "/src", nuget_apply.ENV, RESTORE)]
    if failure is None:
        assert isinstance(result, Applied) and result.derived == [], result
        assert result.step["changed_files"] == ["Directory.Packages.props"]
    else:
        assert result == Stopped(
            APPLY_FAILED,
            {
                "detail": "dotnet restore AzureEgressProxy.slnx failed: exit 1: boom",
                "dependency": HTTP,
                "file": "Directory.Packages.props",
                "line": 24,
            },
        )
        assert untouched(path, base)


@pytest.mark.parametrize(
    "moved, runs, file, line",
    [
        # The scan's line of the SDK, or of the central version its raise forces, moved since.
        (SDK, [], APPHOST, 2),
        (
            "nuget:Directory.Packages.props:Microsoft.Extensions.Http",
            [FAILS_WITH_NU1109],
            PROPS,
            27,
        ),
    ],
)
def test_a_derived_line_that_moved_stops_the_unit_behind_the_sdk_raise(
    aspire, monkeypatch, moved, runs, file, line
):
    path, base, found = aspire
    found = [
        e | {"location": {"file": file, "line": line}} if e["id"] == moved else e for e in found
    ]
    calls = fake_restore(monkeypatch, *runs)
    result = apply_unit(path, unit(*ASPIRE), found, base)

    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED, result
    name = moved.rpartition(":")[2]
    assert result.stopped == {
        "detail": f"derived from the MSBuild SDK raise for {SETS[0]}: line {line} of {file} "
        f"doesn't name {name}",
        "dependency": SETS[0],
        "file": file,
        "line": line,
    }
    assert len(calls) == len(runs)
    assert untouched(path, base)


def test_a_lock_file_the_plan_cant_read_leaves_the_unit_without_an_applier(aspire, monkeypatch):
    path, _, found = aspire
    (path / APPHOST_LOCK).write_text("{")
    git(path, "commit", "--quiet", "-am", "broken")
    base = git(path, "rev-parse", "HEAD").strip()
    monkeypatch.setattr("sdlc.nuget_apply.container", lambda *a: pytest.fail("ran restore"))
    result = apply_unit(path, unit(*ASPIRE), found, base)

    assert isinstance(result, Stopped) and result.outcome == NO_APPLIER_YET
    assert result.stopped["detail"].startswith(f"{APPHOST_LOCK} can't be read: ")
    assert result.stopped["dependency"] == SETS[0]
    assert untouched(path, base)


def test_lock_drift_of_a_central_version_is_reached_by_restore(subject, monkeypatch):
    path, base = subject
    lock = "src/EgressProxy.Client/packages.lock.json"
    text = (path / lock).read_text().replace('"resolved": "1.53.0"', '"resolved": "1.62.0"')
    calls = fake_restore(monkeypatch, ({lock: text.encode()}, None))
    result = apply_unit(path, unit(target(LOCKED, "1.53.0", "1.62.0")), INVENTORY, base)

    assert isinstance(result, Applied), result
    assert [command for *_, command in calls] == [RESTORE]
    assert result.step["changed_files"] == [lock]


@pytest.mark.parametrize(
    "dependency, file",
    [
        ("locked:proxy/go.sum:golang.org/x/text", "proxy/go.sum"),
        (f"{LOCKED}#2", "src/EgressProxy.Client/packages.lock.json"),
    ],
)
def test_a_locked_target_of_no_nuget_lock_file_has_no_declaration_line(
    subject, monkeypatch, dependency, file
):
    path, base = subject
    monkeypatch.setattr("sdlc.nuget_apply.container", lambda *a: pytest.fail("ran restore"))
    found = [*INVENTORY, entry(dependency, file, origin="locked")]
    result = apply_unit(path, unit(target(dependency, "1.0.0", "1.1.0")), found, base)

    assert isinstance(result, Stopped) and result.outcome == NO_APPLIER_YET
    assert result.stopped["detail"] == f"{dependency} has no declaration line"
    assert untouched(path, base)


def test_the_check_accepts_what_the_applier_made(aspire, monkeypatch):
    """The unit nuget-root: the SDK raise, the central raise it forces, MessagePack, which it
    lifts past its plan, and the pin of Microsoft.Bcl.Cryptography in two projects."""
    path, base, found = aspire
    targets = [*ASPIRE, MESSAGEPACK, *BCL]
    calls = fake_restore(monkeypatch, *AFTER_SDK_STEP, *PINNED)
    applied = apply_unit(path, unit(*targets), found, base)
    assert isinstance(applied, Applied), applied
    assert [command for *_, command in calls] == [RESTORE, RESTORE, ADD_TESTS, ADD, RESTORE]
    assert (path / PROPS).read_bytes() == pinned(PROPS)[PROPS]

    monkeypatch.setattr(renovate, "run", nuget_extract)
    result = check(path, base, targets, None)
    assert result["result"] == "passed", result["failures"]
    assert result["derived_targets"] == applied.derived
    assert result["pins"] == [
        {
            "dependency": f"nuget:{PROPS}:{BCL_PACKAGE}",
            "version": "10.0.16",
            "projects": [CONTROLPLANE_TESTS, CONTROLPLANE],
            "central": PROPS,
        }
    ]
    assert [r["dependency"] for r in result["raised_targets"]] == [MESSAGEPACK["dependency"]]
    assert result["needs_review"]


def test_a_failure_with_a_line_target_and_an_sdk_raise_names_the_sdk_raise(aspire, monkeypatch):
    path, base, found = aspire
    fake_restore(monkeypatch, (assets(nu1109(code="NU1101")), "exit 1: NU1101"))
    azure_core = target(f"nuget:{PROPS}:Azure.Core", "1.62.0", "1.63.0")
    result = apply_unit(path, unit(azure_core, *ASPIRE), found, base)

    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert (result.stopped["dependency"], result.stopped["file"]) == (SETS[0], APPHOST)
    assert result.stopped["line"] == 1
    assert untouched(path, base)


def test_a_runtime_that_cant_start_fails_restore(aspire, monkeypatch):
    path, base, found = aspire

    def missing(*args):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr("sdlc.nuget_apply.container", missing)
    result = apply_unit(path, unit(*ASPIRE), found, base)
    assert result == Stopped(
        APPLY_FAILED,
        {
            "detail": "dotnet restore AzureEgressProxy.slnx couldn't start: No such file or "
            "directory",
            "dependency": SETS[0],
            "file": APPHOST,
            "line": 1,
        },
    )
    assert untouched(path, base)


def test_an_nu1109_in_a_project_without_a_central_file_fails(aspire, monkeypatch):
    path, _, found = aspire
    git(path, "rm", "--quiet", PROPS)
    git(path, "commit", "--quiet", "-m", "no central file")
    base = git(path, "rev-parse", "HEAD").strip()
    fake_restore(monkeypatch, FAILS_WITH_NU1109)
    result = apply_unit(path, unit(*ASPIRE), [e for e in found if e["id"] == SDK], base)

    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert (
        f"an NU1109 in {ASSETS} names Microsoft.Extensions.Http, and no central file governs "
        f"{APPHOST}"
    ) in result.stopped["detail"]
    assert untouched(path, base)


def test_a_central_target_below_what_the_sdk_raise_needs_fails(aspire, monkeypatch):
    path, base, found = aspire
    message = downgrade("centrally defined 10.0.12", "centrally defined 10.0.13")
    fake_restore(monkeypatch, (assets(nu1109(message=message)), "exit 1: NU1109"))
    http = target(f"nuget:{PROPS}:Microsoft.Extensions.Http", "10.0.12", "10.0.13")
    result = apply_unit(path, unit(http, *ASPIRE), found, base)

    assert isinstance(result, Stopped) and result.outcome == APPLY_FAILED
    assert (
        "restore says Microsoft.Extensions.Http is centrally defined at 10.0.13, not 10.0.12"
        in result.stopped["detail"]
    )
    assert untouched(path, base)


def test_two_sdk_raises_force_one_central_raise(aspire, monkeypatch):
    """A second AppHost, like the first: both restores ask for the same Http, which follows the
    first SDK raise, and requires it of the first lock file by path."""
    path, _, found = aspire
    second = "src/Second"
    for name in ("AppHost.csproj", "packages.lock.json"):
        (path / second).mkdir(exist_ok=True)
        shutil.copy(path / "src/AppHost" / name, path / second / name.replace("AppHost", "Second"))
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "second")
    base = git(path, "rev-parse", "HEAD").strip()
    second_sdk = f"nuget:{second}/Second.csproj:Aspire.AppHost.Sdk"
    found = [*found, entry(second_sdk, f"{second}/Second.csproj", 1, current="13.5.4")]
    second_targets = [
        t | {"dependency": t["dependency"].replace("src/AppHost", second)} for t in ASPIRE
    ]
    second_assets = f"{second}/obj/project.assets.json"
    failing = (assets(nu1109()) | {second_assets: assets(nu1109())[ASSETS]}, "exit 1: NU1109")
    restored = RAISED | {
        f"{second}/packages.lock.json": RAISED[APPHOST_LOCK],
        second_assets: RAISED[ASSETS],
    }
    calls = fake_restore(monkeypatch, failing, (restored, None))
    result = apply_unit(path, unit(*ASPIRE, *second_targets), found, base)

    assert isinstance(result, Applied), result
    second_raise = ASPIRE_SDK_RAISE | {
        "dependency": second_sdk,
        "sets": sorted(t["dependency"] for t in second_targets),
    }
    assert result.derived == [ASPIRE_SDK_RAISE, second_raise, FORCED_RAISE]
    assert len(calls) == 2
