# Spec Delta

## MODIFIED Requirements

### Requirement: Keep secrets and control sequences out of progress and logs

Every progress line and agent log line SHALL have the value of every token the run holds, and of every sandbox's key, replaced by `[redacted]`, and ANSI escapes and control and format characters removed, before it is printed or written.

#### Scenario: The agent prints its token

- **WHEN** the agent echoes its sandbox's key in a tool call
- **THEN** the log line shows `[redacted]` in its place

#### Scenario: A tool result holds a terminal escape

- **WHEN** a tool result holds an ANSI escape sequence that would move the cursor or retitle the terminal, or a bidi control character
- **THEN** the log line holds the text without it

#### Scenario: A dependency name holds a control character

- **WHEN** a target's dependency name holds a control character
- **THEN** the progress line shows the name without it
