"""How a routine unit reaches the NuGet packages a lock file names but nothing declares
(transitive-nuget, design decisions 1 and 2), on the subject's unit nuget-root at 33eb4ad."""

import copy
import json
import re
from pathlib import Path

import pytest

from sdlc.nuget_transitive import (
    Declared,
    DriftTarget,
    PinTarget,
    Plan,
    SdkRaise,
    Undecidable,
    highest_minimum,
    nuget_locked,
    plan,
    required_minimum,
    sdk_target,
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
HTTP = f"nuget:{PROPS}:Microsoft.Extensions.Http"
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
        target(HTTP, "10.0.12", "10.0.14"),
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


def base_files() -> dict[str, bytes]:
    """Every project file and central versions file of the base."""
    paths = [*BASE.glob("src/*/*.csproj"), BASE / PROPS]
    return {str(path.relative_to(BASE)): path.read_bytes() for path in paths}


def apphost_lock(locks: dict[str, dict]) -> dict[str, dict]:
    """The packages of the AppHost's only framework, to edit."""
    return locks[APPHOST_LOCK]["dependencies"]["net10.0"]


def test_the_subjects_unit_raises_the_sdk_restores_the_drift_and_pins_the_rest():
    """Aspire.Hosting.AppHost and Aspire.Dashboard.Sdk.linux-x64 are implicit, Aspire.Hosting
    is set by the SDK as only they depend on it, at the SDK's version; MessagePack isn't, as
    StreamJsonRpc, at 2.25.29, depends on it too."""
    planned = plan(unit_targets(), base_inventory(), base_locks(), base_files())

    sdk_raise = SdkRaise(
        SDK,
        APPHOST,
        1,
        "13.5.4",
        "13.6.5",
        (DASHBOARD, HOSTING, APPHOST_TARGET),
        APPHOST_LOCK,
        PROPS,
        # Aspire.Hosting isn't implicit: it is locked as Transitive.
        (
            "Aspire.Dashboard.Sdk.linux-x64",
            "Aspire.Hosting.AppHost",
            "Aspire.Hosting.Orchestration.linux-x64",
        ),
    )
    assert planned == Plan(
        sdk_raises=(sdk_raise,),
        drift=(DriftTarget(HTTP_LOCKED, (HTTP,)),),
        pins=(
            PinTarget(MESSAGEPACK, "MessagePack", "2.5.303", APPHOST_LOCK, APPHOST, PROPS),
            PinTarget(
                TESTS_BCL,
                BCL,
                "10.0.16",
                "src/ControlPlane.Tests/packages.lock.json",
                "src/ControlPlane.Tests/ControlPlane.Tests.csproj",
                PROPS,
            ),
            PinTarget(
                CONTROL_PLANE_BCL,
                BCL,
                "10.0.16",
                "src/ControlPlane/packages.lock.json",
                "src/ControlPlane/ControlPlane.csproj",
                PROPS,
            ),
        ),
    )
    assert sdk_raise.target == {
        "dependency": SDK,
        "current": "13.5.4",
        "version": "13.6.5",
        "sets": [DASHBOARD, HOSTING, APPHOST_TARGET],
    }


def test_a_direct_package_at_another_version_than_the_sdk_isnt_implicit():
    """Only what the SDK references at its own version follows its raise."""
    locks = base_locks()
    apphost_lock(locks)["Aspire.Hosting.Orchestration.linux-x64"]["resolved"] = "13.5.3"
    planned = plan(unit_targets(), base_inventory(), locks, base_files())
    assert planned.sdk_raises[0].implicit == (
        "Aspire.Dashboard.Sdk.linux-x64",
        "Aspire.Hosting.AppHost",
    )


@pytest.mark.parametrize("file", ["Directory.Build.props", "src/Directory.Build.targets"])
def test_a_package_a_directory_build_file_declares_isnt_implicit(file):
    """A Directory.Build file above the project may declare a package for it: then the SDK
    doesn't reference it implicitly."""
    name = "Aspire.Hosting.Orchestration.linux-x64"
    inventory = [*base_inventory(), Declared(f"nuget:{file}:{name}", file, name, "13.5.4", 3)]
    planned = plan(unit_targets(), inventory, base_locks(), base_files())
    assert name not in planned.sdk_raises[0].implicit
    assert "Aspire.Hosting.AppHost" in planned.sdk_raises[0].implicit


@pytest.mark.parametrize("file", ["eng/Versions.props", "src/AppHost/Packages.targets"])
def test_a_target_another_msbuild_file_declares_is_undecidable(file):
    """A Directory.Build file may import any .props or .targets file: a declaration there may
    govern the package, so how it is reached can't be told."""
    inventory = [
        *base_inventory(),
        Declared(f"nuget:{file}:Aspire.Hosting", file, "Aspire.Hosting", "13.5.4", 3),
    ]
    with pytest.raises(Undecidable, match=f"named by a declaration in {file}") as raised:
        plan(unit_targets(), inventory, base_locks(), base_files())
    assert raised.value.dependency == HOSTING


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

    planned = plan([target(semver, "13.5.4", "13.6.5")], base_inventory(), locks, base_files())
    assert [r.sets for r in planned.sdk_raises] == (
        [] if also_needed_by_yamldotnet else [(semver,)]
    )
    assert [p.dependency for p in planned.pins] == ([semver] if also_needed_by_yamldotnet else [])


def test_a_package_a_declaration_governs_is_drift_when_the_lock_says_it_governs_it():
    """Azure.Storage.Blobs, which ControlPlane references, is locked as Direct; the AppHost's
    Microsoft.Extensions.Http, which it only gets transitively, as CentralTransitive."""
    blobs = locked("src/ControlPlane/packages.lock.json", "Azure.Storage.Blobs")
    targets = [target(blobs, "12.29.2", "12.30.0"), target(HTTP_LOCKED, "10.0.12", "10.0.14")]

    planned = plan(targets, base_inventory(), base_locks(), base_files())
    governed = (
        DriftTarget(HTTP_LOCKED, (HTTP,)),
        DriftTarget(blobs, (f"nuget:{PROPS}:Azure.Storage.Blobs",)),
    )
    assert planned == Plan((), governed, ())


def test_only_nuget_declarations_govern():
    other = Declared(f"other:{APPHOST}:MessagePack", APPHOST, "MessagePack", "2.5.302", 3)
    targets = [target(MESSAGEPACK, "2.5.302", "2.5.303")]

    planned = plan(targets, [*base_inventory(), other], base_locks(), base_files())
    assert [pin.dependency for pin in planned.pins] == [MESSAGEPACK]


@pytest.mark.parametrize("central", [None, "src/Directory.Packages.props"])
def test_a_pin_names_the_nearest_central_file(central):
    """MSBuild imports only the nearest Directory.Packages.props above the project; with none,
    the project has no central versions."""
    files = {path: text for path, text in base_files().items() if path != PROPS}
    inventory = [SDK_DECLARED]
    if central:
        files[central] = (BASE / PROPS).read_bytes()
        moved = [d for d in base_inventory() if d.file == PROPS]
        inventory += [Declared(d.dependency, central, d.name, d.current, d.line) for d in moved]
    targets = [target(MESSAGEPACK, "2.5.302", "2.5.303")]

    planned = plan(targets, inventory, base_locks(), files)
    assert planned.pins == (
        PinTarget(MESSAGEPACK, "MessagePack", "2.5.303", APPHOST_LOCK, APPHOST, central),
    )


def sdk_attribute(value: str):
    def edit(files, locks, inventory, targets):
        files[APPHOST] = files[APPHOST].replace(
            b'Sdk="Aspire.AppHost.Sdk/13.5.4"', f'Sdk="{value}"'.encode()
        )

    return edit


def locked_at(package: str, version: str):
    def edit(files, locks, inventory, targets):
        apphost_lock(locks)[package]["resolved"] = version

    return edit


def moved_to(version: str, *dependencies: str):
    def edit(files, locks, inventory, targets):
        for t in targets:
            if t["dependency"] in dependencies:
                t["version"] = version

    return edit


def only_in_global_json(files, locks, inventory, targets):
    sdk_attribute("Aspire.AppHost.Sdk")(files, locks, inventory, targets)
    inventory.remove(SDK_DECLARED)
    inventory.append(
        Declared(
            "nuget:global.json:Aspire.AppHost.Sdk", "global.json", SDK_DECLARED.name, "13.5.4", 3
        )
    )


def another_project_beside(files, locks, inventory, targets):
    files["src/AppHost/Other.csproj"] = b'<Project Sdk="Microsoft.NET.Sdk" />'


def with_a_dtd(files, locks, inventory, targets):
    files[APPHOST] = b'<!DOCTYPE p [<!ENTITY v "13.5.4">]>\n' + files[APPHOST]


def sdk_not_on_a_line(files, locks, inventory, targets):
    inventory.remove(SDK_DECLARED)


def sdk_at_another_version_in_the_inventory(files, locks, inventory, targets):
    inventory.remove(SDK_DECLARED)
    inventory.append(Declared(SDK, APPHOST, SDK_DECLARED.name, "13.5.3", 1))


def lock_not_read(files, locks, inventory, targets):
    del locks[APPHOST_LOCK]


def lock_without_frameworks(files, locks, inventory, targets):
    locks[APPHOST_LOCK] = {"version": 2, "dependencies": {}}


def not_locked(files, locks, inventory, targets):
    targets.append(target(locked(APPHOST_LOCK, "Not.Locked"), "1.0.0", "1.0.1"))


def without_a_version(files, locks, inventory, targets):
    targets.append(target(locked(APPHOST_LOCK, "Aspire.Hosting"), "13.5.4", ""))


def hosting_alone(files, locks, inventory, targets):
    targets[:] = [target(HOSTING, "13.5.4", "13.6.5")]


def hosting_alone_with_its_sdk_only_in_global_json(files, locks, inventory, targets):
    only_in_global_json(files, locks, inventory, targets)
    hosting_alone(files, locks, inventory, targets)


def hosting_alone_with_two_sdks(files, locks, inventory, targets):
    sdk_attribute("Aspire.AppHost.Sdk/13.5.4;Other.Sdk/1.0.0")(files, locks, inventory, targets)
    hosting_alone(files, locks, inventory, targets)


IMPORT = b'  <Import Project="Sdk.props" Sdk="Aspire.AppHost.Sdk" Version="13.5.4" />\n</Project>'


def sdk_imported_too(files, locks, inventory, targets):
    files[APPHOST] = files[APPHOST].replace(b"</Project>", IMPORT)


def sdk_only_imported(files, locks, inventory, targets):
    sdk_attribute("Microsoft.NET.Sdk")(files, locks, inventory, targets)
    sdk_imported_too(files, locks, inventory, targets)


def sdk_a_target_too(files, locks, inventory, targets):
    targets.append(target(SDK, "13.5.4", "17.0.2"))


def sdk_on_two_lines(files, locks, inventory, targets):
    inventory.append(Declared(f"{SDK}#2", APPHOST, SDK_DECLARED.name, "13.5.4", 5))


def declared_but_locked_as_transitive(files, locks, inventory, targets):
    inventory.append(Declared(f"nuget:{PROPS}:MessagePack", PROPS, "MessagePack", "2.5.302", 40))


def a_nearer_central_file(files, locks, inventory, targets):
    files["src/Directory.Packages.props"] = b"<Project />"


def a_runtime_section(files, locks, inventory, targets):
    locks[APPHOST_LOCK]["dependencies"]["net10.0/linux-x64"] = {}


@pytest.mark.parametrize(
    ("edit", "dependency", "reason"),
    [
        (
            sdk_attribute("Microsoft.NET.Sdk"),
            DASHBOARD,
            f"{DASHBOARD} may be set by an MSBuild SDK, and {APPHOST} declares no versioned "
            "MSBuild SDK, so which SDK sets it can't be told",
        ),
        (
            sdk_attribute("Aspire.AppHost.Sdk/13.5.4;Other.Sdk/1.0.0"),
            DASHBOARD,
            f"{APPHOST} declares Aspire.AppHost.Sdk/13.5.4, Other.Sdk/1.0.0, so which SDK sets",
        ),
        (
            locked_at("Aspire.Hosting.AppHost", "13.5.3"),
            APPHOST_TARGET,
            f"{APPHOST_TARGET} is set by Aspire.AppHost.Sdk at 13.5.4, but is locked at 13.5.3, "
            "so which SDK sets it can't be told",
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
        (without_a_version, HOSTING, "doesn't name a version to move to"),
        (
            hosting_alone_with_its_sdk_only_in_global_json,
            HOSTING,
            f"{HOSTING} may be set by an MSBuild SDK, and {APPHOST} declares no versioned",
        ),
        (hosting_alone_with_two_sdks, HOSTING, "Other.Sdk/1.0.0, so which SDK sets it"),
        (
            sdk_imported_too,
            DASHBOARD,
            "declares Aspire.AppHost.Sdk/13.5.4, Aspire.AppHost.Sdk/13.5.4 in an Import, so",
        ),
        (sdk_only_imported, DASHBOARD, "declares Aspire.AppHost.Sdk/13.5.4 in an Import, so"),
        (
            sdk_a_target_too,
            DASHBOARD,
            f"{DASHBOARD} is set by Aspire.AppHost.Sdk, whose declaration {SDK} is a target of "
            "the unit too",
        ),
        (sdk_on_two_lines, DASHBOARD, f"doesn't declare on one line of {APPHOST}"),
        (
            declared_but_locked_as_transitive,
            MESSAGEPACK,
            f"{MESSAGEPACK} is named by a declaration for {APPHOST}, but {APPHOST_LOCK} locks it "
            "as Transitive, so whether the declaration governs it can't be told",
        ),
        (
            a_nearer_central_file,
            DASHBOARD,
            f"{APPHOST} takes its central versions from src/Directory.Packages.props, and "
            f"{PROPS} further up declares versions too, which it may import",
        ),
        (a_runtime_section, DASHBOARD, "it has a section for a runtime, net10.0/linux-x64"),
    ],
)
def test_what_cant_be_decided_is_undecidable(edit, dependency, reason):
    files, locks = base_files(), base_locks()
    inventory, targets = base_inventory(), unit_targets()
    edit(files, locks, inventory, targets)

    with pytest.raises(Undecidable) as raised:
        plan(targets, inventory, locks, files)
    assert reason in str(raised.value)
    assert raised.value.dependency == dependency


def declared_in_versions_props(files, locks, inventory, targets):
    name = "Aspire.Hosting.AppHost"
    file = "eng/Versions.props"
    inventory.append(Declared(f"nuget:{file}:{name}", file, name, "13.5.4", 3))


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (sdk_attribute("Aspire.AppHost.Sdk/13.5.4;Other.Sdk/1.0.0"), "so which SDK sets it"),
        (a_runtime_section, "a section for a runtime"),
        (declared_in_versions_props, "named by a declaration in eng/Versions.props"),
    ],
)
def test_what_follows_a_target_sdk_is_undecidable_when_what_it_sets_cant_be_told(edit, reason):
    files, locks, inventory = base_files(), base_locks(), base_inventory()
    edit(files, locks, inventory, [])
    with pytest.raises(Undecidable, match=reason):
        sdk_target(SDK, "17.0.2", APPHOST_LOCK, inventory, locks, files)


