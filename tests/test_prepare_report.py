"""The prepare report, rendered from a prepare record alone."""

import json
import re
from pathlib import Path

import pytest

from sdlc.prepare_record import validate_prepare_record
from sdlc.prepare_report import OUTCOMES, PRS, PUSHES, render
from sdlc.report import text

FIXTURE = Path(__file__).parent / "fixtures" / "records" / "prepare.valid.json"


@pytest.fixture
def record():
    return json.loads(FIXTURE.read_text())


def test_the_fixture_is_valid(record):
    assert validate_prepare_record(record) == []


def sections(out):
    """Each unit's section of the report, by unit name."""
    units = out.split("\n## Units\n")[1].split("\n## Closed PRs")[0]
    return {
        part.split("\n", 1)[0].removesuffix(" (breaking)"): part for part in units.split("### ")[1:]
    }


def test_every_part_of_the_record_appears_in_its_own_unit_section(record):
    out = render(record)
    found = sections(out)
    assert list(found) == [text(u["name"]) for u in record["units"]]
    for unit in record["units"]:
        sec = found[text(unit["name"])]
        assert OUTCOMES[unit["outcome"]] in sec
        if "pr" in unit:
            assert unit["pr"]["url"] in sec
        else:
            assert "- PR:" not in sec
        if "delivery" in unit:
            delivery = unit["delivery"]
            assert f"- Delivery: push {PUSHES[delivery['push']]}, PR {PRS[delivery['pr']]}" in sec
            if "error" in delivery:
                assert f"error: {text(delivery['error'])}" in sec
        else:
            assert "- Delivery:" not in sec
        for t in unit["targets"]:
            assert text(t["dependency"]) in sec and text(t["version"]) in sec
        if "stopped" in unit:
            stopped = unit["stopped"]
            assert text(stopped["detail"]) in sec
            for key in ("dependency", "file"):
                if key in stopped:
                    assert text(stopped[key]) in sec
            if "line" in stopped:
                assert f":{stopped['line']})" in sec
        if "branch" in unit:
            assert text(unit["branch"]["name"]) in sec
            assert text(unit["branch"]["base"]) in sec
            for t in unit["branch"]["targets"]:
                assert f"branch target: {text(t['dependency'])}" in sec
        for step in unit["steps"]:
            for path in step["changed_files"]:
                assert text(path) in sec
            if step["kind"] == "agent":
                for key in ("role", "model", "claude_code_version"):
                    assert text(step[key]) in sec
                assert step["prompt_sha256"][:12] in sec
                assert step["image"].split("@sha256:")[1][:12] in sec
                assert str(step["result"]["turns"]) in sec
        if "check" in unit:
            check = unit["check"]
            assert f"Check: {check['result']}" in sec
            for failure in check["failures"]:
                assert text(failure["dependency"]) in sec and text(failure["detail"]) in sec
            for c in check["transitive_changes"]:
                assert text(c["name"]) in sec and c["to"] in sec
            for path in check["review_paths"]:
                assert "needs review: " in sec and text(path) in sec
            assert ("needs review" in sec) == check["needs_review"]
        if "ci" in unit:
            assert f"CI: {unit['ci']['state']}" in sec
            for run in unit["ci"]["check_runs"]:
                assert text(run["name"]) in sec
            if "reason" in unit["ci"]:
                assert text(unit["ci"]["reason"]) in sec
    for closed in record["closed_prs"]:
        assert closed["pr"]["url"] in out and text(closed["reason"]) in out
    for left in record["batch_prs_left_open"]:
        assert left["pr"]["url"] in out and text(left["unit"]) in out
    for kept in record["prs_not_closed"]:
        assert kept["pr"]["url"] in out and text(kept["reason"]) in out


def test_closing_not_done_says_why(record):
    record.update(
        closing={"state": "not_done", "reason": "GitHub answered 502"},
        closed_prs=[],
        batch_prs_left_open=[],
        prs_not_closed=[],
    )
    assert "wasn't done, so none was closed: GitHub answered 502" in render(record)


def test_a_unit_with_no_pr_says_none(record):
    assert "[#" not in sections(render(record))["yarp"]


def test_stopped_without_dependency_file_or_line(record):
    sec = sections(render(record))["serilog"]
    assert "- Stopped: the change failed its check (1 failures)\n" in sec


