"""The prepare record of a run: units, integration, escalations, spending and tools; and
writing it, validated, with its report."""

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sdlc import fork_ci, status_issue, verify_policy
from sdlc.need_issues import closing_unread
from sdlc.prepare.reasons import HELD, MINIMUM_USD, MODULES_SHOWN, RECORD_VERSION
from sdlc.prepare.run import Run, tools
from sdlc.prepare_record import DETAIL_LENGTH, MOVE_KINDS, validate_prepare_record
from sdlc.prepare_report import move_text, pass_name, render
from sdlc.report import count as counted


def spending(run: Run) -> dict[str, Any]:
    """The record's spending: the pass's limits and what its agent steps cost. A run makes one
    pass, which has the run's cap; a pass of a followed run has what the run's earlier passes
    left of it, nothing once their cost is unknown, since no step starts then."""
    before = run.this_pass.spent_before
    cap = 0.0 if before is None else max(0.0, run.cap_usd - before)
    if before is None:
        spent: float | None = 0.0
    else:
        spent = None if run.spent is None else run.spent - before
    found: dict[str, Any] = {
        # Unrounded, as `Run.budget` takes it, so each step's budget holds against it.
        "cap_usd": cap,
        "step_usd": run.step_usd,
        "minimum_usd": MINIMUM_USD,
        "spent_usd": None if spent is None else round(spent, 6),
    }
    if spent is None:
        found["reason"] = "the cost of an agent step couldn't be read"
    return found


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
    PR's to say (decision 2). A raise or pin beyond the plan is said as the report says it, cut
    to the bound. The modules a change adds transitively are listed under "review: supply
    chain", with their count (the maintainer's decision 5)."""
    if reason["kind"] == "transitive_modules":
        modules = reason["modules"]
        shown = ", ".join(modules[:MODULES_SHOWN])
        more = len(modules) - MODULES_SHOWN
        return f"review: supply chain: adds {counted(len(modules), 'module')} transitively: " + (
            f"{shown} and {more} more" if more > 0 else shown
        )
    if reason["kind"] == "pseudo_version":
        return f"pseudo_version: {reason['dependency']} pins a commit"
    if reason["kind"] in MOVE_KINDS:
        return f"{reason['kind']}: {move_text(reason)}"[:DETAIL_LENGTH]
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


def write(
    prepared: dict[str, Any],
    record_path: Path,
    name: str = "prepare",
    say: Callable[[str], None] = print,
) -> bool:
    """Validate the prepare record and write it as `<name>.json`, with its report as
    `<name>.md`, next to the scan's record at `record_path`, saying where with `say`, standard
    output by default; or say why not on standard error, keeping an invalid record as
    `<name>.invalid.json` for whoever looks into it. Whether it was written."""
    problems = validate_prepare_record(prepared)
    if problems:
        print("error: the prepare record fails its schema:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        kept = record_path.with_name(f"{name}.invalid.json")
        try:
            kept.write_text(json.dumps(prepared, indent=2) + "\n")
            print(f"the invalid prepare record is kept as {kept}", file=sys.stderr)
        except OSError as error:
            print(f"the invalid prepare record couldn't be kept either: {error}", file=sys.stderr)
        return False
    json_path = record_path.with_name(f"{name}.json")
    report_path = record_path.with_name(f"{name}.md")
    try:
        json_path.write_text(json.dumps(prepared, indent=2) + "\n")
        report_path.write_text(render(prepared))
    except OSError as error:
        print(f"error: {error}; no prepare record written", file=sys.stderr)
        return False
    say(f"prepare record: {json_path}")
    say(f"prepare report: {report_path}")
    return True


def _still_waiting(prepared: dict[str, Any], earlier: dict[str, Any]) -> dict[str, Any]:
    """A later pass's record, in which what waited for the agent's budget in the `earlier` pass's
    still does while this pass couldn't settle it (actionable-needs, design decision 7). No agent
    starts once the budget is used up, so a unit is settled once it joined, failed with a marker,
    or is known to be closed by the maintainer; and the integration's repair once the
    integration was replaced, or this pass knows whether a repair is due."""
    waited = {u["name"] for u in earlier["units"] if "waits_for_budget" in u}
    units = []
    for unit in prepared["units"]:
        settled = (
            unit["outcome"] == "integrated"
            or "marker" in unit
            or ("closed_pr" in unit and not closing_unread(unit["closed_pr"]))
        )
        waits = unit["name"] in waited and not settled
        units.append(unit | {"waits_for_budget": True} if waits else unit)
    integration, repair = prepared["integration"], earlier["integration"].get("repair", {})
    if (
        "waits_for_budget" in repair
        and integration["push"]["state"] != "pushed"
        and fork_ci.repair_unknown(integration)
    ):
        integration = integration | {"repair": repair}
    return prepared | {"units": units, "integration": integration}


class NotWritten(Exception):
    """A pass's record couldn't be written; `write` said why."""


@dataclass
class Records:
    """Writes a run's prepare record next to the scan's record at `record_path`: a run's one,
    or each pass's of a followed run as the pass ends (`pass_name`), saying where in the run's
    progress, and the last again as the run's. Standard output gets the run's result once: each
    unit's outcome, and where the run's record is."""

    record_path: Path
    units: list[dict[str, Any]]
    date_source: str
    # The last pass's record, once it was written.
    last: dict[str, Any] | None = None
    # This run's latest attempt at each unit, as its entry by name, for the later passes that
    # only find its marker: any entry with a marker that wasn't found, as a push that failed may
    # still have reached the fork. Every pass has the same scan, so an entry stays true until
    # the run ends.
    attempts: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __call__(
        self, run: Run, integration: dict[str, Any], follow: dict[str, Any] | None = None
    ) -> None:
        """Build a pass's record, and write it when the run follows, and remember the attempts
        the pass made. What waited for the agent's budget in the pass before may still wait.
        Raises NotWritten."""
        prepared = record(
            run,
            list(self.units),
            integration,
            scan_path=self.record_path.name,
            prepared_at=datetime.now(UTC).isoformat(timespec="seconds"),
            date_source=self.date_source,
            follow=follow,
        )
        if self.last is not None:
            prepared = _still_waiting(prepared, self.last)
        if follow is not None:
            name = pass_name(follow["pass"])
            if not write(prepared, self.record_path, name, run.progress):
                raise NotWritten(f"pass {follow['pass']}'s prepare record couldn't be written")
        self.last = prepared
        self.attempts |= {
            u["name"]: u
            for u in prepared["units"]
            if "marker" in u and u["marker"]["state"] != "found"
        }

    def finish(
        self,
        keep: Callable[[dict[str, Any], dict[str, dict[str, Any]]], dict[str, Any]] | None,
    ) -> bool:
        """Keep the issues with `keep`, given the record and the run's `attempts` (none with
        None, which skips them), print each unit's outcome, `<unit>: <outcome>`, and what came
        of the issues, and write the last pass's record as the run's. Whether it was written.

        The issues are kept only for a record that passes validation, and are rendered from
        it; what came of them goes into the record, which is validated again as it is written
        (factory-visibility, design decisions 7 and 8)."""
        if self.last is None:
            return False
        prepared = self.last | (status_issue.SKIPPED if keep is None else status_issue.NOT_YET)
        if keep is not None and not validate_prepare_record(prepared):
            prepared |= keep(prepared, self.attempts)
        for unit in prepared["units"]:
            print(f"{unit['name']}: {unit['outcome']}")
        for line in status_issue.said(prepared):
            print(line)
        return write(prepared, self.record_path)
