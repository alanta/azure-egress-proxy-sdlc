# dependency-scan Specification

## Purpose

The dependency scan tells the maintainer, and later slices of the SDLC system, everything that can be updated in a pinned revision of a subject repository: what is declared, what newer versions exist, what the repository's policy allows, what is known to be vulnerable, and what the scan could not cover.

## Requirements

### Requirement: Scan a pinned revision

The scan SHALL take a subject repository and a ref, resolve the ref to a commit before scanning, and scan a disposable copy of that commit. The record SHALL identify the repository, the commit, the scan time and the version of every tool that contributed to it.

#### Scenario: A branch name is resolved to a commit

- **WHEN** the scan is started with the subject repository and the ref `main`
- **THEN** the record names the commit `main` pointed to at scan time, and every result in it refers to that commit

#### Scenario: An unknown ref stops the scan

- **WHEN** the ref can't be resolved in the subject repository
- **THEN** the scan fails with that reason and writes no record

### Requirement: Inventory declared dependencies

The scan SHALL list every dependency declared in the revision for each supported source type, with its ecosystem, name, current version or constraint, and the file and location that declares it. Dependencies that are only resolved in a lock file are listed only as the next two requirements describe.

#### Scenario: Supported sources appear in the inventory

- **WHEN** the revision contains NuGet central versions and lockfiles, `go.mod`, Dockerfile `FROM` lines, workflow `uses:` pins, Bicep `br/public` module references, devcontainer features or tool versions, or an inline `pip install` with a pinned version
- **THEN** each declared dependency appears in the inventory with its file and location

#### Scenario: The same dependency in several files is listed per location

- **WHEN** one dependency is declared in more than one file
- **THEN** the inventory lists each declaration with its own location and version

### Requirement: Report lock-file drift

When a lock file resolves a dependency at an older version than the repository declares for it elsewhere, such as a central package version, the scan SHALL list the locked entry with its lock file, its locked version, and the newer version as a candidate. Other dependencies that only appear in lock files SHALL NOT be listed.

#### Scenario: A lock file lags behind the central version

- **WHEN** `Directory.Packages.props` declares `Microsoft.Extensions.Http` 10.0.12 and AppHost's lock file resolves it at 10.0.11
- **THEN** the inventory lists AppHost's locked entry at 10.0.11, with 10.0.12 as a candidate

#### Scenario: A transitive dependency is merely outdated

- **WHEN** a lock file resolves a dependency the repository doesn't declare, and a newer version exists
- **THEN** the dependency is not listed, unless a known vulnerability concerns it

### Requirement: Report coverage gaps

The scan SHALL report every dependency-bearing file or declaration it detects but can't inventory, with the reason. A source the scan can't parse or doesn't support SHALL NOT be omitted silently.

#### Scenario: An unsupported source type is present

- **WHEN** the revision contains a Packer template with `required_plugins`, and no supported adapter reads it
- **THEN** the record lists the file as an unsupported source

#### Scenario: A supported file can't be parsed

- **WHEN** a file of a supported type is malformed
- **THEN** the record lists the file as unparseable with the parser's error, and the rest of the scan continues

### Requirement: Find update candidates

For each inventoried dependency the scan SHALL report the newest available version for each update type the source offers (patch, minor, major), with the source it queried, the time of the lookup, and the candidate's release date when the source publishes one. A failed lookup SHALL be reported as `unknown` with the reason, never as up to date. A dependency listed only because an advisory concerns it is not looked up: its candidate SHALL be the advisory's fixed version, and the record SHALL say that the candidate came from the advisory, not from a registry lookup.

#### Scenario: Newer minor and major versions exist

- **WHEN** a dependency at `2.12.2` has `2.13.0` and `3.10.2` available
- **THEN** the record lists `2.13.0` as the minor candidate and `3.10.2` as the major candidate

#### Scenario: A lookup fails

- **WHEN** the registry or API for a dependency is unreachable, rate-limited or denies access
- **THEN** the dependency's candidate state is `unknown`, with the failure reason

#### Scenario: No newer version exists

- **WHEN** the lookup succeeds and no newer version exists
- **THEN** the dependency is reported as current, citing the lookup

#### Scenario: A dependency is listed only for its advisory

- **WHEN** an advisory with a fixed version concerns a dependency that only appears in a lock file or as an indirect module
- **THEN** the dependency's candidate is the fixed version, marked as coming from the advisory, and its lookup records no registry query or lookup time

#### Scenario: The source publishes release dates

- **WHEN** the source publishes a release date for a candidate
- **THEN** the record gives that date with the candidate

#### Scenario: The source publishes no release date

- **WHEN** the source publishes no release date for a candidate
- **THEN** the candidate has no release date in the record, and nothing claims one

### Requirement: Classify candidates by the subject's update policy

The scan SHALL read the update policy from the subject repository at the scanned revision and classify each candidate as `in scope` or `held by policy`, naming the rule that holds it. Held candidates SHALL stay in the record. Each candidate SHALL also carry the group that the policy's group rules put it in, or none. The record SHALL state which policy was used.

#### Scenario: A platform-coupled major is held

- **WHEN** the policy holds .NET-runtime-coupled NuGet majors until the runtime moves to the next major, and a NuGet package has an `11.x` candidate while the runtime is `10`
- **THEN** the candidate is `held by policy`, naming that rule

#### Scenario: A candidate in a policy group

- **WHEN** the policy groups minor and patch updates of Microsoft packages as `microsoft`, and a Microsoft package has a minor candidate
- **THEN** the candidate carries the group `microsoft`

#### Scenario: The revision has no policy

- **WHEN** the revision contains no update policy and no trial policy is supplied
- **THEN** the record states that no policy was found, and classifies every candidate as `in scope`

