"""Follow the integration through GitHub's stages in one run (`sdlc prepare --follow`,
factory-visibility, design decision 1).

A followed run makes the run's pass (`prepare_units`) again on the same checkout and scan
record while a stage waits on GitHub, each pass with a new `Pass`, so it confirms the fork and
its guard again; the cap and the agent's limit count over the whole run, on `Run`. After each
pass it decides from the stage states of the integration's releasability, the release PR's
action and its CI on the subject (`decide`), never from their text, and either stops or sleeps
`FOLLOW_INTERVAL` and makes another pass. Each pass's record is kept as the pass ends, as a
run without --follow keeps its one record: its own units, agent steps and spending, and
`follow`, the pass's number, the stage it waits for or why the run stopped and on which stage,
the seconds so far, and the run's spending so far against its cap.
The clock and the sleep are given, so a whole followed run can be tested without waiting.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sdlc.prepare import prepare_units
from sdlc.prepare.fork import ci_stage
from sdlc.prepare.run import Pass, Run

# Seconds between passes; a pass reads what one run reads, so 30 passes an hour stay
# well inside the read token's rate limit.
FOLLOW_INTERVAL = 120
# Seconds CI may show no check runs on a tip, or a dispatched dry run may go unlisted, from the
# pass that first saw it so, before it counts as unknown: right after a push or a dispatch that
# is normal, but CI may never start.
START_LIMIT = 600
# The default of --follow-timeout, in minutes.
FOLLOW_TIMEOUT = 90

WAITING = ("pending", "not_started")
# A search for the unit that breaks CI that is still under way: its next step needs CI on
# the prefix it tests.
SEARCHING = ("testing", "pending")


@dataclass(frozen=True)
class Decision:
    """What a pass leaves: a stop and the stage it stopped on, or a wait for a stage in a
    state, with the commit its CI belongs to when it is CI that hasn't started."""

    stop: str | None
    stage: str | None
    state: str | None = None
    head: str | None = None


def decide(integration: dict[str, Any], release_pr: dict[str, Any], unexpected: bool) -> Decision:
    """Whether to stop after a pass, by the table of decision 1. A release PR opened or updated
    this pass, or kept holding the integration's tip, stops the run once its CI on the subject
    is known or awaits approval; one kept on an older head while the integration moved on
    doesn't, and the stages decide."""
    if unexpected:
        return Decision("unexpected", None)
    action = release_pr["action"]
    if action == "failed":
        return Decision("failed", "release_ci")
    found = release_pr.get("ci")
    holds_tip = action in ("opened", "updated") or (
        action == "kept" and found is not None and found["head"] == integration["tip"]
    )
    if holds_tip:
        state = ci_stage(found) if found is not None else {"state": "unknown"}
        if found is not None and state["state"] in WAITING and not state.get("awaiting_approval"):
            return Decision(None, "release_ci", state["state"], found["head"])
        return Decision("release_pr", "release_ci")
    stages = integration["releasable"]["stages"]
    if action == "none":
        # No release PR runs CI on the tip: one declined, or none opened without the guard.
        stages = [s for s in stages if s["stage"] != "release_ci"]
    search = integration.get("search", {})
    for stage in stages:
        if (
            stage["state"] == "failed"
            and stage["stage"] == "ci"
            and search.get("state") in SEARCHING
        ):
            testing = search["testing"]
            state = "not_started" if testing["result"] == "untested" else "pending"
            return Decision(None, "ci", state, testing["commit"])
        if stage["state"] in ("failed", "unknown"):
            return Decision(stage["state"], stage["stage"])
    for stage in stages:
        if stage["state"] in WAITING:
            return Decision(None, stage["stage"], stage["state"], integration["tip"])
    return Decision("nothing_to_release", None)


def follow(
    checkout: Path,
    run: Run,
    entries: list[dict],
    *,
    timeout: float,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    keep: Callable[[Run, dict[str, Any], dict[str, Any]], None],
) -> None:
    """Make passes until `decide` stops the run, CI that hasn't started passes `START_LIMIT`,
    or `timeout` seconds pass, giving `keep` each pass's integration, with its units in
    `entries`, and its record's `follow`. Each pass, each wait and the stop are reported
    (`Run.progress`)."""
    started = clock()
    first_seen: dict[tuple[str | None, str | None], float] = {}
    passes = 0
    while True:
        passes += 1
        run.progress(f"pass {passes}")
        run.this_pass = Pass(spent_before=run.spent)
        entries.clear()
        integration = prepare_units(checkout, run, entries)
        release_pr = run.this_pass.release_pr or {"action": "none"}
        decision = decide(integration, release_pr, bool(run.unexpected))
        now = clock()
        stop, stage = decision.stop, decision.stage
        if stop is None and decision.state == "not_started":
            seen = first_seen.setdefault((decision.stage, decision.head), now)
            if now - seen >= START_LIMIT:
                stop = "unknown"
        if stop is None and now - started + FOLLOW_INTERVAL > timeout:
            stop = "time_limit"
        found: dict[str, Any] = {"pass": passes, "seconds": round(now - started, 1)}
        found |= {"stop": stop} if stop is not None else {}
        found |= {"stage": stage} if stage is not None else {}
        spent = None if run.spent is None else round(run.spent, 6)
        found |= {"spent_usd": spent, "cap_usd": run.cap_usd}
        keep(run, integration, found)
        if stop is not None:
            run.progress(f"stopped: {stop}" + (f" on {stage}" if stage is not None else ""))
            return
        waits = f"{stage} ({decision.state})"
        run.progress(f"waiting {FOLLOW_INTERVAL}s for {waits}; pass {passes + 1}")
        sleep(FOLLOW_INTERVAL)
