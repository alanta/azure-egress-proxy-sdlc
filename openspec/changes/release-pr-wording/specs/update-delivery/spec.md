# Spec Delta

## MODIFIED Requirements

### Requirement: Title and describe the release PR from the record

The release PR's title SHALL start with the gitmoji `⬆️ ` and SHALL NOT say "needs review", since it becomes the squash commit's subject on the subject's `main`; then `Update <package> to <version>` for each package it names, separated by commas, with `and <n> more` counting the other distinct packages; derived targets SHALL NOT count.

The title SHALL name one package for each of the first four important units: first those with a security or end-of-life reason, then the breaking ones, each in order of package name without regard to case. A breaking unit whose targets are all Azure resource types in Bicep, or all declared below a directory whose name starts with a dot, isn't important. Without an important unit, the title SHALL name the first package by name. A unit's package is the Go directive, named `Go`, when it has one, and else its first by name. When the title would be too long, it SHALL name fewer packages and count them with the others.

Names, versions and the title SHALL be bounded and limited to a safe set of characters. The body SHALL be rendered from the record, opening with a "Needs review" heading and each "needs review" reason when any applies: each unit with its reasons, evidence, targets and derived targets, who made the change; the modules added transitively, under "Review: supply chain", one line per unit with the count and the names; the validation; the units left out with their outcomes; and the held escalations.

#### Scenario: The title of a release with one module unit

- **WHEN** the release PR holds only `go-proxy`, which moves Go to 1.27.5 and three Go modules and needs review
- **THEN** it is titled `⬆️ Update Go to 1.27.5 and 3 more`, and its body names the unit `go-proxy`

#### Scenario: The title of a routine release

- **WHEN** the release PR holds one routine unit that moves only `golang.org/x/net` to `v0.64.0`
- **THEN** it is titled `⬆️ Update golang.org/x/net to v0.64.0`

#### Scenario: The title of a batch with major updates

- **WHEN** the release PR holds major updates of `Scalar.AspNetCore` to 3.6.0 and `github.com/stripe/smokescreen` to v1.0.1, a major update of `Microsoft.Network/loadBalancers` in a Bicep file, and routine updates of 5 other packages
- **THEN** it is titled `⬆️ Update github.com/stripe/smokescreen to v1.0.1, Scalar.AspNetCore to 3.6.0 and 6 more`

#### Scenario: A security fix among major updates

- **WHEN** the release PR holds five breaking units, and a unit that moves `golang.org/x/net` to v0.64.0 for an advisory
- **THEN** the title names `golang.org/x/net` first, then the packages of three breaking units

#### Scenario: The body lists what was left out and what is held

- **WHEN** `gomod-minor-patch` was left out because its verification failed, and a unit is held for a host the sandbox refused
- **THEN** the body lists `gomod-minor-patch` as verification failed, and the held unit under supply chain without the refused host, pointing to the run's prepare report

#### Scenario: The body names the validation

- **WHEN** the release PR is opened
- **THEN** its body links the PR inside the fork that ran CI and the release dry run on the fork, names the outputs the dry run built, and gives each unit's local verification
