"""Where the agent may write (design decision 15), on the subject's scan at e93d706 and a fixture
copy of the subject at 064aa09."""

import copy
import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from sdlc import agent, footprint
from sdlc.footprint import Footprint
from sdlc.policy import Policy
from sdlc.selection import select
from sdlc.verify_policy import NO_POLICY, load_trial

ROOT = Path(__file__).parents[1]
SCAN = json.loads(
    (ROOT / "fixtures/azure-egress-proxy/runs/e93d706-20261213T071159Z/record.json").read_text()
)
TRIAL = load_trial(ROOT / "policies" / "azure-egress-proxy.verify.json5")
SELECTED = select(copy.deepcopy(SCAN), Policy(SCAN["policy"], "{}", "{}"), date(2026, 12, 13))[
    "units"
]
GO_PROXY, NUGET_ROOT = SELECTED
GO_FOOTPRINT = footprint.of_units([GO_PROXY], SCAN, TRIAL)
PORTAL_TESTS = "nuget:src/Portal.Tests/Portal.Tests.csproj:xunit"


def test_the_units_are_the_go_and_nuget_units_of_e93d706():
    assert GO_PROXY["name"] == "go-proxy" and NUGET_ROOT["name"] == "nuget-root"


@pytest.mark.parametrize(
    "path",
    [
        "proxy/go.mod",
        "proxy/go.sum",
        "proxy/Dockerfile",
        ".github/workflows/ci.yml",
        ".github/workflows/release.yml",
        "proxy/server.go",
        "proxy/internal/config/config.go",
    ],
)
def test_go_proxy_may_change_its_module_and_the_go_toolchains_declarations(path):
    assert GO_FOOTPRINT.allows(path)


@pytest.mark.parametrize(
    "path",
    [
        "src/ControlPlane/Program.cs",
        "cmd/tool/main.go",
        "proxy/README.md",
        "proxy/Makefile",
        "proxy/vendor/modules.txt",
        "proxy/go.work",
        "src/ControlPlane/packages.lock.json",
        ".github/workflows/deploy.yml",
        "mock-idp/Dockerfile",
        "README.md",
        "../proxy/server.go",
        "proxy/../src/x.cs",
        "./proxy/server.go",
    ],
)
def test_go_proxy_may_change_nothing_else(path):
    assert not GO_FOOTPRINT.allows(path)
    assert GO_FOOTPRINT.refused([path]) == [(path, "outside")]


@pytest.mark.parametrize(
    "path",
    [
        "proxy/config_test.go",
        "proxy/testdata/allowlist.json",
        "proxy/internal/testdata/x.go",
        "src/ControlPlane.Tests/ApiTests.cs",
        "src/ControlPlane.tests/ApiTests.cs",
        "test/e2e/main.go",
        "scripts/ci/check-go-toolchain.py",
        ".github/update-verify.json5",
    ],
)
def test_protected_paths_are_refused_for_any_unit(path):
    for unit in (GO_PROXY, NUGET_ROOT):
        found = footprint.of_units([unit], SCAN, TRIAL)
        assert found.protected(path) and not found.allows(path)
        assert found.refused([path]) == [(path, "protected")]
    wide = Footprint(under=((".", ""),), checks=frozenset(footprint.check_paths(TRIAL)))
    assert not wide.allows(path)


def test_a_test_projects_target_line_and_its_lock_file_may_change():
    unit = {
        "targets": [{"dependency": PORTAL_TESTS, "current": "2.9.2", "version": "2.9.3"}],
        "scopes": [{"ecosystem": "nuget", "directory": "."}],
    }
    found = footprint.of_units([unit], SCAN, TRIAL)
    assert found.allows("src/Portal.Tests/Portal.Tests.csproj")
    assert found.allows("src/Portal.Tests/packages.lock.json")
    assert not found.allows("src/Portal.Tests/PortalTests.cs")
    assert not found.allows("src/ControlPlane.Tests/ControlPlane.Tests.csproj")
    assert found.allows("src/Portal/Pages/Index.cs")


def test_nuget_root_may_change_source_and_lock_files_but_not_go():
    found = footprint.of_units([NUGET_ROOT], SCAN, TRIAL)
    assert found.allows("src/AppHost/packages.lock.json")
    assert found.allows("src/AppHost/Program.cs")
    assert not found.allows("proxy/server.go")
    assert not found.allows("proxy/go.sum")
    assert not found.allows(".github/workflows/ci.yml")


def test_a_batch_unit_without_a_scope_may_change_only_its_declarations():
    batch = {
        "targets": [
            {
                "dependency": "dockerfile:proxy/Dockerfile:gcr.io/distroless/static-debian12",
                "current": "nonroot",
                "version": "latest",
            }
        ],
        "scopes": [],
    }
    found = footprint.of_units([batch], SCAN, TRIAL)
    assert found.allows("proxy/Dockerfile")
    for path in ("proxy/go.sum", "proxy/server.go", "src/AppHost/packages.lock.json"):
        assert not found.allows(path)


