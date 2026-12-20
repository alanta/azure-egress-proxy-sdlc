"""How a routine unit reaches the NuGet packages a lock file names but nothing declares
(transitive-nuget, design decisions 1 and 2), on the subject's unit nuget-root at 33eb4ad."""

import copy
import json
import re
from pathlib import Path

import pytest

from sdlc.nuget_transitive import (
    Declared,
    PinTarget,
    Plan,
    SdkRaise,
    Undecidable,
    plan,
    required_minimum,
)

FIXTURE = Path(__file__).parents[1] / "fixtures/azure-egress-proxy/nuget-transitive/33eb4ad"
BASE = FIXTURE / "base"
APPHOST = "src/AppHost/AppHost.csproj"
APPHOST_LOCK = "src/AppHost/packages.lock.json"
PROPS = "Directory.Packages.props"
SDK = f"nuget:{APPHOST}:Aspire.AppHost.Sdk"
SDK_DECLARED = Declared(SDK, APPHOST, "Aspire.AppHost.Sdk", "13.5.4", 1)


def locked(lock: str, package: str) -> str:
    return f"locked:{lock}:{package}"


APPHOST_TARGET = locked(APPHOST_LOCK, "Aspire.Hosting.AppHost")
DASHBOARD = locked(APPHOST_LOCK, "Aspire.Dashboard.Sdk.linux-x64")
HOSTING = locked(APPHOST_LOCK, "Aspire.Hosting")
MESSAGEPACK = locked(APPHOST_LOCK, "MessagePack")
HTTP_LOCKED = locked(APPHOST_LOCK, "Microsoft.Extensions.Http")
BCL = "Microsoft.Bcl.Cryptography"
CONTROL_PLANE_BCL = locked("src/ControlPlane/packages.lock.json", BCL)
TESTS_BCL = locked("src/ControlPlane.Tests/packages.lock.json", BCL)


def target(dependency: str, current: str, version: str) -> dict[str, str]:
    return {"dependency": dependency, "current": current, "version": version}


def unit_targets() -> list[dict[str, str]]:
    """The targets of nuget-root: the Aspire packages the SDK sets, MessagePack and
    Microsoft.Bcl.Cryptography to pin, and Microsoft.Extensions.Http, central and locked."""
    return [
        target(f"nuget:{PROPS}:Microsoft.Extensions.Http", "10.0.12", "10.0.14"),
        target(HTTP_LOCKED, "10.0.12", "10.0.14"),
        target(APPHOST_TARGET, "13.5.4", "13.6.5"),
        target(DASHBOARD, "13.5.4", "13.6.5"),
        target(HOSTING, "13.5.4", "13.6.5"),
        target(MESSAGEPACK, "2.5.302", "2.5.303"),
        target(CONTROL_PLANE_BCL, "10.0.2", "10.0.16"),
        target(TESTS_BCL, "10.0.2", "10.0.16"),
    ]


def base_inventory() -> list[Declared]:
    """The base's NuGet declarations: the central versions and the AppHost's SDK."""
    declared = [SDK_DECLARED]
    lines = (BASE / PROPS).read_text().splitlines()
    for number, line in enumerate(lines, start=1):
        found = re.search(r'<PackageVersion Include="([^"]+)" Version="([^"]+)"', line)
        if found:
            name, version = found.groups()
            declared.append(Declared(f"nuget:{PROPS}:{name}", PROPS, name, version, number))
    return declared


def base_locks() -> dict[str, dict]:
    return {
        str(path.relative_to(BASE)): json.loads(path.read_text())
        for path in BASE.glob("src/*/packages.lock.json")
    }


def base_projects() -> dict[str, bytes]:
    return {str(path.relative_to(BASE)): path.read_bytes() for path in BASE.glob("src/*/*.csproj")}


def apphost_lock(locks: dict[str, dict]) -> dict[str, dict]:
    """The packages of the AppHost's only framework, to edit."""
    return locks[APPHOST_LOCK]["dependencies"]["net10.0"]