def test_a_failed_attempt_and_its_marker_are_shown(record):
    sec = sections(render(record))["serilog"]
    assert "- Marker of the failed attempt: pushed to the fork" in sec
    assert "replaced by the marker of this run's failed attempt (pushed)" in sec
    assert "    - attempt failed: the agent's change failed its check" in sec
    sec = sections(render(record))["xunit"]
    assert "- Outcome: already attempted" in sec
    assert "unchanged, it remembers an attempt that failed" in sec
    assert "attempt failed: what the agent left was refused" in sec
    assert "- Outcome: deferred" in sections(render(record))["moq"]


def test_stopped_with_dependency_file_and_line(record):
    sec = sections(render(record))["yarp"]
    assert "[nuget:Yarp.ReverseProxy] (Directory.Packages.props:12)" in sec.replace("\\", "")


def test_an_unchanged_branch_says_why(record):
    sec = sections(render(record))["golang.org-x-crypto"]
    assert "unchanged, nothing changed since the last run" in sec
    record["units"][1]["outcome"] = "check_failed"
    record["units"][1]["check"]["result"] = "failed"
    record["units"][1]["check"]["failures"] = [{"kind": "unknown", "detail": "no inventory"}]
    sec = sections(render(record))["golang.org-x-crypto"]
    # With no step of this run, the check was of the fork's branch, which is kept.
    assert "unchanged, the fork's branch was checked again, and isn't rebuilt" in sec
    record["units"][1]["steps"][-1]["this_run"] = True
    sec = sections(render(record))["golang.org-x-crypto"]
    assert "unchanged, this run's change failed its check" in sec


def test_agent_steps_are_split_over_short_lines(record):
    out = render(record)
    assert "image ghcr.io/alanta/sdlc-agent@sha256:cdcdcdcdcdcd," in out
    assert "cd" * 33 not in out and "ab" * 33 not in out
    assert max(len(line) for line in out.splitlines() if "image" in line) < 100


def test_added_and_removed_transitive_changes(record):
    changes = record["units"][0]["check"]["transitive_changes"]
    changes.append({**changes[0], "name": "New.Pkg", "from": None, "to": "2.0.0"})
    changes.append({**changes[0], "name": "Old.Pkg", "from": "1.0.0", "to": None})
    sec = sections(render(record))["azure-identity"]
    assert "New.Pkg added 2.0.0" in sec
    assert "Old.Pkg removed 1.0.0" in sec
    assert "unknown" not in sec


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
    assert re.search(r"CI: unknown on commit [0-9a-f]{40}: no check runs yet", out)
    assert "checks unknown" in out


def test_an_agent_error_is_shown(record):
    step = record["units"][5]["steps"][0]
    step["result"] = {"error": "crashed"}
    assert "error: crashed" in render(record)


def test_the_review_mark_names_its_paths(record):
    assert "needs review: .github/workflows/build.yml" in render(record)


def test_a_go_directive_raise_is_listed_and_marks_review(record):
    sec = sections(render(record))["golang.org-x-crypto"]
    assert "Go directive raised: go in go.mod from 1.25.14 to 1.26.0" in sec
    assert "needs review: the Go directive raise" in sec

    raised = record["units"][1]["check"]["directive_raises"]
    raised.append({"file": "go.mod", "directive": "toolchain", "from": None, "to": "go1.26.1"})
    sec = sections(render(record))["golang.org-x-crypto"]
    assert "toolchain in go.mod from no toolchain line to go1.26.1" in sec


def test_a_redundant_toolchain_removal_says_why(record):
    raised = record["units"][1]["check"]["directive_raises"]
    raised[0].update({"from": "1.21.0", "to": "1.24.0"})
    raised.append({"file": "go.mod", "directive": "toolchain", "from": "go1.22.3", "to": None})
    sec = sections(render(record))["golang.org-x-crypto"]
    assert "Go directive raised: go in go.mod from 1.21.0 to 1.24.0" in sec
    assert (
        "Go directive: removed `toolchain go1.22.3` from go.mod "
        "(redundant after raising go to 1.24.0)"
    ) in sec
    assert "None" not in sec


