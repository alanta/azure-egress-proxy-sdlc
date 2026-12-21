"""The versioned MSBuild SDKs a project file declares (transitive-nuget)."""

from pathlib import Path

import pytest

from sdlc import msbuild

TRANSITIVE = Path(__file__).parents[1] / "fixtures/azure-egress-proxy/nuget-transitive/33eb4ad"
APPHOST = TRANSITIVE / "base/src/AppHost/AppHost.csproj"


def test_the_subjects_apphost_declares_its_sdk_on_project():
    assert msbuild.versioned_sdks(APPHOST.read_bytes()) == [("Aspire.AppHost.Sdk", "13.5.4", False)]


@pytest.mark.parametrize(
    ("project", "sdks"),
    [
        (
            '<Project Sdk="Microsoft.NET.Sdk; Aspire.AppHost.Sdk/13.5.4 ;Other.Sdk/1.0.0" />',
            [("Aspire.AppHost.Sdk", "13.5.4", False), ("Other.Sdk", "1.0.0", False)],
        ),
        (
            "<Project>\n"
            '  <Sdk Name="Aspire.AppHost.Sdk" Version="13.5.4" />\n'
            '  <Sdk Name="Microsoft.NET.Sdk" />\n'
            "</Project>",
            [("Aspire.AppHost.Sdk", "13.5.4", False)],
        ),
        ('<Project Sdk="Microsoft.NET.Sdk.Web" />', []),
        (
            # An item that happens to be called Sdk declares none; an Import of a versioned
            # SDK does, wherever it is, and says so.
            '<Project Sdk="Microsoft.NET.Sdk">\n'
            '  <ItemGroup><Sdk Name="Other.Sdk" Version="1.0.0" /></ItemGroup>\n'
            '  <Import Project="Sdk.props" Sdk="Microsoft.NET.Sdk" />\n'
            "  <ImportGroup>\n"
            '    <Import Project="Sdk.props" Sdk="Aspire.AppHost.Sdk" Version="13.5.4" />\n'
            "  </ImportGroup>\n"
            "</Project>",
            [("Aspire.AppHost.Sdk", "13.5.4", True)],
        ),
    ],
)
def test_only_an_sdk_with_a_version_counts(project, sdks):
    assert msbuild.versioned_sdks(project.encode()) == sdks


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (
            b'<!DOCTYPE p [<!ENTITY v "13.5.4">]>\n<Project Sdk="Aspire.AppHost.Sdk/&v;" />',
            "a DTD",
        ),
        (b'<Import Sdk="Aspire.AppHost.Sdk/13.5.4" />', "not an MSBuild project"),
    ],
)
def test_a_file_that_cant_be_read_safely_as_a_project_is_refused(text, reason):
    with pytest.raises(msbuild.NotAProject, match=reason):
        msbuild.versioned_sdks(text)


CENTRAL = (
    Path(__file__).parents[1]
    / "fixtures/azure-egress-proxy/nuget-transitive/33eb4ad/base/Directory.Packages.props"
)


def test_the_central_file_gives_each_package_its_version():
    text = CENTRAL.read_bytes()
    assert msbuild.package_versions(text, "Microsoft.Extensions.Http") == ["10.0.12"]
    assert msbuild.package_versions(text, "microsoft.extensions.http") == ["10.0.12"]
    assert msbuild.package_versions(text, "Aspire.Hosting") == []


def test_a_package_version_may_be_a_child_an_update_or_given_twice():
    text = (
        b"<Project><ItemGroup>\n"
        b'  <PackageVersion Include="A"><Version>1.0.0</Version></PackageVersion>\n'
        b'  <PackageVersion Update="A" Version="1.1.0" />\n'
        b'  <PackageReference Include="A" Version="9.9.9" />\n'
        b"</ItemGroup></Project>"
    )
    assert msbuild.package_versions(text, "A") == ["1.0.0", "1.1.0"]


def test_a_central_file_that_cant_be_read_safely_is_refused():
    with pytest.raises(msbuild.NotAProject, match="a DTD"):
        msbuild.package_versions(b'<!DOCTYPE p [<!ENTITY v "1">]>\n<Project />', "A")


def project(*references: str, group: str = "<ItemGroup>") -> bytes:
    lines = "\n".join(f"    {r}" for r in references)
    return f"<Project>\n  {group}\n{lines}\n  </ItemGroup>\n</Project>\n".encode()


def test_a_plain_reference_that_includes_the_package_alone_is_a_pin():
    assert msbuild.pin_reference(project('<PackageReference Include="A" />'), "a")
    assert msbuild.pin_reference(
        project('<PackageReference Include="A" />', '<X Include="A" />'), "A"
    )