def test_the_subjects_unit_raises_the_sdk_restores_the_drift_and_pins_the_rest():
    """Aspire.Hosting.AppHost and Aspire.Dashboard.Sdk.linux-x64 are implicit, Aspire.Hosting
    is set by the SDK as only they depend on it, at the SDK's version; MessagePack isn't, as
    StreamJsonRpc, at 2.25.29, depends on it too."""
    planned = plan(unit_targets(), base_inventory(), base_locks(), base_projects())

    sdk_raise = SdkRaise(SDK, APPHOST, 1, "13.5.4", "13.6.5", (DASHBOARD, HOSTING, APPHOST_TARGET))
    assert planned == Plan(
        sdk_raises=(sdk_raise,),
        drift=(HTTP_LOCKED,),
        pins=(
            PinTarget(MESSAGEPACK, "MessagePack", "2.5.303", APPHOST_LOCK, APPHOST),
            PinTarget(
                TESTS_BCL,
                BCL,
                "10.0.16",
                "src/ControlPlane.Tests/packages.lock.json",
                "src/ControlPlane.Tests/ControlPlane.Tests.csproj",
            ),
            PinTarget(
                CONTROL_PLANE_BCL,
                BCL,
                "10.0.16",
                "src/ControlPlane/packages.lock.json",
                "src/ControlPlane/ControlPlane.csproj",
            ),
        ),
    )
    assert sdk_raise.target == {
        "dependency": SDK,
        "current": "13.5.4",
        "version": "13.6.5",
        "sets": [DASHBOARD, HOSTING, APPHOST_TARGET],
    }


def test_a_unit_without_locked_targets_has_nothing_to_plan():
    declared_only = [target(f"nuget:{PROPS}:Azure.Core", "1.62.0", "1.63.0")]
    assert plan(declared_only, base_inventory(), {}, {}) == Plan((), (), ())


@pytest.mark.parametrize("also_needed_by_yamldotnet", [False, True])
def test_a_package_at_the_sdks_version_is_set_only_if_only_what_the_sdk_sets_needs_it(
    also_needed_by_yamldotnet,
):
    """Semver, moved to the SDK's version, is set by the SDK while only the Aspire packages
    depend on it, and pinned once YamlDotNet, which the SDK doesn't set, does too."""
    locks = base_locks()
    packages = apphost_lock(locks)
    packages["Semver"]["resolved"] = "13.5.4"
    if also_needed_by_yamldotnet:
        packages["YamlDotNet"]["dependencies"] = {"Semver": "3.0.0"}
    semver = locked(APPHOST_LOCK, "Semver")

    planned = plan([target(semver, "13.5.4", "13.6.5")], base_inventory(), locks, base_projects())
    assert [r.sets for r in planned.sdk_raises] == (
        [] if also_needed_by_yamldotnet else [(semver,)]
    )
    assert [p.dependency for p in planned.pins] == ([semver] if also_needed_by_yamldotnet else [])


def sdk_attribute(value: str):
    def edit(projects, locks, inventory, targets):
        projects[APPHOST] = projects[APPHOST].replace(
            b'Sdk="Aspire.AppHost.Sdk/13.5.4"', f'Sdk="{value}"'.encode()
        )

    return edit


def locked_at(package: str, version: str):
    def edit(projects, locks, inventory, targets):
        apphost_lock(locks)[package]["resolved"] = version

    return edit


def moved_to(version: str, *dependencies: str):
    def edit(projects, locks, inventory, targets):
        for t in targets:
            if t["dependency"] in dependencies:
                t["version"] = version

    return edit


def only_in_global_json(projects, locks, inventory, targets):
    sdk_attribute("Aspire.AppHost.Sdk")(projects, locks, inventory, targets)
    inventory.remove(SDK_DECLARED)
    inventory.append(
        Declared(
            "nuget:global.json:Aspire.AppHost.Sdk", "global.json", SDK_DECLARED.name, "13.5.4", 3
        )
    )


def another_project_beside(projects, locks, inventory, targets):
    projects["src/AppHost/Other.csproj"] = b'<Project Sdk="Microsoft.NET.Sdk" />'


def with_a_dtd(projects, locks, inventory, targets):
    projects[APPHOST] = b'<!DOCTYPE p [<!ENTITY v "13.5.4">]>\n' + projects[APPHOST]


def sdk_not_on_a_line(projects, locks, inventory, targets):
    inventory.remove(SDK_DECLARED)


def sdk_at_another_version_in_the_inventory(projects, locks, inventory, targets):
    inventory.remove(SDK_DECLARED)
    inventory.append(Declared(SDK, APPHOST, SDK_DECLARED.name, "13.5.3", 1))


def lock_not_read(projects, locks, inventory, targets):
    del locks[APPHOST_LOCK]


def lock_without_frameworks(projects, locks, inventory, targets):
    locks[APPHOST_LOCK] = {"version": 2, "dependencies": {}}


def not_locked(projects, locks, inventory, targets):
    targets.append(target(locked(APPHOST_LOCK, "Not.Locked"), "1.0.0", "1.0.1"))


def without_a_package(projects, locks, inventory, targets):
    targets.append(target(f"locked:{APPHOST_LOCK}", "1.0.0", "1.0.1"))


