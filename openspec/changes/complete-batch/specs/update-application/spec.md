# Spec Delta

## ADDED Requirements

### Requirement: Update actions pinned by commit SHA

For a target that is a GitHub action pinned by commit SHA with its version in a comment, the applier SHALL replace the SHA and the version on the recorded line with the target's, and nothing else. It SHALL take the SHA from the scan's record only. The check SHALL accept the target only when the line names both the target's version and its SHA.

The SHA SHALL be part of what identifies the target, so that an earlier attempt or a closed PR for one commit of a tag doesn't count for another.

#### Scenario: A newer version

- **WHEN** a unit moves `docker/setup-qemu-action` from v4.3.0 to v4.4.0
- **THEN** its line has the SHA of v4.4.0 and the comment `# v4.4.0`, and no other line changes

#### Scenario: A major tag that moved

- **WHEN** a unit moves `actions/setup-go` from one commit of v7 to another
- **THEN** only the SHA on its line changes

#### Scenario: Another commit than the scan's

- **WHEN** a change pins an action to a SHA other than the target's
- **THEN** the change fails the check, the target not reached

### Requirement: Let the packages an SDK sets follow an SDK target

When a unit's target is an MSBuild SDK that a project declares, the check SHALL accept that a package the SDK references implicitly, at the SDK's version in the base, moves to the target's version in that project's lock file, or is gone from it. The record SHALL list each one with the transitive changes. Any other version SHALL fail the check. When which packages the SDK sets can't be told, the check SHALL be unknown, never passed.

#### Scenario: Aspire 17 drops two packages

- **WHEN** a unit raises `Aspire.AppHost.Sdk` from 13.6.5 to 17.0.2, and in `src/AppHost/packages.lock.json` Aspire.Hosting.AppHost moves to 17.0.2 while Aspire.Dashboard.Sdk.linux-x64 and Aspire.Hosting.Orchestration.linux-x64 disappear
- **THEN** the change passes the check, and the record lists the three packages with the transitive changes

#### Scenario: A package goes to another version

- **WHEN** the same change leaves Aspire.Hosting.AppHost at 16.0.0
- **THEN** the change fails the check, naming that package

#### Scenario: A package a declaration names disappears

- **WHEN** the same change also drops YamlDotNet, which the project references itself, from the lock file
- **THEN** the change fails the check, naming YamlDotNet

## MODIFIED Requirements

### Requirement: Report units without an applier

A routine unit with a target the applier can't change, such as an image pinned by digest, or a NuGet package only a lock file names that the applier can't decide how to reach, SHALL NOT be applied in part. It SHALL be reported as "no applier yet", with the target that stopped it and why.

#### Scenario: An image pinned by digest

- **WHEN** a routine unit contains an image pinned by digest
- **THEN** the unit is reported as "no applier yet", naming that image, and no branch is changed

#### Scenario: An action whose commit isn't known

- **WHEN** a routine unit contains an action pinned by commit SHA, and its target has no SHA or its line has no version comment
- **THEN** the unit is reported as "no applier yet", naming that action, and no branch is changed

#### Scenario: A locked-only package whose SDK can't be told

- **WHEN** a routine unit's target is a package a lock file locks as `Direct`, that nothing declares, in a project that declares no versioned MSBuild SDK, or two
- **THEN** the unit is reported as "no applier yet", naming that target and saying which SDK sets it can't be told, and no branch is changed

### Requirement: Fall back to the agent only where it can do better

A breaking unit SHALL go to the agent's apply when the applier has no plan for it, which is known before any file changes, or when the applier's attempt failed, with the checkout put back first. A breaking unit with a target that only a NuGet lock file names SHALL NOT go to the agent after a failed attempt: it SHALL be left out as apply failed, without a marker, so the next run tries again.

#### Scenario: No plan

- **WHEN** a breaking unit raises an image pinned by digest
- **THEN** the applier changes nothing, and the agent applies the unit

#### Scenario: The new version drops an imported package

- **WHEN** the applier raises a breaking Go unit's module, and `go mod tidy` fails because the code imports a package the new version doesn't have
- **THEN** the checkout is put back, and the agent applies the unit

#### Scenario: Restore fails for a locked-only target

- **WHEN** the applier's `dotnet restore` fails for a breaking unit with a locked-only NuGet target
- **THEN** no agent runs, and the unit is recorded as apply failed with restore's message and without a marker
