"""Derived toolchain targets: which Go toolchain declarations follow a go directive raise."""

import re

import pytest

from sdlc.derive import Declaration, Undecidable, derived_targets, record_declarations

GOLANG = "dockerfile:proxy/Dockerfile:docker.io/library/golang"
CI = "github-actions:.github/workflows/ci.yml:go"
CI_2 = "github-actions:.github/workflows/ci.yml:go#2"
RELEASE = "github-actions:.github/workflows/release.yml:go"
GO = "gomod:proxy/go.mod:go"
RAISE = {"file": "proxy/go.mod", "directive": "go", "from": "1.25.14", "to": "1.26.0"}
CAUSE = {"file": "proxy/go.mod", "from": "1.25.14", "to": "1.26.0"}


def declarations(**values):
    files = {GOLANG: "proxy/Dockerfile", GO: "proxy/go.mod"}
    return [Declaration(i, files.get(i, i.split(":")[1]), v) for i, v in values.items()]


def derived(dep_id, current, version, cause=CAUSE):
    return {"dependency": dep_id, "current": current, "version": version, "raise": cause}


def test_the_declarations_of_the_old_line_follow_the_raise():
    found = derived_targets(
        [RAISE],
        [
            Declaration(GOLANG, "proxy/Dockerfile", "1.25-alpine"),
            Declaration(CI, ".github/workflows/ci.yml", "1.25"),
            Declaration(CI_2, ".github/workflows/ci.yml", "1.25.x"),
            Declaration(RELEASE, ".github/workflows/release.yml", "1.25.3"),
            Declaration(GO, "proxy/go.mod", "1.25.14"),
        ],
    )
    assert found == [
        derived(GOLANG, "1.25-alpine", "1.26-alpine"),
        derived(CI, "1.25", "1.26"),
        derived(CI_2, "1.25.x", "1.26.x"),
        derived(RELEASE, "1.25.3", "1.26.0"),
    ]


@pytest.mark.parametrize(
    "value",
    [
        "1.24",  # another line: the scan reports it as inconsistent already
        "1.26",  # already on the new line
        "1.26-alpine",
        "11.25",  # not the 1.25 line
        "1.250",
    ],
)
def test_a_declaration_on_another_line_is_left_alone(value):
    assert derived_targets([RAISE], [Declaration(CI, ".github/workflows/ci.yml", value)]) == []


@pytest.mark.parametrize(
    "value",
    [
        "1",  # floats; no line to compare
        "1.x",
        "^1.25",  # a range
        "${GO_VERSION}",
        "1.25rc1-alpine",
        "1.25.0-rc.1",  # a pre-release, not a tag suffix
        "1.25-beta2",
        "01.25",
        "\u0661.\u0662\u0665",  # other scripts' digits
        "1.25 ",
        "",
    ],
)
def test_a_toolchain_declaration_it_cant_read_cant_be_decided(value):
    # It might be on the old line: never left behind unseen.
    with pytest.raises(Undecidable, match="isn't a Go version it can follow"):
        derived_targets([RAISE], [Declaration(CI, ".github/workflows/ci.yml", value)])
    # Without a raise, nothing is read at all.
    assert derived_targets([], [Declaration(CI, ".github/workflows/ci.yml", value)]) == []


def test_a_go_mod_and_a_unit_target_are_never_derived():
    found = derived_targets(
        [RAISE],
        [
            Declaration("gomod:tools/go.mod:go", "tools/go.mod", "1.25.14"),
            Declaration(GOLANG, "proxy/Dockerfile", "1.25-alpine"),
            Declaration(CI, ".github/workflows/ci.yml", "1.25"),
        ],
        targets=[GOLANG],
    )
    assert found == [derived(CI, "1.25", "1.26")]


def test_a_prefix_and_a_suffix_stay():
    found = derived_targets([RAISE], [Declaration(CI, "ci.yml", "v1.25.3-bookworm")])
    assert found == [derived(CI, "v1.25.3-bookworm", "v1.26.0-bookworm")]


def test_no_go_raise_derives_nothing():
    toolchain = {"file": "proxy/go.mod", "directive": "toolchain", "from": None, "to": "go1.26.1"}
    removed = {"file": "proxy/go.mod", "directive": "toolchain", "from": "go1.25.1", "to": None}
    same_line = RAISE | {"to": "1.25.15"}
    for raises in ([], [toolchain], [removed], [same_line]):
        assert derived_targets(raises, [Declaration(CI, "ci.yml", "1.25")]) == []


def test_raises_to_different_lines_cant_be_decided():
    other = {"file": "tools/go.mod", "directive": "go", "from": "1.25.0", "to": "1.27.0"}
    with pytest.raises(
        Undecidable, match=re.escape("different Go lines: proxy/go.mod to 1.26.0, tools")
    ):
        derived_targets([RAISE, other], [Declaration(CI, "ci.yml", "1.25")])
    # Even when nothing would follow either: which line the toolchain is on can't be told.
    with pytest.raises(Undecidable):
        derived_targets([RAISE, other], [])