def test_nothing_follows_a_target_sdk_that_references_no_package():
    """Not even with another SDK in the project: there is nothing that either could set."""
    files, locks, inventory = base_files(), base_locks(), base_inventory()
    sdk_attribute("Aspire.AppHost.Sdk/13.5.4;Other.Sdk/1.0.0")(files, locks, inventory, [])
    direct = {n for n, p in apphost_lock(locks).items() if p["type"] == "Direct"}
    for name in direct:
        inventory.append(Declared(f"nuget:{APPHOST}:{name}", APPHOST, name, "", 2))
    assert sdk_target(SDK, "17.0.2", APPHOST_LOCK, inventory, locks, files) is None
    for name in direct:
        del apphost_lock(locks)[name]
    assert sdk_target(SDK, "17.0.2", APPHOST_LOCK, inventory, locks, files) is None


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


@pytest.mark.parametrize(
    ("frameworks", "reason"),
    [
        # nuget_lock's shape, and the plan's own rules on top of it.
        ({"net10.0": {"A": {}}}, "A in net10.0 has no type or version"),
        ({}, "it has no frameworks"),
        ({"net10.0/linux-x64": {}}, "it has a section for a runtime, net10.0/linux-x64"),
    ],
)
def test_a_lock_file_of_the_wrong_shape_has_no_required_minimum(frameworks, reason):
    with pytest.raises(ValueError, match=re.escape(reason)):
        required_minimum({"dependencies": frameworks}, "MessagePack")


