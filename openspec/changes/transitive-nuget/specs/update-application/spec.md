# Spec Delta

## ADDED Requirements

### Requirement: Reach a locked-only NuGet target through its MSBuild SDK

When a routine unit's NuGet target is one that a lock file names and an MSBuild SDK of its project sets, the applier SHALL raise that SDK on its declaration line to the target's version, and refresh the lock files. An SDK sets a package that its project's lock file locks as `Direct` while nothing declares it, at the SDK's version, and a package locked at the SDK's version that only such packages depend on.

#### Scenario: The Aspire SDK sets the Aspire packages

- **WHEN** a unit targets Aspire.Hosting.AppHost, Aspire.Dashboard.Sdk.linux-x64 and Aspire.Hosting in `src/AppHost/packages.lock.json` at 13.6.5, and `src/AppHost/AppHost.csproj` declares `<Project Sdk="Aspire.AppHost.Sdk/13.5.4">`
- **THEN** the applier changes that line to `Aspire.AppHost.Sdk/13.6.5`, regenerates the lock files with `dotnet restore --force-evaluate`, and the record lists the SDK as a derived target that sets the three targets

#### Scenario: A transitive package another package also needs

- **WHEN** the same unit targets MessagePack at 2.5.303, which StreamJsonRpc at 2.25.29 also depends on
- **THEN** MessagePack isn't taken as set by the SDK: once the SDK is raised, it is pinned only if the lock file still resolves it below 2.5.303

#### Scenario: The implicit packages aren't at the SDK's version

- **WHEN** a lock file locks an implicit `Direct` target at 13.5.3 and the project's SDK is at 13.5.4
- **THEN** the unit is reported as "no applier yet", saying the SDK that sets the target can't be told

### Requirement: Raise a central version that an SDK raise forces

