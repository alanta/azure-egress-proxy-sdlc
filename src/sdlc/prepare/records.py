"""The prepare record of a run: units, integration, escalations, spending and tools; and
writing it, validated, with its report."""

import json
import sys
from pathlib import Path
from typing import Any

from sdlc import (
    verify_policy,
)
from sdlc.prepare.reasons import HELD, MINIMUM_USD, MODULES_SHOWN, RECORD_VERSION
from sdlc.prepare.run import Run, tools
from sdlc.prepare_record import validate_prepare_record
from sdlc.prepare_report import render
from sdlc.report import count as counted


def spending(run: Run) -> dict[str, Any]:
    """The record's spending: the run's limits and what its agent steps cost."""
    spent: dict[str, Any] = {
        "cap_usd": run.cap_usd,
        "step_usd": run.step_usd,
        "minimum_usd": MINIMUM_USD,
        "spent_usd": None if run.spent is None else round(run.spent, 6),
    }
    if run.spent is None:
        spent["reason"] = "the cost of an agent step couldn't be read"
    return spent


def escalations(units: list[dict[str, Any]], guard: dict[str, Any]) -> list[dict[str, Any]]:
    """What needs the maintainer, from facts this run's code observed: each guard setting that
    isn't met stops every push; each unit held for a refused host; and each integrated unit
    with a reason for review, which the release PR lists."""
    found: list[dict[str, Any]] = []
    for problem in guard["problems"]:
        setting = problem["setting"]
        same = [f for f in found if f["concerns"] == {"setting": setting}]
        if same:
            same[0]["evidence"].append(problem["detail"])
            continue
        found.append(
            {
                "category": "permissions",
                "concerns": {"setting": setting},
                "reason": "A setting of the fork's guard isn't met, or couldn't be read, so "
                "nothing is pushed once that is found.",
                "evidence": [problem["detail"]],
                "holds": "pushes",
            }
        )
    for unit in units:
        if unit["outcome"] == HELD:
            found.append(
                {
                    "category": "supply_chain",
                    "concerns": {"unit": unit["name"]},
                    "reason": "The sandbox's proxy refused a host the unit's work asked for.",
                    "evidence": [unit["stopped"]["detail"]],
                    "holds": "unit",
                }
            )
        if unit.get("review"):
            found.append(
                {
                    "category": "review",
                    "concerns": {"unit": unit["name"]},
                    "reason": "The unit's change needs review before it is released.",
                    "evidence": [_evidence(r) for r in unit["review"]],
                    "holds": "nothing",
                }
            )
    return found


def _evidence(reason: dict[str, Any]) -> str:
    """A review reason as the escalation's evidence. A pseudo-version target is said to pin a
    commit, which holds for every one; whether no tagged release reaches a fix is the release
    PR's to say (decision 2). The modules a change adds transitively are listed under "review:
    supply chain", with their count (the maintainer's decision 5)."""
    if reason["kind"] == "transitive_modules":
        modules = reason["modules"]
        shown = ", ".join(modules[:MODULES_SHOWN])
        more = len(modules) - MODULES_SHOWN
        return f"review: supply chain: adds {counted(len(modules), 'module')} transitively: " + (
            f"{shown} and {more} more" if more > 0 else shown
        )
    if reason["kind"] == "pseudo_version":
        return f"pseudo_version: {reason['dependency']} pins a commit"
    if reason["kind"] == "raised_target":
        return (
            f"raised_target: {reason['dependency']} raised past its target to "
            f"{reason['version']} by Go's version selection"
        )
    detail = reason.get("path") or reason.get("dependency")
    return f"{reason['kind']}: {detail}" if detail else reason["kind"]


def record(
    run: Run,
    units: list[dict[str, Any]],
    integration: dict[str, Any],
    *,
    scan_path: str,
    prepared_at: str,
    date_source: str = "scan",
    follow: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The prepare record of a run that built `integration` from `units`. `date_source` says
    whether selection was made for the scan's date or for `--date`; `follow` is how a followed
    run went."""
    scan = run.scan
    prepared = {
        "schema_version": RECORD_VERSION,
        "scan": {"path": scan_path, "commit": scan["subject"]["commit"]},
        "subject": {"repository": run.fork.subject},
        "fork": _fork_record(run),
        "prepared_at": prepared_at,
        "date": {"value": scan["selection"]["date"], "source": date_source},
        "tools": tools(run),
        "verification_policy": policy_source(run.verification_policy),
        "units": units,
        "integration": integration,
        "release_pr": run.this_pass.release_pr
        or {"action": "none", "reason": "This run didn't get as far as the release PR."},
        "escalations": escalations(units, integration["guard"]),
        "spending": spending(run),
    }
    return prepared | ({"follow": follow} if follow is not None else {})


def _fork_record(run: Run) -> dict[str, Any]:
    """The fork as the record lists it, with the commit identity once the guard read it."""
    fork: dict[str, Any] = {"account": run.fork.account, "repository": run.fork.repository}
    identity = run.this_pass.identity
    if identity is not None:
        fork["commit_identity"] = {"name": identity[0], "email": identity[1]}
    return fork


def policy_source(policy: verify_policy.VerifyPolicy) -> dict[str, str]:
    """Where the verification policy came from. A trial file given by an absolute path is
    named by its file name alone, so the record names no local directory."""
    source = dict(policy.source)
    if source.get("source") == "trial" and Path(source["path"]).is_absolute():
        source["path"] = Path(source["path"]).name
    return source


def write(prepared: dict[str, Any], record_path: Path) -> bool:
    """Validate the prepare record and write it, with its report, next to the scan's record at
    `record_path`, saying where on standard output; or say why not on standard error, keeping
    an invalid record as prepare.invalid.json for whoever looks into it. Whether it was
    written."""
    problems = validate_prepare_record(prepared, RECORD_VERSION)
    if problems:
        print("error: the prepare record fails its schema:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        kept = record_path.with_name("prepare.invalid.json")
        try:
            kept.write_text(json.dumps(prepared, indent=2) + "\n")
            print(f"the invalid prepare record is kept as {kept}", file=sys.stderr)
        except OSError as error:
            print(f"the invalid prepare record couldn't be kept either: {error}", file=sys.stderr)
        return False
    json_path = record_path.with_name("prepare.json")
    report_path = record_path.with_name("prepare.md")
    try:
        json_path.write_text(json.dumps(prepared, indent=2) + "\n")
        report_path.write_text(render(prepared))
    except OSError as error:
        print(f"error: {error}; no prepare record written", file=sys.stderr)
        return False
    print(f"prepare record: {json_path}")
    print(f"prepare report: {report_path}")
    return True
