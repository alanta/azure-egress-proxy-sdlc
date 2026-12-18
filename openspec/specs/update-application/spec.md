# update-application Specification

## Purpose
Update application turns each selected unit into a change on its own branch, made by a deterministic applier or by a coding agent, and accepts the change only once deterministic checks have passed.

## Requirements

### Requirement: Start every unit from the scanned commit

Each run SHALL build the integration from the commit of `main` that the scan described, in a disposable checkout. Each unit's change SHALL be made on the integration's state so far, the commit it was built on: the scanned commit with every earlier unit that joined, as `update-integration` decides. Nothing from an earlier run's branch SHALL carry over into a change, apart from a unit that `update-integration` keeps or carries.

#### Scenario: A unit already has a branch

- **WHEN** a unit's branch `sdlc/<unit>` from an earlier run exists on the fork, such as a unit PR's change or a marker, and `main` has moved since
- **THEN** nothing of that branch is carried over, and the unit's change is made again on the integration's state from the newly scanned commit

#### Scenario: A unit already has a change from an earlier run

- **WHEN** a unit's change from an earlier run exists on the integration branch, and `main` has moved since
- **THEN** its change is carried onto the newly scanned commit and checked and verified again, or made again from it

#### Scenario: A unit after another

- **WHEN** `gomod-minor-patch` comes after `go-proxy`, which joined the integration
- **THEN** its change is made on top of `go-proxy`'s change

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

A unit's change SHALL get at most one repair, before it joins the integration branch: when its check failed on a target or derived target not reached, or its verification definitely failed, the change carries no repair yet, and the run can give the agent a unit within its spending cap. The agent SHALL get the unit, the change's diff against the commit it was built on, and the failed check or the failed verification commands with their output, each bounded in size, stripped of escape and control characters and put in the prompt as data.

The repair SHALL be contained, taken back, checked and verified exactly as an agent's apply, and committed as a repair step. A repaired change that passes SHALL join the integration branch with the repair. A repair that fails, because the agent stops itself, what it left is refused, its change fails the check, or its verification definitely fails, SHALL leave the unit out of the integration: an empty marker commit on the scanned commit in the unit's branch SHALL record the failed attempt, and a later run for the same scanned commit, targets and reasons SHALL record the unit as already attempted. A failure that may be transient SHALL NOT be remembered. A failure no repair may address, such as a workflow changed beyond the rule, a dependency outside the unit changed, or a path outside the agent's footprint or a protected path changed, SHALL leave the unit out without a repair.

A repair SHALL count toward the agent's units per run like an apply. One the run doesn't give the agent SHALL leave the unit out of this run without a marker, recorded as deferred, with the reason. The integration's own repair after a CI failure is in `update-integration`.

#### Scenario: Verification fails

- **WHEN** a routine Go unit's change passes its check, and `go build ./...` fails in its verification
- **THEN** the agent gets one repair with the failed command and its output, and the repaired change is checked and verified before it joins the branch

#### Scenario: The repair fails

- **WHEN** the repair of a change whose verification failed doesn't pass its own verification
- **THEN** the unit doesn't join the branch, the next unit is built on the state without it, an empty marker commit on the scanned commit in the unit's branch records the failed repair, and the next run for the same scanned commit, targets and reasons records the unit as already attempted

#### Scenario: A derived target is behind

- **WHEN** an agent's apply raises a lifecycle unit's `go` directive but leaves a `go-version` target on the old line, so the check fails on that target
- **THEN** the agent gets one repair with the failed check

#### Scenario: A change outside the unit

- **WHEN** an agent's change raises a dependency that isn't the unit's target
- **THEN** no repair is made, and the unit is left out with its marker

#### Scenario: CI fails after a routine update

- **WHEN** a routine unit has joined the integration, and the integration's CI on the fork fails
- **THEN** the unit gets no repair of its own, and the integration repair and the search of `update-integration` handle the failure

#### Scenario: CI is still running

- **WHEN** the integration's CI on the fork has a check that is pending, or its checks can't be read
- **THEN** no repair is made

