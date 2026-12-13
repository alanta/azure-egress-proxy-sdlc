# update-application Specification

## Purpose
Update application turns each selected unit into a change on its own branch, made by a deterministic applier or by a coding agent, and accepts the change only once deterministic checks have passed.

## Requirements

### Requirement: Start every unit from the scanned commit

Each unit's change SHALL be made on a fresh branch from the commit of `main` that the scan described, in a disposable checkout. Nothing from an earlier run's branch SHALL carry over into the change.

#### Scenario: A unit already has a branch

- **WHEN** a unit's branch from an earlier run exists, and `main` has moved since
- **THEN** the change is made again from the newly scanned commit

### Requirement: Apply routine units deterministically

A routine unit SHALL be applied by replacing each target's current version at the file and location the scan recorded, then refreshing the lock files of the affected ecosystem with its own tools.

#### Scenario: A NuGet update with a central version and lock files

- **WHEN** a routine unit raises a package declared in `Directory.Packages.props`, and projects lock their packages
- **THEN** the central version is changed and the lock files are regenerated with the .NET tools

#### Scenario: A Go module update

- **WHEN** a routine unit raises a module in `go.mod`
- **THEN** `go.mod` and `go.sum` are updated with the Go tools

#### Scenario: A container image tag

- **WHEN** a routine unit raises the tag of an image in a Dockerfile
- **THEN** the tag is changed where the scan recorded it, and no other line changes

### Requirement: Report units without an applier

A routine unit with a target the applier can't change, such as a reference pinned by digest, SHALL NOT be applied in part. It SHALL be reported as "no applier yet", with the target that stopped it.

#### Scenario: An action pinned by SHA

- **WHEN** a routine unit contains an action pinned by commit SHA
- **THEN** the unit is reported as "no applier yet", naming that action, and no branch is changed

### Requirement: Let the agent apply breaking units

A breaking unit SHALL be applied by a coding agent, in a single attempt per scanned commit and targets. The agent SHALL get the unit, its targets and the scan's evidence for it, with every string from upstream bounded in length. It SHALL NOT get upstream release notes, changelogs or PR text.

A run SHALL give the agent at most a set number of breaking units that need a change, two unless the run says otherwise, in the selection's order. Every other breaking unit that needs a change SHALL be recorded as deferred to a later run, with the reason, and SHALL NOT be attempted.

An attempt that fails, because the agent stops itself at its turns, its budget or the run's timeout, what it left is refused or changes nothing, or its change fails the check, SHALL be remembered on the unit's branch on the fork by a marker commit: an empty commit on the scanned commit, whose trailers record the base, the targets and the failed attempt in the system's own words, never the agent's. A failure that may be transient, such as a container that couldn't run, an API error, or a check that could only say what it couldn't establish, SHALL NOT be remembered. A later run that finds the marker, for the same scanned commit and targets, SHALL NOT give the unit to the agent again, and SHALL record it as already attempted, with the earlier outcome.

#### Scenario: A lifecycle move

- **WHEN** a lifecycle unit moves Go from 1.25 to 1.27
- **THEN** the agent makes the change, builds and tests in its sandbox, and its result goes to the checks

#### Scenario: More breaking units than the run gives the agent

- **WHEN** a run that gives the agent at most two units finds three breaking units that need a change
- **THEN** the first two go to the agent, and the third is recorded as deferred to a later run, with the reason

#### Scenario: An attempt fails

- **WHEN** the agent's change for a unit fails its check
- **THEN** the change isn't delivered, an empty marker commit on the scanned commit is pushed to the unit's branch, and no PR is opened or updated for it

#### Scenario: A failure that may be transient

- **WHEN** the agent's container couldn't run, or its change's check failed only with what it couldn't establish
- **THEN** no marker is pushed, and the next run gives the unit to the agent again

#### Scenario: A later run finds the marker

- **WHEN** a run finds the unit's branch ending in a marker for the scanned commit and the unit's targets
- **THEN** the agent doesn't run, and the unit is recorded as already attempted, with the earlier outcome

#### Scenario: Main moves after a failed attempt

- **WHEN** a run finds a marker for an earlier scanned commit
- **THEN** the change is made again from the newly scanned commit, and the agent gets a new attempt

### Requirement: Repair a failed unit once

When a unit's PR has definitely failed CI checks, and its branch on the fork has the scanned commit and the unit's targets, passes its check again, and carries no repair yet, the run SHALL give the agent one repair attempt. CI that is pending or unknown SHALL NOT be repaired. While the subject's own CI awaits the maintainer's approval, a failed check of another app than GitHub Actions SHALL NOT be repaired: the unit is checks pending, and its repair SHALL be recorded as deferred, with the reason. A repair SHALL count toward the agent's units per run like an apply; one the run doesn't give the agent SHALL be recorded as deferred, with the reason.

