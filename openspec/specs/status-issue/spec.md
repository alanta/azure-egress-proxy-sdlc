# status-issue Specification

## Purpose
Gives the subject's maintainer one place on GitHub, kept current by the machine account each run, that says what the factory last did, where the release PR stands, and what needs them, and a notification for each new need that blocks until they act.

## Requirements

### Requirement: Keep one status issue on the subject

At the end of each prepare whose record is valid, the machine account SHALL replace the body of the subject's status issue when it differs from this run's, or open the issue when there is none. A followed run SHALL do so once, after its last pass. The status issue is an issue on the subject opened by the machine account whose body starts with the system's hidden marker; pull requests and issues of other authors SHALL never count, whatever their body. When several status issues exist, the one with the highest number SHALL decide, and the others SHALL be left as they are.

#### Scenario: The first run

- **WHEN** a prepare finds no issue by the machine account with the marker, open or closed
- **THEN** it opens one, and the record says it opened it

#### Scenario: A later run

- **WHEN** a prepare finds the open status issue, and this run's body differs from its body
- **THEN** it replaces the body, and the record says it updated it

#### Scenario: Someone copies the marker

- **WHEN** an issue by another account has a body that starts with the marker
- **THEN** it is not the status issue, and is never edited

### Requirement: Find the status issue without guessing

The run SHALL read every page of the machine account's issues on the subject before deciding. When they can't all be read, the run SHALL NOT open or edit an issue, and SHALL record why.

#### Scenario: The listing fails part-way

- **WHEN** a page of the machine account's issues can't be read
- **THEN** no issue is opened or edited, and the record says the status issue wasn't done, with the reason

### Requirement: Leave a closed status issue closed

When the status issue with the highest number is closed, the run SHALL NOT edit it, reopen it or open another, and SHALL record that it is closed. Reopening it SHALL make the next run update it again.

#### Scenario: The maintainer closes it

- **WHEN** the maintainer closes the status issue, and a later run finds it closed
- **THEN** the run leaves it as it is and opens no new one, and the record and the terminal say it is closed and that reopening it resumes the updates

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

### Requirement: Render only enumerated, sanitised fields

The body SHALL be built only from enumerated fields of the prepare record: the time, the scanned commit, unit names and outcomes, the release PR's action and number, the integration's stage states, and the escalations' categories and what they concern, with fixed text for each value. It SHALL NOT hold a free-text detail, reason, evidence or error, an agent's text, hosts, costs, session ids, file paths, or anything from the scan record beyond the scanned commit. Every name SHALL go through the same sanitising as a PR body, so the body mentions no one and references no issue. The body SHALL stay under GitHub's limit for an issue body: when it would not, the unit rows SHALL be cut and the body SHALL say how many were left out, and "needs the maintainer" SHALL be kept whole.

#### Scenario: A unit name with a mention

- **WHEN** a unit's name holds `@azure` and `#12`
- **THEN** the body shows the name without mentioning anyone or referencing an issue

#### Scenario: A unit stopped with a detail

- **WHEN** a unit's record entry has a stopped detail
- **THEN** the body shows the unit's outcome in fixed text, without the detail

#### Scenario: Many units

- **WHEN** a run has more units than fit in the body
- **THEN** "needs the maintainer" is whole, the unit rows are cut, and the body says how many were left out

### Requirement: Record the status issue's result

The prepare record SHALL say what the run did with the status issue: opened, updated, unchanged, left closed, skipped, not done (and why), or failed (with the error, tokens redacted), with the issue's number when there is one. A failure SHALL NOT change any unit's outcome or the run's exit code. A record that fails its schema SHALL write no issue. With `--no-status-issue`, the run SHALL read and write no issue, status or need, and SHALL record that it skipped them.

#### Scenario: GitHub refuses the edit

- **WHEN** GitHub refuses to edit the status issue
- **THEN** the record says the status issue failed, with GitHub's answer redacted, every unit keeps its outcome, and the run's exit code is unchanged

#### Scenario: An invalid record

- **WHEN** the prepare record fails its schema
- **THEN** no issue is read or written

#### Scenario: Told to skip

- **WHEN** a prepare runs with `--no-status-issue`
- **THEN** no issue is read or written, and the record says the issues were skipped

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