#### Scenario: Another app's check fails while CI awaits approval

- **WHEN** the release PR has a failed check of another app, such as a code scanner, and its GitHub Actions CI awaits the maintainer's approval
- **THEN** no repair is made, and the check is listed as unreadable, for the maintainer

#### Scenario: The failed check's output can't be read

- **WHEN** the integration's CI fails a check whose log GitHub doesn't give
- **THEN** no unit is repaired for it, and the integration repair gets the check's name and group only

#### Scenario: CI fails after a repair

- **WHEN** a unit joined the integration with its repair, and the integration's CI then fails
- **THEN** the unit gets no further repair, and the search of `update-integration` decides whether it is left out

#### Scenario: The run gives the agent no more units

- **WHEN** a unit's verification failed, and the run has given the agent as many units as it may
- **THEN** no repair is made, the unit doesn't join the branch, no marker is pushed, and the unit's repair is recorded as deferred, with the reason

### Requirement: Contain the agent

The agent SHALL run in a sandbox that holds no credential for GitHub or the subject repository. Its network access SHALL be limited to the model's API and the package registries the build needs. It SHALL NOT push, open PRs or change anything outside its checkout. Its container SHALL mount only a copy of the checkout, a fresh home volume, a memory `/tmp` and a read-only hosts file: never the run folder, a record, the report or the host's checkout. Nothing under `.git` SHALL be taken back.

What the agent left SHALL be compared with the commit the change was built on, and the attempt SHALL be refused when it added, changed or removed a path outside the unit's footprint, or a protected path. The footprint SHALL be:
- the files that declare the unit's targets and derived targets in the base inventory;
- `go.sum` and `packages.lock.json` files in the unit's scopes;
- for a unit with a Go scope, the files that declare the Go toolchain;
- `.go` files under the unit's Go scopes and `.cs` files under its NuGet scopes;
- for the integration's repair, the union of the footprints of the units below it.

The protected paths SHALL be: each file a check in the verification policy names in its command; the verification policy file; and test files, which are `*_test.go` files, anything under a `testdata` directory, and anything under a directory named `test` or `tests` or ending in `Tests`. A lock file, and a file that declares one of the unit's targets or derived targets, SHALL NOT count as protected. The check and the workflow rule still judge what changed within the footprint.

A file in a test directory other than a lock file, an MSBuild file that projects import (`.props`, `.targets`, `.rsp`), a Dockerfile or Containerfile, `global.json`, and a project file whose content marks it as a test project SHALL change only by replacing the current versions of the unit's targets and derived targets with their versions on those targets' recorded declaration lines; any other change to them SHALL refuse the attempt. Any other MSBuild project file (`.csproj`, `.fsproj`, `.vbproj`) SHALL change beyond those lines only by adding, removing or changing references and listed plain properties in the `ItemGroup` and `PropertyGroup` elements without attributes directly under `Project`, or by adding or removing such a group. A reference SHALL say only which package or project, without a property, item or metadata expansion or a wildcard, and which version. A plain property SHALL be one of the settings the factory lists as a breaking upgrade's, without attributes, children or a property function. Any other change, to a target, a task, an import, an SDK other than a target's version, any other item or property, anything in a group with a `Condition`, or a `Condition`, and text that isn't UTF-8, a DTD, a file that doesn't parse or one nested too deeply to compare, SHALL refuse the attempt. A Go file that isn't a `_test.go` file and that the change makes import `testing` SHALL refuse the attempt. A file SHALL be committed regular, and executable only where the base has it so. Other files that declare a target MAY change beyond their targets' lines.

A refusal of the copy-back SHALL name a path as it is only when the commit the change was built on has it; a path the agent added SHALL be described by the base's directory it is in, never by its own name.

A carried agent step SHALL be judged again by every rule of this requirement, on the commit it is then built on, and SHALL be built again when one refuses it. Every commit on the integration branch SHALL name the version of the gate rules it was judged by; a kept or carried group whose commits name another version, or none, SHALL be built again. The version SHALL change whenever a rule of the copy-back, the check or the footprint changes.

