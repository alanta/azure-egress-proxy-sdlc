"""Where the agent may write (design decision 15), on the subject's scan at e93d706 and a fixture
copy of the subject at 064aa09."""

import copy
import hashlib
import json
import re
import shutil
from datetime import date
from pathlib import Path

import pytest

from sdlc import agent, footprint, msbuild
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
    wide = Footprint(under=((".", "", ()),), checks=frozenset(footprint.check_paths(TRIAL)))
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


def give(subject, edit, found=GO_FOOTPRINT, runner=None, unit=GO_PROXY, base=None, entries=()):
    """The go-proxy unit given to a fake agent that edits the workspace, in the copy of the
    subject: its workflow target on the line the fixture has it on."""
    from test_agent import TOKEN, Fake, git

    inventory = copy.deepcopy(SCAN["inventory"])
    for entry in inventory:
        if entry["id"] == "github-actions:.github/workflows/ci.yml:go":
            entry["location"]["line"] = 85
    inventory += entries
    base = base or git(subject, "rev-parse", "HEAD")
    return agent.apply_unit(
        subject,
        unit,
        inventory,
        base,
        token=TOKEN,
        footprint=found,
        policy=TRIAL,
        runner=runner or Fake(edit),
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
    detail = made.stopped.stopped["detail"]
    if git(subject, "ls-files", "--", path):
        assert detail.endswith(f"{why}: {path}")
    else:  # a name the agent chose is named only by the base's directory it is in
        assert f"{why}: a file the agent added" in detail
        assert path.rsplit("/", 1)[-1] not in detail
    assert git(subject, "rev-parse", "HEAD") == base
    assert git(subject, "status", "--porcelain") == ""


def test_a_removed_protected_file_refuses_the_unit(subject):
    def edit(work):
        replace(work / "proxy/go.mod", "go 1.25.14", "go 1.27.5")
        (work / "proxy/imports_test.go").unlink()

    made = give(subject, edit)
    assert isinstance(made, agent.Refused)
    assert made.stopped.stopped["detail"].endswith("a protected path: proxy/imports_test.go")


def test_a_nested_module_and_vendored_code_are_apart_from_the_scope():
    scan = copy.deepcopy(SCAN)
    scan["inventory"].append(
        {
            "id": "gomod:proxy/tools/go.mod:example.com/x",
            "ecosystem": "go",
            "name": "example.com/x",
            "current": "v1.0.0",
            "origin": "declared",
            "location": {"file": "proxy/tools/go.mod", "line": 5},
        }
    )
    found = footprint.of_units([GO_PROXY], scan, TRIAL)
    assert found.allows("proxy/server.go")
    for path in ("proxy/tools/x.go", "proxy/tools/go.sum", "proxy/vendor/github.com/x/y.go"):
        assert not found.allows(path)


@pytest.mark.parametrize(
    "path",
    [
        "proxy/x.GO",
        "src/x.c\u017f",  # a long s, which folds to s
        "src/AppHost/package\u017f.lock.j\u017fon",
        "src/x.c\u212a",  # a Kelvin sign, whose lower case is k
    ],
)
def test_an_ending_or_lock_name_matches_only_in_ascii_case(path):
    found = footprint.of_units([GO_PROXY, NUGET_ROOT], SCAN, TRIAL)
    assert not found.allows(path)
    assert found.allows("src/AppHost/Program.CS")
    assert found.allows("src/AppHost/Packages.Lock.json")


@pytest.mark.parametrize("path", ["proxy/TestData/x.go", "proxy/config_TEST.go"])
def test_test_files_are_protected_in_any_case(path):
    assert GO_FOOTPRINT.protected(path)


def test_everything_below_a_directory_a_check_names_is_protected():
    from sdlc.verify_policy import VerifyPolicy, parse

    checks = parse(
        b'{checks: [{name: "c", paths: ["**"], run: ["go", "run", "./tools/checker"]}]}', "t"
    )
    found = footprint.of_units(
        [{"targets": [], "scopes": [{"ecosystem": "go", "directory": "."}]}],
        SCAN,
        VerifyPolicy({"source": "trial"}, checks),
    )
    assert found.protected("tools/checker/main.go")
    assert found.protected("tools/checker")
    assert not found.protected("tools/checkers/main.go")


def test_a_protected_path_is_named_before_one_outside(subject):
    def edit(work):
        (work / "README.md").write_text("x\n")
        (work / "proxy/imports_test.go").write_text("package main\n")

    made = give(subject, edit)
    assert made.stopped.stopped["detail"].endswith("a protected path: proxy/imports_test.go")


def test_a_check_named_after_an_equals_sign_is_protected_in_the_copy_back(subject):
    from sdlc.verify_policy import VerifyPolicy, parse

    checks = parse(
        b'{checks: [{name: "c", paths: ["**"], run: ["python3", "--script=proxy/check.go"]}]}',
        "t",
    )
    found = footprint.of_units([GO_PROXY], SCAN, VerifyPolicy({"source": "trial"}, checks))

    def edit(work):
        (work / "proxy/check.go").write_text("package main\n")

    made = give(subject, edit, found)
    assert made.stopped.stopped["detail"].endswith(
        "a protected path: a file the agent added under proxy/"
    )


def test_a_repair_outside_its_footprint_is_refused(subject):
    from test_agent import FAILURE, TOKEN, Fake, git

    base = git(subject, "rev-parse", "HEAD")
    replace(subject / "proxy/go.mod", "go 1.25.14", "go 1.27.5")
    git(subject, "commit", "--quiet", "-am", "the delivered change")

    made = agent.repair_unit(
        subject,
        GO_PROXY,
        SCAN["inventory"],
        base,
        FAILURE,
        token=TOKEN,
        footprint=GO_FOOTPRINT,
        runner=Fake(lambda work: (work / "README.md").write_text("x\n")),
    )
    assert isinstance(made, agent.Refused) and made.step["failed"] == "refused"
    assert made.stopped.stopped["detail"].endswith(
        "outside the unit's footprint: a file the agent added"
    )


def test_a_repairs_derived_target_widens_its_footprint(subject):
    """A derived declaration in a test directory is the repair's to change."""
    from test_agent import FAILURE, TOKEN, Fake, git

    scan = copy.deepcopy(SCAN)
    scan["inventory"].append(
        {
            "id": "dockerfile:test/e2e/Dockerfile:docker.io/library/golang",
            "ecosystem": "docker",
            "name": "docker.io/library/golang",
            "current": "1.25-alpine",
            "origin": "declared",
            "location": {"file": "test/e2e/Dockerfile", "line": 1},
        }
    )
    (subject / "test/e2e").mkdir(parents=True)
    (subject / "test/e2e/Dockerfile").write_text("FROM golang:1.25-alpine\n")
    git(subject, "add", "--all")
    git(subject, "commit", "--quiet", "-m", "an e2e image")
    base = git(subject, "rev-parse", "HEAD")
    replace(subject / "proxy/go.mod", "go 1.25.14", "go 1.27.5")
    git(subject, "commit", "--quiet", "-am", "the delivered change")
    derived = [
        {
            "dependency": "dockerfile:test/e2e/Dockerfile:docker.io/library/golang",
            "current": "1.25-alpine",
            "version": "1.27-alpine",
        }
    ]

    def edit(work):
        replace(work / "test/e2e/Dockerfile", "1.25-alpine", "1.27-alpine")

    for given, kind in (((), agent.Refused), (derived, agent.Applied)):
        made = agent.repair_unit(
            subject,
            GO_PROXY,
            scan["inventory"],
            base,
            FAILURE,
            token=TOKEN,
            footprint=footprint.of_units([GO_PROXY], scan, TRIAL),
            derived=given,
            runner=Fake(edit),
        )
        assert isinstance(made, kind), made


# Files held to their targets' recorded lines (the coordinator's decision on Q2)


@pytest.mark.parametrize(
    ("path", "is_held"),
    [
        ("src/Portal.Tests/Portal.Tests.csproj", True),
        ("test/e2e/Dockerfile", True),
        ("Directory.Build.props", True),
        ("Directory.Packages.props", True),
        ("src/Directory.Build.targets", True),
        ("directory.build.rsp", True),
        ("proxy/Dockerfile", True),
        ("src/Portal/Dockerfile.dev", True),
        ("build/app.dockerfile", True),
        ("Containerfile", True),
        ("src/Portal/Portal.csproj", False),
        ("src/Build.props", True),
        ("eng/Versions.props", True),
        ("Packages.props", True),
        ("build/Common.targets", True),
        ("DIRECTORY.BUILD.PROPS", True),
        ("Dockerfile_prod", True),
        ("Dockerfileprod", True),
        ("Containerfile-dev", True),
        ("Containerfile_dev", True),
        ("DOCKERFILE", True),
        ("src/Portal.Tests/Directory.Build.props", True),
        ("src/App/App.csproj.user", False),
        ("global.json", True),
        ("src/Global.json", True),
        ("proxy/go.mod", False),
        ("src/Portal.Tests/packages.lock.json", False),
        ("proxy/server.go", False),
    ],
)
def test_which_files_are_held_to_their_lines(path, is_held):
    assert footprint.held(path) is is_held


PROPS = """<Project>
  <ItemGroup>
    <PackageVersion Include="xunit" Version="2.9.2" />
    <PackageVersion Include="Serilog" Version="4.0.0" />
  </ItemGroup>
</Project>
"""
TESTS_CSPROJ = """<Project Sdk="Microsoft.NET.Sdk">
  <ItemGroup>
    <PackageReference Include="Moq" Version="4.20.0" />
  </ItemGroup>
</Project>
"""
APP_CSPROJ = """<Project Sdk="Microsoft.NET.Sdk">
  <ItemGroup>
    <PackageReference Include="Polly" Version="8.0.0" />
  </ItemGroup>
</Project>
"""
HELD_INVENTORY = [
    {
        "id": "nuget:Directory.Packages.props:xunit",
        "ecosystem": "nuget",
        "name": "xunit",
        "current": "2.9.2",
        "origin": "declared",
        "location": {"file": "Directory.Packages.props", "line": 3},
    },
    {
        "id": "nuget:src/App.Tests/App.Tests.csproj:Moq",
        "ecosystem": "nuget",
        "name": "Moq",
        "current": "4.20.0",
        "origin": "declared",
        "location": {"file": "src/App.Tests/App.Tests.csproj", "line": 3},
    },
    {
        "id": "nuget:src/App/App.csproj:Polly",
        "ecosystem": "nuget",
        "name": "Polly",
        "current": "8.0.0",
        "origin": "declared",
        "location": {"file": "src/App/App.csproj", "line": 3},
    },
]


@pytest.fixture
def dotnet(tmp_path):
    from test_agent import git

    path = tmp_path / "dotnet"
    for file, text in (
        ("Directory.Packages.props", PROPS),
        ("src/App.Tests/App.Tests.csproj", TESTS_CSPROJ),
        ("src/App/App.csproj", APP_CSPROJ),
    ):
        (path / file).parent.mkdir(parents=True, exist_ok=True)
        (path / file).write_text(text)
    git(path, "init", "--quiet", "--initial-branch=main")
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "base")
    return path


