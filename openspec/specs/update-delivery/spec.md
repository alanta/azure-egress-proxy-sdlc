# update-delivery Specification

## Purpose
Update delivery brings checked changes to the subject repository as draft PRs from a fork, keeps those PRs in step with the selection, and reads their CI results back, so that every run reports where each unit stands.

## Requirements

### Requirement: Push only to the fork

Delivery SHALL push only to a fork of the subject owned by the system's machine account, using that account's token. It SHALL never push to the subject repository, and SHALL push a unit's branch only when its content differs from what the fork already has.

GitHub Actions SHALL be disabled on the fork, so that nothing pushed there, agent-written code included, runs with the fork's token. Before it pushes, a run SHALL confirm through GitHub's API that Actions is disabled on the fork, and SHALL push nothing when it is enabled or the answer doesn't say.

#### Scenario: Nothing changed since the last run

- **WHEN** a unit's change is identical to the branch already on the fork
- **THEN** nothing is pushed, and the PR's CI isn't started again

#### Scenario: Actions is enabled on the fork

- **WHEN** GitHub says Actions is enabled on the fork, or its answer doesn't say
- **THEN** nothing is pushed, and each unit that would have pushed is recorded with the reason

#### Scenario: The kept branch can't be vouched for

- **WHEN** a unit's branch on the fork has the scanned base and targets, and checking it again can't tell what it does, or it fails and the branch carries a repair
- **THEN** nothing is pushed, the branch and its PR are left as they are, and the unit is recorded as check failed with the reason

### Requirement: Keep one draft PR per unit

Each delivered unit SHALL have exactly one PR on the subject, from its branch on the fork, opened as a draft. A marker commit that remembers a failed attempt SHALL NOT open or update a PR, and SHALL NOT start the PR's CI. When a failed apply's unit has an open PR, no marker SHALL be pushed: the PR keeps its checked change, and the record says the marker wasn't pushed. A failed repair's marker SHALL be pushed on top of the PR's change, which it leaves as it is. Its body SHALL come from the record: the unit's reason and evidence, its targets, the check result, whether the agent made changes, and the "needs review" mark when it applies. Delivery SHALL NOT mark a PR ready, approve or merge it.

#### Scenario: A unit is delivered for the first time

- **WHEN** a unit passes its check and has no PR yet
- **THEN** a draft PR is opened from its branch, with a body taken from the record

#### Scenario: A failed attempt for a unit with an open PR

- **WHEN** the agent's attempt for a unit fails, and the unit has an open PR from an earlier change
- **THEN** no marker is pushed, the branch and the PR are left as they are, and the next run attempts the unit again

#### Scenario: A failed repair

- **WHEN** the agent's repair of a unit with an open PR fails
- **THEN** an empty marker commit is pushed on top of the PR's change, so the PR's diff stays the same, its title and body aren't updated, and its CI isn't started again

#### Scenario: A unit's change is updated

- **WHEN** a unit with an open PR gets a different change
- **THEN** the branch is updated and the PR body is rewritten from the record

### Requirement: Close PRs whose unit is gone

A PR SHALL be closed when its unit is no longer selected, with a comment giving the reason. A batch unit's PR SHALL be left unchanged while the batch window is closed.

#### Scenario: The fix was merged another way

- **WHEN** a security unit's vulnerability is no longer present on `main`
- **THEN** its PR is closed, saying the reason no longer holds

#### Scenario: A batch PR outside the window

- **WHEN** a run outside the batch window finds an open batch PR
- **THEN** the PR is left as it is

#### Scenario: The scan can't tell whether the unit is gone

- **WHEN** a unit isn't selected, but the open PRs couldn't all be listed, or the scan couldn't evaluate the unit's reason, look up one of its dependencies, or parse or read a file while one of them is missing, or the unit's branch was built on a commit after the scanned one
- **THEN** its PR is left open, and the record says why

### Requirement: Respect a PR the maintainer closed