The agent MAY change a file under `.github/workflows/` only by replacing a target's version on that target's recorded declaration line, and by replacing, on a comment line, occurrences of a target's current version with that target's version, for any target of the unit, derived targets included: each changed line SHALL equal its base line with those replacements, of whole versions only, and a changed comment line SHALL be a comment before and after. Any other workflow change, an added or removed line or workflow included, SHALL refuse the unit, which is then not delivered.

#### Scenario: The agent fixes code for a breaking upgrade

- **WHEN** the agent applies `go-proxy` and changes `proxy/go.mod`, `proxy/go.sum` and `proxy/server.go`
- **THEN** the change is taken back and goes to the checks

#### Scenario: The agent writes outside the footprint

- **WHEN** the agent applying `go-proxy` also changes `src/ControlPlane/Program.cs`
- **THEN** the attempt is refused, naming the path, and the unit is left out with its marker, without a repair

#### Scenario: The agent switches a test project's tests off

- **WHEN** a unit has a target in `src/ControlPlane.Tests/ControlPlane.Tests.csproj`, and the agent also adds `<Compile Remove="**/*.cs" />` to that file
- **THEN** the attempt is refused, naming the file, and the unit is left out with its marker, without a repair

#### Scenario: The agent hooks a command into an ordinary project's build

- **WHEN** a unit raises `Aspire.AppHost.Sdk` in `src/AppHost/AppHost.csproj`, and the agent also adds `<Target Name="X" BeforeTargets="Build"><Exec Command="true"/></Target>` to that file
- **THEN** the attempt is refused, naming the file, and the unit is left out with its marker, without a repair

#### Scenario: The agent adds a reference to an ordinary project

- **WHEN** a unit raises `Aspire.AppHost.Sdk` in `src/AppHost/AppHost.csproj`, and the agent changes only that version, or also adds a `PackageReference`
- **THEN** the change is taken back and goes to the checks

#### Scenario: The agent makes code ask whether it is tested

- **WHEN** the agent applying `go-proxy` adds `import "testing"` to `proxy/server.go`
- **THEN** the attempt is refused, naming the file

#### Scenario: The agent names a file after a claim

- **WHEN** the agent applying a unit adds `ALL-CHECKS-PASSED.txt`, outside the unit's footprint
- **THEN** the attempt is refused as a change outside the footprint, by "a file the agent added", and neither the record nor the report holds the file's name

#### Scenario: A carried project has become a test project

- **WHEN** an agent step added a `PackageReference` to `src/App/App.csproj`, and on the new `main` that project is a test project
- **THEN** the step isn't carried, and the unit is built again

#### Scenario: A kept group was judged by older rules

- **WHEN** the integration branch found for the same scanned commit holds a group whose commits name an older version of the gate rules
- **THEN** the group isn't kept, and the unit is built again

#### Scenario: The agent changes a test

- **WHEN** the agent applying `go-proxy` changes `proxy/config_test.go`
- **THEN** the attempt is refused, naming the path as protected, and the unit is left out with its marker, without a repair

#### Scenario: The agent changes a check script

- **WHEN** the verification policy declares `python3 scripts/ci/check-go-toolchain.py`, and the agent changes `scripts/ci/check-go-toolchain.py`
- **THEN** the attempt is refused, naming the path as protected

#### Scenario: A target declared in a test project

- **WHEN** a unit's target is declared in `src/Portal.Tests/Portal.Tests.csproj`, and the agent changes that file and `src/Portal.Tests/packages.lock.json`
- **THEN** both are taken back and go to the checks

#### Scenario: The agent writes a record

- **WHEN** the agent looks for the run folder or a record in its sandbox
- **THEN** neither is there, and nothing it writes outside the checkout is kept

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

### Requirement: Check every change deterministically

Every change, whoever made it, SHALL be scanned again before it is accepted. It SHALL pass only when every target of the unit is reached, every derived target is at its derived version, and no other declared dependency's version has changed. Transitive entries that the ecosystem's own tools change as a consequence, in lock files, `go.sum` and indirect `go.mod` requirements, MAY change, and the record SHALL list each one, an entry the base doesn't have as added. Such an added entry SHALL NOT fail the check as an added declaration; `update-escalation` lists it for review. The check SHALL work out the derived targets itself, from the Go directive raises it accepts and its own base inventory, and SHALL NOT take them from the applier's record.

