## ADDED Requirements

### Requirement: Move the Go toolchain declarations with a Go directive raise

When the applier's `go mod tidy` raises a module's `go` directive from one Go line to another, the applier SHALL, in the same step, move every other declaration of the Go toolchain on the old line (the `golang` images and `go-version` in the workflows) to the new line, at the declaration's own precision and with its prefix and suffix kept. These derived targets SHALL be worked out deterministically from the raise and the base inventory, never chosen by the agent.

#### Scenario: A security fix raises the go directive

- **WHEN** the applier's `go mod tidy` raises `proxy/go.mod` from `go 1.25.14` to `go 1.26.0`, and the base declares `golang:1.25-alpine` in `proxy/Dockerfile` and `go-version: '1.25'` in `.github/workflows/ci.yml`
- **THEN** the same applier step changes them to `golang:1.26-alpine` and `go-version: '1.26'`, and the record lists both as derived from the raise

#### Scenario: A derived declaration pinned by digest

- **WHEN** a derived declaration is an image pinned by digest
- **THEN** the unit is reported as "no applier yet", naming that declaration, and no part of it is applied

#### Scenario: A declaration on another line

- **WHEN** the base declares `go-version: '1.24'` in a workflow, and the raise moves `go.mod` from the 1.25 line
- **THEN** that declaration isn't changed

#### Scenario: Two modules raised to different lines

- **WHEN** one change raises two modules' `go` directives to different Go lines
- **THEN** the unit fails to apply, saying the derived targets can't be decided

## MODIFIED Requirements

### Requirement: Start every unit from the scanned commit

Each unit's change SHALL be made on a fresh branch in a disposable checkout, from the commit of `main` that the scan described or, for a unit stacked on another, from that unit's change on that commit, as `update-sequencing` decides. Nothing from an earlier run's branch SHALL carry over into the change.

#### Scenario: A unit already has a branch

- **WHEN** a unit's branch from an earlier run exists, and `main` has moved since
- **THEN** the change is made again from the newly scanned commit

#### Scenario: A stacked unit

- **WHEN** a unit is stacked on `go-proxy`, whose change on the scanned commit is on the fork
- **THEN** the unit's change is made on top of `go-proxy`'s change

### Requirement: Check every change deterministically

Every change, whoever made it, SHALL be scanned again before it is accepted. It SHALL pass only when every target of the unit is reached, every derived target is at its derived version, and no other declared dependency's version has changed. Transitive entries that the ecosystem's own tools change as a consequence, in lock files, `go.sum` and indirect `go.mod` requirements, MAY change, and the record SHALL list each one. The check SHALL work out the derived targets itself, from the Go directive raises it accepts and its own base inventory, and SHALL NOT take them from the applier's record.

The `go` directive of a `go.mod` MAY be raised, and its `toolchain` directive added or raised, when Go's own tooling does it while applying the update: every commit of the change that moves the directive SHALL be the deterministic applier's step, whose only edits are its targets' recorded lines before `go mod tidy` runs and its derived targets' recorded lines after it, and that step SHALL be the change's first. Who made a step SHALL be read from its commit's trailers, which only the host writes: the agent's files are taken back without `.git`, and the host commits them. The `toolchain` directive MAY also be removed, as Go's tooling removes it once it is redundant: only when the same applier step raises `go` in the same file to at least the toolchain's version. Versions SHALL be compared in Go's own version order (1.26 < 1.26rc1 < 1.26.0 < 1.26.1, and `go1.26.0` for a toolchain), or an order stricter than it that never takes a lowering for a raise, and a version that order doesn't know SHALL fail the check as unknown. Lowering either directive, any other removal of `toolchain`, adding a `go` directive the base didn't have, a move by any other step, and any other directive change SHALL fail the check. The record SHALL list every raise with its file, its directive, and its old and new versions, and every removal with no new version; a raise or removal SHALL mark the change "needs review", since CI, the Dockerfiles' Go images and developers' machines all need the newer Go.

The change SHALL be compared with the commit it was built on: the scanned commit, or for a stacked unit the change below it.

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

#### Scenario: The derived targets follow the raise

