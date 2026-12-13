## Purpose

Shows the history of prepare runs on the maintainer's machine, so that how the factory does over time can be judged from its records, without publishing anything.

## ADDED Requirements

### Requirement: Build a static dashboard from the local runs

`sdlc dashboard` SHALL read every prepare record under the runs directory and write one HTML file, by default `dashboard.html` in that directory. The file SHALL load nothing from the network and run no script. It SHALL be built from the records alone: it SHALL NOT call GitHub or any other service.

#### Scenario: Building it

- **WHEN** `sdlc dashboard` runs on a runs directory holding prepare records of two subjects
- **THEN** it writes `dashboard.html` with a section per subject, and prints its path

#### Scenario: Opening it offline

- **WHEN** the file is opened in a browser without a network connection
- **THEN** it shows everything, and requests nothing

### Requirement: Show outcomes, cost, repairs, CI and PRs over time

For each subject, the dashboard SHALL show per run: the count of units per outcome, the agent's cost, the repairs made and how they ended, and the CI states read. It SHALL show the PRs: open as of the latest run, closed by the system, closed by the maintainer, and those no longer seen. It SHALL list the runs, newest first, each linked to its report.

#### Scenario: Agent cost per run

- **WHEN** a run's record holds two agent steps of this run, at $0.80 and $1.20
- **THEN** the dashboard shows $2.00 for that run

#### Scenario: A repair that turned CI green

- **WHEN** a run repaired a unit, and a later run read that unit's CI as passed
- **THEN** the dashboard counts the repair as followed by green CI

#### Scenario: A PR that is no longer seen

- **WHEN** a PR appears in an earlier run's record and not in the latest one's, nor among its closed PRs
- **THEN** the dashboard lists it as no longer seen, merged or closed outside the run, never as merged

### Requirement: Report what it can't read as unknown

A record that can't be read, fails its schema or is of an unknown schema version SHALL be listed as unreadable, by path, and left out of the figures. An agent step without a cost SHALL be counted as a step of unknown cost, never as free; a CI state that is pending or unknown SHALL be shown as such, never as passed or failed.

#### Scenario: An invalid record

- **WHEN** a run directory holds `prepare.invalid.json` and no `prepare.json`
- **THEN** the dashboard lists that run as invalid, and its figures leave it out

#### Scenario: An agent step that errored

- **WHEN** an agent step's result is an error, without a cost
- **THEN** the run's cost says one step's cost is unknown

### Requirement: Render record content as text

Every value the dashboard shows from a record SHALL be escaped as HTML text, so that nothing from a record becomes markup, a link or a script. Links SHALL be made only to the subject's PRs, from their numbers, and to local reports.

#### Scenario: A unit name with markup

- **WHEN** a record holds a unit name with `<script>` in it
- **THEN** the dashboard shows it as text
