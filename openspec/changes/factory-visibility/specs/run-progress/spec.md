## Purpose

Lets whoever starts a run see, while it runs, which step is running and what it is for, and follow the agent's work as it happens, without reading container logs.

## ADDED Requirements

### Requirement: Show each step as it starts

A scan and a prepare SHALL print one line to standard error when each step starts, with the time, the unit when there is one, and what the step does in the system's own words, such as `lifecycle-go-1.25: agent applying Go 1.25 to 1.27.5`. Standard output SHALL keep only the lines it has today.

#### Scenario: A unit goes to the agent

- **WHEN** a prepare gives the unit `lifecycle-go-1.25`, which moves Go from 1.25 to 1.27.5, to the agent
- **THEN** a line naming the unit, the agent's role and the move is printed before the agent starts, and a line with the unit's outcome when it is done

#### Scenario: A routine unit

- **WHEN** a prepare applies, checks and delivers a routine unit
- **THEN** a line is printed as each of those steps starts, and as its PR's CI is read

### Requirement: Keep the progress in the run directory

The run SHALL write every progress line also to `progress.log` in its run directory. Lines printed before the run directory exists SHALL be written to it once it does.

#### Scenario: Following a run from another terminal

- **WHEN** someone runs `tail -f` on a running prepare's `progress.log`
- **THEN** they see the same lines as its terminal, as they are printed

### Requirement: Log the agent's work as it happens

Each agent run SHALL write, in the run directory, files of its own named after the unit and the agent's role, appended to as the agent works: the stream as it came, one event per line, and a readable log of its text, each tool call with a short form of its input, a short form of each tool result, its standard error, and its final result. The terminal SHALL name the readable log when the agent starts, and the record SHALL name both files with the agent's step.

#### Scenario: Watching the agent

- **WHEN** someone runs `tail -f` on the log file the terminal named for an agent run
- **THEN** they see the agent's turns as readable lines while the agent works, and its result line when it ends

#### Scenario: A long tool result

- **WHEN** a tool result is longer than the readable log shows of one event
- **THEN** the readable log shows its start and says how much was left out, and the raw stream holds it whole

### Requirement: Keep secrets and control sequences out of logs

Every progress line, agent log line and raw stream line SHALL have the value of every token the run holds replaced by `[redacted]` before it is printed or written. Every progress line and readable log line SHALL also have ANSI escapes and control and format characters removed. Each file SHALL stop growing at a set size, and say that it was cut, and the record SHALL say so.

#### Scenario: The agent prints its token

- **WHEN** the agent echoes the Claude token's value in a tool call
- **THEN** the log line shows `[redacted]` in its place

#### Scenario: The agent prints a terminal escape

- **WHEN** a tool result holds an ANSI escape sequence that would move the cursor or retitle the terminal
- **THEN** the log line holds the text without it, so `tail -f` shows it as plain text

### Requirement: Never act on what a log holds

The system SHALL NOT read the agent's files back, and SHALL NOT put their content into the record, the report, a commit, a PR or the status issue. The agent's result SHALL still be read only from its final result event, against the same strict schema as before. Besides the result, the run SHALL take from the stream only a count of tool calls per tool name, and no decision SHALL depend on it.

#### Scenario: The agent writes a fake result into its text

- **WHEN** the agent's text holds a line that looks like a successful result
- **THEN** only the final result event of its stream is read as its result

#### Scenario: A tool name that isn't plainly a name

- **WHEN** the stream holds a tool call whose name has characters outside a tool name's
- **THEN** the call is counted as `other`, and the name is in no record

#### Scenario: The stream ends without a result

- **WHEN** the agent's stream holds no final result event
- **THEN** the step's result is an error in the system's own words, as for output that isn't a JSON result today