def test_an_integration_repair_may_change_the_source_of_any_unit_below_it():
    found = footprint.of_units([GO_PROXY, NUGET_ROOT], SCAN, TRIAL)
    for path in ("proxy/server.go", "src/AppHost/Program.cs", "proxy/go.sum"):
        assert found.allows(path)
    for path in ("README.md", "proxy/config_test.go", "scripts/ci/check-go-toolchain.py"):
        assert not found.allows(path)


def test_a_derived_targets_file_is_in_the_footprint():
    unit = {"targets": [GO_PROXY["targets"][0]], "scopes": []}
    derived = [{"dependency": "github-actions:.github/workflows/release.yml:go"}]
    assert not footprint.of_units([unit], SCAN, TRIAL).allows(".github/workflows/release.yml")
    assert footprint.of_units([unit], SCAN, TRIAL, derived).allows(".github/workflows/release.yml")


def test_the_files_a_check_names_are_protected_relative_to_its_directory():
    from sdlc.verify_policy import VerifyPolicy, parse

    checks = parse(
        b'{checks: [{name: "c", directory: "proxy", paths: ["**"],'
        b' run: ["python3", "tools/lint.py", "--config=lint.toml", "-v", "/usr/bin/x"]}]}',
        "t",
    )
    found = footprint.check_paths(VerifyPolicy({"source": "trial"}, checks))
    assert found == {"proxy/python3", "proxy/tools/lint.py", "proxy/lint.toml"}
    assert footprint.check_paths(NO_POLICY) == set()


# Through the copy-back, on a fixture copy of the subject


@pytest.fixture
def subject(tmp_path):
    from test_agent import git

    path = tmp_path / "subject"
    shutil.copytree(ROOT / "fixtures/azure-egress-proxy/checkout/064aa09", path)
    (path / "proxy" / "server.go").write_text("package main\n")
    git(path, "init", "--quiet", "--initial-branch=main")
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "base")
    return path


def give(subject, edit, found=GO_FOOTPRINT):
    """The go-proxy unit given to a fake agent that edits the workspace, in the copy of the
    subject: its workflow target on the line the fixture has it on."""
    from test_agent import TOKEN, Fake, git

    inventory = copy.deepcopy(SCAN["inventory"])
    for entry in inventory:
        if entry["id"] == "github-actions:.github/workflows/ci.yml:go":
            entry["location"]["line"] = 85
    base = git(subject, "rev-parse", "HEAD")
    return agent.apply_unit(
        subject, GO_PROXY, inventory, base, token=TOKEN, footprint=found, runner=Fake(edit)
    )


def replace(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


def test_go_proxys_change_is_taken_back(subject):
    def edit(work):
        replace(work / "proxy/go.mod", "go 1.25.14", "go 1.27.5")
        (work / "proxy/go.sum").write_text((work / "proxy/go.sum").read_text() + "\n")
        replace(work / "proxy/Dockerfile", "golang:1.25-alpine", "golang:1.27-alpine")
        replace(work / ".github/workflows/ci.yml", "go-version: '1.25'", "go-version: '1.27'")
        (work / "proxy/server.go").write_text("package main\n\nfunc main() {}\n")

    made = give(subject, edit)
    assert isinstance(made, agent.Applied), made
    assert made.step["changed_files"] == [
        ".github/workflows/ci.yml",
        "proxy/Dockerfile",
        "proxy/go.mod",
        "proxy/go.sum",
        "proxy/server.go",
    ]


@pytest.mark.parametrize(
    ("path", "why"),
    [
        ("src/EgressProxy.Client/Client.cs", "outside the unit's footprint"),
        ("tools/main.go", "outside the unit's footprint"),
        ("proxy/config_test.go", "a protected path"),
        ("proxy/imports_test.go", "a protected path"),
        ("proxy/testdata/x.json", "a protected path"),
        ("src/ControlPlane.Tests/ApiTests.cs", "a protected path"),
        ("scripts/ci/check-go-toolchain.py", "a protected path"),
        (".github/update-verify.json5", "a protected path"),
    ],
)
def test_a_write_outside_or_to_a_protected_path_refuses_the_unit(subject, path, why):
    from test_agent import git

    base = git(subject, "rev-parse", "HEAD")

    def edit(work):
        replace(work / "proxy/go.mod", "go 1.25.14", "go 1.27.5")
        target = work / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((target.read_text() if target.exists() else "") + "// changed\n")

    made = give(subject, edit)
    assert isinstance(made, agent.Refused) and made.step["failed"] == "refused"
    assert made.stopped.stopped["detail"].endswith(f"{why}: {path}")
    assert git(subject, "rev-parse", "HEAD") == base
    assert git(subject, "status", "--porcelain") == ""


def test_a_removed_protected_file_refuses_the_unit(subject):
    def edit(work):
        replace(work / "proxy/go.mod", "go 1.25.14", "go 1.27.5")
        (work / "proxy/imports_test.go").unlink()

    made = give(subject, edit)
    assert isinstance(made, agent.Refused)
    assert made.stopped.stopped["detail"].endswith("a protected path: proxy/imports_test.go")
