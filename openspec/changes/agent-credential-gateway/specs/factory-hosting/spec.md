# Spec Delta

## MODIFIED Requirements

### Requirement: Give the tokens to the prepare alone, through its environment

The scan token, the machine account token and the Anthropic API key SHALL be secrets of an environment that only `main` may use. They SHALL reach only the steps that need them, as `SDLC_GITHUB_TOKEN`, `SDLC_MACHINE_TOKEN` and `SDLC_ANTHROPIC_API_KEY` in the step's environment, never in a command line or a file. The workflow's own token SHALL only read this repository.

#### Scenario: A secret is missing

- **WHEN** the machine account token secret isn't set
- **THEN** the prepare fails before scanning with the message that the variable isn't set, nothing is written to GitHub, and the run fails

#### Scenario: A run dispatched on another branch

- **WHEN** the workflow is dispatched on a branch other than `main`
- **THEN** the run gets none of the three secrets

#### Scenario: The steps that set up the run

- **WHEN** the run checks out this repository and installs its dependencies
- **THEN** none of the three tokens is in those steps' environment

### Requirement: Publish nothing that holds a token's value

Before the upload, every file under `runs/` SHALL be searched for the value of each of the three tokens. When any file holds one, nothing SHALL be uploaded, and the run SHALL fail naming the files and which token's variable each holds, never the value. A token that isn't set SHALL be reported as not searched for, not as absent.

#### Scenario: An agent log holds the Anthropic API key

- **WHEN** a file under `runs/` holds the Anthropic API key's value
- **THEN** no artifact is uploaded, and the run fails with that file's path and `SDLC_ANTHROPIC_API_KEY`

#### Scenario: A clean run directory

- **WHEN** no file under `runs/` holds any token's value
- **THEN** the run directory is uploaded

#### Scenario: A token that wasn't set

- **WHEN** the scan token isn't set in the search's environment
- **THEN** the search says `SDLC_GITHUB_TOKEN` wasn't searched for, and fails