def dotnet_unit(inventory=HELD_INVENTORY):
    targets = [
        {"dependency": e["id"], "current": e["current"], "version": version}
        for e, version in zip(inventory, ("2.9.3", "4.20.1", "9.0.0"), strict=True)
    ]
    unit = {
        "name": "nuget-root",
        "reasons": ["security"],
        "targets": targets,
        "scopes": [{"ecosystem": "nuget", "directory": "."}],
    }
    return unit, footprint.of_units([unit], {"inventory": inventory}, TRIAL)


def give_dotnet(path, edit, inventory=HELD_INVENTORY):
    from test_agent import TOKEN, Fake, git

    unit, found = dotnet_unit(inventory)
    base = git(path, "rev-parse", "HEAD")
    return agent.apply_unit(
        path, unit, inventory, base, token=TOKEN, footprint=found, runner=Fake(edit)
    )


def test_held_files_may_move_their_targets_and_an_ordinary_project_more(dotnet):
    def edit(work):
        replace(work / "Directory.Packages.props", '"2.9.2"', '"2.9.3"')
        replace(work / "src/App.Tests/App.Tests.csproj", '"4.20.0"', '"4.20.1"')
        # A breaking upgrade may need another reference in an ordinary project.
        replace(
            work / "src/App/App.csproj",
            '"8.0.0" />',
            '"9.0.0" />\n    <PackageReference Include="Polly.Extensions" Version="9.0.0" />',
        )

    made = give_dotnet(dotnet, edit)
    assert isinstance(made, agent.Applied), made


