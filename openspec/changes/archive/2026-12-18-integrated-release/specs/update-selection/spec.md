## ADDED Requirements

### Requirement: Merge security and lifecycle units per module

Selection SHALL give each target a scope: for a Go module, its `go.mod` directory; for NuGet, the directory of the nearest `Directory.Packages.props` at or above its file, else its file's directory; for other sources, none. Security and lifecycle units that share a scope SHALL be merged, transitively, into one unit with every target, reason and piece of evidence of its parts. Batch units SHALL NOT be merged this way.

#### Scenario: Go security and lifecycle units in one module

- **WHEN** a scan selects security units for `golang.org/x/net`, `golang.org/x/crypto` and `github.com/klauspost/compress` in `proxy/go.mod`, and a lifecycle unit for Go 1.25 that targets the `go` directive in `proxy/go.mod`, the `golang` image in `proxy/Dockerfile` and `go-version` in two workflows
- **THEN** one unit holds every one of those targets, with the reasons security and lifecycle, and no separate unit is selected for any of them

#### Scenario: NuGet fixes under one central package file

- **WHEN** a scan selects security units for packages in `src/AppHost/packages.lock.json` and `src/ControlPlane/packages.lock.json`, and the repository root holds `Directory.Packages.props`
- **THEN** one unit holds every one of those targets

#### Scenario: A batch unit in the same module

- **WHEN** a scan inside the batch window selects the `gomod-minor-patch` batch unit for `proxy/go.mod`, and a security unit for the same module
- **THEN** the batch unit stays a unit of its own, named after its group

#### Scenario: A unit without a scope

- **WHEN** a security unit targets a source without a scope, such as an image tag in a Dockerfile
- **THEN** it is not merged with any other unit

### Requirement: Order the units

Selection SHALL put its units in one order, decided only from the selection: by their most urgent reason (security, then lifecycle, then batch), then by name. The same selection SHALL always give the same order. No unit SHALL be named `integration`, `base`, `trial` or `release`, which are reserved for the factory's own branches on the fork, `integration` also for the integration's repair. A policy group with such a name SHALL be reported as not prepared, saying the name is reserved, until it is renamed.

#### Scenario: A security unit and a batch unit

- **WHEN** a selection holds the batch unit `actions-minor-patch` and the security unit `go-proxy`
- **THEN** `go-proxy` comes first

#### Scenario: Two batch units

- **WHEN** a selection holds the batch units `gomod-minor-patch` and `actions-minor-patch`
- **THEN** `actions-minor-patch` comes before `gomod-minor-patch`

#### Scenario: A policy group named after a factory branch

- **WHEN** the policy groups batch updates as `release`
- **THEN** no unit is named `release`, and the group's updates are reported as not prepared, saying the name is reserved

## MODIFIED Requirements

### Requirement: Select security fixes

For each inventoried dependency with a known vulnerability that an in-scope candidate fixes, selection SHALL select a security unit for its package on every scan, whether the vulnerability is reachable or not. The unit SHALL cover every declaration of the package at a vulnerable version, in any file. Each declaration's target SHALL be the smallest in-scope candidate that the scan records as reaching the fix of every advisory on it, with tagged releases before Go pseudo-versions: a pseudo-version SHALL be the target only when no tagged in-scope candidate reaches the fix, and the target SHALL then say it is a pseudo-version. No minimum release age applies.

#### Scenario: A reachable and an unreachable vulnerability

- **WHEN** one dependency has a reachable vulnerability and another an unreachable one, both fixed by an in-scope candidate
- **THEN** both get a security unit

#### Scenario: Patch and minor both reach the fix

- **WHEN** a dependency at `1.2.0` is fixed in `1.2.3`, and its in-scope candidates are `1.2.5` (patch) and `1.4.0` (minor)
- **THEN** the security unit's target is `1.2.5`

#### Scenario: The fixing release is new

- **WHEN** the only candidate that reaches the fix was released the day before the scan
- **THEN** the security unit is still selected

#### Scenario: The vulnerability is in the Go standard library

- **WHEN** govulncheck reports a standard library vulnerability fixed in a newer Go release, and the `go` directive has an in-scope candidate that reaches it
- **THEN** the directive gets a security unit

#### Scenario: A vulnerable package declared in two files

- **WHEN** the same package is declared at a vulnerable version in two files
- **THEN** one security unit covers both declarations

#### Scenario: A pseudo-version and a tagged release both reach the fix

- **WHEN** `golang.org/x/crypto` at `v0.55.0` is fixed by the in-scope candidates `v0.58.1-0.20261009181718-2f1f834330b2` (a pseudo-version) and `v0.59.0` (a tagged release)
- **THEN** the target is `v0.59.0`

#### Scenario: Only a pseudo-version reaches the fix

- **WHEN** the only in-scope candidate that reaches a Go module's fix is a pseudo-version
- **THEN** the pseudo-version is the target, and the target says it is a pseudo-version

### Requirement: Name units stably

Each unit SHALL have a name derived only from its reason and from its group, package or version line, or, for a security or lifecycle unit with a scope, only from its ecosystem and scope, whether or not other units merged into it. The same unit SHALL keep its name across scans, even when its targets or its reasons change.

#### Scenario: A newer target in a later scan

- **WHEN** a later scan selects the same group with a newer target version
- **THEN** the unit has the same name as before

#### Scenario: A lifecycle reason joins a module's security unit

- **WHEN** one scan selects only a security unit for a module in `proxy/go.mod`, and a later scan also selects a lifecycle move of that module's Go line
- **THEN** the unit in both scans is named `go-proxy`

### Requirement: Mark breaking units

Selection SHALL mark each unit as breaking or routine. A unit SHALL be breaking when it contains a major update or has the lifecycle reason, and routine otherwise.

#### Scenario: A security fix that needs a major

- **WHEN** a security unit's target is a major update
- **THEN** the unit is breaking

#### Scenario: A batch of minor and patch updates

- **WHEN** a batch unit has only minor and patch updates
- **THEN** the unit is routine

#### Scenario: Security fixes merged with a lifecycle move

- **WHEN** a module's patch-level security fixes are merged with a lifecycle move of its Go line
- **THEN** the merged unit is breaking

### Requirement: Show the selection in the record and the report

The scan record SHALL contain the selection, and the Markdown report SHALL render it as a "Would prepare" section. For each unit, they SHALL show:
- its name and reason;
- each target, with its current version, update type and release age, and whether it is a pseudo-version;
- its breaking mark;
- the evidence: the advisory, the lifecycle line, or the batch window;
- its scopes, and its position in the order.

Both SHALL also show the defaults in use and the reports of what can't be prepared.

#### Scenario: A scan with units and a held fix

- **WHEN** a scan selects a security unit and a batch unit, and finds a held fix
- **THEN** the record and the report both list the two units with their details, the held fix, and the batch window and minimum release age they used

#### Scenario: The order of a scan's units

- **WHEN** a scan inside the batch window selects `go-proxy` and the `gomod-minor-patch` batch unit
- **THEN** the record and the report show `go-proxy` at position 1 and `gomod-minor-patch` at position 2
