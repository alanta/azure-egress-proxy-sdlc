# Integrating units on the fork and delivering one release PR

## Status
Accepted. Partly supersedes [ADR-0001](ADR-0001-how-updates-are-applied.md): the fork, the credentials and the validation by the subject's CI still stand, but updates no longer reach the subject as a draft PR per unit.

## Created / Updated
17-Dec-2026

## Deciders
Marnix van Valen

## Context
Slice 2's first end-to-end runs on the subject (scan of `main` at `e93d706`) opened four draft PRs, #139 to #142, and every one failed CI. Units fought over one Go module: govulncheck reports every reachable vulnerability of the module, so each single-package PR failed on the findings the others fixed, and two PRs raised the `go` directive to 1.26.0 while a third moved it to 1.27.5, so merging one conflicted the rest. Each PR also reached the maintainer red and needed a look, which costs more than the updates save ([ADR-0003](ADR-0003-escalation-policy.md)).

The maintainer set the direction: a PR to the subject's `main` must not fail its validations, which must already have run, and must be releasable software. No partial work goes into `main`.

## Decision drivers
* **Releasable PRs only.** What reaches `main` has passed everything the factory can run.
* **Units depend on each other.** Updates of one module, and a toolchain raise that moves several files, can't be judged one at a time.
* **Maintainer time.** One thing to review, not one per unit.
* **Trust boundaries.** Code an agent wrote runs only on the machine account's fork, under a guard, never on the subject.
* **Determinism.** What joins, what is left out and when a release is ready are decided by code from CI results on fixed commits ([ADR-0002](ADR-0002-deterministic-decisions-agent-work.md)).

## Considered options

### Option 1: A draft PR per unit

The design of slice 2 so far: each unit's branch `sdlc/<unit>` on the fork and its own draft PR on the subject.

**Pro:**
* Simple, and each PR shows one change.

**Con:**
* The runs of #139 to #142 showed it: each PR fails on what the others fix, and the PRs conflict.
* Every PR reaches the subject before the whole is releasable.

### Option 2: PRs per unit, stacked where units overlap

Units that overlap are stacked, each PR on the branch of the one below.

**Pro:**
* Keeps one PR per change, and the order of merging is explicit.

**Con:**
* Each PR in the stack still reaches `main` before the whole is releasable. Rejected by the maintainer.
* The maintainer must merge in order, and a unit that fails stalls those above it.

### Option 3: An integration branch on the fork, one release PR

The factory integrates the units one by one on `sdlc/integration` on its fork, verifies each locally, runs the subject's CI and a release dry run on the fork under a guard, leaves out the unit that breaks them, and opens one PR into `main` only when the branch is releasable.

**Pro:**
* The PR to `main` is green, and releasable by what the factory can run.
* The maintainer reviews one PR, with each unit's evidence and its "needs review" reasons.
* A failing unit is found by deterministic search and left out, without holding the others.

**Con:**
* Actions runs on the fork, which needs a guard and a check on every run, since GitHub can't limit it to some branches.
* The loop is slower, because CI and the dry run must finish between stages.
* A flaky check can blame the wrong unit, which is retried once `main` moves.

## Decision
The decision has been made, by the maintainer, to adopt option 3: units are integrated on `sdlc/integration` on the fork and delivered as one release PR, because only that gives the subject a PR that has already passed its validations.

**The branch.** Selection orders the units (security, then lifecycle, then batch). Each is applied on the state below it, checked and verified in the sandbox, and gets one repair before it is left out with a marker. Groups of commits are kept, or carried when `main` moves, rather than redone.

**CI and the dry run on the fork.** The subject's `ci.yml` runs through a PR inside the fork, and `release.yml` runs as a snapshot build. Actions is enabled under the fork guard (read-only token, only those two workflows active, no secrets, pinned actions), checked before every push. Failed checks are compared with `main`'s CI; the integration gets one repair, then a search over prefixes of the branch finds the first unit that fails the new checks.

**The release PR.** A releasable branch (at least one unit, CI green, dry run passed, nothing held or declined) goes to `sdlc/release` and into one PR on `main`, ready for review, titled from its targets and opening its body with the reasons to review. A release PR closed by the maintainer declines its units for their targets. The factory never approves or merges.

### Consequences
* The maintainer gets one PR that is green, instead of several red ones. The first release PR, [alanta/azure-egress-proxy#154](https://github.com/alanta/azure-egress-proxy/pull/154) (Go 1.27.5 and 5 modules), passed its CI on the subject and was merged.
* Every run checks the guard, and pushes nothing when it isn't met.
* A release takes several runs, one stage each.
* The units' own PRs and branches of the earlier design are left as they are, and no longer carry changes.

### Potential next steps
* Update the release PR's units when the maintainer declines one, without a run that needs it (#76).
* NuGet packages that appear only in lock files (#57).

## Links
* [ADR-0001: How updates are applied](ADR-0001-how-updates-are-applied.md)
* [ADR-0002: Deterministic decisions, agent work](ADR-0002-deterministic-decisions-agent-work.md)
* [ADR-0003: When the factory involves the maintainer](ADR-0003-escalation-policy.md)
* [`integrated-release` design](../../openspec/changes/integrated-release/design.md): decisions 3, 8 and 10
* Evidence: the runs behind [the proposal](../../openspec/changes/integrated-release/proposal.md) (#139 to #142), and the runs of tasks 10.1 (scratch repository) and 10.2 (the subject, `19ea819`, release PR #154, and the run after its merge at `33eb4ad`) in [`tasks.md`](../../openspec/changes/integrated-release/tasks.md)
* [Running a prepare](../running-a-prepare.md)