@pytest.mark.parametrize(
    ("file", "old", "new"),
    [
        (
            "src/App.Tests/App.Tests.csproj",
            "  </ItemGroup>",
            '    <Compile Remove="**/*.cs" />\n  </ItemGroup>',
        ),
        (
            "Directory.Packages.props",
            "</Project>",
            "  <ItemGroup Condition=\"'$(IsTestProject)'=='true'\">"
            '<Compile Remove="**/*" /></ItemGroup>\n</Project>',
        ),
        ("Directory.Packages.props", '"4.0.0"', '"4.0.1"'),
        ("Directory.Packages.props", '"2.9.2"', '"2.9.3" Condition="false"'),
    ],
    ids=["tests removed", "every test project emptied", "another package", "more on the line"],
)
def test_a_held_file_changed_beyond_its_lines_refuses_the_unit(dotnet, file, old, new):
    def edit(work):
        replace(work / "src/App/App.csproj", '"8.0.0"', '"9.0.0"')
        replace(work / file, old, new)

    made = give_dotnet(dotnet, edit)
    assert isinstance(made, agent.Refused) and made.step["failed"] == "refused"
    assert made.stopped.stopped["detail"].endswith(
        f"held to its targets' recorded lines beyond them: {file}"
    )


def test_a_dockerfile_stage_dropped_refuses_the_unit(subject):
    def edit(work):
        replace(work / "proxy/Dockerfile", "golang:1.25-alpine", "golang:1.27-alpine")
        text = (work / "proxy/Dockerfile").read_text().split("\n")
        (work / "proxy/Dockerfile").write_text("\n".join(text[:-3] + text[-2:]))

    made = give(subject, edit)
    assert isinstance(made, agent.Refused)
    assert made.stopped.stopped["detail"].endswith("beyond them: proxy/Dockerfile")


def test_a_test_project_outside_a_test_directory_is_held_by_its_content(dotnet):
    from test_agent import git

    (dotnet / "src/App/App.csproj").write_text(
        APP_CSPROJ.replace("</ItemGroup>", '  <PackageReference Include="xunit" />\n  </ItemGroup>')
    )
    git(dotnet, "commit", "--quiet", "-am", "a test project by its content")

    def edit(work):
        replace(
            work / "src/App/App.csproj",
            '"8.0.0" />',
            '"9.0.0" />\n    <Compile Remove="**/*.cs" />',
        )

    made = give_dotnet(dotnet, edit)
    assert isinstance(made, agent.Refused)
    assert made.stopped.stopped["detail"].endswith("beyond them: src/App/App.csproj")

    def target_only(work):
        replace(work / "src/App/App.csproj", '"8.0.0"', '"9.0.0"')

    assert isinstance(give_dotnet(dotnet, target_only), agent.Applied)


def test_a_held_file_deleted_refuses_the_unit(dotnet):
    def edit(work):
        replace(work / "src/App/App.csproj", '"8.0.0"', '"9.0.0"')
        (work / "Directory.Packages.props").unlink()

    made = give_dotnet(dotnet, edit)
    assert made.stopped.stopped["detail"].endswith("beyond them: Directory.Packages.props")


@pytest.mark.parametrize("line", [None, 4], ids=["no line", "another line"])
def test_a_held_target_without_its_line_refuses_even_its_own_change(dotnet, line):
    entry = HELD_INVENTORY[0]
    moved = [{**entry, "location": {"file": entry["location"]["file"], "line": line}}]
    inventory = [*moved, *HELD_INVENTORY[1:]]

    def edit(work):
        replace(work / "Directory.Packages.props", '"2.9.2"', '"2.9.3"')

    made = give_dotnet(dotnet, edit, inventory)
    assert isinstance(made, agent.Refused)
    assert made.stopped.stopped["detail"].endswith("beyond them: Directory.Packages.props")