When restoring after an SDK raise fails only because a central `PackageVersion` is below what the raised packages need (NuGet's NU1109), the applier SHALL raise each such central version, on its line, to the minimum restore names, in the same major, and restore again once. Any other restore failure SHALL fail the unit. The check SHALL accept such a raise only from the applier's step, at exactly the highest minimum the restored lock file records.

#### Scenario: Aspire needs a newer Microsoft.Extensions.Http

- **WHEN** the SDK raise to 13.6.5 makes restore report a downgrade of Microsoft.Extensions.Http from 10.0.14 to the central 10.0.12
- **THEN** the applier raises the central version to 10.0.14, restore succeeds, the check accepts it because Aspire.Hosting.AppHost 13.6.5 records Microsoft.Extensions.Http 10.0.14 in the lock file, and the record lists it as a derived target required by that package

#### Scenario: A central raise beyond the minimum

- **WHEN** a change raises that central version to 10.0.16 while the lock file's highest minimum is 10.0.14
- **THEN** the change fails the check, naming Microsoft.Extensions.Http

#### Scenario: Restore fails for another reason

- **WHEN** restore after the SDK raise fails with an error that isn't NU1109 on a centrally versioned package, or fails again after the forced raises
- **THEN** the unit fails to apply, with restore's message, and nothing of it is committed

### Requirement: Pin a locked-only NuGet target with the .NET CLI

A NuGet target that a lock file names, that no SDK sets, and that the lock file still resolves below its version after any SDK raise SHALL be pinned with `dotnet add <project> package <id> --version <version>` in each project whose lock file the unit's targets name, followed by `dotnet restore --force-evaluate`. A target whose package a declaration already governs SHALL NOT be pinned: the lock refresh reaches it. A project not under central package management SHALL make the unit "no applier yet".

#### Scenario: A transitive package with a fix

- **WHEN** a unit targets Microsoft.Bcl.Cryptography from 10.0.2 to 10.0.16 in the lock files of `src/ControlPlane` and `src/ControlPlane.Tests`, under `Directory.Packages.props`
- **THEN** each project gains a `PackageReference` without a version, `Directory.Packages.props` gains one `PackageVersion` at 10.0.16, every lock file is regenerated, and the change is marked "needs review"

#### Scenario: The SDK raise already fixed it

- **WHEN** a unit targets MessagePack at 2.5.303, and after the SDK raise the lock file resolves it at 2.5.307
- **THEN** no pin is added for MessagePack

## MODIFIED Requirements

### Requirement: Report units without an applier

A routine unit with a target the applier can't change, such as a reference pinned by digest, or a NuGet package only a lock file names that the applier can't decide how to reach, SHALL NOT be applied in part. It SHALL be reported as "no applier yet", with the target that stopped it and why.

#### Scenario: An action pinned by SHA

- **WHEN** a routine unit contains an action pinned by commit SHA
- **THEN** the unit is reported as "no applier yet", naming that action, and no branch is changed

#### Scenario: A locked-only package whose SDK can't be told

- **WHEN** a routine unit's target is a package a lock file locks as `Direct`, that nothing declares, in a project that declares no versioned MSBuild SDK, or two
- **THEN** the unit is reported as "no applier yet", naming that target and saying which SDK sets it can't be told, and no branch is changed

### Requirement: Check every change deterministically

Every change, whoever made it, SHALL be scanned again before it is accepted. It SHALL pass only when every target of the unit is reached, every derived target is at its derived version, and no other declared dependency's version has changed. Transitive entries that the ecosystem's own tools change as a consequence, in lock files, `go.sum` and indirect `go.mod` requirements, MAY change, and the record SHALL list each one, an entry the base doesn't have as added. Such an added entry SHALL NOT fail the check as an added declaration; `update-escalation` lists it for review. The check SHALL work out the derived targets itself, from the Go directive raises it accepts and its own base inventory, and SHALL NOT take them from the applier's record.

The `go` directive of a `go.mod` MAY be raised, and its `toolchain` directive added or raised, when Go's own tooling does it while applying the update: every commit of the change that moves the directive SHALL be the deterministic applier's step, whose only edits are its targets' recorded lines before `go mod tidy` runs and its derived targets' recorded lines after it, and that step SHALL be the change's first. Who made a step SHALL be read from its commit's trailers, which only the host writes: the agent's files are taken back without `.git`, and the host commits them. The `toolchain` directive MAY also be removed, as Go's tooling removes it once it is redundant: only when the same applier step raises `go` in the same file to at least the toolchain's version. Versions SHALL be compared in Go's own version order (1.26 < 1.26rc1 < 1.26.0 < 1.26.1, and `go1.26.0` for a toolchain), or an order stricter than it that never takes a lowering for a raise, and a version that order doesn't know SHALL fail the check as unknown. Lowering either directive, any other removal of `toolchain`, adding a `go` directive the base didn't have, a move by any other step, and any other directive change SHALL fail the check. The record SHALL list every raise with its file, its directive, and its old and new versions, and every removal with no new version; a raise or removal SHALL mark the change "needs review", since CI, the Dockerfiles' Go images and developers' machines all need the newer Go.

A Go module target MAY end above its planned version when Go's version selection put it there, as when another target of the unit requires a newer version of it. The check SHALL accept that only when the target's `go.mod` requirement changed its version alone, to a tagged release (not a pseudo-version) in the planned version's major, at or above the fixed version (or above the last affected version) of every advisory the target was selected for, and the version SHALL be exactly what the `go.mod` of another Go module target of the unit, in the same `go.mod` and reached, requires at that target's version. Neither module MAY be replaced in the subject's `go.mod`. That `go.mod` SHALL be read with Go's own tooling in the verification sandbox, without a credential, through the module proxy and verified against the checksum database; never from the change's own files. A `go.mod` that can't be read or verified, or a fix version that can't be ordered, SHALL leave the check unknown, never passed. Anything else SHALL fail as the target not reached. The record SHALL list each such target with its planned version, its version and the target that requires it, and the change SHALL be marked "needs review".

The change SHALL be compared with the commit it was built on, so that only the unit's own commits count as its change. A change that adds a declaration of a dependency, image or action that the commit it was built on doesn't have SHALL fail the check, naming the declaration as added, except the `PackageReference` and `PackageVersion` that pin a locked-only NuGet target (see "Pin a locked-only NuGet target with the .NET CLI"). The integration's repair has no targets: it SHALL pass only when no declared dependency changed, a go.mod requirement marked `// indirect` included, and no go.mod directive moved.

A NuGet target that only a lock file names SHALL count as reached when every framework of its lock file resolves it at its version, or above it in the planned version's major for one of two causes, and only from the applier's step. Either another package needs it: the version is exactly the highest minimum that a package of the same lock file records for it. Or the unit supersedes it: the change moves the declaration that governs the package in that lock file, as a target or a derived target, and the lock file resolves it at exactly that declaration's new version. The record SHALL list such a target with its planned version, its version and its cause, the requiring package or the superseding declaration. A target raised because another package needs it SHALL mark the change "needs review"; a superseded one SHALL NOT, since its own declaration's move is the reviewed change. The check SHALL work out a unit's SDK raise itself, from its own base inventory and the base's project files, and SHALL accept a forced central raise and a pin only as "Raise a central version that an SDK raise forces" and "Pin a locked-only NuGet target with the .NET CLI" say. A lock-file package that the SDK references implicitly, at the SDK's version in the base, MAY follow the SDK to its new version.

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

#### Scenario: An SDK raise reaches the packages it sets

- **WHEN** a unit's targets are Aspire.Hosting.AppHost, Aspire.Dashboard.Sdk.linux-x64 and Aspire.Hosting in `src/AppHost/packages.lock.json`, from 13.5.4 to 13.6.5, and the change raises `Aspire.AppHost.Sdk` on line 1 of `src/AppHost/AppHost.csproj` from 13.5.4 to 13.6.5, and Aspire.Hosting.Orchestration.linux-x64, which no target names, moves with it
- **THEN** the change passes the check, and the record lists the SDK as a derived target that sets those three targets

#### Scenario: A pin adds a reference and a central version

- **WHEN** a unit's targets are Microsoft.Bcl.Cryptography at 10.0.16 in the lock files of `src/ControlPlane` and `src/ControlPlane.Tests`, and the change adds a `PackageReference` without a version to each project and one `PackageVersion` at 10.0.16 to `Directory.Packages.props`
- **THEN** the change passes the check, and the record lists the pin with both projects and the central file

#### Scenario: A pin in a project whose lock file doesn't name the target

- **WHEN** the change also adds a `PackageReference` to Microsoft.Bcl.Cryptography in `src/Portal/Portal.csproj`, whose lock file no target names
- **THEN** the change fails the check, naming that declaration as added

#### Scenario: A lock-drift target superseded by its declaration's move

- **WHEN** a unit plans the lock-drift target `locked:src/AppHost/packages.lock.json:Microsoft.Extensions.Http` from 10.0.11 to 10.0.12 and also moves `Directory.Packages.props` Microsoft.Extensions.Http from 10.0.12 to 10.0.16, and after the lock refresh the lock file resolves it at 10.0.16
- **THEN** the change passes the check, the record lists the lock-drift target as superseded by the declaration's move to 10.0.16, and the target alone doesn't mark the change "needs review"

#### Scenario: A lock-drift target left behind its declaration

- **WHEN** the same unit's lock file still resolves Microsoft.Extensions.Http at 10.0.12, below the declaration's new 10.0.16
- **THEN** the change fails the check, the target not reached

#### Scenario: A locked target resolves above its plan

- **WHEN** a unit plans MessagePack at 2.5.303 in `src/AppHost/packages.lock.json`, and after the applier's SDK raise the lock file resolves it at 2.5.307, the minimum Aspire.Hosting.AppHost 13.6.5 records for it there
- **THEN** the change passes the check, the record lists MessagePack as raised past its target, required by Aspire.Hosting.AppHost, and the change is marked "needs review"

### Requirement: Flag changes that need review

A change that touches a file that steers CI, deployment, the build or dependency resolution SHALL be marked "needs review", whatever its checks say. These are anything under `.github/`, `infra/` or `scripts/`; `CODEOWNERS`; `nuget.config`, `global.json`, `.gitmodules`, `.gitignore` and `.gitattributes`; and a Dockerfile, `.dockerignore` or MSBuild input (project, props, targets, response, user and solution files) changed in any way other than the unit's target and derived target versions replaced on their recorded declaration lines. A change that raises a Go directive (see "Check every change deterministically") SHALL be marked "needs review" too, and so SHALL a change with a target that is a pseudo-version: for a security target, saying no tagged release reaches the fix; for any other target, saying it pins a commit, not a tagged release. So SHALL a change with a target Go's version selection or NuGet's resolution raised past its planned version, naming the version it went to. So SHALL a change that raises an MSBuild SDK, raises a central version an SDK raise forces, or pins a locked-only NuGet package, naming each. A unit's change or an integration repair that carries an agent step (apply by the agent, or a repair) SHALL also be marked "needs review", whatever paths it changes: the agent's footprint limits where it writes, and its code changes are functional changes for the maintainer to read.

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

#### Scenario: An SDK raised on its line

- **WHEN** a routine unit's change raises `Aspire.AppHost.Sdk` only on its recorded line of `src/AppHost/AppHost.csproj`, with the lock files restored
- **THEN** the change is marked "needs review", naming the SDK raise