- **WHEN** the applier raises `go` from 1.25.14 to 1.26.0 and moves `proxy/Dockerfile` from `golang:1.25-alpine` to `golang:1.26-alpine`
- **THEN** the change passes the check, and the record lists the image as a derived target of the raise

#### Scenario: A toolchain declaration moves to another version

- **WHEN** a change raises `go` from 1.25.14 to 1.26.0 and moves `proxy/Dockerfile` to `golang:1.27-alpine`
- **THEN** the change fails the check, naming the image and its derived version 1.26-alpine

#### Scenario: A toolchain declaration is left behind

- **WHEN** the applier raises `go` from 1.25.14 to 1.26.0 and `proxy/Dockerfile` still has `golang:1.25-alpine`
- **THEN** the change fails the check, naming the image as a derived target that wasn't reached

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

### Requirement: Repair a failed unit once

A change SHALL get at most one repair, whichever comes first: after its verification failed before any push, or after its PR's CI failed.

When a change's verification definitely failed, and the run can give the agent a unit, the agent SHALL get one repair attempt before anything is pushed, with the failed verification commands and their output. A repaired change that passes its check and its verification SHALL be delivered with the repair. When the repair fails, nothing of the change SHALL be pushed: an empty marker commit on the commit the change was built on SHALL record the failed repair, unless the unit has an open PR, and a later run for the same base, targets and stack SHALL record the unit as already attempted.

When a unit's PR has definitely failed CI checks, and its branch on the fork has the scanned commit, the unit's targets and stack, passes its check again, and carries no repair yet, the run SHALL give the agent one repair attempt, but only when at least one failed check is readable and doesn't also fail on the base, as "Compare failed checks with the base's CI" in `update-delivery` says. CI that is pending or unknown SHALL NOT be repaired. A repair SHALL count toward the agent's units per run like an apply; one the run doesn't give the agent SHALL be recorded as deferred, with the reason.

The agent SHALL get the unit, the change's diff against the commit it was built on, and the output of the failed checks that start the repair, each bounded in size, and the output stripped of escape and control characters and put in the prompt as data. Failed checks that are pre-existing or unreadable SHALL be listed by name, conclusion and group only. The output SHALL be read with a read-only credential, never the machine account's token. When it can't be read, the agent SHALL still get the failed checks' names and conclusions, and the record SHALL say the output was unavailable.

The repair SHALL be contained, taken back, checked and verified exactly as an agent's apply. A repaired change that passes its check and verification SHALL be delivered on top of the delivered change, recorded as a repair. A repair of a delivered change that fails, because the agent stops itself, what it left is refused, its change fails the check, or its verification fails, SHALL be remembered by an empty marker commit on top of the delivered change that records the repair, so the PR's change stays as it was. A failure that may be transient SHALL NOT be remembered. A unit whose branch carries a repair or its marker, and whose CI still fails, SHALL be reported as failed, without another attempt.

#### Scenario: Verification fails before the push

- **WHEN** a routine Go unit's change passes its check, and `go build ./...` fails in its verification
- **THEN** nothing is pushed, the agent gets one repair with the failed command and its output, and the repaired change is checked and verified before it is pushed

#### Scenario: The local repair fails

- **WHEN** the repair of a change whose verification failed doesn't pass its own verification
- **THEN** nothing of the change is pushed, no PR is opened, an empty marker commit on the commit the change was built on records the failed repair, and the next run for the same base, targets and stack records the unit as already attempted

#### Scenario: A change repaired locally fails CI

- **WHEN** a change that was repaired before its push has a failed CI check
- **THEN** no further repair is made, and the unit is reported as failed

#### Scenario: CI fails after a routine update

- **WHEN** a routine unit's PR has a failed check that passed on the base, and no repair yet
- **THEN** the agent gets one attempt, with the unit, the diff and the failed check's output, and its result goes to the checks

#### Scenario: Every failure is pre-existing

- **WHEN** a unit's PR fails only "Scan proxy module for reachable vulnerabilities" and "CI result", and both also fail on the scanned commit
- **THEN** no repair is made, and the record says every failed check also fails on the base

#### Scenario: Only an unreadable check is new

- **WHEN** a unit's only failed check that isn't pre-existing comes from another app, such as "Aikido Security: check code"
- **THEN** no repair is made, and the record says only checks the system can't read failed