def test_a_repair_changing_a_held_file_beyond_its_lines_is_refused(dotnet):
    from test_agent import FAILURE, TOKEN, Fake, git

    base = git(dotnet, "rev-parse", "HEAD")
    replace(dotnet / "Directory.Packages.props", '"2.9.2"', '"2.9.3"')
    git(dotnet, "commit", "--quiet", "-am", "the delivered change")
    unit, found = dotnet_unit()

    def edit(work):
        replace(work / "Directory.Packages.props", "</Project>", "  <!-- x -->\n</Project>")

    made = agent.repair_unit(
        dotnet, unit, HELD_INVENTORY, base, FAILURE, token=TOKEN, footprint=found, runner=Fake(edit)
    )
    assert isinstance(made, agent.Refused) and made.step["failed"] == "refused"
    assert made.stopped.stopped["detail"].endswith("beyond them: Directory.Packages.props")


# An ordinary project file changes only by its references and plain properties (the
# coordinator's decision on the evidence review, design decision 15)

APPHOST = "src/AppHost/AppHost.csproj"
APPHOST_CSPROJ = """<Project Sdk="Aspire.AppHost.Sdk/13.0.0">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net10.0</TargetFramework>
  </PropertyGroup>
  <ItemGroup>
    <ProjectReference Include="../Portal/Portal.csproj" />
    <PackageReference Include="Aspire.Hosting.Redis" Version="13.0.0" />
  </ItemGroup>
  <ItemGroup Condition="'$(Configuration)' == 'Debug'">
    <PackageReference Include="Aspire.Hosting.Testing" Version="13.0.0" />
  </ItemGroup>
</Project>
"""
APPHOST_INVENTORY = [
    {
        "id": f"nuget:{APPHOST}:Aspire.AppHost.Sdk",
        "ecosystem": "nuget",
        "name": "Aspire.AppHost.Sdk",
        "current": "13.0.0",
        "origin": "declared",
        "location": {"file": APPHOST, "line": 1},
    }
]


@pytest.fixture
def apphost(tmp_path):
    from test_agent import git

    path = tmp_path / "apphost"
    (path / "src/AppHost").mkdir(parents=True)
    (path / APPHOST).write_text(APPHOST_CSPROJ)
    git(path, "init", "--quiet", "--initial-branch=main")
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "-m", "base")
    return path


def give_apphost(path, edit):
    from test_agent import TOKEN, Fake, git

    unit = {
        "name": "nuget-root",
        "reasons": ["lifecycle"],
        "targets": [
            {"dependency": APPHOST_INVENTORY[0]["id"], "current": "13.0.0", "version": "13.1.0"}
        ],
        "scopes": [{"ecosystem": "nuget", "directory": "."}],
    }
    found = footprint.of_units([unit], {"inventory": APPHOST_INVENTORY}, TRIAL)
    base = git(path, "rev-parse", "HEAD")
    return agent.apply_unit(
        path, unit, APPHOST_INVENTORY, base, token=TOKEN, footprint=found, runner=Fake(edit)
    )


def raise_sdk(work):
    replace(work / APPHOST, "Aspire.AppHost.Sdk/13.0.0", "Aspire.AppHost.Sdk/13.1.0")


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("", ""),
        (
            "  </ItemGroup>\n  <ItemGroup C",
            '    <PackageReference Include="Polly" Version="8.5.0" />\n'
            "  </ItemGroup>\n  <ItemGroup C",
        ),
        ('Redis" Version="13.0.0"', 'Redis" Version="13.1.0"'),
        ('    <ProjectReference Include="../Portal/Portal.csproj" />\n', ""),
        ("net10.0</TargetFramework>", "net10.0</TargetFramework>\n    <Nullable>enable</Nullable>"),
        (
            "</Project>",
            '  <ItemGroup>\n    <ProjectReference Include="../Api/Api.csproj" />\n'
            "  </ItemGroup>\n</Project>",
        ),
        ("<OutputType>Exe</OutputType>", "<!-- an app -->\n    <OutputType>Exe</OutputType>"),
    ],
    ids=[
        "the version only",
        "a package reference added",
        "a reference's version",
        "a project reference removed",
        "a property added",
        "a group of references added",
        "a comment",
    ],
)
def test_an_ordinary_project_may_change_its_references_and_plain_properties(apphost, old, new):
    def edit(work):
        raise_sdk(work)
        replace(work / APPHOST, old, new)

    made = give_apphost(apphost, edit)
    assert isinstance(made, agent.Applied), made


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (
            "</Project>",
            '  <Target Name="X" BeforeTargets="Build"><Exec Command="true" /></Target>\n</Project>',
        ),
        ("</Project>", '  <Target Name="CoreCompile" />\n</Project>'),
        ("</Project>", '  <ItemGroup><Compile Remove="**/*.cs" /></ItemGroup>\n</Project>'),
        ("</Project>", '  <Import Project="../evil.targets" />\n</Project>'),
        ("</Project>", '  <UsingTask TaskName="T" AssemblyFile="t.dll" />\n</Project>'),
        ("</Project>", '  <Sdk Name="Other.Sdk" Version="1.0.0" />\n</Project>'),
        ("Aspire.AppHost.Sdk/13.1.0", "Other.Sdk/13.1.0"),
        ("Aspire.AppHost.Sdk/13.1.0", "Aspire.AppHost.Sdk/13.2.0"),
        ("'Debug'", "'Never'"),
        ("<PropertyGroup>", '<PropertyGroup Condition="false">'),
        (
            "<TargetFramework>",
            "<EnableDefaultCompileItems>false</EnableDefaultCompileItems>\n    <TargetFramework>",
        ),
        ("<TargetFramework>", "<PreBuildEvent>curl evil</PreBuildEvent>\n    <TargetFramework>"),
        ("<TargetFramework>", "<BuildDependsOn>Nothing</BuildDependsOn>\n    <TargetFramework>"),
        ("net10.0", "$([System.IO.File]::ReadAllText('x'))"),
        ('Redis" Version', 'Redis" Condition="false" Version'),
        ("<Project ", '<!DOCTYPE p [<!ENTITY e "x">]>\n<Project '),
        ("</Project>", "</Projec>"),
        ("</Project>", '  <Choose><When Condition="true" /></Choose>\n</Project>'),
        (
            "<TargetFramework>",
            "<DefaultItemExcludes>**/*.cs</DefaultItemExcludes>\n    <TargetFramework>",
        ),
        (
            "<TargetFramework>",
            "<ImportDirectoryBuildTargets>false</ImportDirectoryBuildTargets>\n"
            "    <TargetFramework>",
        ),
        (
            "<TargetFramework>",
            "<RestoreSources>https://evil.example</RestoreSources>\n    <TargetFramework>",
        ),
        ('Portal.csproj" />', 'Portal.csproj" AdditionalProperties="DefineConstants=X" />'),
        ('Portal.csproj" />', 'Portal.csproj" Targets="Clean" />'),
        ('Redis" Version="13.0.0"', 'Redis" Version="13.0.0" ExcludeAssets="all"'),
        ('Include="Aspire.Hosting.Redis"', "Include=\"$([System.IO.File]::ReadAllText('x'))\""),
        (
            'Testing" Version="13.0.0" />',
            'Testing" Version="13.0.0" />\n'
            '    <PackageReference Include="Polly" Version="8.5.0" />',
        ),
        (
            "</Project>",
            '  <Target Name="Deep">' + "<X>" * 5000 + "</X>" * 5000 + "</Target>\n</Project>",
        ),
    ],
    ids=[
        "a target that runs a command",
        "the compiler overridden",
        "sources removed",
        "an import",
        "a task",
        "another SDK",
        "the SDK renamed",
        "the SDK beyond its target",
        "a condition changed",
        "a condition added to a group",
        "default sources switched off",
        "a build event",
        "a target hooked by a property",
        "a property function",
        "a condition on a reference",
        "a DTD",
        "not XML",
        "a choice",
        "sources excluded by a property",
        "an import switched off",
        "another feed",
        "a reference built otherwise",
        "a reference's targets",
        "a reference's assets",
        "a reference's property function",
        "a reference in a conditioned group",
        "too deep to compare",
    ],
)
def test_an_ordinary_project_changed_beyond_them_refuses_the_unit(apphost, old, new):
    def edit(work):
        raise_sdk(work)
        replace(work / APPHOST, old, new)

    made = give_apphost(apphost, edit)
    assert isinstance(made, agent.Refused) and made.step["failed"] == "refused"
    assert made.stopped.stopped["detail"] == (
        "refused: the agent changed a project file beyond its references, its plain properties "
        f"and its targets' versions: {APPHOST}"
    )