The agent SHALL get the unit, the delivered change's diff against the scanned commit and the failed checks' output, each bounded in size, and the output stripped of escape and control characters and put in the prompt as data. The output SHALL be read with a read-only credential, never the machine account's token. When it can't be read, the agent SHALL still get the failed checks' names and conclusions, and the record SHALL say the output was unavailable.

The repair SHALL be contained, taken back and checked exactly as an agent's apply. A repaired change that passes its check SHALL be delivered on top of the delivered change, recorded as a repair. A repair that fails, because the agent stops itself, what it left is refused or changes nothing, or its change fails the check, SHALL be remembered by an empty marker commit on top of the delivered change that records the repair, so the PR's change stays as it was. A failure that may be transient SHALL NOT be remembered. A unit whose branch carries a repair or its marker, and whose CI still fails, SHALL be reported as failed, without another attempt.

#### Scenario: CI fails after a routine update

- **WHEN** a routine unit's PR has a failed check and no repair yet
- **THEN** the agent gets one attempt, with the unit, the diff and the failed check's output, and its result goes to the checks

#### Scenario: CI is still running

- **WHEN** a unit's PR has a check that is pending, or its checks can't be read
- **THEN** no repair is made

#### Scenario: Another app's check fails while CI awaits approval

- **WHEN** a unit's PR has a failed check of another app, such as a code scanner, and its GitHub Actions CI awaits the maintainer's approval
- **THEN** no repair is made, the unit is recorded as checks pending, and its repair as deferred, with the reason

#### Scenario: The failed check's output can't be read

- **WHEN** a unit's PR has a failed check whose log GitHub doesn't give
- **THEN** the agent gets the check's name and conclusion only, and the record says the output was unavailable

#### Scenario: The repair fails

- **WHEN** the agent's repair is refused, or fails its check
- **THEN** nothing of it is delivered, an empty marker commit on top of the delivered change is pushed to the unit's branch, and the unit is reported as failed

#### Scenario: CI fails after a repair

- **WHEN** a unit's PR still fails after its repair, or its branch ends in the marker of a failed repair
- **THEN** the unit is reported as failed, and no further attempt is made

#### Scenario: The run gives the agent no more units

- **WHEN** a unit's PR has a failed check, and the run has given the agent as many units as it may
- **THEN** no repair is made, and the unit's repair is recorded as deferred, with the reason

### Requirement: Contain the agent

The agent SHALL run in a sandbox that holds no credential for GitHub or the subject repository. Its network access SHALL be limited to the model's API and the package registries the build needs. It SHALL NOT push, open PRs or change anything outside its checkout.

The agent MAY change a file under `.github/workflows/` only by replacing a target's version on that target's recorded declaration line: each changed line SHALL equal its base line with the old version text replaced by the new. Any other workflow change, an added or removed workflow included, SHALL refuse the unit, which is then not delivered.

#### Scenario: The agent tries to push

- **WHEN** the agent runs `git push` in its sandbox
- **THEN** the push fails for lack of a credential and a route, and only the files in the checkout are kept

#### Scenario: The agent raises a workflow's target on its line

- **WHEN** a unit has a target declared in `.github/workflows/ci.yml`, such as `go-version: "1.25"`, and the agent changes only that line, to `go-version: "1.27"`
- **THEN** the change is taken back and goes to the checks

#### Scenario: The agent edits a workflow otherwise

- **WHEN** the agent changes a workflow line that isn't a target's recorded line, changes a target's line beyond its version, or adds or removes a workflow
- **THEN** the unit is refused, nothing of the change is delivered, and the report says a workflow changed beyond the targets' versions

### Requirement: Check every change deterministically

Every change, whoever made it, SHALL be scanned again before it is accepted. It SHALL pass only when every target of the unit is reached, and no other declared dependency's version has changed. Transitive entries that the ecosystem's own tools change as a consequence, in lock files, `go.sum` and indirect `go.mod` requirements, MAY change, and the record SHALL list each one.

The `go` directive of a `go.mod` MAY be raised, and its `toolchain` directive added or raised, when Go's own tooling does it while applying the update: every commit of the change that moves the directive SHALL be the deterministic applier's step, whose only edits are its targets' recorded lines before `go mod tidy` runs, and that step SHALL be the change's first. Who made a step SHALL be read from its commit's trailers, which only the host writes: the agent's files are taken back without `.git`, and the host commits them. The `toolchain` directive MAY also be removed, as Go's tooling removes it once it is redundant: only when the same applier step raises `go` in the same file to at least the toolchain's version. Versions SHALL be compared in Go's own version order (1.26 < 1.26rc1 < 1.26.0 < 1.26.1, and `go1.26.0` for a toolchain), or an order stricter than it that never takes a lowering for a raise, and a version that order doesn't know SHALL fail the check as unknown. Lowering either directive, any other removal of `toolchain`, adding a `go` directive the base didn't have, a move by any other step, and any other directive change SHALL fail the check. The record SHALL list every raise with its file, its directive, and its old and new versions, and every removal with no new version; a raise or removal SHALL mark the change "needs review", since CI, the Dockerfiles' Go images and developers' machines all need the newer Go.