@pytest.mark.parametrize(
    ("edit", "dependency", "reason"),
    [
        (
            sdk_attribute("Microsoft.NET.Sdk"),
            DASHBOARD,
            f"{DASHBOARD} is set by an MSBuild SDK, and {APPHOST} declares no versioned MSBuild "
            "SDK, so which SDK sets it can't be told",
        ),
        (
            sdk_attribute("Aspire.AppHost.Sdk/13.5.4;Other.Sdk/1.0.0"),
            DASHBOARD,
            f"{APPHOST} declares Aspire.AppHost.Sdk/13.5.4, Other.Sdk/1.0.0, so which SDK sets",
        ),
        (
            locked_at("Aspire.Hosting.AppHost", "13.5.3"),
            APPHOST_TARGET,
            f"{APPHOST_TARGET} is set by Aspire.AppHost.Sdk at 13.5.4, but is locked at 13.5.3",
        ),
        (
            moved_to("13.6.4", DASHBOARD),
            DASHBOARD,
            "which move to different versions (13.6.4, 13.6.5)",
        ),
        (
            moved_to("13.5.0", DASHBOARD, HOSTING, APPHOST_TARGET),
            DASHBOARD,
            f"{DASHBOARD} would move Aspire.AppHost.Sdk from 13.5.4 to 13.5.0, which isn't a raise",
        ),
        (
            moved_to("latest", DASHBOARD, HOSTING, APPHOST_TARGET),
            DASHBOARD,
            "from 13.5.4 to latest, which isn't a raise",
        ),
        (only_in_global_json, DASHBOARD, "declares no versioned MSBuild SDK"),
        (
            another_project_beside,
            DASHBOARD,
            f"{DASHBOARD}'s lock file {APPHOST_LOCK} has no single project file beside it "
            f"(found {APPHOST}, src/AppHost/Other.csproj)",
        ),
        (with_a_dtd, DASHBOARD, f"{APPHOST} can't be read safely: a DTD"),
        (sdk_not_on_a_line, DASHBOARD, f"doesn't declare on one line of {APPHOST}"),
        (
            sdk_at_another_version_in_the_inventory,
            DASHBOARD,
            "declares at 13.5.4 and the inventory at 13.5.3",
        ),
        (lock_not_read, DASHBOARD, f"lock file {APPHOST_LOCK} wasn't read"),
        (lock_without_frameworks, DASHBOARD, "can't be read: it has no frameworks"),
        (
            not_locked,
            f"locked:{APPHOST_LOCK}:Not.Locked",
            f"{APPHOST_LOCK} doesn't lock Not.Locked",
        ),
        (without_a_package, f"locked:{APPHOST_LOCK}", "doesn't name a lock file, a package"),
    ],
)
def test_what_cant_be_decided_is_undecidable(edit, dependency, reason):
    projects, locks = base_projects(), base_locks()
    inventory, targets = base_inventory(), unit_targets()
    edit(projects, locks, inventory, targets)

    with pytest.raises(Undecidable) as raised:
        plan(targets, inventory, locks, projects)
    assert reason in str(raised.value)
    assert raised.value.dependency == dependency


RAISED_LOCK = json.loads((FIXTURE / "raised" / APPHOST_LOCK).read_text())


@pytest.mark.parametrize(
    ("package", "minimum"),
    [
        ("Microsoft.Extensions.Http", ("10.0.14", "Aspire.Hosting.AppHost")),
        ("MessagePack", ("2.5.307", "Aspire.Hosting.AppHost")),
        ("messagepack", ("2.5.307", "Aspire.Hosting.AppHost")),
        ("Aspire.Hosting.AppHost", None),
    ],
)
def test_the_required_minimum_is_the_highest_a_package_of_the_lock_records(package, minimum):
    """Aspire.Hosting records the same minimum as Aspire.Hosting.AppHost, which the lock locks
    as Direct and is named for it; StreamJsonRpc's 2.5.302 is lower."""
    assert required_minimum(RAISED_LOCK, package) == minimum


def test_a_range_records_its_minimum():
    lock = copy.deepcopy(RAISED_LOCK)
    lock["dependencies"]["net10.0"]["StreamJsonRpc"]["dependencies"]["MessagePack"] = (
        "[2.5.310, 3.0.0)"
    )
    assert required_minimum(lock, "MessagePack") == ("2.5.310", "StreamJsonRpc")


def test_a_minimum_that_cant_be_ordered_is_unknown_not_skipped():
    lock = copy.deepcopy(RAISED_LOCK)
    lock["dependencies"]["net10.0"]["StreamJsonRpc"]["dependencies"]["MessagePack"] = "(2.5.3, )"
    with pytest.raises(
        ValueError, match=re.escape("StreamJsonRpc records '(2.5.3, )' for MessagePack")
    ):
        required_minimum(lock, "MessagePack")


def test_a_lock_file_of_the_wrong_shape_has_no_required_minimum():
    with pytest.raises(ValueError, match="it has no frameworks"):
        required_minimum({"dependencies": []}, "MessagePack")
