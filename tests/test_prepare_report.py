"""The prepare report, rendered from a prepare record alone."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from test_prepare_record import nuget_unit

from sdlc.prepare_record import schema
from sdlc.prepare_report import render
from sdlc.report import text

FIXTURE = Path(__file__).parent / "fixtures" / "records" / "prepare.valid.json"
HOSTILE = "<b>x</b> *bold* [x](http://evil.example) @user"
SCHEMA = schema()


def _resolved(node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        target: Any = SCHEMA
        for part in node["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        node = target
    return node


def _alternative(value: Any, node: dict[str, Any]) -> dict[str, Any] | None:
    """The branch of a oneOf that describes this value, by its kind and its constant fields."""
    for alt in map(_resolved, node.get("oneOf", [])):
        if isinstance(value, dict):
            props = alt.get("properties", {})
            if alt.get("type") == "object" and all(
                k in props and props[k].get("const", v) == v for k, v in value.items()
            ):
                return alt
        elif isinstance(value, list) and alt.get("type") == "array":
            return alt
        elif isinstance(value, str) and alt.get("type") == "string":
            return alt
    return None


def free_text_paths(value: Any, node: dict[str, Any], path: tuple = ()) -> list[tuple]:
    """Where the record holds a string its schema leaves free: no enum, constant, pattern or
    format. Whatever such a field holds can come from upstream, the subject or the agent."""
    node = _resolved(node)
    if "oneOf" in node:
        node = _alternative(value, node) or {}
    if isinstance(value, dict):
        return [
            p
            for k, v in value.items()
            if k in node.get("properties", {})
            for p in free_text_paths(v, node["properties"][k], (*path, k))
        ]
    if isinstance(value, list) and "items" in node:
        return [
            p for i, v in enumerate(value) for p in free_text_paths(v, node["items"], (*path, i))
        ]
    if isinstance(value, str) and not {"enum", "const", "pattern", "format"} & node.keys():
        return [path]
    return []


# The fixture, and the fixture with a NuGet unit's raises and pins beyond its plan.
@pytest.mark.parametrize("extend", [lambda record: None, nuget_unit])
def test_untrusted_text_is_escaped_in_every_free_text_field(extend):
    record = json.loads(FIXTURE.read_text())
    extend(record)
    paths = free_text_paths(record, {"type": "object", "properties": SCHEMA["properties"]})
    assert len(paths) > 100  # a walk that found nothing would prove nothing
    hostile = copy.deepcopy(record)
    for *parents, last in paths:
        holder = hostile
        for key in parents:
            holder = holder[key]
        holder[last] = HOSTILE
    out = render(hostile)
    assert "<b>" not in out and "<script>" not in out
    assert "[x](http" not in out.replace("`[x](http://evil.example)`", "")
    assert out.count(text(HOSTILE)) >= len(paths) // 2


def test_an_already_attempted_unit_is_listed_under_needs_the_maintainer():
    record = json.loads(FIXTURE.read_text())
    units = [u for u in record["units"] if u["outcome"] == "already_attempted"]
    out = render(record | {"escalations": [], "units": units})
    needs = out.split("## Needs the maintainer\n")[1].split("\n## ")[0]
    assert "- Stuck: the attempt at pypi-minor-patch failed" in needs
    assert "Nothing." not in needs