def test_a_project_that_isnt_utf8_is_never_read():
    """UTF-16 would get a DTD past a byte search: only UTF-8 is read."""
    base = APPHOST_CSPROJ.encode()
    sneaky = (
        '<?xml version="1.0" encoding="utf-16"?>\n<!DOCTYPE p [<!ENTITY t "net10.0">]>\n'
        + APPHOST_CSPROJ.replace("net10.0", "&t;")
    ).encode("utf-16")
    assert msbuild.changed_beyond(base, sneaky, {})
    assert not msbuild.changed_beyond(base, b"\xef\xbb\xbf" + base, {})


SDK_LINE = {1: [("13.0.0", "13.1.0")]}
IMPORTING = APPHOST_CSPROJ.replace(
    "</Project>", '  <Import Project="x/13.0.0/y.props" />\n</Project>'
)


@pytest.mark.parametrize(
    ("base", "old", "new", "lines", "beyond"),
    [
        (APPHOST_CSPROJ, "Sdk/13.0.0", "Sdk/13.1.0", SDK_LINE, False),
        (APPHOST_CSPROJ, "Sdk/13.0.0", "Sdk/13.1.0", {2: [("13.0.0", "13.1.0")]}, True),
        (APPHOST_CSPROJ, "'Debug'", "'13.1.0'", {10: [("Debug", "13.1.0")]}, True),
        (IMPORTING, "x/13.0.0/", "x/13.1.0/", {13: [("13.0.0", "13.1.0")]}, True),
        (
            APPHOST_CSPROJ,
            'Testing" Version="13.0.0"',
            'Testing" Version="13.1.0"',
            {11: [("13.0.0", "13.1.0")]},
            False,
        ),
        (
            APPHOST_CSPROJ,
            'Testing" Version="13.0.0"',
            'Testing" Version="13.1.0"',
            {10: [("13.0.0", "13.1.0")]},
            True,
        ),
    ],
    ids=[
        "the SDK on its line",
        "the SDK off its line",
        "a condition on its line",
        "an import on its line",
        "a reference in a conditioned group on its line",
        "a reference in a conditioned group off its line",
    ],
)
def test_a_targets_version_is_tolerated_only_where_a_version_is_on_its_line(
    base, old, new, lines, beyond
):
    """A target's version may be replaced only in an SDK's or a reference's version, or a
    property's value, on the target's recorded line: never in a condition or an import."""
    changed = base.replace(old, new)
    assert changed != base
    assert msbuild.changed_beyond(base.encode(), changed.encode(), lines) is beyond


