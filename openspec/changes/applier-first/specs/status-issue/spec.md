# Spec Delta

## ADDED Requirements

### Requirement: Tell the maintainer about a stuck unit

A unit that was left out by a failure, and whose marker, found or pushed this run, stops later runs from trying it again, SHALL be a need that blocks, in the category stuck, identified by the unit's name and its targets. A held unit SHALL NOT be one: its escalation is its need. The need SHALL be worked out from the record's outcome and marker alone. It isn't an escalation, and it holds nothing.

#### Scenario: An attempt fails

- **WHEN** the agent's attempt at `nuget-root` fails, and the run pushes its marker
- **THEN** one issue is opened on the fork that mentions the maintainer and names `nuget-root` as stuck, and "needs the maintainer" lists it with a link

#### Scenario: Later runs find the marker

- **WHEN** the next runs record `nuget-root` as already attempted, and its issue is open
- **THEN** no issue is opened or edited

#### Scenario: The unit joins

- **WHEN** the marker is gone, and `nuget-root` joins the integration
- **THEN** the factory closes the issue

#### Scenario: A failure that isn't remembered

- **WHEN** a stuck unit's issue is open, `main` moves, and the unit's next attempt with the same targets is deferred or fails without a marker
- **THEN** the issue is left open

#### Scenario: New targets fail too

- **WHEN** the maintainer closed a stuck unit's issue, and the unit later fails with other targets and gets a marker
- **THEN** a new issue is opened

#### Scenario: The marker couldn't be pushed

- **WHEN** a unit fails, and its marker isn't pushed because the fork's guard isn't met
- **THEN** the unit isn't stuck, since the next run tries it again

## MODIFIED Requirements

### Requirement: Show the last run, the release PR and what needs the maintainer

The body SHALL show the run's time and scanned commit, the release PR's state (opened, updated, kept or none, with what the integration waits for when there is none), what needs the maintainer, which is the record's escalations, the release PR's CI awaiting approval and each stuck unit, by category and what they concern, each linked to its issue on the fork when there is one, and each unit with its outcome. It SHALL say that the machine account keeps it, that its body is replaced each run, and that closing it stops the updates.

#### Scenario: A release PR is open

- **WHEN** the run kept the release PR #154
- **THEN** the body links #154 and says it is open

#### Scenario: The integration waits for the dry run

- **WHEN** the run has no release PR and the release dry run is pending
- **THEN** the body says there is no release PR yet and that the integration waits for the release dry run

#### Scenario: The fork's guard isn't met

- **WHEN** the record has a permissions escalation for a guard setting
- **THEN** "needs the maintainer" names the permissions category and the setting

### Requirement: Tell the maintainer about each new blocking need with an issue on the fork

For each need of the run that blocks until the maintainer acts, a unit held for supply chain or spending (a spending need comes once spending escalations are raised; no run raises one yet), a guard setting that stops every push, the release PR's CI awaiting approval, or a stuck unit, the machine account SHALL keep one issue on its fork that mentions the maintainer, identified by a hidden marker with a stable key built from the need's category and what it concerns. It SHALL open one when no issue with that key exists, or when the last one with that key was closed by the machine account. It SHALL NOT open, reopen or edit one while an issue with that key is open, or after the maintainer closed the issue with that key. It SHALL close its own open need issue whose need is gone or doesn't block, and SHALL leave it open when this run couldn't establish its need: one of a unit that is deferred or whose verification or proxy refusals are unknown, one of a stuck unit that failed this run without a marker or was left alone for a closed PR whose closer or targets couldn't be read, or one of approval when the release PR's CI wasn't read. Unknown is not gone. A review escalation SHALL get no need issue: the release PR and the status issue list it. The title and body SHALL be built only from enumerated fields with fixed text, names sanitised as for a PR body, and the maintainer's mention SHALL be a fixed string from the system's configuration; no free text of the record and no upstream text SHALL reach them. The status issue SHALL link each need's issue. When the fork's issues can't all be read, the run SHALL open and close none, and SHALL record why. The fork guard SHALL accept issues enabled on the fork and SHALL still refuse every setting it refused before.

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
