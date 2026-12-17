import pytest

from sdlc.gomodver import compare, is_release, major

# In golang.org/x/mod/semver's order, each before the next.
ORDERED = [
    "v0.55.0",
    "v0.56.0",
    "v0.58.1-0.20261009181718-2f1f834330b2",
    "v0.58.1-rc.1",
    "v0.58.1",
    "v0.60.0-alpha",
    "v0.60.0-alpha.1",
    "v0.60.0-alpha.beta",
    "v0.60.0-beta.2",
    "v0.60.0-beta.11",
    "v0.60.0",
    "v0.100.0",
    "v1.0.0",
    "v2.0.0+incompatible",
]


@pytest.mark.parametrize("index", range(len(ORDERED) - 1))
def test_versions_are_ordered_as_go_orders_them(index):
    a, b = ORDERED[index], ORDERED[index + 1]
    assert compare(a, b) == -1 and compare(b, a) == 1 and compare(a, a) == 0


def test_build_metadata_isnt_ordered():
    assert compare("v1.2.3+meta", "v1.2.3") == 0


@pytest.mark.parametrize(
    "version", ["1.2.3", "v1.2", "v01.2.3", "v1.2.3-", "v1.2.3-01", "", None, "v1." + "9" * 200]
)
def test_what_isnt_a_version_isnt_ordered(version):
    assert compare(version, "v1.0.0") is None and compare("v1.0.0", version) is None
    assert major(version) is None and not is_release(version)


@pytest.mark.parametrize(
    "version, released",
    [
        ("v0.60.0", True),
        ("v0.58.1-0.20261009181718-2f1f834330b2", False),
        ("v0.61.0-rc.1", False),
        ("v2.0.0+incompatible", False),
        ("v0.60.0\n", False),
    ],
)
def test_a_tagged_release_has_no_pre_release_nor_metadata(version, released):
    assert is_release(version) is released


def test_major():
    assert major("v0.58.1-0.20261009181718-2f1f834330b2") == 0 and major("v2.1.0") == 2