#### Scenario: CI is still running

- **WHEN** a unit's PR has a check that is pending, or its checks can't be read
- **THEN** no repair is made

#### Scenario: The failed check's output can't be read

- **WHEN** a unit's PR has a failed GitHub Actions check whose log GitHub doesn't give
- **THEN** the agent gets the check's name and conclusion only, and the record says the output was unavailable

#### Scenario: The repair fails

- **WHEN** the agent's repair of a delivered change is refused, or fails its check or its verification
- **THEN** nothing of it is delivered, an empty marker commit on top of the delivered change is pushed to the unit's branch, and the unit is reported as failed

#### Scenario: CI fails after a repair

- **WHEN** a unit's PR still fails after its repair, or its branch ends in the marker of a failed repair
- **THEN** the unit is reported as failed, and no further attempt is made

#### Scenario: The run gives the agent no more units

- **WHEN** a unit's PR has a failed check that would start a repair, or its verification failed, and the run has given the agent as many units as it may
- **THEN** no repair is made, nothing new is pushed, and the unit's repair is recorded as deferred, with the reason

### Requirement: Contain the agent

The agent SHALL run in a sandbox that holds no credential for GitHub or the subject repository. Its network access SHALL be limited to the model's API and the package registries the build needs. It SHALL NOT push, open PRs or change anything outside its checkout.

The agent MAY change a file under `.github/workflows/` only by replacing a target's version on that target's recorded declaration line, and by replacing, on a comment line, occurrences of a target's current version with that target's version, for any target of the unit, derived targets included: each changed line SHALL equal its base line with those replacements, and a changed comment line SHALL be a comment before and after. Any other workflow change, an added or removed line or workflow included, SHALL refuse the unit, which is then not delivered.

#### Scenario: The agent tries to push

- **WHEN** the agent runs `git push` in its sandbox
- **THEN** the push fails for lack of a credential and a route, and only the files in the checkout are kept

#### Scenario: The agent raises a workflow's target on its line

- **WHEN** a unit has a target declared in `.github/workflows/ci.yml`, such as `go-version: "1.25"`, and the agent changes only that line, to `go-version: "1.27"`
- **THEN** the change is taken back and goes to the checks

#### Scenario: The agent updates a comment next to the version

- **WHEN** a unit moves `go-version` in `ci.yml` from `1.25` to `1.27`, and the agent changes the comment line `# Same version policy as release.yml: the 1.25 line` to `# Same version policy as release.yml: the 1.27 line`
- **THEN** the change is taken back and goes to the checks

#### Scenario: The agent rewrites a comment

- **WHEN** the agent changes a workflow comment line in any other way than replacing a target's current version with its target version
- **THEN** the unit is refused, and the report says a workflow changed beyond the targets' versions

#### Scenario: The agent edits a workflow otherwise

- **WHEN** the agent changes a workflow line that isn't a target's recorded line or a comment, changes a target's line beyond its version, or adds or removes a line or a workflow
- **THEN** the unit is refused, nothing of the change is delivered, and the report says a workflow changed beyond the targets' versions

### Requirement: Flag changes that need review

A change that touches a file that steers CI, deployment, the build or dependency resolution SHALL be marked "needs review", whatever its checks say. These are anything under `.github/`, `infra/` or `scripts/`; `CODEOWNERS`; `nuget.config`, `global.json`, `.gitmodules`, `.gitignore` and `.gitattributes`; and a Dockerfile, `.dockerignore` or MSBuild input (project, props, targets, response, user and solution files) changed in any way other than the unit's target and derived target versions replaced on their recorded declaration lines. A change that raises a Go directive (see "Check every change deterministically") SHALL be marked "needs review" too, and so SHALL a change with a target that is a pseudo-version, saying no tagged release reaches the fix. Until the path allowlist of issue #50 exists, a change whose branch carries an agent step (apply by the agent, or a repair) SHALL also be marked "needs review", whatever paths it changes.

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

#### Scenario: A pseudo-version target

- **WHEN** a routine security unit's target for `golang.org/x/crypto` is a pseudo-version, because no tagged release reaches the fix
- **THEN** the change is marked "needs review", and the PR body says no tagged release reaches the fix