@pytest.mark.parametrize(
    ("dependency", "planned"),
    [
        (HOSTING, True),
        ("locked:proxy/go.sum:golang.org/x/text", False),
        (f"{HOSTING}#2", False),
        (f"locked:{APPHOST_LOCK}", False),
        (f"nuget:{PROPS}:Microsoft.Extensions.Http", False),
    ],
)
def test_only_a_target_of_a_nuget_lock_file_is_planned(dependency, planned):
    assert nuget_locked(dependency) is planned


def test_the_highest_minimum_is_the_first_lock_files_on_a_tie():
    locks = base_locks()
    raised = json.loads((FIXTURE / "raised" / APPHOST_LOCK).read_text())
    found = {"src/Z/packages.lock.json": raised, APPHOST_LOCK: copy.deepcopy(raised)}
    assert highest_minimum(found, "Microsoft.Extensions.Http") == (
        "10.0.14",
        APPHOST_LOCK,
        "Aspire.Hosting.AppHost",
    )
    assert highest_minimum({APPHOST_LOCK: locks[APPHOST_LOCK]}, "No.Such.Package") is None
    with pytest.raises(ValueError, match=f"^{APPHOST_LOCK} can't be read: "):
        highest_minimum({APPHOST_LOCK: {}}, "Microsoft.Extensions.Http")