A change that fails SHALL NOT be delivered, and the report SHALL say why.

#### Scenario: The change reaches its targets

- **WHEN** the re-scan shows every target at its new version, and every other dependency as before
- **THEN** the change passes the check

#### Scenario: The lock refresh moves transitive packages

- **WHEN** the re-scan shows the targets reached, and lock-file entries for transitive packages at new versions
- **THEN** the change passes the check, and the record lists each transitive change

#### Scenario: The update needs a newer language version

- **WHEN** the applier's `go mod tidy` raises the `go` directive in `go.mod` from 1.25.14 to 1.26.0, because the updated module needs Go 1.26.0
- **THEN** the change passes the check, the record lists the raise with the file, the directive, 1.25.14 and 1.26.0, and the change is marked "needs review", with the PR body saying why

#### Scenario: A change lowers a Go directive

- **WHEN** a change lowers the `go` directive in `go.mod`, such as from 1.26.0 to 1.26, which comes before 1.26.0 in Go's order
- **THEN** the change fails the check, naming the directive

#### Scenario: Go's tooling drops a redundant toolchain line

- **WHEN** the base's `go.mod` has `go 1.21.0` and `toolchain go1.22.3`, and the applier's `go mod tidy` raises `go` to 1.24.0 and drops the toolchain line
- **THEN** the change passes the check, the record lists the `go` raise and the toolchain's removal from `go1.22.3`, and the report and PR body say the toolchain line was removed as redundant after raising `go` to 1.24.0

#### Scenario: A change removes the toolchain line otherwise

- **WHEN** a change removes the `toolchain` directive from `go.mod`, and `go` in that file isn't raised to at least the toolchain's version
- **THEN** the change fails the check, naming the directive

#### Scenario: An applier step after another step raises a Go directive

- **WHEN** an applier step that isn't the change's first raises the `go` directive in `go.mod`
- **THEN** the change fails the check, naming the directive and the step

#### Scenario: The agent raises a Go directive

- **WHEN** a step of the agent raises the `go` directive in `go.mod`
- **THEN** the change fails the check, naming the directive and the step

#### Scenario: The agent raised another dependency

- **WHEN** the re-scan shows a dependency outside the unit at a different version
- **THEN** the change fails the check, naming that dependency, and isn't delivered

### Requirement: Flag changes that need review

A change that touches a file that steers CI, deployment, the build or dependency resolution SHALL be marked "needs review", whatever its checks say. These are anything under `.github/`, `infra/` or `scripts/`; `CODEOWNERS`; `nuget.config`, `global.json`, `.gitmodules`, `.gitignore` and `.gitattributes`; and a Dockerfile, `.dockerignore` or MSBuild input (project, props, targets, response, user and solution files) changed in any way other than the unit's target versions replaced on their recorded declaration lines. A change that raises a Go directive (see "Check every change deterministically") SHALL be marked "needs review" too. Until the path allowlist of issue #50 exists, a change whose branch carries an agent step (apply by the agent, or a repair) SHALL also be marked "needs review", whatever paths it changes.

#### Scenario: The agent raises a workflow's target

- **WHEN** an agent step changes a file under `.github/workflows/` only by replacing a target's version on its recorded line
- **THEN** the change is marked "needs review"

#### Scenario: A change edits a Dockerfile build step

- **WHEN** a change edits a `RUN` line in a Dockerfile, beyond the image tag the unit updates
- **THEN** the change is marked "needs review"

#### Scenario: A routine image tag update

- **WHEN** a routine unit changes only the recorded tag line of a Dockerfile
- **THEN** the change isn't marked "needs review" for that file

#### Scenario: The agent made part of the change

- **WHEN** a unit's branch carries an agent step, applying or repairing, and every changed path is one the policy otherwise accepts
- **THEN** the change is marked "needs review"

#### Scenario: A target line changes more than its version

- **WHEN** a change rewrites a target's declaration line beyond its version, such as adding a package index or a platform
- **THEN** the change is marked "needs review"

### Requirement: Record who made each change

The record SHALL state, for each change, whether a deterministic applier or the agent made it. For the agent, it SHALL state the model, pinned to Sonnet 5.5 (`claude-sonnet-5-5`), together with the Claude Code version, the image digest and the input it was given.

#### Scenario: A repaired unit

- **WHEN** a unit was applied deterministically and then repaired by the agent
- **THEN** the record lists both steps, with the model for the repair
