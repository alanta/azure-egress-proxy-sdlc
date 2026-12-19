"""The checks a schema can't express, for version 3 of the prepare record, the version a run
writes (factory-visibility, design decision 6).

Version 3 is version 2 with new parts: how a followed run went (`follow`), the state of each
stage of the integration's releasability (`integration.releasable.stages`), the agent's console
log and tool calls on each agent step this run took, and the status issue and the need issues
(`status_issue`, `needs`). The part that is unchanged is held to version 2's checks; the new
parts get their own only where they guard what the status issue and the need issues render.
"""

from typing import Any

from sdlc import prepare_record_v2
from sdlc.prepare_record_v2 import CENTS

# The parts version 3 adds at the top of the record.
NEW_PARTS = ("follow", "status_issue", "needs")
# The parts it adds to an agent step.
NEW_STEP_PARTS = ("log", "tool_calls")
# The stages of releasability, in the order they are checked (`prepare.fork.releasable`).
STAGES = ("unit", "push", "ci", "dry_run", "release_ci")


def consistency_problems(record: dict[str, Any]) -> list[str]:
    problems = prepare_record_v2.consistency_problems(as_v2(record))
    problems += _stage_problems(record["integration"]["releasable"]["stages"])
    problems += _need_problems(record.get("needs"))
    problems += _pass_spending_problems(record)
    return problems


def as_v2(record: dict[str, Any]) -> dict[str, Any]:
    """The record without version 3's new parts: what version 2's checks read."""
    v2 = {k: v for k, v in record.items() if k not in NEW_PARTS}
    integration = dict(record["integration"])
    integration["releasable"] = {
        k: v for k, v in integration["releasable"].items() if k != "stages"
    }
    if "repair" in integration and "step" in integration["repair"]:
        integration["repair"] = integration["repair"] | {
            "step": _step_as_v2(integration["repair"]["step"])
        }
    v2["integration"] = integration
    v2["units"] = [u | {"steps": [_step_as_v2(s) for s in u["steps"]]} for u in record["units"]]
    return v2


def _step_as_v2(step: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in step.items() if k not in NEW_STEP_PARTS}


def _stage_problems(stages: list[dict[str, Any]]) -> list[str]:
    """The stages checked, in order, none skipped: the status issue reads them in order."""
    names = [s["stage"] for s in stages]
    if names != list(STAGES[: len(names)]):
        return ["$.integration.releasable.stages: not the stages in the order they are checked"]
    return []


def _pass_spending_problems(record: dict[str, Any]) -> list[str]:
    """A pass of a followed run spends within the run: its cap is what the run's cap left, and
    what it spent is in the run's spending so far; the first pass's are the run's."""
    follow, spending = record.get("follow"), record["spending"]
    if follow is None:
        return []
    problems = []
    if spending["cap_usd"] > follow["cap_usd"] + CENTS:
        problems.append("$.spending.cap_usd: more than the run's cap")
    spent, so_far = spending["spent_usd"], follow["spent_usd"]
    if spent is not None and so_far is not None and spent > so_far + CENTS:
        problems.append("$.spending.spent_usd: more than the run spent so far")
    if follow["pass"] == 1 and (
        abs(spending["cap_usd"] - follow["cap_usd"]) > CENTS
        or (spent is None) != (so_far is None)
        or (spent is not None and abs(spent - so_far) > CENTS)
    ):
        problems.append("$.follow: the first pass's spending isn't the run's so far")
    return problems


def _need_problems(needs: dict[str, Any] | None) -> list[str]:
    """One entry per need, and per issue: each need has its one issue on the fork."""
    if needs is None:
        return []
    problems = []
    keys = [n["key"] for n in needs["needs"]]
    if len(set(keys)) != len(keys):
        problems.append("$.needs.needs: a need is listed twice")
    issues = [n["issue"] for n in needs["needs"]]
    if len(set(issues)) != len(issues):
        problems.append("$.needs.needs: two needs name the same issue")
    return problems
