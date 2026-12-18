import pytest

from sdlc.pseudo import is_pseudo_version, of_go_module

# The examples of golang.org/x/mod/module's own tests, and the commit x/crypto's fix needed.
PSEUDO_VERSIONS = [
    "v0.0.0-20191109021931-daa7c04131f5",
    "v1.2.4-0.20191109021931-daa7c04131f5",
    "v1.2.3-pre.0.20191109021931-daa7c04131f5",
    "v1.2.3-rc.1.0.20191109021931-daa7c04131f5",
    "v2.0.0-20191109021931-daa7c04131f5+incompatible",
    "v1.2.4-0.20191109021931-daa7c04131f5+build.1",
    "v0.58.1-0.20261009181718-2f1f834330b2",
]

NOT_PSEUDO_VERSIONS = [
    "v1.2.3",
    "v1.2.3-pre",
    "v1.2.3-pre.1",
    "v2.0.0+incompatible",
    "0.0.0-20191109021931-daa7c04131f5",  # no v
    "v0.0.0-2019110902193-daa7c04131f5",  # 13 digits for the time
    "v0.0.0-201911090219311-daa7c04131f5",  # 15
    "v01.0.0-20191109021931-daa7c04131f5",  # a leading zero isn't semantic versioning
    "v1.2-0.20191109021931-daa7c04131f5",  # the shorthand Go's semver takes elsewhere
    "v1.2.4-01.20191109021931-daa7c04131f5",
    "v1.2.4-1.20191109021931-daa7c04131f5",  # a release's form ends in 0.
    "v1.2.4-0.20191109021931-daa7c04131f5+",  # empty build metadata
    "v1.2.4-0.20191109021931-daa_7c04131f5",
    "v1.2.4-0.20191109021931-daa7c04131f5\n",
    "v0.0.0-٢٠١٩١١٠٩٠٢١٩٣١-daa7c04131f5",
    "",
]


@pytest.mark.parametrize("version", PSEUDO_VERSIONS)
def test_go_s_pseudo_version_forms_are_pseudo_versions(version):
    assert is_pseudo_version(version)


@pytest.mark.parametrize("version", NOT_PSEUDO_VERSIONS)
def test_anything_else_isnt_a_pseudo_version(version):
    assert not is_pseudo_version(version)


@pytest.mark.parametrize(
    ("ecosystem", "expected"),
    [("go", True), ("nuget", False), ("docker", False), ("golang-version", False)],
)
def test_only_a_go_module_has_pseudo_versions(ecosystem, expected):
    entry = {"ecosystem": ecosystem}
    assert of_go_module(entry, "v0.0.0-20191109021931-daa7c04131f5") is expected
