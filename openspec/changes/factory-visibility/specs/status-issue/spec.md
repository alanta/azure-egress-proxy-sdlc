## Purpose

Gives the subject's maintainer one place on GitHub, kept up to date by the machine account each run, that says what the factory did and what waits on them.

## ADDED Requirements

### Requirement: Keep one status issue on the subject

At the end of each prepare run whose record is valid, the machine account SHALL update the subject's status issue, or open it when there is none. The status issue is the system's channel for asking the maintainer. The status issue is an issue on the subject opened by the machine account whose body starts with the system's hidden marker; pull requests and issues of other authors SHALL never count, whatever their body.

#### Scenario: The first run

- **WHEN** a prepare run finds no issue by the machine account with the marker, open or closed
- **THEN** it opens one, and the record names it as opened

#### Scenario: A later run

- **WHEN** a prepare run finds the open status issue
- **THEN** it replaces the issue's body with this run's state, and adds a comment only when something new needs the maintainer

#### Scenario: Someone copies the marker

- **WHEN** an issue by another account has a body that starts with the marker
- **THEN** it is not the status issue, and is never edited

### Requirement: Find the status issue without guessing

The run SHALL read every page of the machine account's issues on the subject before deciding. When the issues can't all be read, the run SHALL NOT open or edit an issue, and SHALL record why. When several open issues are status issues, the run SHALL update the most recent and record the others.

#### Scenario: The listing fails part-way

- **WHEN** a page of the machine account's issues can't be read
- **THEN** no issue is opened or edited, and the record says the status issue is unknown, with the reason

#### Scenario: Two open status issues

- **WHEN** two open issues by the machine account start with the marker
- **THEN** the one with the higher number is updated, and the record lists the other

### Requirement: Leave a closed status issue closed

When the most recent status issue is closed, the run SHALL NOT edit it, reopen it or open another, and SHALL record that it is closed. Reopening it SHALL make the next run update it again.

#### Scenario: The maintainer closes it

- **WHEN** the maintainer closes the status issue, and a later run finds it closed
- **THEN** the run leaves it as it is, adds no comment, opens no new one, and the record, the terminal and the report say the status issue is closed and how to resume

#### Scenario: The maintainer reopens it

- **WHEN** the maintainer reopens the status issue
- **THEN** the next run updates it

### Requirement: Show the run's state and what needs the maintainer

The body SHALL show the run's time and scanned commit, what needs the maintainer as the report gives it, what the factory holds, each unit with its targets, outcome, PR and CI state, and the PRs closed this run. When the record has an integration branch, the body SHALL also show the branch, its units, the units held out with their outcome, and the release PR with its CI and dry-run state. It SHALL say that the machine account keeps it, that it is replaced each run, that a comment is added only when something new needs the maintainer, and that closing it stops the updates.

#### Scenario: CI awaits approval

- **WHEN** two of the run's PRs have CI that awaits approval
- **THEN** "what needs you" in the issue names both PRs, linked, and says to approve their runs

#### Scenario: A failed PR whose repair is used up

- **WHEN** a unit's CI failed after its one repair
- **THEN** the issue shows its PR under what the factory holds, not under what needs the maintainer

#### Scenario: A release PR

- **WHEN** the record has an integration branch whose release PR's CI and dry run passed
- **THEN** the issue shows the branch, the units in it and held out, and "what needs you" names the release PR to merge

### Requirement: Comment only when something new needs the maintainer

When the run updates an open status issue and what needs the maintainer holds an item, keyed by its kind and its PR or unit, that the newest earlier record of the subject that updated or opened the issue didn't list, the run SHALL add one comment listing the new items in the body's fixed text. When no earlier record lists them, every item SHALL count as new. A run that opens the issue, finds no new item, or leaves the issue closed SHALL add no comment. The record SHALL hold this run's item keys and whether it commented.

#### Scenario: A new item

- **WHEN** the previous run listed one PR to merge, and this run lists it and a PR whose CI awaits approval
- **THEN** the run adds one comment naming the PR whose CI awaits approval

#### Scenario: Nothing new

- **WHEN** this run lists the same items as the previous run
- **THEN** the run edits the body and adds no comment

### Requirement: Render only enumerated, sanitised fields

The body and every comment SHALL be built only from enumerated fields of the prepare record: unit names, breaking marks, targets, outcomes, PR links, CI states and whether CI awaits approval, the review mark, the repair state, the kinds of what needs the maintainer and what the factory holds, and the integration branch's name, units and release PR state, with fixed text for each value. They SHALL NOT hold a free-text detail, a reason, a decision's text, an agent's text, refused hosts (only their count), costs or amounts, session ids, file paths, timings or anything from the scan record beyond the scanned commit. Every name, version and branch name SHALL go through the same sanitising as a PR body, so the body mentions no one and references no issue.

#### Scenario: A dependency name with an @

- **WHEN** a target's dependency is `@azure/identity`
- **THEN** the body shows it without mentioning anyone

#### Scenario: The agent was refused hosts

- **WHEN** the proxy refused the agent two hosts
- **THEN** the body says two hosts were refused and the local report names them, without naming either

#### Scenario: A unit stopped with a detail

- **WHEN** a unit's record entry has a stopped detail
- **THEN** the body shows the unit's outcome in fixed text, without the detail

### Requirement: Keep the body within GitHub's limit

The body SHALL stay under GitHub's limit for an issue body. When it would not, the units' rows SHALL be cut, and the body SHALL say how many were left out and that the local report has them all; "what needs you" SHALL be kept whole before anything else is cut.

#### Scenario: Many units

- **WHEN** a run has more units than fit in the body
- **THEN** "what needs you" is whole, the unit table is cut, and the body says how many were left out

### Requirement: Record the status issue's result

The prepare record SHALL say what the run did with the status issue: opened, updated, unchanged, left closed, skipped, not done (and why), or failed (with the error, tokens redacted), and whether it commented. A failure SHALL NOT change any unit's outcome or the run's exit code. The run SHALL skip the status issue when told to, and record that.

#### Scenario: GitHub refuses the edit

- **WHEN** GitHub refuses to edit the status issue
- **THEN** the record says the status issue failed, with GitHub's answer, every unit keeps its outcome, and the run's exit code is unchanged

#### Scenario: The run is told to skip it

- **WHEN** a prepare runs with `--no-status-issue`
- **THEN** no issue is read or written, and the record says it was skipped
