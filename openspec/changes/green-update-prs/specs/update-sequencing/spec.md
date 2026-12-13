## Purpose

Update sequencing decides, deterministically, in which order a run takes its units and which unit's change is built on which, so that a PR doesn't fail or conflict on what another PR changes. It also keeps stacked PRs in step as the units below them change, merge or close.

## ADDED Requirements

### Requirement: Work out each unit's footprint

Each unit SHALL have a footprint, the files its change may write, worked out from the scan record before anything is applied: each target's file; for a Go target, its module's `go.mod` and `go.sum` and every file that declares the Go toolchain; for a NuGet target, every lock file the scan read under its scope.

#### Scenario: A Go module unit

- **WHEN** a unit targets `golang.org/x/net` in `proxy/go.mod`, and the Go toolchain is also declared in `proxy/Dockerfile` and `.github/workflows/ci.yml`
- **THEN** its footprint is `proxy/go.mod`, `proxy/go.sum`, `proxy/Dockerfile` and `.github/workflows/ci.yml`

### Requirement: Order the units

A run SHALL take its units in one order, decided only from the selection: by their most urgent reason (security, then lifecycle, then batch), then by name. The same selection SHALL always give the same order.

#### Scenario: A security unit and a batch unit

- **WHEN** a selection holds the batch unit `actions-minor-patch` and the security unit `go-proxy`
- **THEN** `go-proxy` comes first

### Requirement: Stack a unit on the earlier unit it overlaps

A unit's lowers SHALL be the earlier units whose footprints share a file with its own and that leave a checked change on the fork for the scanned commit this run. A unit without lowers SHALL be built on the scanned commit. A unit whose lowers form one chain SHALL be stacked on the latest of them. Any other unit SHALL wait: it is not attempted, and its outcome is waiting, naming the units it waits for.

#### Scenario: A batch unit overlaps a module's security unit

- **WHEN** `go-proxy` leaves a checked change on the fork, and the `gomod-minor-patch` batch unit's footprint shares `proxy/go.mod` with it
- **THEN** `gomod-minor-patch` is built on `go-proxy`'s change

#### Scenario: A chain of overlaps

- **WHEN** `gomod-minor-patch` is stacked on `go-proxy`, and `actions-minor-patch` overlaps both of them
- **THEN** `actions-minor-patch` is stacked on `gomod-minor-patch`

#### Scenario: The unit below has no change

- **WHEN** a unit's only overlapping earlier unit failed its check, was deferred, or is closed by the maintainer
- **THEN** the unit is built on the scanned commit

#### Scenario: Two lowers that aren't stacked on each other

- **WHEN** a unit overlaps two earlier units with checked changes, neither of which is stacked on the other
- **THEN** the unit isn't attempted, and is recorded as waiting for both

### Requirement: Build a stacked unit on the change below it

A stacked unit's change SHALL be built on the lower unit's change: the lower PR's head, or the commit below the marker of its failed repair. Its commits SHALL record that commit and the lower unit. The check, the diff policy and the Go directive rules SHALL compare the stacked change with that commit, so that only the unit's own commits count as its change. A marker of a failed attempt SHALL be an empty commit on that commit.

#### Scenario: The check of a stacked unit

- **WHEN** `gomod-minor-patch` is built on `go-proxy`'s change, which raised `golang.org/x/net` and the `go` directive
- **THEN** its check compares with `go-proxy`'s change, and neither raise counts against `gomod-minor-patch`

### Requirement: Deliver a stacked unit into the base branch

A stacked unit's PR SHALL go into the subject's base branch, like any other, since a PR from the fork can't target a branch that exists only on the fork. Its body SHALL name the lower unit and its PR, say that the PR's diff also shows the lower's change until the lower merges, and say that the lower merges first.

#### Scenario: A stacked PR is opened

- **WHEN** `gomod-minor-patch` is delivered stacked on `go-proxy`, whose PR is #150
- **THEN** its draft PR goes into `main`, and its body says it is stacked on #150 (`go-proxy`), whose change its diff shows until #150 merges

### Requirement: Rebuild a stacked unit when the unit below it changes

A stacked unit's branch SHALL be kept only while its base, targets, reasons and stack (the lower unit and its change commit) are unchanged. When the lower's change moves, merges or no longer exists, the next run SHALL rebuild the stacked unit on what it now stacks on, and update its PR. A rebuilt change SHALL get a fresh repair. A branch without a stack record SHALL read as unstacked.

#### Scenario: The lower PR merges

- **WHEN** `go-proxy`'s PR is merged, and the next run still selects `gomod-minor-patch`
- **THEN** `gomod-minor-patch` is rebuilt on the new scanned commit, its PR is updated, and its body no longer says it is stacked

#### Scenario: The maintainer closes the lower PR

- **WHEN** the maintainer closes `go-proxy`'s PR without merging it
- **THEN** the next run records `go-proxy` as closed by the maintainer, and rebuilds `gomod-minor-patch` on the scanned commit

#### Scenario: The lower unit is repaired

- **WHEN** a repair commit is pushed on `go-proxy`'s change
- **THEN** the next run rebuilds `gomod-minor-patch` on the repaired change

#### Scenario: The lower's repair fails

- **WHEN** a marker of a failed repair is pushed on top of `go-proxy`'s change
- **THEN** `gomod-minor-patch` stays built on the change below the marker, and isn't rebuilt for it
