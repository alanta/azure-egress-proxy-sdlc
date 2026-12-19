## ADDED Requirements

### Requirement: Follow the integration through GitHub's stages in one run

With `--follow`, a prepare SHALL run its pass again on the same checkout and scan record while a stage of the integration waits on GitHub, and SHALL stop when the release PR is opened, updated or kept and its CI on the subject has passed, failed, is unknown or awaits the maintainer's approval, when a stage has failed or is unknown, when an unexpected error stopped a unit or the release PR, when nothing waits and there is no release PR, or when its time limit, set by `--follow-timeout`, passes. It SHALL decide from the stage states of the integration's releasability (the unit, the push, the fork's CI, the release dry run and the release PR's CI, each passed, pending, not started, failed, unknown or not needed), never from their text. CI that hasn't started, on the fork or on the release PR, SHALL count as pending only for a set time after the pass that first saw it on that tip, and as unknown after that. The spending cap and the agent limit SHALL count over the whole run. Each pass SHALL confirm the fork's guard as a run does. Each pass SHALL write its own record as a run without `--follow` does, with its own units, agent steps and spending, saying which pass it is, what the next pass waits for or why the run stopped and on which stage, and what the run has spent so far against its cap; the last pass's record SHALL also be the run's record. Without `--follow`, a prepare SHALL make one pass, as before.

#### Scenario: From a push to the release PR

- **WHEN** a followed run pushes the integration, the fork's CI then passes, and the release dry run it dispatches passes
- **THEN** the run waits between passes, dispatches the dry run once, opens the release PR, waits for the release PR's CI on the subject, and stops once that CI has passed, with a record that says it stopped on the release PR, its CI passed, after its passes

#### Scenario: The release PR's CI awaits approval

- **WHEN** a followed run opens the release PR and GitHub holds its CI for the maintainer's approval
- **THEN** the run stops with the release PR's CI pending, awaiting approval

#### Scenario: CI fails on the fork

- **WHEN** in a followed run the fork's CI on the tip fails, and the pass's repair or search ends with the failure still there
- **THEN** the run stops after that pass, and the record names the CI stage as failed

#### Scenario: CI never starts

- **WHEN** no check run appears on the pushed tip within the start limit
- **THEN** the run stops, and the record names the CI stage as unknown

#### Scenario: The time limit passes

- **WHEN** the dry run is still pending at the followed run's time limit
- **THEN** the run stops, writes its record with the dry run pending, and the next run reads it again

#### Scenario: Spending in a later pass

- **WHEN** the first pass spent $4 of the $5 cap on the agent, and a later pass needs an integration repair
- **THEN** the repair gets at most what is left of the run's cap, the later pass's record holds the repair's step and cost, and the first pass's record holds the first pass's steps and cost

#### Scenario: Without --follow

- **WHEN** a prepare runs without `--follow` and the fork's CI is pending
- **THEN** it makes one pass and writes its record with CI pending, as before