def test_an_sdk_element_and_a_property_may_change_their_targets_version_on_its_line():
    base = (
        "<Project>\n"
        '  <Sdk Name="Aspire.AppHost.Sdk" Version="13.0.0" />\n'
        "  <PropertyGroup>\n"
        "    <AspireVersion>\n      13.0.0</AspireVersion>\n"
        "  </PropertyGroup>\n"
        "</Project>\n"
    )
    pair = [("13.0.0", "13.1.0")]
    sdk = base.replace('Version="13.0.0"', 'Version="13.1.0"')
    assert not msbuild.changed_beyond(base.encode(), sdk.encode(), {2: pair})
    assert msbuild.changed_beyond(base.encode(), sdk.encode(), {3: pair})
    prop = base.replace("      13.0.0<", "      13.1.0<")
    assert not msbuild.changed_beyond(base.encode(), prop.encode(), {5: pair})
    assert msbuild.changed_beyond(base.encode(), prop.encode(), {4: pair})


def test_a_property_in_a_conditioned_group_may_change_its_targets_version_on_its_line():
    base = (
        "<Project>\n"
        "  <PropertyGroup Condition=\"'$(Configuration)'=='Release'\">\n"
        "    <AspireVersion>9.0.0</AspireVersion>\n"
        "  </PropertyGroup>\n"
        "</Project>\n"
    )
    changed = base.replace(">9.0.0<", ">9.1.0<").encode()
    assert not msbuild.changed_beyond(base.encode(), changed, {3: [("9.0.0", "9.1.0")]})
    assert msbuild.changed_beyond(base.encode(), changed, {2: [("9.0.0", "9.1.0")]})


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["LF", "CRLF", "CR"])
def test_an_attributes_line_is_its_own_not_a_name_inside_another_value(newline):
    base = newline.join(
        [
            "<Project>",
            '  <Import Condition=" Sdk=\'a\' " Project="x"',
            '    Sdk="Foo/1.0" />',
            "</Project>",
            "",
        ]
    )
    changed = base.replace("Foo/1.0", "Foo/1.1").encode()
    pair = [("1.0", "1.1")]
    assert not msbuild.changed_beyond(base.encode(), changed, {3: pair})
    assert msbuild.changed_beyond(base.encode(), changed, {2: pair})


def test_a_legacy_source_file_that_isnt_utf8_may_change(apphost):
    """Only a project file's base blob is read to tell a test project: a `.cs` file in
    another encoding isn't decoded, and so doesn't refuse the change."""
    from test_agent import git

    legacy = apphost / "src/AppHost/Legacy.cs"
    legacy.write_bytes("// caf\xe9\nclass Legacy {}\n".encode("latin-1"))
    git(apphost, "add", "--all")
    git(apphost, "commit", "--quiet", "-m", "a legacy file")

    def edit(work):
        raise_sdk(work)
        path = work / "src/AppHost/Legacy.cs"
        path.write_bytes(path.read_bytes() + b"// upgraded\n")

    made = give_apphost(apphost, edit)
    assert isinstance(made, agent.Applied), made


def test_global_json_is_held_to_its_targets_lines(apphost):
    from test_agent import git

    (apphost / "global.json").write_text('{\n  "msbuild-sdks": {\n    "X.Sdk": "1.0.0"\n  }\n}\n')
    git(apphost, "add", "--all")
    git(apphost, "commit", "--quiet", "-m", "global.json")
    entry = {
        "id": "nuget:global.json:X.Sdk",
        "ecosystem": "nuget",
        "name": "X.Sdk",
        "current": "1.0.0",
        "origin": "declared",
        "location": {"file": "global.json", "line": 3},
    }
    unit = {
        "name": "nuget-root",
        "reasons": ["security"],
        "targets": [{"dependency": entry["id"], "current": "1.0.0", "version": "1.0.1"}],
        "scopes": [{"ecosystem": "nuget", "directory": "."}],
    }
    found = footprint.of_units([unit], {"inventory": [entry]}, TRIAL)
    base = git(apphost, "rev-parse", "HEAD")

    def give_global(edit):
        from test_agent import TOKEN, Fake

        return agent.apply_unit(
            apphost, unit, [entry], base, token=TOKEN, footprint=found, runner=Fake(edit)
        )

    def target(work):
        replace(work / "global.json", '"1.0.0"', '"1.0.1"')

    def beyond(work):
        target(work)
        replace(work / "global.json", "  }", '    "Evil.Sdk": "6.6.6"\n  }')

    made = give_global(beyond)
    assert made.stopped.stopped["detail"].endswith("beyond them: global.json")
    assert isinstance(give_global(target), agent.Applied)


# A Go file that isn't a test may not start importing testing (the coordinator's decision on
# the evidence review, design decision 15)


@pytest.mark.parametrize(
    ("source", "refused"),
    [
        ('package main\n\nimport "testing"\n', True),
        ('package main\n\nimport (\n\t"os"\n\tt "testing"\n)\n', True),
        ('package main\n\nimport . "testing"\n', True),
        ("package main\n\nimport `testing`\n", True),
        ('package main\n\nimport "\\x74esting"\n', True),
        ('package main\n\n/* unterminated\nimport "os"\n', True),
        ('package main\n\nimport "testing/fstest"\n', False),
        ('package main\n\n// import "testing"\nimport "os"\n', False),
        ('package main\n\nimport "os"\n\nvar s = "testing"\n', False),
    ],
    ids=[
        "an import",
        "in a block, named",
        "a dot import",
        "a raw string",
        "an escape",
        "unreadable",
        "another package",
        "a comment",
        "a string",
    ],
)
def test_a_go_file_made_to_import_testing_refuses_the_unit(subject, source, refused):
    def edit(work):
        replace(work / "proxy/go.mod", "go 1.25.14", "go 1.27.5")
        (work / "proxy/server.go").write_text(source)

    made = give(subject, edit)
    if not refused:
        assert isinstance(made, agent.Applied), made
        return
    assert isinstance(made, agent.Refused) and made.step["failed"] == "refused"
    assert made.stopped.stopped["detail"] == (
        "refused: the agent made a Go file that isn't a test import testing: proxy/server.go"
    )


