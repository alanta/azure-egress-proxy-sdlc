## Purpose

Update verification builds every checked change in the sandbox with the ecosystem's cheap checks and the subject's declared checks before anything is pushed, so that a failure the system could find itself never reaches the subject as a red PR.

## ADDED Requirements

### Requirement: Verify every change before it is pushed

Every change that passes its check SHALL be verified before it is pushed: a new or rebuilt change, and the result of a repair. Verification SHALL run in the sandbox image, with network access only through the sandbox's allowlist, and with no credential at all. It SHALL work on a disposable copy of the change, and nothing it writes SHALL be kept. A branch kept from an earlier run SHALL NOT be verified again.

#### Scenario: A routine Go update

- **WHEN** the applier's change for a Go module passes its check
- **THEN** it is verified before it is pushed, and the verification's container holds no GitHub or Claude token

#### Scenario: A kept branch

- **WHEN** a unit's branch on the fork is kept, with the same base, targets, reasons and stack
- **THEN** it isn't verified again

### Requirement: Run the ecosystem's cheap checks for what changed

Verification SHALL run, for each Go module whose `go.mod`, `go.sum` or Go files changed, `go mod tidy -diff`, `go build ./...` and `go vet ./...` in the module. For each .NET solution that contains a changed NuGet declaration, lock file, MSBuild input or C# file, it SHALL run `dotnet restore --locked-mode` and `dotnet build`. The Go command SHALL use the toolchain the module's `go.mod` asks for, and the record SHALL name the Go version used.

#### Scenario: The go directive asks for a newer patch than the image has

- **WHEN** a change raises `proxy/go.mod` to `go 1.27.5`, and the sandbox image has Go 1.27.4
- **THEN** the Go checks run with Go 1.27.5, fetched through the module proxy, and the record names go1.27.5

#### Scenario: go mod tidy would change the module

- **WHEN** `go mod tidy -diff` reports a difference
- **THEN** verification fails, naming that command

### Requirement: Run the checks the subject declares

Verification SHALL also run each check that the subject's verification policy declares and whose path globs match a changed path. The policy SHALL be read from the scanned commit, or from a trial file given to the run, and never from the change itself. A policy that can't be read or holds an unknown key SHALL fail the run before anything is applied.

#### Scenario: The toolchain consistency script

- **WHEN** the policy declares `python3 scripts/ci/check-go-toolchain.py` for `proxy/go.mod`, `**/Dockerfile*` and `.github/workflows/**`, and a change raises the `go` directive in `proxy/go.mod` without moving `proxy/Dockerfile`
- **THEN** the script runs, fails, and verification fails, naming it

#### Scenario: A change edits the policy

- **WHEN** a change modifies the verification policy file
- **THEN** verification still runs the checks of the policy at the scanned commit

### Requirement: Report verification as passed, failed or unknown

Each verification command SHALL be recorded with its name, command, exit code, duration and state: passed, failed (a non-zero exit) or unknown (the container didn't run, the time limit was reached, or the runtime failed). A failed command SHALL keep a bounded, cleaned and redacted excerpt of its output, which SHALL NOT appear in a PR. Verification SHALL be failed when a command failed, unknown when none failed but one is unknown, and passed only otherwise.

#### Scenario: A build that times out

- **WHEN** `dotnet build` reaches its time limit
- **THEN** that command is unknown, and verification is unknown unless another command failed

### Requirement: Keep a change that isn't verified local

A change whose verification isn't passed SHALL NOT be pushed, and no PR SHALL be opened or updated for it. When verification is unknown, no marker SHALL be pushed, and the next run SHALL try again. A change whose verification failed SHALL get its one repair before any push, as "Repair a failed unit once" in `update-application` says.

#### Scenario: Verification is unknown

- **WHEN** the verification container couldn't start
- **THEN** nothing is pushed, no marker is pushed, and the unit is recorded as verification failed, with verification unknown and the reason

### Requirement: Give the agent the same checks

The agent's apply and repair prompts SHALL list the verification commands that would run for the unit, and SHALL ask the agent to run them before it stops. The sandbox's egress allowlist SHALL keep the package registries those commands need. What the agent says about its own runs SHALL NOT count as verification.

#### Scenario: The agent says the build passed

- **WHEN** the agent ran `go build ./...` in its sandbox and says it passed
- **THEN** the system still verifies the change itself before any push
