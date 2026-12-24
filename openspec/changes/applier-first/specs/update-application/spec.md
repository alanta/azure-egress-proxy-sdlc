# Spec Delta

## ADDED Requirements

### Requirement: Apply every unit with the deterministic applier first

Every unit, breaking or routine, SHALL be given to the deterministic applier before any agent. A change the applier makes for a breaking unit SHALL be checked, verified and repaired as a routine unit's is. The unit SHALL stay breaking, so its change is marked "needs review". The limits on agent work SHALL NOT keep the applier from a unit.

#### Scenario: A breaking unit the applier can make

- **WHEN** `nuget-root` is breaking because YamlDotNet moves from 16.3.0 to 18.1.2, and the applier has a plan for each of its locked-only targets
- **THEN** the applier makes the change, no agent runs when its check and verification pass, and the unit joins the integration marked "needs review" as breaking

#### Scenario: The code needs adapting

- **WHEN** the applier's change for a breaking unit passes its check, and the build fails in its verification
- **THEN** the agent gets the unit's one repair, and the repaired change is checked with the applier's derived targets and pins still accepted

#### Scenario: The run gives the agent nothing

- **WHEN** a run with an agent limit of zero units has a breaking unit the applier can make
- **THEN** the unit is applied, checked and verified, and isn't deferred

### Requirement: Fall back to the agent only where it can do better

A breaking unit SHALL go to the agent's apply when the applier has no plan for it, which is known before any file changes, or when the applier's attempt failed, with the checkout put back first. A breaking unit with a target that only a NuGet lock file names SHALL NOT go to the agent after a failed attempt: it SHALL be left out as apply failed, without a marker, so the next run tries again.

#### Scenario: No plan

- **WHEN** a breaking unit raises an action pinned by commit SHA
- **THEN** the applier changes nothing, and the agent applies the unit

#### Scenario: The new version drops an imported package

- **WHEN** the applier raises a breaking Go unit's module, and `go mod tidy` fails because the code imports a package the new version doesn't have
- **THEN** the checkout is put back, and the agent applies the unit

#### Scenario: Restore fails for a locked-only target

- **WHEN** the applier's `dotnet restore` fails for a breaking unit with a locked-only NuGet target
- **THEN** no agent runs, and the unit is recorded as apply failed with restore's message and without a marker

### Requirement: Pin a locked-only NuGet target across a major version

A locked-only NuGet target that its lock file still resolves in a lower major version than its target, after any SDK raise, SHALL be pinned as one that is short within its major. A target the lock file resolves in a higher major than its target SHALL fail the unit.

#### Scenario: Nothing else raises the package

- **WHEN** a unit targets YamlDotNet 18.1.2, and the lock file still resolves 16.3.0 after the SDK step
- **THEN** YamlDotNet is pinned at 18.1.2, and the change passes its check

#### Scenario: The lock file is a major ahead

- **WHEN** a unit targets Microsoft.Bcl.Cryptography 10.0.16, and the lock file resolves 11.0.0 after the SDK step
- **THEN** the unit fails, naming both versions, and nothing is changed

## MODIFIED Requirements

### Requirement: Let the agent apply breaking units

A breaking unit that the deterministic applier can't make, as "Fall back to the agent only where it can do better" says, SHALL be applied by a coding agent, in a single attempt per scanned commit and targets. The agent SHALL get the unit, its targets and the scan's evidence for it, with every string from upstream bounded in length. It SHALL NOT get upstream release notes, changelogs or PR text.

A run SHALL give the agent at most a set number of breaking units that need the agent, two unless the run says otherwise, in the selection's order. Every other breaking unit that needs the agent SHALL be recorded as deferred to a later run, with the reason, and SHALL NOT be attempted.

An attempt that fails, because the agent stops itself at its turns, its budget or the run's timeout, what it left is refused or changes nothing, or its change fails the check, SHALL be remembered on the unit's branch on the fork by a marker commit: an empty commit on the scanned commit, whose trailers record the base, the targets and the failed attempt in the system's own words, never the agent's. A failure that may be transient, such as a container that couldn't run, an API error, or a check that could only say what it couldn't establish, SHALL NOT be remembered. A later run that finds the marker, for the same scanned commit and targets, SHALL NOT give the unit to the agent again, and SHALL record it as already attempted, with the earlier outcome.

#### Scenario: A lifecycle move

- **WHEN** a lifecycle unit moves an image pinned by digest to a supported line
- **THEN** the agent makes the change, builds and tests in its sandbox, and its result goes to the checks

#### Scenario: More breaking units than the run gives the agent

- **WHEN** a run that gives the agent at most two units finds three breaking units the applier has no plan for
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
