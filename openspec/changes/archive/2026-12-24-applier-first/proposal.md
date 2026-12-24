# Proposal

## Why

`nuget-root`, a unit of security fixes, never reaches the subject ([#107](https://github.com/alanta/azure-egress-proxy-sdlc/issues/107)). One of its seven targets is a major update, so the whole unit is breaking and goes to the agent, whose rules don't allow the edits the unit needs. The deterministic applier can make them, but is never asked. The failed attempt leaves a marker, so later runs don't try again, and nobody is told: the runs are green and the status issue says "Needs the maintainer: Nothing."

## What Changes

- **The deterministic applier goes first for every unit, breaking or not.** A breaking unit goes to the agent's apply step only when the applier has no plan for it, or when its attempt fails and the agent is allowed to do better. Its change is checked, verified and repaired like any other, so the agent adapts code only where something fails.
- **A breaking unit stays breaking.** Its release PR still asks for review, whoever made the change.
- **A NuGet package that only a lock file names can be pinned across a major version.** The applier plans such a pin today and then always fails it.
- **A stuck unit gets a need issue.** When a unit's attempt failed and its marker stops later runs, the machine account opens an issue on its fork that mentions the maintainer. It closes the issue once the unit is no longer stuck.

Not in this change:

- **Pre-existing check failures that block a release** ([#104](https://github.com/alanta/azure-egress-proxy-sdlc/issues/104)). The need added here could carry them later.
- **Clearing existing markers.** The two `sdlc/nuget-root` markers are deleted by hand, once.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `update-application`: the applier goes first for every unit; the agent applies a breaking unit only when the applier can't; a locked-only NuGet target can be pinned across a major.
- `update-escalation`: only a unit that still needs the agent is deferred at the spending cap.
- `status-issue`: a stuck unit is a need, with a need issue.

## Impact

- **Code:** the routing in `prepare/__init__.py` and `prepare/unit.py`, one rule in `nuget_apply.py`, and one need in `need_issues.py`. The check, the repair step and the marker don't change.
- **Record:** the category `stuck` in the one living `prepare-record.json`.
- **Decisions:** ADR-0002 sends breaking units straight to the agent. Its text is rewritten.
- **Cost:** a breaking unit the applier can make costs no agent money, and one agent unit instead of two when it needs a repair. An applier attempt takes a few minutes of the runner.
- **Permissions, tools and hosts:** nothing new.