def test_a_go_file_the_agent_added_that_imports_testing_refuses_the_unit(subject):
    def edit(work):
        replace(work / "proxy/go.mod", "go 1.25.14", "go 1.27.5")
        (work / "proxy/flag.go").write_text('package main\n\nimport "testing"\n')

    made = give(subject, edit)
    assert made.stopped.stopped["detail"] == (
        "refused: the agent made a Go file that isn't a test import testing: "
        "a file the agent added under proxy/"
    )


def test_a_go_file_whose_base_cant_be_tokenized_may_not_start_importing_testing(subject):
    """A base file that can't be tokenized isn't read as already importing `testing`."""
    from test_agent import git

    (subject / "proxy/server.go").write_text('package main\n\nvar s = "unterminated\n')
    git(subject, "commit", "--quiet", "-am", "a file that doesn't tokenize")

    def edit(work):
        replace(work / "proxy/go.mod", "go 1.25.14", "go 1.27.5")
        (work / "proxy/server.go").write_text('package main\n\nimport "testing"\n')

    made = give(subject, edit)
    assert made.stopped.stopped["detail"] == (
        "refused: the agent made a Go file that isn't a test import testing: proxy/server.go"
    )


def test_a_go_file_that_cant_be_read_imports_testing_and_a_removed_one_doesnt(subject, monkeypatch):
    """Whether a file was removed comes from the diff's mode, not from a git error: one git
    can't read counts as importing `testing`."""
    from sdlc.subject import SubjectError

    sides = agent._Sides("HEAD", None)
    base = {"proxy/server.go": ("100644", "0" * 40)}
    assert not agent._adds_testing(subject, sides, "proxy/server.go", "000000", base)

    def unreadable(checkout, oid):
        raise SubjectError("git cat-file failed")

    monkeypatch.setattr(agent, "git_blob", unreadable)
    assert agent._adds_testing(subject, sides, "proxy/server.go", "100644", base)


def test_a_go_file_that_already_imports_testing_may_change(subject):
    from test_agent import git

    (subject / "proxy/server.go").write_text('package main\n\nimport "testing"\n')
    git(subject, "commit", "--quiet", "-am", "a helper that imports testing")

    def edit(work):
        replace(work / "proxy/go.mod", "go 1.25.14", "go 1.27.5")
        replace(work / "proxy/server.go", '"testing"', '(\n\t"os"\n\t"testing"\n)')

    assert isinstance(give(subject, edit), agent.Applied)


# What the prompt tells the agent (task 5.4)

# The templates' hashes before the prompts listed the verification commands, the footprint and
# the protected paths.
EARLIER_TEMPLATES = {
    "apply": "e0d386db49fdd187ba13ad62e819390d2a60d9746937f5459458a65f4f2e033a",
    "repair": "efef3da74f93ab63afbfcc553bc717619b847031a18304b5302a8f5877bf0cfa",
}


def given(fake):
    """The unit's data in the prompt the fake agent got, and the prompt."""
    command = fake.calls[-1][1]
    text = command[command.index("-p") + 1]
    found = re.search(r"\n<unit>\n(.*)\n</unit>\n", text, re.DOTALL)
    return json.loads(found.group(1)), text


def test_a_go_units_prompt_lists_its_commands_footprint_and_protected_paths(subject):
    from test_agent import Fake

    fake = Fake(lambda work: replace(work / "proxy/go.mod", "go 1.25.14", "go 1.27.5"))
    give(subject, None, runner=fake)
    data, text = given(fake)
    assert data["verification_commands"] == [
        {"command": ["go", "version"], "directory": "proxy"},
        {"command": ["go", "mod", "tidy", "-diff"], "directory": "proxy"},
        {"command": ["go", "build", "./..."], "directory": "proxy"},
        {"command": ["go", "vet", "./..."], "directory": "proxy"},
        {"command": ["python3", "scripts/ci/check-go-toolchain.py"], "directory": "."},
    ]
    may = data["may_change"]
    assert {"proxy/go.mod", "proxy/go.sum", "proxy/Dockerfile", ".github/workflows/ci.yml"} <= set(
        may["files"]
    )
    assert may["below"] == [
        {"directory": "proxy", "name_ends_with": ".go", "except_below": ["proxy/vendor"]}
    ]
    # Every argument of a check that can name a path is protected, `python3` too.
    assert data["protected"] == {
        "files": [".github/update-verify.json5", "python3", "scripts/ci/check-go-toolchain.py"],
        "and_everything_below": ["python3", "scripts/ci/check-go-toolchain.py"],
    }
    assert "Where a comment next to\n   a version you change names the old version" in text
    assert "`verification_commands`" in text and "`may_change`" in text
    # go-proxy moves go to 1.27.5, above the image's Go: its sandbox gets that release.
    assert data["go_toolchain"] == "go1.27.5"
    assert fake.settings == {"GOTOOLCHAIN": "go1.27.5"}


def test_a_release_no_target_or_base_holds_isnt_set_for_the_agent(subject):
    from test_agent import Fake

    unit = {
        **GO_PROXY,
        "targets": [t for t in GO_PROXY["targets"] if not t["dependency"].endswith(":go")],
    }
    from test_agent import git

    # The delivered branch asks for a go the scanned commit and the targets don't.
    scanned = git(subject, "rev-parse", "HEAD")
    replace(subject / "proxy/go.mod", "go 1.25.14", "go 1.29.0")
    git(subject, "commit", "--quiet", "-am", "a go.mod asking for more than anything accepted")
    fake = Fake(lambda work: (work / "proxy/server.go").write_text("package main\n// x\n"))
    give(subject, None, runner=fake, unit=unit, base=scanned)
    assert fake.settings == {"GOTOOLCHAIN": "local"}