def test_two_raises_to_one_line_derive_once():
    other = {"file": "tools/go.mod", "directive": "go", "from": "1.24.3", "to": "1.26.0"}
    found = derived_targets(
        [other, RAISE],
        [Declaration(CI, "ci.yml", "1.25"), Declaration(RELEASE, "release.yml", "1.24")],
    )
    tools = {"file": "tools/go.mod", "from": "1.24.3", "to": "1.26.0"}
    assert found == [derived(CI, "1.25", "1.26"), derived(RELEASE, "1.24", "1.26", tools)]


def test_two_raises_that_would_move_one_declaration_apart_cant_be_decided():
    other = {"file": "tools/go.mod", "directive": "go", "from": "1.25.0", "to": "1.26.2"}
    # The line alone agrees.
    assert derived_targets([RAISE, other], [Declaration(CI, "ci.yml", "1.25")]) == [
        derived(CI, "1.25", "1.26")
    ]
    with pytest.raises(Undecidable, match=re.escape("1.26.0 and tools/go.mod to 1.26.2")):
        derived_targets([RAISE, other], [Declaration(CI, "ci.yml", "1.25.3")])


@pytest.mark.parametrize(
    ("to", "value", "why"),
    [
        ("1.26rc1", "1.25", "a pre-release"),
        ("1.26", "1.25.3", "can't be written with the 3 numbers"),
        ("1.26.0", "1.25.3.1", "can't be written with the 4 numbers"),
    ],
)
def test_a_version_a_declaration_cant_follow_cant_be_decided(to, value, why):
    with pytest.raises(Undecidable, match=why):
        derived_targets([RAISE | {"to": to}], [Declaration(CI, "ci.yml", value)])


def test_a_language_version_moves_a_line():
    assert derived_targets([RAISE | {"to": "1.26"}], [Declaration(CI, "ci.yml", "1.25")]) == [
        derived(CI, "1.25", "1.26", CAUSE | {"to": "1.26"})
    ]


@pytest.mark.parametrize("version", ["1", "go1.26.0", "1.26.0 ", "\u0661.\u0662\u0666.\u0660"])
def test_a_raise_without_a_go_line_cant_be_decided(version):
    with pytest.raises(Undecidable, match="not on a Go line"):
        derived_targets([RAISE | {"to": version}], [Declaration(CI, "ci.yml", "1.25")])


def test_the_same_inputs_give_the_same_targets():
    found = declarations(**{GOLANG: "1.25-alpine", CI: "1.25", RELEASE: "1.25"})
    first = derived_targets([RAISE], found)
    assert derived_targets([RAISE], list(reversed(found))) == first


def test_a_scan_records_declarations_are_what_its_alias_compared():
    def entry(dep_id, file, current, origin="declared"):
        return {"id": dep_id, "current": current, "origin": origin, "location": {"file": file}}

    scan = {
        "inventory": [
            entry(GOLANG, "proxy/Dockerfile", "1.25-alpine"),
            entry(CI, ".github/workflows/ci.yml", "1.25"),
            entry(GO, "proxy/go.mod", "1.25.14"),
            entry("gomod:proxy/go.mod:golang.org/x/net", "proxy/go.mod", "v0.58.0"),
        ],
        "consistency": [
            {"dependency": "Go toolchain", "compared": [GOLANG, CI, GO]},
            {"dependency": "Aspire", "compared": ["gomod:proxy/go.mod:golang.org/x/net"]},
        ],
    }
    assert record_declarations(scan) == [
        Declaration(GOLANG, "proxy/Dockerfile", "1.25-alpine"),
        Declaration(CI, ".github/workflows/ci.yml", "1.25"),
        Declaration(GO, "proxy/go.mod", "1.25.14"),
    ]
    # Nothing known is never "no declarations".
    assert record_declarations({"inventory": scan["inventory"]}) is None
    unresolved = scan | {"consistency": [{"dependency": "Go toolchain", "compared": [CI, RELEASE]}]}
    assert record_declarations(unresolved) is None
    empty = scan | {"consistency": [{"dependency": "Go toolchain", "compared": []}]}
    assert record_declarations(empty) == []
    # A declaration the scan couldn't read might be on the old line; one that floats needn't.
    reason = "Go toolchain: golang declares '${GO}-alpine', a variable the scan can't resolve, "
    gap = {"kind": "unparseable_source", "subject": "x/Dockerfile", "reason": reason + "so ..."}
    assert record_declarations(scan | {"gaps": [gap]}) is None
    floats = gap | {"reason": "Go toolchain: go declares '1.x', which floats to the newest release"}
    other = gap | {"reason": ".NET: dotnet-sdk declares 'latest', which isn't one version"}
    gomod = gap | {"subject": "proxy/go.mod", "reason": "Go toolchain: go declares '1.26rc1'"}
    assert len(record_declarations(scan | {"gaps": [floats, other, gomod]})) == 3
    assert record_declarations(scan | {"gaps": ["not a gap"]}) is None
