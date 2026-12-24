# Spec Delta

## MODIFIED Requirements

### Requirement: Tell the maintainer about each new blocking need with an issue on the fork

For each need of the run that blocks until the maintainer acts, a unit held for supply chain or spending (a spending need comes once spending escalations are raised; no run raises one yet), a guard setting that stops every push, the release PR's CI awaiting approval, or a stuck unit, the machine account SHALL keep one issue on its fork that mentions the maintainer, identified by a hidden marker with a stable key built from the need's category and what it concerns. It SHALL open one when no issue with that key exists, or when the last one with that key was closed by the machine account. It SHALL NOT open, reopen or edit one while an issue with that key is open, or after the maintainer closed the issue with that key. It SHALL close its own open need issue whose need is gone or doesn't block, and SHALL leave it open when this run couldn't establish its need: one of a unit that is deferred or whose verification or proxy refusals are unknown, one of a stuck unit that failed this run without a marker or was left alone for a closed PR whose closer or targets couldn't be read, or one of approval when the release PR's CI wasn't read. Unknown is not gone. A review escalation SHALL get no need issue: the release PR and the status issue list it. The title and body SHALL be built only from fixed text and these values of the run's records, sanitised as for a PR body: the names of units, packages and guard settings, versions, advisory ids, PR and issue numbers, and the run's address. The maintainer's mention SHALL be a fixed string from the system's configuration; no other text from the record, the agent, a tool or upstream SHALL reach them. The status issue SHALL link each need's issue. When the fork's issues can't all be read, the run SHALL open and close none, and SHALL record why. The fork guard SHALL accept issues enabled on the fork and SHALL still refuse every setting it refused before.

#### Scenario: A new escalation

- **WHEN** a run raises a permissions escalation for a guard setting that no earlier run raised
- **THEN** one issue is opened on the fork that mentions the maintainer and names the category and the setting, and the status issue links it

#### Scenario: A review escalation

- **WHEN** a run raises a review escalation for an integrated unit
- **THEN** no need issue is opened for it, the status issue lists it, and an open need issue an earlier run opened for it is closed

#### Scenario: The same need in the next run

- **WHEN** the next run raises the same escalation while its issue is open
- **THEN** nothing is written to that issue, and no other is opened

#### Scenario: The need is gone

- **WHEN** a run no longer raises the escalation of an open need issue
- **THEN** the factory closes that issue

#### Scenario: The need is unknown

- **WHEN** an open need issue concerns a unit held for supply chain, and this run defers that unit, so it doesn't raise the escalation
- **THEN** the issue is left open, and nothing is written to it

#### Scenario: The maintainer closed it

- **WHEN** the maintainer closed a need issue, and a later run raises the same need
- **THEN** no issue is opened or reopened, and the status issue still lists the need

#### Scenario: A unit name in the title

- **WHEN** a held unit's name holds `@someone`
- **THEN** the title and body mention no one but the configured maintainer

#### Scenario: Issues are off on the fork

- **WHEN** the fork's issues can't be listed
- **THEN** no need issue is opened or closed, and the record says the needs weren't done, with the reason

## ADDED Requirements

### Requirement: Say what is at stake, why, and what the maintainer can do

A need issue SHALL say what is at stake, why it happened and what the maintainer can do about it, in words that need no knowledge of the system's internals. Its title SHALL say what is at stake. Each action SHALL link the place where it is done, and SHALL be one that works in the system as it is. The body SHALL say what closing the issue does for its category.

#### Scenario: A stuck unit with security fixes

- **WHEN** an issue is opened for `nuget-root`, stuck with fixes for five advisories
- **THEN** its title says that 5 security fixes for the subject are stuck, and its body offers to make the update by hand, to delete the unit's branch through a link so that the next run tries again, and to leave it by closing the issue

#### Scenario: A refused host

- **WHEN** an issue is opened for a unit held because the sandbox's proxy refused a host
- **THEN** it links the allowlist and the unit's branch, and says that the unit stays held after the host is allowed until that branch is deleted or `main` has a new commit

#### Scenario: A guard setting

- **WHEN** an issue is opened for the guard setting `SHA pinning`
- **THEN** it says that no update is delivered, what the setting must be, where it is set and with which account, and that no new issue is opened for this setting once the maintainer closes this one

#### Scenario: CI awaiting approval

- **WHEN** an issue is opened for release PR #158, whose CI awaits approval
- **THEN** it links the PR and its changed files, and says how to approve the CI

#### Scenario: Spending

- **WHEN** an issue is opened for a unit held for spending
- **THEN** it says that the next run tries again by itself, and links where the limit is set

### Requirement: Show an update's versions and advisories in a bounded table

A need issue about a selected unit SHALL list the unit's packages with the version on the scanned commit, the version to go to and the advisories the update fixes, each linked. A package with the same versions in several files SHALL be listed once. The table SHALL be bounded in rows, in advisories per row and in the length of a value, packages with advisories first, and SHALL say how many it leaves out. A version the scan doesn't know SHALL be shown as unknown.

#### Scenario: Two files with the same package

- **WHEN** a unit updates one package from 10.0.2 to 10.0.16 in two lock files, for one advisory
- **THEN** the table has one row for it, and the title counts one security fix

#### Scenario: A large unit

- **WHEN** a unit has more packages than the table may hold
- **THEN** the packages with advisories come first, the table says how many are left out, the title counts every advisory, and the actions below the table are whole

#### Scenario: No advisories

- **WHEN** a stuck unit was selected for the routine batch only
- **THEN** the title says that an update is stuck, without naming security fixes, and the table has no advisories

#### Scenario: A hostile value

- **WHEN** a package name, version or advisory id holds a mention, an issue reference, a link or a table delimiter
- **THEN** the issue shows it as plain text, and mentions no one but the configured maintainer

### Requirement: Give the reason from a fixed list, and say when it isn't known

A need issue SHALL give its reason in fixed text, chosen by enumerated values of the run's records. When a pass of this run made the attempt, a later pass of the same run SHALL still give that attempt's reason. When an earlier run made it, the issue SHALL give only the outcome its marker remembers, and SHALL say that the details and the run aren't known.

#### Scenario: The agent changed nothing

- **WHEN** this run's agent changed nothing for `nuget-root`, and its marker was pushed
- **THEN** the issue says that the agent changed nothing

#### Scenario: A followed run

- **WHEN** the first pass of a followed run fails `nuget-root` and pushes its marker, and the last pass finds that marker
- **THEN** the issue gives the first pass's reason and links the run

#### Scenario: An earlier run's failure

- **WHEN** an issue is opened by a run that only found the marker of an earlier run
- **THEN** it says what the marker remembers, says that the details and the run aren't known, and links the branch whose latest commit has the attempt's date, without presenting this run as the one that tried

#### Scenario: A refused host

- **WHEN** a unit is held for a host the proxy refused
- **THEN** the issue doesn't show the host, and says where the run's report names it, or that the host isn't known when an earlier run held the unit

### Requirement: Link the run only when there is one

A need issue that refers to this run's report SHALL link the run on GitHub Actions, and SHALL say that its files come once the run has ended and are deleted after a while. When the run wasn't made on GitHub Actions, or its address isn't a valid one, the issue SHALL say that there is no page to link to.

#### Scenario: A run on GitHub Actions

- **WHEN** a run on GitHub Actions opens an issue for a failure of its own
- **THEN** the issue links that run

#### Scenario: A run on a laptop

- **WHEN** a run outside GitHub Actions opens an issue for a failure of its own
- **THEN** the issue says that the run has no page to link to, and that its report is on the machine it ran on
