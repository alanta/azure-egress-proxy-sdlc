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
