# update-integration Specification

## Purpose
Update integration combines the selected units, one by one and in a deterministic order, on one branch of the fork, validates the whole with the subject's CI and a release dry run there, and decides when that branch is releasable, so that nothing reaches the subject's `main` before it is.

## Requirements

### Requirement: Integrate the units one by one

Each run SHALL build `sdlc/integration` on the fork as the scanned commit with each candidate unit's change on top, in the selection's order. The candidates SHALL be the selected units, minus those closed by the maintainer, those with a marker for the same scanned commit, targets and reasons, routine units without an applier, and units that need the agent and that the run can't give it. Each change SHALL be made, checked and verified on the integration's state so far, and SHALL join the branch only when it passes.

#### Scenario: Two units in order

- **WHEN** a run's candidates are `go-proxy` and then `gomod-minor-patch`, and both pass their check and verification
- **THEN** the branch is the scanned commit, then `go-proxy`'s change, then `gomod-minor-patch`'s change built on it

#### Scenario: A unit with a marker

- **WHEN** `gomod-minor-patch` has a marker for the scanned commit with the same targets and reasons
- **THEN** it isn't attempted, and it is recorded as already attempted

### Requirement: Mark each unit's commits

Every commit of a unit's change on the integration branch SHALL carry the unit's name in a trailer, with the scanned commit, its targets and reasons, and the derived targets and "needs review" reasons its check found, as only the host writes them. A kept unit, which isn't checked again, SHALL take its derived targets and review reasons for the record and the release PR from these trailers. Reading the branch SHALL split it into consecutive groups per unit, from the scanned commit up. A commit without the trailers, a unit that appears in two groups, or a scanned commit that isn't an ancestor SHALL make the branch unreadable, and it SHALL then be rebuilt from the scanned commit.

#### Scenario: A branch from a run reads back

- **WHEN** a run finds `sdlc/integration` with `go-proxy`'s apply and repair commits and then `gomod-minor-patch`'s apply commit
- **THEN** it reads two groups, `go-proxy` with its repair and `gomod-minor-patch`

#### Scenario: A foreign commit

- **WHEN** `sdlc/integration` has a commit without the trailers
- **THEN** the branch is unreadable, and it is rebuilt from the scanned commit

### Requirement: Commit as the machine account

Every commit the run makes on the fork's branches SHALL be authored and committed as the machine account: its login and its GitHub noreply address, `<id>+<login>@users.noreply.github.com`, with the id read from GitHub for the machine token at run time. When the token's account isn't the fork's, or GitHub's answer doesn't give its login and id, the run SHALL push nothing, as for a guard setting that isn't met. A carried commit SHALL be stamped again as the machine account. While the run may push, a group found for the same scanned commit with commits by any other identity SHALL NOT be kept, and SHALL NOT hold back the push of the branch built without it.

#### Scenario: A group made with an unattributed identity

- **WHEN** a run finds `go-proxy`'s group for the same scanned commit, made with an address GitHub links to no account
- **THEN** the group is built again, and the commits pushed to `sdlc/integration`, and from there to `sdlc/release`, are authored and committed as the machine account

#### Scenario: The token is another account's

- **WHEN** GitHub gives the machine token's login as another account than the fork's
- **THEN** nothing is pushed, and the guard's problem names the commit identity

### Requirement: Leave out a unit that fails and go on

A unit whose apply, check or verification fails after its one repair, or that can't be repaired, SHALL be left out of the integration. The next unit SHALL be built on the state without it. A unit left out for a definite failure SHALL get an empty marker commit on the scanned commit in its own branch `sdlc/<unit>`, recording its outcome, its targets and reasons, and whether a repair was spent. A unit left out for an unknown or transient result SHALL get no marker.

#### Scenario: The first unit fails

- **WHEN** `go-proxy` fails its verification and its repair fails too, and `gomod-minor-patch` comes next
- **THEN** `go-proxy` is left out with a marker, and `gomod-minor-patch` is built on the scanned commit

#### Scenario: Verification is unknown

- **WHEN** a unit's verification times out
- **THEN** the unit is left out of this run without a marker, recorded as verification unknown, and the next run attempts it again

### Requirement: Keep or carry what still holds

When the integration branch exists for the same scanned commit, the run SHALL keep, from the bottom, each group that is the next candidate's, with the same targets and reasons, sits on the integration's state so far, was judged by the current version of the gate rules, and whose commits were all authored and committed as the machine account, without checking or verifying it again, and build the rest. When `main` has moved, each candidate with a group of the same unit, targets and reasons on the old branch, judged by the current version of the gate rules, SHALL be carried: its commits applied onto the state so far, its agent steps judged again by the agent's containment rules, then checked and verified as a new change. A unit that can't be carried SHALL be built from scratch. The branch SHALL be pushed only when it differs from the fork's.

#### Scenario: Nothing changed

- **WHEN** a run finds the branch for the same scanned commit with the same units, targets and reasons
- **THEN** every group is kept, nothing is applied, checked or verified again, and nothing is pushed

#### Scenario: A new unit after the kept ones

- **WHEN** the branch holds `go-proxy` for the scanned commit, and the batch window opens with `gomod-minor-patch`
- **THEN** `go-proxy` is kept, and `gomod-minor-patch` is built on top of it

#### Scenario: Main moved

- **WHEN** `main` moved, and `go-proxy`, which the agent applied, is selected with the same targets and reasons
- **THEN** its commits are applied onto the new scanned commit and checked and verified, without starting the agent

#### Scenario: A carried unit conflicts

- **WHEN** a carried unit's commits don't apply onto the new state
- **THEN** the unit is built from scratch, with the applier or the agent

### Requirement: Run the subject's CI on the fork