#### Scenario: A trial policy is supplied

- **WHEN** the maintainer supplies a policy file explicitly for the run
- **THEN** the scan uses it instead of any policy in the revision, and the record names the trial file

#### Scenario: The policy is invalid

- **WHEN** the policy can't be parsed or contains an unknown rule
- **THEN** the scan fails with the policy error and writes no record, rather than widening scope

### Requirement: Report known vulnerabilities

The scan SHALL report known vulnerabilities in the inventoried versions, with the advisory identifier, affected package and version, the fixed version when one exists, and the advisory source. It SHALL also report which in-scope candidates are outside the advisory's affected ranges. Reachability SHALL be reported separately from a version match, as `reachable`, `not reachable` or `unknown`.

#### Scenario: A vulnerable version has a fix

- **WHEN** an inventoried version matches an advisory with a fixed version
- **THEN** the record lists the advisory, the fixed version, whether an update candidate reaches the fixed version, and which in-scope candidates do

#### Scenario: A higher version is affected again

- **WHEN** an advisory affects `[0, 6.0.5)` and `[6.1.0, 6.1.2)`, the dependency is at `6.0.1`, and its in-scope candidates are `6.1.1` and `7.0.0`
- **THEN** the record lists only `7.0.0` as reaching the fix

#### Scenario: A vulnerability concerns an indirect dependency

- **WHEN** an advisory matches a dependency that only appears in a lock file or as an indirect module
- **THEN** the inventory lists that dependency as a locked entry, so the vulnerability can refer to it

#### Scenario: Reachability can't be determined

- **WHEN** no reachability analysis exists for the dependency's ecosystem
- **THEN** reachability is `unknown`, not `not reachable`

#### Scenario: An advisory source is unavailable

- **WHEN** an advisory source can't be read, such as Dependabot alerts without permission
- **THEN** the record lists the source as unavailable, and does not claim the dependency has no vulnerabilities

### Requirement: Report end-of-life versions

For platforms, language toolchains and base images with published lifecycle data, the scan SHALL report whether the version line in use is supported, its end-of-life date, and the oldest supported line. Missing lifecycle data SHALL be reported as `unknown`, not as supported.

#### Scenario: A toolchain line is past end of life

- **WHEN** the revision builds with Go `1.25` and lifecycle data shows that line ended when Go `1.27` was released
- **THEN** the record marks the Go toolchain as end of life, with the date and the supported lines

#### Scenario: A version line nears end of life

- **WHEN** a line's end-of-life date falls within 90 days of the scan
- **THEN** the record marks it as nearing end of life, with the date

#### Scenario: No lifecycle data exists

- **WHEN** no lifecycle data is available for a platform or image
- **THEN** its lifecycle state is `unknown`

### Requirement: Flag inconsistent declarations

The scan SHALL flag a logical dependency whose declarations in different files resolve to different versions at the precision each declares, and list every declaring location.

#### Scenario: The Go toolchain differs between files

- **WHEN** `go.mod` declares `go 1.25.14`, the workflows set up Go `1.25`, and a Dockerfile builds with `golang:1.27-alpine`
- **THEN** the Go toolchain is flagged as inconsistent, listing all three locations and versions

#### Scenario: Declarations agree at their precision

- **WHEN** `go.mod` declares `go 1.25.14` and the workflows set up Go `1.25`
- **THEN** the Go toolchain is not flagged

### Requirement: Leave the subject repository unchanged

The scan SHALL NOT write to the subject repository or its hosting: no pushes, branches, PRs, comments, labels or workflow runs. It SHALL use only read-only credentials, and SHALL store its outputs outside the subject repository.

#### Scenario: A scan has no remote effect

- **WHEN** a scan completes
- **THEN** the subject's branches, PRs, check runs and workflow runs are unchanged, and no output file is in the subject repository

### Requirement: Produce paired, versioned outputs

Each scan SHALL produce a machine-readable record conforming to a versioned schema and a Markdown report rendered from that record. Both SHALL name the repository, commit, scan time, tool versions and policy source.

#### Scenario: Both outputs describe the same scan

- **WHEN** a scan completes
- **THEN** every inventory entry, candidate, vulnerability, inconsistency and gap in the Markdown report comes from the record, and the record states its schema version

#### Scenario: A record fails its schema

- **WHEN** the generated record doesn't conform to its schema
- **THEN** the scan fails and writes no Markdown report

### Requirement: Record the commit of a pinned action's candidate

For a GitHub action pinned by commit SHA, the scan SHALL record with each candidate the commit SHA that the lookup gives for its version, and selection SHALL carry it into the unit's target.

#### Scenario: A newer version

- **WHEN** a workflow uses `docker/setup-qemu-action@1f40c72289eff860ee54a304f1438e3cff362e0a # v4.3.0` and the lookup finds v4.4.0
- **THEN** the candidate has version v4.4.0 and the commit SHA of v4.4.0

#### Scenario: A major tag that moved

- **WHEN** a workflow pins an action with the comment `# v7`, and the tag v7 now names another commit
- **THEN** the candidate has version v7 and the new commit SHA

### Requirement: Name a dependency's source repository

The inventory SHALL name the GitHub repository a dependency is built from when the lookup gives one, and SHALL leave it out otherwise.

#### Scenario: The registry names a repository

- **WHEN** the lookup of `Aspire.AppHost.Sdk` gives the source `https://github.com/microsoft/aspire`
- **THEN** its inventory entry names the repository `microsoft/aspire`

#### Scenario: No repository is known

- **WHEN** the lookup of a Bicep resource type gives no source, or one that isn't on github.com
- **THEN** its inventory entry names no repository
