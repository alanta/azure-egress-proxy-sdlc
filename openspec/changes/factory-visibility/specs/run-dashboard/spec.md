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

For each subject, the dashboard SHALL show per run: the count of units per outcome, the agent's cost against the run's spend cap and the units it deferred, the repairs made and how they ended, the CI states read, and the items that needed the maintainer per category. It SHALL show the PRs from the latest record that holds their states: open, merged and closed, merges over time and time to merge, the release PR included. It SHALL list the runs, newest first, each linked to its report.

#### Scenario: Agent cost per run

- **WHEN** a run's record holds two agent steps of this run, at $0.80 and $1.20
- **THEN** the dashboard shows $2.00 for that run

#### Scenario: A repair that turned CI green

- **WHEN** a run repaired a unit, and a later run read that unit's CI as passed
- **THEN** the dashboard counts the repair as followed by green CI

#### Scenario: Time to merge

- **WHEN** the latest record lists a PR opened on 1 December and merged on 4 December
- **THEN** the dashboard counts it as merged, after three days

#### Scenario: A PR no longer seen in older records

- **WHEN** no record holds the PRs' states, and a PR appears in an earlier run's record and not in the latest one's, nor among its closed PRs
- **THEN** the dashboard lists it as no longer seen, merged or closed outside the run, never as merged

### Requirement: Point at improvement areas

For each subject, the dashboard SHALL show, over all its runs: the share of finished repairs followed by green CI; the agent's spend summed and per unit by the unit's outcome; the most common reasons units stopped, counted by decision id, by check failure kind and by failed CI check name; the median and longest time per step; and how often the agent called each tool, per role, with the count of agent runs that ran no command.

#### Scenario: Spend on units that didn't ship

- **WHEN** two runs spent $6 of agent cost on units whose CI failed after their repair, and $2 on units whose CI passed
- **THEN** the dashboard shows $6 against the failed outcome and $2 against the passed one

#### Scenario: A common refusal

- **WHEN** three units over two runs were stopped by the copy-back for a file over its size limit
- **THEN** the dashboard lists that refusal's id with a count of three

#### Scenario: Records without timings

- **WHEN** some records are of a version without timings
- **THEN** their steps are left out of the times, and the dashboard says how many runs have no timings

### Requirement: Report what it can't read as unknown

A record that can't be read, fails its schema or is of an unknown schema version SHALL be listed as unreadable, by path, and left out of the figures. An agent step without a cost SHALL be counted as a step of unknown cost, never as free; a CI state that is pending, not started or unknown SHALL be shown as such, never as passed or failed; a field a record's version doesn't have SHALL be shown as not recorded, never as zero.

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