@pytest.mark.parametrize(
    "text",
    [
        project('<PackageReference Include="A" Version="1.0" />'),
        project('<PackageReference Include="A" versionOverride="[1.0,2.0)" />'),
        project('<PackageReference Include="A"><version>1.0</version></PackageReference>'),
        project('<PackageReference Include="A" PrivateAssets="all" />'),
        project('<packagereference Include="A" />', '<PackageReference Include="A" />'),
        project(
            '<PackageReference Include="B;a" VersionOverride="2.0" />',
            '<PackageReference Include="A" />',
        ),
        project(
            '<PackageReference include="A" />', '<PackageReference UPDATE="A" Version="2.0" />'
        ),
        project('<PackageReference Include="A" />', '<PackageReference Remove="A" />'),
        project('<PackageReference Include="A;B" />'),
        project('<PackageReference Include="A" />', group='<ItemGroup Condition="false">'),
        b'<Project><Target Name="T"><ItemGroup><PackageReference Include="A" />'
        b"</ItemGroup></Target></Project>",
        b'<Other><ItemGroup><PackageReference Include="A" /></ItemGroup></Other>',
        project(),
        # Another reference that may apply to it, as MSBuild reads it.
        project(
            '<PackageReference Include="A" />',
            '<PackageReference Update="*" VersionOverride="2" />',
        ),
        project(
            '<PackageReference Include="A" />',
            '<PackageReference Update="$(P)" VersionOverride="2" />',
        ),
        b"<Project>\n"
        b"  <ItemDefinitionGroup><PackageReference><VersionOverride>2</VersionOverride>"
        b"</PackageReference></ItemDefinitionGroup>\n"
        b'  <ItemGroup><PackageReference Include="A" /></ItemGroup>\n'
        b"</Project>\n",
    ],
)
def test_anything_else_isnt_a_pin(text):
    assert not msbuild.pin_reference(text, "A")


def test_a_pin_reference_that_cant_be_read_safely_is_refused():
    with pytest.raises(msbuild.NotAProject, match="a DTD"):
        msbuild.pin_reference(b'<!DOCTYPE p [<!ENTITY v "1">]>\n<Project />', "A")


def test_a_package_version_reads_names_without_case_and_in_lists():
    text = (
        b"<Project><ItemGroup>\n"
        b'  <packageversion include="B;a" version="1.0.0" />\n'
        b'  <PackageVersion Remove="A" />\n'
        b"</ItemGroup></Project>"
    )
    assert msbuild.package_versions(text, "A") == ["1.0.0", ""]


def test_a_project_without_a_reference_to_the_package_may_gain_a_pin():
    assert msbuild.unreferenced(project('<PackageReference Include="B" />'), "A")
    assert msbuild.unreferenced(project('<ProjectReference Include="..\\a\\a.csproj" />'), "A")


@pytest.mark.parametrize(
    "text",
    [
        project('<PackageReference Include="a" />'),
        project('<PackageReference Update="B;A" VersionOverride="2" />'),
        project('<PackageReference Remove="A" />', group='<ItemGroup Condition="false">'),
        project('<PackageReference Update="*" VersionOverride="2" />'),
        project('<PackageReference Include="$(P)" />'),
        b"<Project><ItemDefinitionGroup><PackageReference><VersionOverride>2</VersionOverride>"
        b"</PackageReference></ItemDefinitionGroup></Project>",
    ],
)
def test_a_reference_that_may_apply_to_the_package_already_leaves_no_room_for_a_pin(text):
    assert not msbuild.unreferenced(text, "A")


def central(*properties: str, group: str = "<PropertyGroup>") -> bytes:
    lines = "\n".join(f"    {p}" for p in properties)
    return f"<Project>\n  {group}\n{lines}\n  </PropertyGroup>\n</Project>\n".encode()


def test_the_subjects_central_file_manages_versions_centrally():
    props = TRANSITIVE / "base" / "Directory.Packages.props"
    assert msbuild.manages_centrally(props.read_bytes())
    assert msbuild.manages_centrally(
        central("<managepackageversionscentrally>True</managepackageversionscentrally>")
    )


@pytest.mark.parametrize(
    "text",
    [
        central(),
        central("<ManagePackageVersionsCentrally>false</ManagePackageVersionsCentrally>"),
        # MSBuild keeps the whitespace, and `'$(…)' == 'true'` then doesn't hold.
        central("<ManagePackageVersionsCentrally> true </ManagePackageVersionsCentrally>"),
        central("<ManagePackageVersionsCentrally>$(Cpm)</ManagePackageVersionsCentrally>"),
        central(
            "<ManagePackageVersionsCentrally>true</ManagePackageVersionsCentrally>",
            group="<PropertyGroup Condition=\"'$(X)' == ''\">",
        ),
        central(
            '<ManagePackageVersionsCentrally Condition="false">true'
            "</ManagePackageVersionsCentrally>"
        ),
        central(
            "<ManagePackageVersionsCentrally>true</ManagePackageVersionsCentrally>",
            "<ManagePackageVersionsCentrally>false</ManagePackageVersionsCentrally>",
        ),
        b"<Project><Target Name='T'><PropertyGroup><ManagePackageVersionsCentrally>true"
        b"</ManagePackageVersionsCentrally></PropertyGroup></Target></Project>",
    ],
)
def test_anything_else_doesnt_manage_versions_centrally(text):
    assert not msbuild.manages_centrally(text)


@pytest.mark.parametrize(
    "read",
    [
        msbuild.manages_centrally,
        lambda text: msbuild.unreferenced(text, "A"),
        lambda text: msbuild.sets_property(text, "P"),
    ],
)
def test_a_file_that_isnt_a_project_cant_tell(read):
    with pytest.raises(msbuild.NotAProject):
        read(b"<Other><PropertyGroup /></Other>")


@pytest.mark.parametrize(
    "text, sets",
    [
        (central("<managePackageVersionsCentrally>false</managePackageVersionsCentrally>"), True),
        (central("<P>x</P>", group="<PropertyGroup Condition=\"'$(X)' == ''\">"), False),
        (
            b"<Project><Target Name='T'><PropertyGroup><ManagePackageVersionsCentrally>true"
            b"</ManagePackageVersionsCentrally></PropertyGroup></Target></Project>",
            True,
        ),
        (central("<Nullable>enable</Nullable>"), False),
    ],
)
def test_a_project_may_set_a_property_anywhere(text, sets):
    assert msbuild.sets_property(text, "ManagePackageVersionsCentrally") is sets
