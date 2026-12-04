"""The prepare report, rendered from a prepare record alone."""

import copy
import json
from pathlib import Path

import pytest

from sdlc.prepare_record import validate_prepare_record
from sdlc.prepare_report import OUTCOMES, render
from sdlc.report import text

FIXTURE = Path(__file__).parent / "fixtures" / "records" / "prepare.valid.json"


@pytest.fixture
def record():
    return json.loads(FIXTURE.read_text())


def test_the_fixture_is_valid(record):
    assert validate_prepare_record(record) == []


def test_every_part_of_the_record_appears(record):
    out = render(record)
    for unit in record["units"]:
        assert f"### {text(unit['name'])}" in out
        assert OUTCOMES[unit["outcome"]] in out
        if "pr" in unit:
            assert unit["pr"]["url"] in out
        for t in unit["targets"]:
            assert text(t["dependency"]) in out and text(t["version"]) in out
        if "stopped" in unit:
            assert text(unit["stopped"]["detail"]) in out
            if "file" in unit["stopped"]:
                assert text(unit["stopped"]["file"]) in out
        if "branch" in unit:
            assert text(unit["branch"]["name"]) in out
        for step in unit["steps"]:
            for path in step["changed_files"]:
                assert text(path) in out
            if step["kind"] == "agent":
                for key in ("role", "model", "image", "claude_code_version"):
                    assert text(step[key]) in out
                assert step["prompt_sha256"] in out
                assert str(step["result"]["turns"]) in out
        if "check" in unit:
            check = unit["check"]
            for failure in check["failures"]:
                assert text(failure["dependency"]) in out and text(failure["detail"]) in out
            for c in check["transitive_changes"]:
                assert text(c["name"]) in out and c["to"] in out
            for path in check["review_paths"]:
                assert text(path) in out
        if "ci" in unit:
            assert f"CI: {unit['ci']['state']}" in out
            for run in unit["ci"]["check_runs"]:
                assert text(run["name"]) in out
            if "reason" in unit["ci"]:
                assert text(unit["ci"]["reason"]) in out
    for closed in record["closed_prs"]:
        assert closed["pr"]["url"] in out and text(closed["reason"]) in out
    for left in record["batch_prs_left_open"]:
        assert left["pr"]["url"] in out and text(left["unit"]) in out


def test_the_summary_counts_each_outcome(record):
    out = render(record)
    assert "- checks passed: 1" in out
    assert "- apply failed: 1" in out
    assert "- PRs closed: 1" in out


def test_steps_say_which_ran_this_run(record):
    out = render(record)
    assert "applier, this run" in out
    assert "agent (repair), earlier run" in out


def test_unknown_is_shown_as_unknown(record):
    out = render(record)
    assert "CI: unknown: no check runs yet" in out
    assert "checks unknown" in out


def test_an_agent_error_is_shown(record):
    step = record["units"][5]["steps"][0]
    step["result"] = {"error": "crashed"}
    assert "error: crashed" in render(record)


def test_the_review_mark_names_its_paths(record):
    assert "needs review: .github/workflows/build.yml" in render(record)


def test_untrusted_text_is_escaped(record):
    record = copy.deepcopy(record)
    evil = "<script> *bold* [x](http://evil.example) @user"
    record["units"][4]["stopped"]["detail"] = evil
    record["closed_prs"][0]["reason"] = evil
    record["units"][5]["check"]["failures"][0]["detail"] = evil
    out = render(record)
    assert "<script>" not in out
    assert "`[x](http://evil.example)`" in out  # a code span, so nothing links
    assert out.count(text(evil)) == 3