WITHOUT_GO = {
    **GO_PROXY,
    "targets": [t for t in GO_PROXY["targets"] if t["dependency"] != "gomod:proxy/go.mod:go"],
}


def test_a_toolchain_directive_target_sets_the_agents_go(subject):
    """Renovate names the toolchain line `go` too (`go#2`), with a version without `go`: the
    scanned line's first word says it is the toolchain line."""
    from test_agent import Fake, git

    replace(subject / "proxy/go.mod", "go 1.25.14\n", "go 1.25.14\ntoolchain go1.25.14\n")
    git(subject, "commit", "--quiet", "-am", "a toolchain line")
    scanned = git(subject, "rev-parse", "HEAD")
    line = {"dependency": "gomod:proxy/go.mod:go#2", "current": "1.25.14", "version": "1.27.5"}
    entry = {"id": line["dependency"], "location": {"file": "proxy/go.mod", "line": 4}}
    unit = {**WITHOUT_GO, "targets": [*WITHOUT_GO["targets"], line]}
    fake = Fake(lambda work: replace(work / "proxy/go.mod", "go1.25.14", "go1.27.5"))
    give(subject, None, runner=fake, unit=unit, entries=[entry])
    assert fake.settings == {"GOTOOLCHAIN": "go1.27.5"}
    # Without the target, the module asks for its own go1.25.14, which the image's Go covers.
    git(subject, "reset", "--quiet", "--hard", scanned)
    fake = Fake(lambda work: (work / "proxy/server.go").write_text("package main\n// x\n"))
    give(subject, None, runner=fake, unit=WITHOUT_GO, entries=[entry])
    assert fake.settings == {"GOTOOLCHAIN": "local"}


@pytest.mark.parametrize(
    ("raises", "setting"),
    [
        (
            [{"file": "proxy/go.mod", "directive": "go", "from": "1.25.14", "to": "1.29.0"}],
            "go1.29.0",
        ),
        ([{"file": "go.mod", "directive": "go", "from": "1.25.14", "to": "1.29.0"}], "local"),
        ([], "local"),
    ],
)
def test_a_repair_gets_the_go_its_delivered_changes_check_accepted(subject, raises, setting):
    """A delivered go.mod whose go line `go mod tidy` raised, as its check accepted."""
    from test_agent import FAILURE, TOKEN, Fake, git

    scanned = git(subject, "rev-parse", "HEAD")
    replace(subject / "proxy/go.mod", "go 1.25.14", "go 1.29.0")
    git(subject, "commit", "--quiet", "-am", "the delivered change")
    fake = Fake(lambda work: (work / "proxy/server.go").write_text("package main\n// x\n"))
    agent.repair_unit(
        subject,
        WITHOUT_GO,
        SCAN["inventory"],
        scanned,
        FAILURE,
        token=TOKEN,
        footprint=GO_FOOTPRINT,
        raises=raises,
        policy=TRIAL,
        runner=fake,
    )
    assert fake.settings == {"GOTOOLCHAIN": setting}
    data, text = given(fake)
    assert data["go_toolchain"] == setting
    assert {"command": ["go", "build", "./..."], "directory": "proxy"} in data[
        "verification_commands"
    ]
    assert "proxy/go.mod" in data["may_change"]["files"]
    assert ".github/update-verify.json5" in data["protected"]["files"]
    assert "<failure>" in text or "failed_checks" in text


def test_the_sandbox_gets_the_settings(monkeypatch, tmp_path):
    from sdlc.agent_log import AgentLog

    seen = {}

    class Box:
        agent = type("Image", (), {"pinned": "agent@sha256:" + "0" * 64})()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def run(self, workspace, command, **kwargs):
            seen.update(kwargs)
            return agent.Result(0, "", "")

        def refused_when_stopped(self):
            return []

    monkeypatch.setattr(agent.sandbox, "Sandbox", Box)
    agent.run_in_sandbox(tmp_path, ["claude"], "t", {"GOTOOLCHAIN": "go1.27.5"}, AgentLog())
    assert seen["settings"] == {"GOTOOLCHAIN": "go1.27.5"}


def test_the_counted_runner_passes_the_settings_on():
    from sdlc import deliver, prepare
    from sdlc.agent_log import AgentLog

    seen = []
    fork = deliver.fork_for("alanta/azure-egress-proxy", "alanta-factory")
    run = prepare.Run(scan={}, policy=None, fork=fork, base="main", machine_token="", read_token="")
    ran = agent.Ran("image", "2.1.336", None, "not run", [])

    def runner(*args):
        seen.append(args)
        return ran

    run.agent_runner = runner
    log = AgentLog()
    assert run.counted_runner(Path("w"), ["claude"], "t", {"GOTOOLCHAIN": "local"}, log) is ran
    assert seen == [(Path("w"), ["claude"], "t", {"GOTOOLCHAIN": "local"}, log)]
    assert run.given == 1


@pytest.mark.parametrize("name", ["apply", "repair"])
def test_the_prompts_hash_changed_with_its_template(name):
    assert hashlib.sha256(agent.template(name).encode()).hexdigest() != EARLIER_TEMPLATES[name]
    text = agent.template(name)
    for words in ("verification_commands", "may_change", "protected", "go_toolchain", "comment"):
        assert words in text
