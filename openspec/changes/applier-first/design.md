# Design

## Context

See proposal.md for why. What the code and the runs show (`main` at `c812558`, subject at `33eb4ad`):

- **The route is one `if`.** `prepare_unit` sends a unit to `agent.apply_unit` when it is `breaking`, else to `apply.apply_unit`. The check, the verification, the repair and the review reasons that follow don't ask who made the change.
- **The applier already reaches `nuget-root`.** Tried on a local copy of the subject at `33eb4ad`, with the scan record of run 51049905377 and the code of `c812558`. The applier took 161 seconds. It raised `Aspire.AppHost.Sdk` to 13.6.5 and Microsoft.Extensions.Http to 10.0.14, and pinned Microsoft.Bcl.Cryptography at 10.0.16 and YamlDotNet at 18.1.2. YamlDotNet needs its pin because Aspire.Hosting 13.6.5 asks for 18.1.0. The check passed, and so did the verification (`dotnet restore --locked-mode`, `dotnet build`). The subject's tests and its CI weren't run.
- **The agent can't do it.** `nuget-root`'s footprint holds lock files and `.cs` files. `Directory.Packages.props` and every project file are outside it.
- **A marker matches on the scanned commit, the targets and the reasons** (`Marker.matches`), not on the code that failed.

## Goals / Non-Goals

**Goals:**
- Deliver what the applier can make, whatever the unit's breaking mark says.
- Tell the maintainer once about each unit the factory has given up on.

**Non-Goals:**
- Changing what the check accepts, or what the agent may edit.
- Telling a transient applier failure from a lasting one (see Risks).

## Decisions

### 1. The applier's own answer decides who applies

`apply_unit` already says whether it has a plan, before it changes any file. `_plan` finds every target's line and calls `nuget_apply.plan` for the locked ones, and the first target it can't edit makes the whole unit `no_applier_yet`. `prepare_unit` calls the applier for every unit and reads that answer, so there is no separate "can it?" function that could disagree with the attempt.

*Alternative:* route only units with locked NuGet targets to the applier. That is a second rule about who applies, and the maintainer approved the general one.

**What this means for the other ecosystems.** The applier edits any version on a recorded line, so breaking Go, image and action units change route too:

| Breaking unit | Today | Applier first |
|---|---|---|
| Go module or `go` directive, with `golang` images and `go-version` | agent | applier, then `go mod tidy`; the agent if tidy fails |
| Image tag, action tag, SDK version in a workflow | agent | applier |
| Anything pinned by digest or commit SHA, or without a line | agent | agent |

- **Cost** goes down: no agent step where the edit is enough. The agent's apply of `go-proxy` (subject PR #154) changed only versions, `go.sum` and comments.
- **Comments go stale.** The agent also updated comments that name the old version, such as "the newest 1.25.x patch". The applier doesn't.
- **One risk grows.** A breaking update that needs a code change, but fails no check, no build and no CI job, now gets no agent's look at all. The agent had no release notes and the same commands to go by, so little is lost. The unit still says "breaking" under "Needs review".

This is wanted: it is point 1 of what the maintainer approved, and it makes these changes reproducible.

### 2. After a failed attempt: the agent, unless the unit has a locked NuGet target

The applier can have a plan and still fail: restore or tidy fails, or a target is still short. It then puts the checkout back, so the agent could start clean.

- **A breaking unit goes to the agent.** `go mod tidy` fails, for example, when a new version drops a package the code imports. Only a code change solves that, and today the agent gets to make it.
- **A unit with a target that only a NuGet lock file names stops as `apply_failed`.** The agent may not edit the SDK line, `Directory.Packages.props` or a pin, so it can't reach the target. `nuget_transitive.nuget_locked` on the unit's targets tells them apart.
- **A routine unit stops, as today.**

Stopping leaves no marker, as for a routine unit: a restore that failed may be nuget.org being down, and the next run tries again for free.

A breaking unit with a locked target and *no* plan still goes to the agent, as approved. It will usually stop there without a change, for about $0.07, and then be reported as stuck.

*Alternative:* never fall back. That takes breaking Go units away from the agent, which can do them today.

### 3. The agent's limits move to where the agent starts

`Run.withheld` is asked just before the agent's apply, no longer before the unit is touched. So with `--max-agent-units 0`, or with the cap spent, a breaking unit the applier can make still joins. One that needs the agent is deferred without a marker, as today.

### 4. The repair step and the check stay as they are