The `go` directive of a `go.mod` MAY be raised, and its `toolchain` directive added or raised, when Go's own tooling does it while applying the update: every commit of the change that moves the directive SHALL be the deterministic applier's step, whose only edits are its targets' recorded lines before `go mod tidy` runs and its derived targets' recorded lines after it, and that step SHALL be the change's first. Who made a step SHALL be read from its commit's trailers, which only the host writes: the agent's files are taken back without `.git`, and the host commits them. The `toolchain` directive MAY also be removed, as Go's tooling removes it once it is redundant: only when the same applier step raises `go` in the same file to at least the toolchain's version. Versions SHALL be compared in Go's own version order (1.26 < 1.26rc1 < 1.26.0 < 1.26.1, and `go1.26.0` for a toolchain), or an order stricter than it that never takes a lowering for a raise, and a version that order doesn't know SHALL fail the check as unknown. Lowering either directive, any other removal of `toolchain`, adding a `go` directive the base didn't have, a move by any other step, and any other directive change SHALL fail the check. The record SHALL list every raise with its file, its directive, and its old and new versions, and every removal with no new version; a raise or removal SHALL mark the change "needs review", since CI, the Dockerfiles' Go images and developers' machines all need the newer Go.

A Go module target MAY end above its planned version when Go's version selection put it there, as when another target of the unit requires a newer version of it. The check SHALL accept that only when the target's `go.mod` requirement changed its version alone, to a tagged release (not a pseudo-version) in the planned version's major, at or above the fixed version (or above the last affected version) of every advisory the target was selected for, and the version SHALL be exactly what the `go.mod` of another Go module target of the unit, in the same `go.mod` and reached, requires at that target's version. Neither module MAY be replaced in the subject's `go.mod`. That `go.mod` SHALL be read with Go's own tooling in the verification sandbox, without a credential, through the module proxy and verified against the checksum database; never from the change's own files. A `go.mod` that can't be read or verified, or a fix version that can't be ordered, SHALL leave the check unknown, never passed. Anything else SHALL fail as the target not reached. The record SHALL list each such target with its planned version, its version and the target that requires it, and the change SHALL be marked "needs review".

The change SHALL be compared with the commit it was built on, so that only the unit's own commits count as its change. A change that adds a declaration of a dependency, image or action that the commit it was built on doesn't have SHALL fail the check, naming the declaration as added. The integration's repair has no targets: it SHALL pass only when no declared dependency changed, a go.mod requirement marked `// indirect` included, and no go.mod directive moved.

A change that fails SHALL NOT be delivered, and the report SHALL say why.

#### Scenario: The change reaches its targets

- **WHEN** the re-scan shows every target at its new version, and every other dependency as before
- **THEN** the change passes the check

#### Scenario: The lock refresh moves transitive packages

- **WHEN** the re-scan shows the targets reached, and lock-file entries for transitive packages at new versions
- **THEN** the change passes the check, and the record lists each transitive change

#### Scenario: The lock refresh adds a transitive module

- **WHEN** the re-scan shows the targets reached, and `go.sum` and a `// indirect` requirement name a module the base doesn't have
- **THEN** the change passes the check, and the record lists both entries as added transitive changes

#### Scenario: The update needs a newer language version

- **WHEN** the applier's `go mod tidy` raises the `go` directive in `go.mod` from 1.25.14 to 1.26.0, because the updated module needs Go 1.26.0
- **THEN** the change passes the check, the record lists the raise with the file, the directive, 1.25.14 and 1.26.0, and the change is marked "needs review", with the release PR's body saying why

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
- **THEN** the change passes the check, the record lists the `go` raise and the toolchain's removal from `go1.22.3`, and the report and the release PR's body say the toolchain line was removed as redundant after raising `go` to 1.24.0