The run SHALL keep `sdlc/base` on the fork at the scanned commit, and one PR inside the fork from `sdlc/integration` into `sdlc/base`, so that the subject's CI runs on the integration's tip through its own pull request trigger, with paths compared against the scanned commit. It SHALL never write the fork's default branch. It SHALL change no workflow for this.

#### Scenario: The integration is pushed

- **WHEN** a run pushes a new tip to `sdlc/integration`
- **THEN** the PR inside the fork exists, from `sdlc/integration` into `sdlc/base` at the scanned commit, and the subject's CI runs on the tip

#### Scenario: Main moved

- **WHEN** `main` moved since the last run
- **THEN** `sdlc/base` is moved to the new scanned commit before the integration is pushed

### Requirement: Run a release dry run on the fork

Once the subject's CI passed on the integration's tip, the run SHALL dispatch the subject's release workflow on `sdlc/integration` as a snapshot build without a tag, unless a dry run for that tip exists. It SHALL record the dry run's result and the outputs it built. A dry run SHALL publish nothing outside the fork.

#### Scenario: CI passed

- **WHEN** every check on the integration's tip passed, and no dry run exists for it
- **THEN** `release.yml` is dispatched on `sdlc/integration` with `snapshot: true` and no tag

#### Scenario: The dry run builds no image

- **WHEN** the subject's release workflow builds no image in a snapshot
- **THEN** the record says the dry run built the binaries only

### Requirement: Repair a failed integration once

When the integration's CI definitely failed on at least one readable check that isn't pre-existing, and the branch carries no integration repair, the agent SHALL get one repair of the whole integration, within the run's spending cap, with those checks' output bounded, cleaned and put in the prompt as data, and the other failed checks by name and group only. Its result SHALL be a group of its own on top of the units, named `integration`, checked against the commit below it with no dependency changed, and verified. A repair that fails SHALL leave nothing on the branch. Pending or unknown CI SHALL NOT be repaired.

#### Scenario: A new failure

- **WHEN** the integration's "Proxy image / Build proxy image" failed, and it was skipped on the scanned commit
- **THEN** the agent gets one repair with that check's output, and its checked and verified result is pushed on top of the units

#### Scenario: Only pre-existing failures

- **WHEN** the integration fails only checks that also fail on the scanned commit
- **THEN** no repair is made, and no search starts

### Requirement: Find the unit that breaks CI

When the integration's CI still fails after its repair, or no repair could run, on checks that aren't pre-existing, the run SHALL find the first prefix of the branch that fails them, taking the scanned commit as passing them. A prefix SHALL fail when one of those checks failed on its commit, and pass when each passed or was skipped there. Each run SHALL test at most one prefix, halfway between the highest known passing prefix and the lowest known failing one, by moving `sdlc/trial` to it inside a PR of the fork into `sdlc/base`. The unit at the top of the first failing prefix, or the integration repair when every unit prefix passes, SHALL be left out with outcome CI failed, a marker naming the checks, and the branch rebuilt without it.

#### Scenario: The second of four units breaks CI

- **WHEN** the integration of four units fails "Build and test .NET solution", the prefix with two units fails it, and the prefix with one unit passes it
- **THEN** the second unit is left out as CI failed, with a marker naming the check, and the branch is rebuilt with the other three

#### Scenario: A search in progress

- **WHEN** the prefix under test still has a check running
- **THEN** the run tests no other prefix, and records the search as pending

#### Scenario: The repair broke it

- **WHEN** the prefix with every unit passes the failing checks, and the tip with the integration repair fails them
- **THEN** the repair is left out, and the integration without it is the tip

### Requirement: Block the release on a failure main already has

A failed check of the integration that also failed on the scanned commit SHALL block the release, start no repair and no search, and be listed in the record and the report as needing the maintainer.

#### Scenario: govulncheck finds a vulnerability without a fix

- **WHEN** govulncheck fails on the integration and on the scanned commit, for a vulnerability no unit fixes
- **THEN** the integration isn't releasable, and the record lists the check as a failure `main` already has, needing the maintainer

### Requirement: Take every gate's result from the code

Every result a decision rests on, a change's check, its local verification, the CI of a commit on the fork or the subject, and the release dry run, SHALL be produced by the system's code or read by it from GitHub for that commit. The agent's result text, its log, and any file it writes SHALL NOT be evidence, and no decision SHALL parse them. From the agent's runtime the system SHALL read only the step's stop reason and its cost, which can fail an attempt or lower what is left of the spending cap, and never pass a gate.

#### Scenario: The agent says CI will pass

- **WHEN** the agent's result says the integration's checks pass
- **THEN** the run reads the tip's CI from GitHub and decides from that alone

#### Scenario: A commit's CI is read

- **WHEN** a check run on the integration's tip passed on the fork
- **THEN** the run records it from GitHub's check runs for that commit, read with the read-only token

### Requirement: Decide when the integration is releasable

The integration SHALL be releasable only when it holds at least one unit, every check on its tip on the fork is complete and none failed, the release dry run on its tip succeeded, no failure blocks the release, and no GitHub Actions check of the open release PR on the subject failed on that same tip. Anything unknown or pending SHALL make it not releasable, and the record SHALL say what it waits for.

#### Scenario: CI passed, dry run pending

- **WHEN** every check on the tip passed and the dry run is still running
- **THEN** the integration isn't releasable, and the record says it waits for the dry run

#### Scenario: The release PR's CI failed on the tip

- **WHEN** the release PR's head is the integration's tip, and a GitHub Actions check of its CI on the subject failed
- **THEN** the integration isn't releasable, the record says the release PR's CI failed on the tip, and the release PR is left as it is

#### Scenario: Nothing to release

- **WHEN** every candidate was left out, held or declined
- **THEN** the integration isn't releasable, and no release PR is opened