def test_untrusted_text_is_escaped_in_every_free_text_field(record):
    evil = "<b>x</b> *bold* [x](http://evil.example) @user"
    shown = text(evil)
    unit, crypto, go, yarp, serilog = (record["units"][i] for i in (0, 1, 2, 4, 5))
    yarp["stopped"].update(detail=evil, file=evil, dependency=evil)
    serilog["check"]["failures"][0].update(detail=evil, dependency=evil, file=evil)
    unit["check"]["transitive_changes"][0].update(name=evil, file=evil, to=evil)
    unit["check"]["compared"][0] = evil
    unit["check"]["changed_paths"][0] = evil
    go["check"]["review_paths"][0] = evil
    unit["steps"][0]["changed_files"][0] = evil
    crypto["steps"][1]["model"] = evil
    crypto["steps"][1]["role"] = evil
    crypto["steps"][1]["claude_code_version"] = evil
    crypto["steps"][1]["result"] = {"error": evil}
    unit["ci"]["check_runs"][0].update(name=evil, status=evil, conclusion=evil)
    record["units"][3]["ci"]["reason"] = evil
    unit["targets"][0].update(dependency=evil, version=evil, current=evil)
    unit["branch"]["targets"][0].update(dependency=evil, version=evil)
    record["closed_prs"][0]["reason"] = evil
    record["prs_not_closed"][0]["reason"] = evil
    out = render(record)
    assert "<b>" not in out and "<script>" not in out
    assert "[x](http" not in out.replace("`[x](http://evil.example)`", "")
    assert out.count(shown) >= 20


def test_a_repair_says_what_the_agent_got_and_how_it_ended(record):
    sec = sections(render(record))["go-1.25"]
    assert "- Repair: made this run, and its change passed its check" in sec
    assert "sdlc/go-1.25, repaired (pushed)" in sec
    assert "  - failed checks given: build (failure); the agent got every failed check's" in sec
    sec = sections(render(record))["golang.org-x-crypto"]
    assert "- Repair: none, the branch already carries a repair" in sec

    repaired = next(u for u in record["units"] if u["name"] == "go-1.25")
    repaired["repair"]["output"] = "unavailable"
    sec = sections(render(record))["go-1.25"]
    assert "couldn't be read, so the agent got their names and conclusions only" in sec


def test_a_repair_deferred_while_ci_awaits_approval_says_why(record):
    pending = next(u for u in record["units"] if u["outcome"] == "checks_passed")
    pending["outcome"] = "checks_pending"
    scan = {"name": "Aikido Security", "status": "completed", "conclusion": "failure"}
    pending["ci"].update(
        state="pending",
        check_runs=[scan | {"app": "aikido-pr-checks"}],
        awaiting_approval=True,
        reason="CI awaits approval: approve it.",
    )
    pending["repair"] = {"state": "deferred", "detail": "the subject's CI awaits approval"}
    assert validate_prepare_record(record) == []
    sec = sections(render(record))[pending["name"]]
    assert "- Repair: deferred to a later run: the subject's CI awaits approval" in sec
    assert "CI awaits approval: approve it." in sec


def test_a_failed_repair_shows_its_check(record):
    failed = next(u for u in record["units"] if u["outcome"] == "checks_failed")
    failed["repair"] = {
        "state": "failed",
        "detail": "the repaired change failed its check (1 failures)",
        "failed_checks": [{"name": "test", "conclusion": "failure"}],
        "output": "partial",
        "check": failed["check"]
        | {"result": "failed", "failures": [{"kind": "unknown", "detail": "no inventory"}]},
    }
    failed["steps"][-1] |= {"this_run": True, "failed": "check_failed"}
    failed["branch"]["state"] = "marked"
    failed["marker"] = {"state": "pushed"}
    sec = sections(render(record))[failed["name"]]
    assert "- Repair: attempted this run, and failed: the repaired change failed" in sec
    # The fork had the change, yet the marker was pushed on top of it: the line says so.
    assert (
        "- Delivery: push not needed, the fork has the checked head; a marker commit was "
        "pushed on top of it, with [skip ci], so the PR's change and CI stay as they were; "
        "PR title and body unchanged\n"
    ) in sec
    assert "PR unchanged" not in sec
    assert "kept, with the marker of this run's failed repair on top (pushed)" in sec
    assert "  - Check: failed;" in sec and "    - failure, unknown: no inventory" in sec