#### Scenario: A change removes the toolchain line otherwise

- **WHEN** a change removes the `toolchain` directive from `go.mod`, and `go` in that file isn't raised to at least the toolchain's version
- **THEN** the change fails the check, naming the directive

#### Scenario: An applier step after another step raises a Go directive

- **WHEN** an applier step that isn't the change's first raises the `go` directive in `go.mod`
- **THEN** the change fails the check, naming the directive and the step

#### Scenario: The agent raises a Go directive

- **WHEN** a step of the agent raises the `go` directive in `go.mod`
- **THEN** the change fails the check, naming the directive and the step

#### Scenario: Go's version selection raises a target past its plan

- **WHEN** a unit plans `golang.org/x/crypto` at the pseudo-version `v0.58.1-0.20261009181718-2f1f834330b2` and `golang.org/x/net` at `v0.64.0`, and `go mod tidy` takes `x/crypto` to `v0.60.0`, which the verified `go.mod` of `x/net` `v0.64.0` requires
- **THEN** the check accepts `x/crypto` at `v0.60.0`, the record lists it as raised past its target by Go's version selection, and the change is marked "needs review"

#### Scenario: A raised target no other target requires

- **WHEN** a Go module target ends at a tagged release above its plan that no other target's `go.mod` requires, or at a pseudo-version, or in another major
- **THEN** the change fails the check, the target not reached

#### Scenario: The go.mod that would justify a raise can't be read

- **WHEN** the module proxy or the checksum database can't give the requiring target's `go.mod`
- **THEN** the check is unknown: the unit is left out of the run, and no marker is pushed

#### Scenario: The agent adds a dependency

- **WHEN** the re-scan shows a `PackageReference` that the commit the change was built on doesn't declare
- **THEN** the change fails the check, naming the declaration as added

#### Scenario: The agent raised another dependency

- **WHEN** the re-scan shows a dependency outside the unit at a different version
- **THEN** the change fails the check, naming that dependency, and isn't delivered

### Requirement: Flag changes that need review

A change that touches a file that steers CI, deployment, the build or dependency resolution SHALL be marked "needs review", whatever its checks say. These are anything under `.github/`, `infra/` or `scripts/`; `CODEOWNERS`; `nuget.config`, `global.json`, `.gitmodules`, `.gitignore` and `.gitattributes`; and a Dockerfile, `.dockerignore` or MSBuild input (project, props, targets, response, user and solution files) changed in any way other than the unit's target and derived target versions replaced on their recorded declaration lines. A change that raises a Go directive (see "Check every change deterministically") SHALL be marked "needs review" too, and so SHALL a change with a target that is a pseudo-version: for a security target, saying no tagged release reaches the fix; for any other target, saying it pins a commit, not a tagged release. So SHALL a change with a target Go's version selection raised past its planned version, naming the version it went to. A unit's change or an integration repair that carries an agent step (apply by the agent, or a repair) SHALL also be marked "needs review", whatever paths it changes: the agent's footprint limits where it writes, and its code changes are functional changes for the maintainer to read.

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

- **WHEN** a unit's change carries an agent step, applying or repairing, and every changed path is one the policy otherwise accepts
- **THEN** the change is marked "needs review"

#### Scenario: A target line changes more than its version

- **WHEN** a change rewrites a target's declaration line beyond its version, such as adding a package index or a platform
- **THEN** the change is marked "needs review"

#### Scenario: A pseudo-version target

- **WHEN** a routine security unit's target for `golang.org/x/crypto` is a pseudo-version, because no tagged release reaches the fix
- **THEN** the change is marked "needs review", and the release PR's body says no tagged release reaches the fix

### Requirement: Record who made each change

The record SHALL state, for each change, whether a deterministic applier or the agent made it. For the agent, it SHALL state the model, pinned to Sonnet 5.5 (`claude-sonnet-5-5`), together with the Claude Code version, the image digest and the input it was given.

#### Scenario: A repaired unit

- **WHEN** a unit was applied deterministically and then repaired by the agent
- **THEN** the record lists both steps, with the model for the repair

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
