import pytest

from sdlc.gover import directive_key, key, toolchain_key

ORDERED = [
    "1",
    "1.0",
    "1.9.0",
    "1.10",
    "1.25.14",
    "1.26",
    "1.26alpha1",
    "1.26beta1",
    "1.26beta2",
    "1.26rc1",
    "1.26rc2",
    "1.26.0",
    "1.26.1",
    "1.26.10",
    "1.27",
    "2.0.0",
]


def test_versions_follow_gos_order():
    keys = [key(v) for v in ORDERED]
    assert all(k is not None for k in keys)
    assert keys == sorted(keys)
    assert len(set(keys)) == len(keys)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "v1.26.0",
        "1.26.x",
        "1.026",
        "01.26",
        "1.26.0rc1",
        "1.26rc",
        "1.26.0.1",
        "go1.26.0",
        "1.26 ",
        "1.2\u0665",  # an Arabic-Indic digit five
        "1.26.0\n",
        "go1.26.0\n",
    ],
)
def test_a_value_that_isnt_a_go_version_has_no_place(value):
    assert key(value) is None


def test_a_toolchain_is_go_and_a_version():
    assert toolchain_key("go1.26.0") == key("1.26.0")
    assert toolchain_key("go1.26rc1") == key("1.26rc1")
    for value in (
        "1.26.0",
        "go1.26.0\n",
        "go1.2\u0665",
        "go1.26.0-custom",
        "go1.26.0+auto",
        "gccgo-go1.26.0",
        "default",
    ):
        assert toolchain_key(value) is None


def test_a_directive_is_read_as_its_kind():
    assert directive_key("go", "1.26.0") == key("1.26.0")
    assert directive_key("toolchain", "go1.26.0") == key("1.26.0")
    assert directive_key("toolchain", "1.26.0") is None
