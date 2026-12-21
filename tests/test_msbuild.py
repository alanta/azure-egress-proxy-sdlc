"""The versioned MSBuild SDKs a project file declares (transitive-nuget)."""

from pathlib import Path

import pytest

from sdlc import msbuild

APPHOST = (
    Path(__file__).parents[1]
    / "fixtures/azure-egress-proxy/nuget-transitive/33eb4ad/base/src/AppHost/AppHost.csproj"
)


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


def test_a_package_reference_gives_its_versions_and_how_it_names_the_package():
    text = (
        b"<Project><ItemGroup>\n"
        b'  <PackageReference Include="A" />\n'
        b'  <PackageReference Include="a" VersionOverride="[1.0,2.0)" />\n'
        b'  <PackageReference Update="A"><Version>$(AVersion)</Version></PackageReference>\n'
        b'  <PackageVersion Include="A" Version="9.9.9" />\n'
        b'  <PackageReference Include="B" Version="1.0.0" />\n'
        b"</ItemGroup></Project>"
    )
    assert msbuild.package_references(text, "A") == [
        ("Include", []),
        ("Include", ["[1.0,2.0)"]),
        ("Update", ["$(AVersion)"]),
    ]
