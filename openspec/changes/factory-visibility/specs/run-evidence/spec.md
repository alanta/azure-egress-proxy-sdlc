## Purpose

Keeps enough of every prepare run, on the maintainer's machine, to diagnose a failure after the fact without running again, and to compare runs to find what to improve.

## ADDED Requirements

### Requirement: Time every step

The prepare record SHALL hold when the run started and ended, and for each step that the progress reporter announced, its unit when there is one, its step id, when it started and how many seconds it took. A step SHALL end when the next step of the same unit, or of the run, starts, or when its unit ends.

#### Scenario: A unit applied by the agent

- **WHEN** a unit is applied by the agent, checked, pushed and its CI read
- **THEN** the record holds a timing for each of those steps of the unit, in order, whose seconds add up to the unit's time

### Requirement: Keep what the agent was given and did

For each agent run, the run directory SHALL keep its raw stream, its readable log, the prompt it was given and the proxy's log for it, with every token the run holds redacted and each file capped in size. The record SHALL name each file relative to the run directory, say whether it was cut, and hold the count of the agent's tool calls per tool, when the agent started and how long it ran.

#### Scenario: Finding out why the agent never built

- **WHEN** an agent run ended without running a build command
- **THEN** the record's tool call counts show it, and the kept stream and log show every command it ran

#### Scenario: A file path in the record

- **WHEN** the record names an agent run's files
- **THEN** each path is relative to the run directory, and none is absolute or holds `..`

### Requirement: Keep command output and CI logs as excerpts

When the applier or the lock refresh runs a command and the step fails, or the check then fails, the run SHALL keep the command's output as an excerpt. When a repair reads failed checks' output, the run SHALL keep exactly what the agent was given as an excerpt. Every excerpt SHALL have tokens redacted and control and format characters removed, SHALL keep the end of the output when it is longer than its cap and say how much was left out, and SHALL be named by the step in the record.

#### Scenario: An applier command fails

- **WHEN** the applier's command exits with an error
- **THEN** the run directory holds its output as an excerpt, and the unit's apply step names it

#### Scenario: A repair reads a long CI log

- **WHEN** a repair reads failed checks' output longer than the excerpt's cap
- **THEN** the excerpt holds its end and says how much was left out

### Requirement: Trace each decision in one place

The prepare record SHALL hold an ordered list of the decisions taken about each unit and about the run: the scan's selection reasons and what it didn't prepare, then each decision of the prepare, each with its stage, a short decision id and one line saying why in the system's own words, tokens redacted. The report SHALL show each unit's decisions in order.

#### Scenario: A deferred unit

- **WHEN** a breaking unit is deferred because the run's agent limit was reached
- **THEN** the trace holds its selection reasons and a decision that it was deferred for the agent limit, and the report shows both under the unit

#### Scenario: A copy-back refusal

- **WHEN** the copy-back refuses a unit for a file over its size limit
- **THEN** the trace holds a decision with the refusal's id and the file named when its name is plainly a path

### Requirement: Record the machine account's PRs each run

Each prepare run SHALL record every PR on the subject whose head is on the machine account's fork, read with the scan's read-only token, every page: its number, head branch, base, state (open, closed or merged), whether it is a draft, and when it was opened, closed and merged. When a page can't be read, the record SHALL say the PRs' state is unknown, with the reason, and SHALL NOT hold a partial list.

#### Scenario: A merged PR

- **WHEN** the maintainer merged one of the machine account's PRs since the last run
- **THEN** the record lists it as merged, with when it was opened and merged

#### Scenario: The listing fails part-way

- **WHEN** the second page of PRs can't be read
- **THEN** the record says the PRs' state is unknown, with the reason, and lists none

### Requirement: Record denied access

Each GitHub or git call the run makes that is answered as unauthorised or forbidden SHALL be recorded with what it was for and its status, whatever else the step records.

#### Scenario: A push refused for permission

- **WHEN** a push to the fork is refused with 403
- **THEN** the record lists a denied push, and the unit's outcome is delivery failed as before

### Requirement: Keep the evidence local

Every file a run keeps for evidence SHALL stay in its run directory. None of it SHALL be put into a commit, a PR, the status issue or anything the system publishes, and the system SHALL NOT read it back to take a decision.

#### Scenario: A PR body after an agent run

- **WHEN** a unit applied by the agent is delivered
- **THEN** its PR body holds nothing from the agent's stream, log, prompt or excerpts