When a PR the system opened for a unit that is still selected was closed without being merged, and the system didn't close it itself, the system SHALL NOT reopen it, open a new PR for the unit, or push to the unit's branch, marker commits included, as long as the unit's targets equal the targets recorded on the closed PR's head commit. Once the targets differ, the unit SHALL be handled as any other. The unit's most recent PR decides; an open or merged one leaves the unit to the usual handling. The system's own close is one by the machine account with its closing comment on the PR. When the unit's PRs can't all be listed, who closed the PR can't be told, or the targets on its head can't be read, the close SHALL be respected, and the record SHALL say why.

#### Scenario: The maintainer closed the PR

- **WHEN** the maintainer closed a unit's PR without merging it, and the unit is selected again for the same targets
- **THEN** the PR stays closed, no PR is opened, nothing is pushed to the unit's branch, and the unit is recorded as closed by the maintainer with the PR and the targets compared

#### Scenario: The targets changed

- **WHEN** the maintainer closed a unit's PR, and the unit is now selected for other targets, such as a newer version
- **THEN** the unit is handled as usual, and a new draft PR may be opened

#### Scenario: Who closed the PR isn't known

- **WHEN** a unit's last PR was closed without being merged, and who closed it, or the targets on its head, can't be read, or the unit's PRs can't all be listed
- **THEN** nothing is pushed and no PR is opened for the unit, and the record says what wasn't known

#### Scenario: The system closed the PR

- **WHEN** the system closed a unit's PR because the unit was gone, and the unit is selected again
- **THEN** the unit is handled as usual, and a new draft PR may be opened

### Requirement: Read CI results back

Each run SHALL read the check results of the PRs it delivers this run, and record each unit's state as checks passed, checks failed or checks pending. The results SHALL be read on the unit's change: the PR's head, or, when the branch ends in a marker, the commit below the marker. CI that awaits the maintainer's approval SHALL be recorded as checks pending, saying that it awaits approval, and SHALL NOT be recorded as passed because other checks passed, nor as failed because another app's check failed. A check that couldn't be read SHALL be recorded as checks unknown, with the reason, never as passed or pending.

#### Scenario: A check is still running

- **WHEN** a PR has a check in progress
- **THEN** its unit is recorded as checks pending

#### Scenario: CI awaits approval

- **WHEN** GitHub holds a PR's workflow runs until the maintainer approves them
- **THEN** its unit is recorded as checks pending, and the record says the CI awaits approval

#### Scenario: Another app's check fails while CI awaits approval

- **WHEN** GitHub holds a PR's workflow runs until the maintainer approves them, and another app's check on the same commit failed
- **THEN** its unit is recorded as checks pending, saying the CI awaits approval, not as checks failed

#### Scenario: The branch ends in a marker

- **WHEN** a unit's branch ends in the marker of a failed repair
- **THEN** the CI of the change below the marker is read, not that of the marker

#### Scenario: The check results can't be read

- **WHEN** reading a PR's checks fails
- **THEN** its unit is recorded as checks unknown, with the reason

### Requirement: Report every unit's outcome

Each run SHALL produce a prepare record conforming to a versioned schema, and a Markdown report rendered from it. For each selected unit, they SHALL give its outcome and the link to its PR when there is one. The outcome is one of: checks passed, checks failed, checks pending, checks unknown, apply failed, check failed, no applier yet, delivery failed, already attempted, deferred or closed by the maintainer. For an agent attempt that failed, they SHALL say whether its marker was pushed. For a unit whose CI failed, they SHALL say whether a repair was made this run and how it ended, with the failed checks the agent got and whether their output could be read, or why no repair was made; a unit whose CI failed without either, and without a repair from an earlier run, SHALL make the record invalid. A push or PR that failed SHALL be recorded as delivery failed, with the error, never as delivered.

#### Scenario: A run with mixed outcomes

- **WHEN** a run delivers one unit, fails the check of another, and finds no applier for a third
- **THEN** the record and the report list all three, each with its outcome, and the delivered one with its PR link

#### Scenario: The PR can't be opened

- **WHEN** a unit's branch is pushed, but GitHub refuses to open its PR
- **THEN** the record and the report give the unit as delivery failed, with GitHub's answer, and the next run tries again
