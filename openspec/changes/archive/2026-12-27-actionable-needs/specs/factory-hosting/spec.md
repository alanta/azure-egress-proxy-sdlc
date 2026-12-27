# Spec Delta

## MODIFIED Requirements

### Requirement: Publish nothing that holds a token's value

Before the upload and before anything is shown on the run's page, every file under `runs/` SHALL be searched for the value of each of the three tokens. When any file holds one, nothing SHALL be uploaded or shown on the page, and the run SHALL fail naming the files and which token's variable each holds, never the value. A token that isn't set SHALL be reported as not searched for, not as absent.

#### Scenario: An agent log holds the Claude token

- **WHEN** a file under `runs/` holds the Claude token's value
- **THEN** no artifact is uploaded, the run's page shows no report or log, and the run fails with that file's path and `SDLC_CLAUDE_TOKEN`

#### Scenario: A clean run directory

- **WHEN** no file under `runs/` holds any token's value
- **THEN** the run directory is uploaded, and the run's page shows its reports and logs

#### Scenario: A token that wasn't set

- **WHEN** the scan token isn't set in the search's environment
- **THEN** the search says `SDLC_GITHUB_TOKEN` wasn't searched for, and fails

## ADDED Requirements

### Requirement: Show what a run did on its page

After every run that passed the search for token values, whether its prepare passed or failed, the run's page SHALL show its last prepare report, and folded below it each earlier pass's report and each agent log, without a download. A run without a run directory SHALL show nothing, and SHALL NOT fail for that reason.

#### Scenario: A followed run with a failure in its first pass

- **WHEN** a run's first pass gives a unit to the agent, whose attempt fails, and its third pass is the last
- **THEN** the page shows the last report, and folded the reports of the first two passes and the agent's log

#### Scenario: A failed prepare

- **WHEN** the prepare fails after its first pass wrote a report
- **THEN** the page shows that report

#### Scenario: A run that failed before scanning

- **WHEN** a run fails because a token isn't set, and there is no run directory
- **THEN** the page shows nothing, and the step that writes it doesn't fail

### Requirement: Show agent logs as inert text

An agent log SHALL be shown on the run's page only as literal text that nothing in the log can end, never as Markdown or HTML. No report or log SHALL be printed to the job's log, where GitHub reads commands.

#### Scenario: A log that tries to end its block

- **WHEN** an agent log holds lines of backticks of any length, HTML that closes the fold, and a link
- **THEN** the page shows them all as text within the log's fold

#### Scenario: A log with a workflow command

- **WHEN** an agent log holds a line that starts with `::add-mask::`
- **THEN** that line is on the run's page as text, and not in the job's log

### Requirement: Keep the run's page within GitHub's limit

What a run shows on its page SHALL stay under GitHub's limit of 1 MiB for a step. When the reports and logs don't fit, an agent log SHALL keep its end and a report its start, every report and log SHALL keep a part, and each that was cut SHALL say so.

#### Scenario: A long log

- **WHEN** an agent log is larger than the page may hold
- **THEN** the page shows the end of the log, says that its start was cut, and stays under the limit
