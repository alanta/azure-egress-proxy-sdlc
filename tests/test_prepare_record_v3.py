"""Version 3 of the prepare record: version 2 with a followed run, the stage states, the agent's
log and tool calls, and the status issue and need issues (factory-visibility, decision 6)."""

import ast
import json
from pathlib import Path

import pytest

from sdlc import prepare_record, prepare_record_v3
from sdlc.prepare_record import validate_prepare_record

RECORDS = Path(__file__).parent / "fixtures" / "records"
FIXTURE = RECORDS / "prepare.v3.valid.json"


@pytest.fixture
def record():
    return json.loads(FIXTURE.read_text())


def validate(record):
    return validate_prepare_record(record, version="3")


def agent_step(record):
    return next(
        s for u in record["units"] for s in u["steps"] if s["kind"] == "agent" and s["this_run"]
    )


def test_a_record_with_every_new_part_filled_is_valid(record):
    assert agent_step(record)["log"].startswith("logs/")
    assert {"follow", "status_issue", "needs"} <= record.keys()
    assert validate(record) == []


def test_the_new_parts_other_than_the_stages_may_be_left_out(record):
    for part in ("follow", "status_issue", "needs"):
        del record[part]
    for unit in record["units"]:
        for step in unit["steps"]:
            step.pop("log", None)
            step.pop("tool_calls", None)
    assert validate(record) == []


@pytest.mark.parametrize(
    ("change", "where"),
    [
        (lambda r: agent_step(r).update(log="runs/x.log"), "log"),
        (lambda r: agent_step(r).update(log="/var/logs/x.log"), "log"),
        (lambda r: agent_step(r).update(log="logs/../x.log"), "log"),
        (lambda r: agent_step(r).update(log="logs/..x.log"), "log"),
        (lambda r: agent_step(r).update(log="logs/a/b.log"), "log"),
        (lambda r: agent_step(r).update(tool_calls={"<b>x</b>": 1}), "tool_calls"),
        (lambda r: agent_step(r).update(tool_calls={"Bash": 0}), "tool_calls"),
        (lambda r: r["follow"].update(stop="gave_up"), "follow"),
        (lambda r: r["follow"].update({"pass": 0}), "follow"),
        (lambda r: r["follow"].pop("spent_usd"), "follow"),
        (lambda r: r["follow"].pop("stop") and r["follow"].pop("stage"), "follow"),
        (lambda r: r["follow"].pop("stage"), "follow"),
        (lambda r: r["follow"].update(stop="release_pr", stage="ci"), "follow"),
        (lambda r: r["follow"].update(stop="nothing_to_release"), "follow"),
        (lambda r: r["needs"].update(state="skipped"), "needs"),
        (lambda r: r["integration"]["releasable"]["stages"][0].update(state="done"), "stages"),
        (lambda r: r["integration"]["releasable"]["stages"][0].update(stage="build"), "stages"),
        (lambda r: r["integration"]["releasable"].pop("stages"), "releasable"),
        (lambda r: r["status_issue"].update(state="reopened"), "status_issue"),
        (lambda r: r["status_issue"].update(state="failed"), "status_issue"),
        (lambda r: r["status_issue"].update(reason="why"), "status_issue"),
        (lambda r: r["needs"]["needs"][0].update(key="not a hash"), "needs"),
        (lambda r: r["needs"]["needs"][0].update(category="other"), "needs"),
        (lambda r: r["needs"]["needs"][0].update(action="reopened"), "needs"),
    ],
)
def test_a_new_part_outside_its_schema_is_refused(record, change, where):
    change(record)
    problems = validate(record)
    assert any(where in p for p in problems), problems


def test_an_earlier_step_has_no_log(record):
    earlier = next(
        s for u in record["units"] for s in u["steps"] if s["kind"] == "agent" and not s["this_run"]
    )
    earlier["log"] = "logs/go-proxy-apply.log"
    assert validate(record)


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s.__setitem__(slice(2, 4), [s[3], s[2]]),  # out of order
        lambda s: s.__setitem__(2, s[3]),  # twice
        lambda s: s.pop(2),  # one skipped
        lambda s: s.pop(0),  # not from the first
    ],
)
def test_the_stages_are_those_checked_in_order(record, change):
    change(record["integration"]["releasable"]["stages"])
    assert validate(record) == [
        "$.integration.releasable.stages: not the stages in the order they are checked"
    ]


def test_each_need_is_listed_once_with_its_own_issue(record):
    needs = record["needs"]["needs"]
    needs[1]["key"] = needs[0]["key"]
    assert validate(record) == ["$.needs.needs: a need is listed twice"]
    needs[1]["key"], needs[1]["issue"] = "b" * 64, needs[0]["issue"]
    assert validate(record) == ["$.needs.needs: two needs name the same issue"]


def test_version_2s_checks_read_no_new_part_of_a_step():
    step = {"kind": "agent", "this_run": True, "log": "logs/x.log", "tool_calls": {"Bash": 1}}
    record = {
        "schema_version": "3",
        "follow": {},
        "status_issue": {},
        "needs": {},
        "units": [{"steps": [step]}],
        "integration": {"releasable": {"value": False, "stages": []}, "repair": {"step": step}},
    }
    v2 = prepare_record_v3.as_v2(record)
    assert v2.keys() == {"schema_version", "units", "integration"}
    assert v2["units"][0]["steps"][0] == {"kind": "agent", "this_run": True}
    assert v2["integration"]["repair"]["step"] == {"kind": "agent", "this_run": True}
    assert v2["integration"]["releasable"] == {"value": False}
    assert record["integration"]["repair"]["step"]["log"] == "logs/x.log"  # left as it was


def test_the_unchanged_part_is_held_to_version_2s_checks(record):
    record["units"][1]["position"] = 7
    assert any(".position" in p for p in validate(record))


@pytest.mark.parametrize(
    ("fixture", "version"), [("prepare.valid.json", "1"), ("prepare.v2.valid.json", "2")]
)
def test_earlier_versions_still_validate_against_their_own(fixture, version):
    record = json.loads((RECORDS / fixture).read_text())
    assert validate_prepare_record(record, version) == []


@pytest.mark.parametrize(("module", "newer"), [("v1", ("v2", "v3")), ("v2", ("v3",))])
def test_a_frozen_version_imports_no_newer_versions_module(module, newer):
    path = Path(prepare_record.__file__).with_name(f"prepare_record_{module}.py")
    imported = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported |= {node.module or ""} | {f"{node.module}.{a.name}" for a in node.names}
    assert not any(f"prepare_record_{n}" in name for name in imported for n in newer)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (
            lambda r: r["spending"].update(cap_usd=r["follow"]["cap_usd"] + 1),
            "$.spending.cap_usd: more than the run's cap",
        ),
        (
            lambda r: r["follow"].update(spent_usd=r["spending"]["spent_usd"] - 0.1),
            "$.spending.spent_usd: more than the run spent so far",
        ),
        (
            lambda r: r["follow"].update({"pass": 1, "spent_usd": r["follow"]["spent_usd"] + 1}),
            "$.follow: the first pass's spending isn't the run's so far",
        ),
    ],
)
def test_a_pass_spends_within_the_run(record, change, problem):
    change(record)
    assert validate(record) == [problem]
