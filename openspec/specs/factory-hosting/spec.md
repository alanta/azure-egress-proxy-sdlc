# factory-hosting Specification

## Purpose
Runs the factory unattended, as a workflow in this public repository: when it runs, that only one run works on a subject at a time, how its tokens reach it, and what a run publishes.

## Requirements

### Requirement: Run every day and on demand, never on code changes

The factory workflow SHALL start a prepare of `alanta/azure-egress-proxy` once a day on a schedule, and on a manual dispatch from `main` against `alanta/azure-egress-proxy` or `alanta/azure-egress-proxy-scratch`. It SHALL have no other trigger, so that no pull request, push or branch other than `main` runs it with its secrets.

#### Scenario: The daily run

- **WHEN** the scheduled time passes
- **THEN** a prepare of `alanta/azure-egress-proxy` starts, on the workflow as it is on `main`

#### Scenario: A dispatch against the scratch repository

- **WHEN** the maintainer dispatches the workflow and chooses `alanta/azure-egress-proxy-scratch`
- **THEN** a prepare of the scratch repository starts, with the scratch fork

#### Scenario: A pull request changes the workflow

- **WHEN** a pull request, from a fork or from a branch of this repository, changes the factory workflow
- **THEN** no factory run starts for it

### Requirement: Run one prepare per subject at a time

At most one factory run per subject SHALL be in progress. A run that starts while another run of the same subject is in progress SHALL wait until that one ends, and SHALL NOT cancel it. Runs of different subjects MAY overlap.

#### Scenario: A dispatch while the daily run follows CI

- **WHEN** the maintainer dispatches a run of the subject while the daily run of the subject is waiting on CI
- **THEN** the dispatched run starts only after the daily run has ended, and the daily run ends on its own terms

#### Scenario: The scratch repository and the subject

- **WHEN** a run of the scratch repository is in progress and a run of the subject starts
- **THEN** the run of the subject starts without waiting

### Requirement: Give the tokens to the prepare alone, through its environment

The scan token, the machine account token and the Claude token SHALL be secrets of an environment that only `main` may use. They SHALL reach only the steps that need them, as `SDLC_GITHUB_TOKEN`, `SDLC_MACHINE_TOKEN` and `SDLC_CLAUDE_TOKEN` in the step's environment, never in a command line or a file. The workflow's own token SHALL only read this repository.

#### Scenario: A secret is missing

- **WHEN** the machine account token secret isn't set
- **THEN** the prepare fails before scanning with the message that the variable isn't set, nothing is written to GitHub, and the run fails

#### Scenario: A run dispatched on another branch

- **WHEN** the workflow is dispatched on a branch other than `main`
- **THEN** the run gets none of the three secrets

#### Scenario: The steps that set up the run

- **WHEN** the run checks out this repository and installs its dependencies
- **THEN** none of the three tokens is in those steps' environment

### Requirement: Run the prepare a maintainer runs

Each run SHALL run `sdlc prepare --follow` on the chosen repository's `main`, with the trial update policy and the trial verification policy from `policies/`, the fork account `alanta-factory`, the agent's spending cap of $5 per run unchanged, and containers under docker. A scheduled run SHALL give the agent at most 20 units; a dispatch SHALL let the maintainer choose that number, 0 keeping the agent out. The run SHALL fail when the prepare exits with an error.

#### Scenario: A dispatch that keeps the agent out

- **WHEN** the maintainer dispatches a run with 0 agent units
- **THEN** units that need the agent are recorded as `deferred`, and the agent spends nothing

#### Scenario: The prepare stops on an unexpected error

- **WHEN** an unexpected error stops a unit and the prepare exits 1
- **THEN** the run is marked failed, and its run directory is still published

### Requirement: Bound a run's time above the followed run's own limit

A run SHALL pass `--follow-timeout 90` to the prepare, and SHALL be stopped by the workflow only after 240 minutes, so that a followed run normally stops on its own `time_limit` and writes its records and the status issue.

#### Scenario: CI on the fork stays pending

- **WHEN** CI on the fork stays pending for longer than 90 minutes after the scan
- **THEN** the prepare stops with `time_limit` and writes its records, before the workflow's limit

#### Scenario: The workflow's limit passes

- **WHEN** a run is still going after 240 minutes
- **THEN** the workflow stops it, the run is marked failed, and what the run directory holds is published as after any run

### Requirement: Publish the run directory after every run

After every run, whether the prepare passed, failed or was stopped, the run's `runs/` directory SHALL be uploaded as an artifact of the workflow run, agent logs included. A run that wrote nothing SHALL upload nothing, and SHALL NOT fail for that reason.

#### Scenario: A run that passed

- **WHEN** a followed run ends with `release_pr`
- **THEN** its scan record and report, each pass's prepare record and report, `progress.log` and the agent logs are in the workflow run's artifact

#### Scenario: A run that failed before scanning

- **WHEN** a run fails because a token isn't set
- **THEN** no artifact is uploaded, and the run's log shows the prepare's error naming the variable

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
