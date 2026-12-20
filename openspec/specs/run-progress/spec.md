# run-progress Specification

## Purpose
Lets whoever starts a prepare see, while it runs, which step is running and for which unit, and follow the agent's work as it happens, without reading container logs.

## Requirements

### Requirement: Show each step as it starts

A prepare SHALL print one line to standard error as each step starts, with the time, the unit when there is one, and what the step does in the system's own words, such as `lifecycle-go-1.25: agent applying Go 1.25 to 1.27.5`. A followed run SHALL also print each pass, each wait with the stage it waits for, and why it stopped. Standard output SHALL hold only what the run ends with, printed once when it ends: a `<unit>: <outcome>` line per unit of the last pass, then a `status issue: …` line and a `need issues: …` line saying what came of those issues. A run that an error stops SHALL print none of them, only the error, to standard error.

#### Scenario: A unit goes to the agent

- **WHEN** a prepare gives the unit `lifecycle-go-1.25`, which moves Go from 1.25 to 1.27.5, to the agent
- **THEN** a line naming the unit, the agent's role, the move and the agent's log file is printed before the agent starts

#### Scenario: Standard output when the run ends

- **WHEN** a followed prepare of two units ends after its third pass
- **THEN** standard output holds each unit's `<unit>: <outcome>` line once, from the last pass, followed by the `status issue:` and `need issues:` lines, and no progress line

#### Scenario: An error stops the run

- **WHEN** an unexpected error stops a prepare before its record is built
- **THEN** standard output holds no `<unit>: <outcome>` line and no issue line, and standard error says what stopped it

#### Scenario: A followed run waits

- **WHEN** a followed run's pass ends with the fork's CI pending
- **THEN** a line says the run waits for CI, for how long, and which pass comes next

### Requirement: Keep the progress in the run directory

The run SHALL append every progress line also to `progress.log` in its run directory, as it prints it.

#### Scenario: Following a run from another terminal

- **WHEN** someone runs `tail -f` on a running prepare's `progress.log`
- **THEN** they see the same lines as its standard error, as they are printed

### Requirement: Log the agent's work as it happens

Each agent run SHALL write a readable log in the run directory, named after the unit and the agent's role, appended to as the agent works: its text, each tool call with a short form of its input, the start of each tool result with how much was left out, thinking as its length only, its standard error, and its final result. The record SHALL name the log with the agent's step, and count the agent's tool calls by tool name.

#### Scenario: Watching the agent

- **WHEN** someone runs `tail -f` on the log the progress line named for an agent run
- **THEN** they see the agent's turns as readable lines while the agent works, and its result line when it ends

#### Scenario: A long tool result

- **WHEN** a tool result is longer than the log shows of one event
- **THEN** the log shows its start and says how many characters were left out

#### Scenario: A log over its size

- **WHEN** an agent run's log reaches its size limit
- **THEN** the log ends with a line saying it was cut, and the stream is still read to its end for the result and the counts

### Requirement: Keep secrets and control sequences out of progress and logs

Every progress line and agent log line SHALL have the value of every token the run holds replaced by `[redacted]`, and ANSI escapes and control and format characters removed, before it is printed or written.

#### Scenario: The agent prints its token

- **WHEN** the agent echoes the Claude token's value in a tool call
- **THEN** the log line shows `[redacted]` in its place

#### Scenario: A tool result holds a terminal escape

- **WHEN** a tool result holds an ANSI escape sequence that would move the cursor or retitle the terminal, or a bidi control character
- **THEN** the log line holds the text without it

#### Scenario: A dependency name holds a control character

- **WHEN** a target's dependency name holds a control character
- **THEN** the progress line shows the name without it

### Requirement: Never act on what an agent log holds

The system SHALL NOT read an agent log back, and SHALL NOT put its content into the record, the report, a commit, a PR or the status issue. The agent's result SHALL still be read only from the final result event of its stream, when it is the stream's last line, against the same strict schema and session check as before. Besides the result, the run SHALL take from the stream only the count of tool calls per tool name, and no decision SHALL depend on it.

#### Scenario: The agent writes a fake result into its text

- **WHEN** a line in the middle of the agent's stream looks like a successful result event
- **THEN** only the stream's final result event is read as its result

#### Scenario: The stream ends without a result

- **WHEN** the agent's stream holds no final result event
- **THEN** the step's result is an error in the system's own words, as for output that isn't a JSON result before

#### Scenario: A tool name that isn't plainly a name

- **WHEN** the stream holds a tool call whose name has characters outside a tool name's
- **THEN** the call is counted as `other`, and the name is in no record
