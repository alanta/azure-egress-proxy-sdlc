# Spec Delta

## MODIFIED Requirements

### Requirement: Show the last run, the release PR and what needs the maintainer

The body SHALL show the run's time and scanned commit, the release PR's state (opened, updated, kept or none, with what the integration waits for when there is none), what needs the maintainer, which is the record's escalations, the release PR's CI awaiting approval, each stuck unit and the updates that wait for the agent's budget, by category and what they concern, each linked to its issue on the fork when there is one, and each unit with its outcome. The review escalations SHALL be one line together, which says how many updates there are to review and links the release PR when that holds this run's integration; otherwise it SHALL say that no release PR holds them yet. That line SHALL come after the other needs. It SHALL say that the machine account keeps it, that its body is replaced each run, and that closing it stops the updates.

#### Scenario: A release PR is open

- **WHEN** the run kept the release PR #154
- **THEN** the body links #154 and says it is open

#### Scenario: The integration waits for the dry run

- **WHEN** the run has no release PR and the release dry run is pending
- **THEN** the body says there is no release PR yet and that the integration waits for the release dry run

#### Scenario: The fork's guard isn't met

- **WHEN** the record has a permissions escalation for a guard setting
- **THEN** "needs the maintainer" names the permissions category and the setting

#### Scenario: Updates wait for the agent's budget

- **WHEN** `go-proxy` and `nuget-root` wait for the agent's budget
- **THEN** "needs the maintainer" has one line that names both, linked to their one issue, without an amount

#### Scenario: Updates to review on the release PR

- **WHEN** 16 units need review and the run opened the release PR #165 with them
- **THEN** "needs the maintainer" has one line for them, which says 16 and links #165

#### Scenario: Updates to review without a release PR that holds them

- **WHEN** 2 units need review, and the open release PR was kept with an older integration
- **THEN** "needs the maintainer" has one line that says 2, doesn't link that PR, and says that no release PR holds them yet

### Requirement: Tell the maintainer about each new blocking need with an issue on the fork

For each need of the run that holds up updates, a unit held for supply chain, a guard setting that stops every push, the release PR's CI awaiting approval, a stuck unit, or the updates that wait for the agent's budget, the machine account SHALL keep one issue on its fork that mentions the maintainer, identified by a hidden marker with a stable key built from the need's category and what it concerns. It SHALL open one when no issue with that key exists, or when the last one with that key was closed by the machine account. It SHALL NOT open, reopen or edit one while an issue with that key is open, or after the maintainer closed the issue with that key. It SHALL close its own open need issue whose need is gone or doesn't block, and SHALL leave it open when this run couldn't establish its need: one of a unit that is deferred or whose verification or proxy refusals are unknown, one of a stuck unit that failed this run without a marker or was left alone for a closed PR whose closer or targets couldn't be read, one of approval when the release PR's CI wasn't read, or one of updates waiting for the agent's budget when no work waits for it, but a unit was left out without a result (deferred, with its verification or proxy refusals unknown, or left alone for a closed PR whose closer or targets couldn't be read), or the integration's repair is deferred for another reason, or the run couldn't establish whether the integration needs a repair: its CI is neither passed nor failed, or it failed on a check a repair may fix, yet no repair was recorded and whether a search is under way isn't known. Unknown is not gone. A review escalation SHALL get no need issue: the release PR lists it and the status issue counts it. The title and body SHALL be built only from fixed text and these values of the run's records, sanitised as for a PR body: the names of units, packages and guard settings, versions, advisory ids, PR and issue numbers, what the run's agent spent and may spend, and the run's address. The maintainer's mention SHALL be a fixed string from the system's configuration; no other text from the record, the agent, a tool or upstream SHALL reach them. The status issue SHALL link each need's issue. When the fork's issues can't all be read, the run SHALL open and close none, and SHALL record why. The fork guard SHALL accept issues enabled on the fork and SHALL still refuse every setting it refused before.

#### Scenario: A new escalation

- **WHEN** a run raises a permissions escalation for a guard setting that no earlier run raised
- **THEN** one issue is opened on the fork that mentions the maintainer and names the category and the setting, and the status issue links it

#### Scenario: A review escalation

- **WHEN** a run raises a review escalation for an integrated unit
- **THEN** no need issue is opened for it, the status issue counts it, and an open need issue an earlier run opened for it is closed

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