- **Budget and limits:** `_repair` asks `Run.withheld` and `Run.budget` itself, and counts as one agent unit. A unit the applier made and the agent repaired costs one, where an agent's apply and repair cost two.
- **What it may change:** `_repair` passes the check's derived targets to the agent, which widens the footprint to their files, but holds them to their recorded lines. Code (`.cs`, `.go`) is free to change.
- **The check still accepts the applier's moves.** `provenance` looks at each commit that moves a value, and accepts it when that is the applier's step and the change's first. A repair on top that doesn't move those values changes nothing. Tried on the change above, with a stand-in repair commit that edits a `.cs` file: the check passes, with the same derived targets, pins and raised target. A repair that moves one of them fails, as it should.

### 5. A pin may cross a major

After the SDK step, `nuget_apply._short` fails a target that the lock file resolves in another major than its plan. That rule was written when only routine units came here. A locked-only major update whose parents don't move would plan a pin and then fail on every run, unmarked. A target resolved in a *lower* major is now short, and is pinned. One resolved in a *higher* major still fails. The check needs no change: it compares a pin with the target's version alone.

### 6. A stuck unit is a need, not an escalation

A unit is **stuck** when it was left out and its marker, found or pushed this run, stops later runs: outcome `apply_failed`, `check_failed`, `verify_failed`, `ci_failed` or `already_attempted`, with a marker in state `pushed` or `found`. A `held` unit has its own escalation.

`needs_of` works it out from the record's units, as it does for a release PR awaiting approval, and `need_issues.keep` does the rest. This is the thinnest mechanism that notifies: an issue on the fork that mentions `@alanta`, with the token and permissions the factory already has. The status issue's "Needs the maintainer" reads `needs_of` too, so it stops saying "Nothing."

*Alternatives:* an escalation would need a fifth category in ADR-0003, and would hold a unit that is already out. A failed run would notify whoever GitHub picks for a scheduled workflow, daily, and would call a working factory broken. A comment on the status issue would notify too, but needs its own memory of what was already said.

**When it opens and closes.** The key is a hash of the category, the unit's name and its targets.

- **It opens** on the run that pushes the marker, or on the first run that finds one without an issue.
- **It isn't repeated.** While an issue with that key is open, nothing is written. A new scanned commit with the same targets keeps the key.
- **It closes** when the unit joins, is no longer selected, is closed by the maintainer, or has other targets. If the new targets fail too, that is a new attempt and a new issue.
- **It stays open** when this run can't tell: the unit is deferred, unknown, failed without a marker, or left alone for a closed PR whose closer or targets couldn't be read. That PR is looked at before the marker, so closing the issue then would open a second one once the marker is found again.
- **Closed by the maintainer,** it isn't opened again for those targets.

*Alternative:* key on the name alone. Unit names such as `nuget-root` live forever, so closing one issue would silence every later failure of that module.

#104 could use this mechanism later: another need that `needs_of` reads from the record, keyed on the failing checks.

### 7. Existing markers are deleted by hand

The `apply_failed` markers on both forks match the same scanned commit, targets and reasons, so they do block the retry after this ships. Deleting `sdlc/nuget-root` on each fork, once, clears them. *Alternative:* put a version of the applier in the marker. That is code for something that happened once.

## Risks / Trade-offs

- [An applier failure that lasts leaves no marker, so it isn't stuck and nobody is notified. Every run tries it again and shows `apply_failed` in the status issue.] → The same holds for routine units today. The maintainer chose not to be notified of it for now: the need would then also open during an outage of nuget.org.
- [A locked target the check still finds short after the applier's step goes to the agent's repair, which can't reach it.] → At most one repair, then a marker and a need issue. No run has shown it.
- [A transient applier failure sends a breaking Go or image unit to the agent, for work the next run would do for free. If the agent then fails too, its marker keeps the applier from trying again.] → The spending is bounded by the step budget and the run's cap, and the unit is stuck, so the maintainer gets a need issue that says how to have it tried again. Leaving out the marker would instead pay for the agent every day.
- [A pin across a major can break the package that brings it in, at run time.] → The unit is breaking and the pin is listed, so both are under "Needs review"; the build, the fork's CI and the dry run come first.

## Migration Plan

Merge, then delete `sdlc/nuget-root` on the scratch fork and test there, then delete it on the subject's fork before the next scheduled run. To roll back, revert the PR: units on the integration branch keep their trailers, which don't change. A revert leaves open `stuck` issues behind; close them by hand.
