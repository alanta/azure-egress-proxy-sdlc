# update-verification Specification

## Purpose
Update verification builds every checked change in the sandbox with the ecosystem's cheap checks and the subject's declared checks before it joins the integration branch, so that a failure the system could find itself never reaches the subject's CI.

## Requirements

### Requirement: Verify every change before it joins the integration

Every change that passes its check SHALL be verified before it joins the integration branch: a newly built unit, a repaired one, a carried one and the integration's repair. Verification SHALL run in the sandbox image, with network access only through the sandbox's allowlist, and with no credential at all. It SHALL work on a disposable copy of the whole tree, and nothing it writes SHALL be kept. A kept part of the integration branch SHALL NOT be verified again.

#### Scenario: A routine Go update

- **WHEN** the applier's change for a Go module passes its check
- **THEN** it is verified before it joins the branch, and the verification's container holds no GitHub or Claude token

#### Scenario: A unit on top of others

- **WHEN** `gomod-minor-patch` is built on the integration after `go-proxy`
- **THEN** its verification builds the tree with both units' changes

#### Scenario: A kept prefix

- **WHEN** a run keeps the bottom groups of the integration branch, with the same scanned commit, units, targets and reasons
- **THEN** they aren't verified again

### Requirement: Run the ecosystem's cheap checks for what changed

Verification SHALL run, for each Go module whose `go.mod`, `go.sum`, `go.work`, `go.work.sum`, Go files or vendored files changed compared with the commit the change was built on, `go mod tidy -diff`, `go build ./...` and `go vet ./...` in the module. For each .NET solution that contains a changed NuGet declaration, lock file, MSBuild input, `nuget.config`, `global.json` or source file, it SHALL run `dotnet restore --locked-mode` and `dotnet build`. A changed file that should run a command but belongs to no module or solution SHALL leave the verification unknown. When a module asks for a newer Go than the image has, the Go commands SHALL use exactly that release, as its `toolchain` or `go` directive names it after a check that accepted it, fetched through the module proxy and verified against the checksum database; no other toolchain SHALL be fetched. The record SHALL name the Go version used.

#### Scenario: The go directive asks for a newer patch than the image has

- **WHEN** a change raises `proxy/go.mod` to `go 1.27.5`, the check accepted it, and the sandbox image has Go 1.27.4
- **THEN** the Go checks run with go1.27.5, fetched through the module proxy, and the record names go1.27.5

#### Scenario: go mod tidy would change the module

- **WHEN** `go mod tidy -diff` reports a difference
- **THEN** verification fails, naming that command

### Requirement: Run the checks the subject declares

Verification SHALL also run each check that the subject's verification policy declares and whose path globs match a changed path. The policy SHALL be read from the scanned commit, or from a trial file given to the run, and never from the change itself. Each check SHALL run on a fresh copy of the tree, untouched by the commands before it, in which each file that the check's command names is what the scanned commit has there, so that the check runs the scanned commit's copy. A policy that can't be read or holds an unknown key SHALL fail the run before anything is applied.

#### Scenario: The toolchain consistency script

- **WHEN** the policy declares `python3 scripts/ci/check-go-toolchain.py` for `proxy/go.mod`, `**/Dockerfile*` and `.github/workflows/**`, and a change raises the `go` directive in `proxy/go.mod` without moving `proxy/Dockerfile`
- **THEN** the script runs, fails, and verification fails, naming it

#### Scenario: A change edits a check script

- **WHEN** a change's tree holds a `scripts/ci/check-go-toolchain.py` that differs from the scanned commit's
- **THEN** verification runs the scanned commit's copy of the script

#### Scenario: A change edits the policy

- **WHEN** a change modifies the verification policy file
- **THEN** verification still runs the checks of the policy at the scanned commit

### Requirement: Report verification as passed, failed or unknown

Each verification command SHALL be recorded with its name, command, exit code, duration and state: passed, failed (a non-zero exit) or unknown (the container didn't run, the time limit was reached, or the runtime failed). A failed command SHALL keep a bounded, cleaned and redacted excerpt of its output, which SHALL NOT appear in a PR. The hosts the sandbox proxy refused during verification SHALL be recorded as a list, empty when the proxy's log was read and it refused nothing, or as unknown when the log couldn't be read, never as an empty list. Verification SHALL be failed when a command failed, unknown when none failed but one is unknown or the refused hosts are unknown, and passed only otherwise.

#### Scenario: A build that times out

- **WHEN** `dotnet build` reaches its time limit
- **THEN** that command is unknown, and verification is unknown unless another command failed

#### Scenario: The proxy's log can't be read

- **WHEN** every verification command passed, but the sandbox proxy's log couldn't be read
- **THEN** the refused hosts are recorded as unknown, not as none, and verification is unknown

### Requirement: Keep a change that isn't verified out of the integration

A change whose verification isn't passed SHALL NOT join the integration branch. When verification is unknown, the unit SHALL be left out of this run without a marker and without a repair, SHALL be recorded as verification unknown, with the reason, and never as verification failed, and the next run SHALL try again. A change whose verification failed SHALL get its one repair, as "Repair a failed unit once" in `update-application` says, and SHALL be left out when that doesn't pass.

#### Scenario: Verification is unknown

- **WHEN** the verification container couldn't start
- **THEN** the unit doesn't join the branch, no marker is pushed, and the unit is recorded as verification unknown, with the reason, not as verification failed

### Requirement: Give the agent the same checks

The agent's apply and repair prompts SHALL list the verification commands that would run for the unit, and SHALL ask the agent to run them before it stops. The agent's sandbox SHALL get the same Go toolchain setting, and its egress allowlist SHALL keep the package registries those commands need. The system SHALL run verification itself, in a container of its own, on the tree taken back from the agent, whatever the agent ran. Nothing the agent says or writes about its own runs, in its result, its log or a file, SHALL count as verification or be read for a decision.

#### Scenario: The agent says the build passed

- **WHEN** the agent ran `go build ./...` in its sandbox and says it passed
- **THEN** the system still verifies the change itself, in its own container, before it joins the branch

#### Scenario: The agent writes a verification log

- **WHEN** the agent leaves a file in the checkout that says every check passed
- **THEN** the file is only part of the change, and verification's result comes from the system's own run
