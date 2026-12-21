"""A NuGet lock file, read as NuGet writes it, the same for every part of the system."""

import json
import re

import pytest

from sdlc import nuget_lock
from sdlc.nuget_lock import Locked, Pin


def test_a_lock_file_reads_by_framework_and_by_package_without_case():
    data = {
        "version": 2,
        "dependencies": {
            "net10.0": {
                "A": {"type": "Direct", "resolved": "1.0.0", "dependencies": {"B": "[2.0.0, )"}},
                "Core": {"type": "Project", "dependencies": {"A": "[1.0.0, )"}},
            },
            "net9.0": {"a": {"type": "Transitive", "resolved": "0.9.0"}},
        },
    }
    read = nuget_lock.frameworks(data)
    assert read["net10.0"]["a"].dependencies == {"b": "[2.0.0, )"}
    # The subject's own project is read, with what it needs, but has no version.
    assert read["net10.0"]["core"] == Locked(
        "Core",
        "Project",
        None,
        json.dumps({"contentHash": None, "dependencies": {"A": "[1.0.0, )"}, "requested": None}),
        {"a": "[1.0.0, )"},
    )
    found = nuget_lock.packages("packages.lock.json", json.dumps(data))
    assert list(found) == ["a"]
    name, pins = found["a"]
    assert name == "A"
    assert [(p.framework, p.type, p.resolved) for p in pins] == [
        ("net10.0", "Direct", "1.0.0"),
        ("net9.0", "Transitive", "0.9.0"),
    ]
    assert all(isinstance(p, Pin) for p in pins)


@pytest.mark.parametrize(
    ("frameworks", "reason"),
    [
        ([], "it has no dependencies by framework"),
        ({"net10.0": []}, "net10.0 isn't a set of packages"),
        ({"net10.0": {"A": []}}, "A in net10.0 isn't a package"),
        ({"net10.0": {"A": {}}}, "A in net10.0 has no type or version"),
        ({"net10.0": {"A": {"type": "Direct"}}}, "A in net10.0 has no type or version"),
        (
            {"net10.0": {"A": {"type": "Direct", "resolved": 1}}},
            "A in net10.0 has no type or version",
        ),
        (
            {"net10.0": {"A": {"type": "Direct", "resolved": "1", "dependencies": {"B": [1]}}}},
            "A in net10.0 has dependencies that aren't versions",
        ),
        (
            {
                "net10.0": {
                    "A": {"type": "Direct", "resolved": "1"},
                    "a": {"type": "Direct", "resolved": "2"},
                }
            },
            "net10.0 locks a twice",
        ),
    ],
)
def test_a_lock_file_of_the_wrong_shape_isnt_read(frameworks, reason):
    with pytest.raises(ValueError, match=re.escape(reason)):
        nuget_lock.frameworks({"dependencies": frameworks})
    with pytest.raises(ValueError, match=re.escape(f"lock.json can't be read: {reason}")):
        nuget_lock.packages("lock.json", json.dumps({"dependencies": frameworks}))


def test_text_that_isnt_json_isnt_read():
    with pytest.raises(ValueError, match=re.escape("lock.json can't be read: Expecting value")):
        nuget_lock.packages("lock.json", "")
