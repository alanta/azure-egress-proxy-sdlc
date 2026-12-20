# update-delivery Specification

## Purpose
Update delivery brings checked changes to the subject repository as draft PRs from a fork, keeps those PRs in step with the selection, and reads their CI results back, so that every run reports where each unit stands.

## Requirements

### Requirement: Push only to the fork

Delivery SHALL push only to a fork of the subject owned by the system's machine account, using that account's token. It SHALL never push to the subject repository, nor to the fork's default branch, and SHALL push a branch only when its content differs from what the fork already has.

GitHub Actions SHALL run on the fork only under the guard: a fork owned by a user, only the subject's CI and release workflows active, actions pinned to a full commit SHA where Actions is enabled, a read-only default workflow token, Actions unable to create or approve PRs, no Actions or Dependabot secrets, variables or environments on the fork, and a machine token with no scopes beyond `repo`, `public_repo` and `workflow`. Before it pushes, a run SHALL confirm the guard through GitHub's API, with the scanned commit's workflow files, and SHALL push nothing when a setting differs or the answer doesn't say. Right before it pushes the integration, it SHALL confirm the guard again, and SHALL also refuse the push when a workflow file of the commit it pushes, other than the CI and release workflows, isn't listed on the fork as disabled.

#### Scenario: Nothing changed since the last run

- **WHEN** the integration's tip is identical to the branch already on the fork
- **THEN** nothing is pushed, and CI isn't started again

#### Scenario: Actions is enabled on the fork

- **WHEN** GitHub says Actions is enabled on the fork, with only `ci.yml` and `release.yml` active, a read-only default workflow token, Actions unable to create or approve PRs, and no secrets, variables or environments
- **THEN** the run pushes the branches whose content changed

#### Scenario: Another workflow is active on the fork

- **WHEN** GitHub says `deploy.yml` is active on the fork
- **THEN** nothing is pushed, and a permissions escalation names the workflow

#### Scenario: The integration brings a workflow the fork hasn't seen

- **WHEN** the integration's tip holds `.github/workflows/new.yml`, which the fork doesn't list
- **THEN** the integration isn't pushed, and a permissions escalation names the workflow

#### Scenario: A setting can't be read

- **WHEN** GitHub's answer doesn't say whether the default workflow token is read-only
- **THEN** nothing is pushed, and a permissions escalation names the setting

#### Scenario: The kept branch can't be vouched for

- **WHEN** `sdlc/integration` on the fork can't be read as groups of the system's units, as `update-integration` says
- **THEN** nothing of it is kept, and the branch is rebuilt from the scanned commit before anything is pushed

### Requirement: Close PRs whose unit is gone

On each run whose integration isn't releasable, the system SHALL close the open release PR, with a comment giving the reason, when none of the units on its head is still selected. A batch unit SHALL NOT count as gone while the batch window is closed. When the units on its head can't be read, the PR SHALL be left open, and the record SHALL say why. The open PRs of the units' branches from before the integration SHALL be left as they are.

#### Scenario: The fix was merged another way

- **WHEN** the release PR holds only `go-proxy`, and `go-proxy` is no longer selected because `main` reached its targets another way
- **THEN** the release PR is closed, saying its updates aren't needed any more

#### Scenario: A batch PR outside the window

- **WHEN** the release PR holds only a batch unit, and the run is outside the batch window
- **THEN** the release PR is left as it is

#### Scenario: The scan can't tell whether the unit is gone

- **WHEN** the release PR's head can't be fetched or read as the system's units
- **THEN** the release PR is left open, and the record says why

### Requirement: Respect a PR the maintainer closed

When the maintainer closed a unit's PR from before the integration without merging it, the unit SHALL NOT join the integration while its targets equal those on that PR's head, and SHALL be recorded as closed by the maintainer with the PR; unknown is respected, as for a release PR.

When the most recent release PR was closed without being merged, and the system didn't close it itself, the system SHALL NOT open a new release PR, nor push to `sdlc/release`, while the releasable tip holds the same units for the same targets as that PR's head. The system's own close is one by the machine account with its closing comment. When who closed the PR, or the units and targets on its head, can't be read, the close SHALL be respected, and the record SHALL say why. The system SHALL NOT reopen a closed PR.

#### Scenario: The maintainer closed the release PR

- **WHEN** the maintainer closed the release PR that held `go-proxy`, and the releasable tip holds `go-proxy` for the same targets
- **THEN** no release PR is opened, and the record says which PR was closed and by whom

#### Scenario: The targets changed

- **WHEN** the maintainer closed a release PR that held `go-proxy`, and the releasable tip holds `go-proxy` for a newer Go, or another unit besides
- **THEN** a new release PR is opened as usual

#### Scenario: The maintainer closed the PR

- **WHEN** the maintainer closed a unit's PR from before this change without merging it, and the unit is selected again for the same targets
- **THEN** the unit doesn't join the integration, and it is recorded as closed by the maintainer with the PR and the targets compared

#### Scenario: The maintainer reopens the release PR

- **WHEN** the maintainer reopens a release PR they closed
- **THEN** it is the open release PR again, and it is updated as usual

#### Scenario: Who closed the PR isn't known

- **WHEN** the release PR was closed without being merged, and who closed it, or the units on its head, can't be read
- **THEN** no release PR is opened, and the record says what wasn't known

#### Scenario: The system closed the PR

- **WHEN** the system closed the release PR with its closing comment, because its units were gone, and a releasable tip holds them again
- **THEN** a new release PR is opened as usual

### Requirement: Read CI results back

Each run SHALL read the check results of the integration's tip and of the prefix under test from the fork, the release dry run of the tip, and the check results of the open release PR's head on the subject, with the read-only credential, the latest run of each check name counting. Each SHALL be recorded as passed, failed, pending or unknown. CI that awaits the maintainer's approval SHALL be recorded as pending, saying so, and SHALL NOT be recorded as passed because other checks passed, nor as failed because another app's check failed. A result that couldn't be read SHALL be recorded as unknown, with the reason, never as passed or pending.

#### Scenario: A check is still running

- **WHEN** the integration's tip has a check in progress on the fork
- **THEN** the integration's CI is recorded as pending, and it isn't releasable

#### Scenario: CI awaits approval

- **WHEN** GitHub holds the workflow runs on the integration's tip until they are approved
- **THEN** the integration's CI is recorded as pending, and the record says it awaits approval

#### Scenario: Another app's check fails while CI awaits approval

- **WHEN** GitHub holds the workflow runs on the integration's tip until they are approved, and another app's check on the same commit failed
- **THEN** the integration's CI is recorded as pending, saying it awaits approval, not as failed

#### Scenario: The branch ends in a marker

- **WHEN** a unit's branch `sdlc/<unit>` ends in a marker
- **THEN** no CI is read on it: the run reads CI only on the integration's tip and the prefix under test

#### Scenario: The check results can't be read

- **WHEN** reading the fork's checks fails
- **THEN** the integration's CI is recorded as unknown, with the reason

#### Scenario: The release PR's CI on the subject

- **WHEN** a run keeps, opens or updates the release PR
- **THEN** the record's release PR has its CI on the subject for the PR's head, passed, failed, pending or unknown, with each failed check classified against the scanned commit's CI, and the report shows it

#### Scenario: The release PR's CI awaits approval

- **WHEN** GitHub holds the workflow runs on the release PR's head until the maintainer approves them
- **THEN** the release PR's CI is recorded as pending, saying it awaits approval

#### Scenario: The release PR's CI can't be read

- **WHEN** reading the release PR's workflow runs or checks on the subject fails
- **THEN** the release PR's CI is recorded as unknown, with the reason, never as passed

### Requirement: Report every unit's outcome

Each run SHALL produce a prepare record conforming to the prepare record's one schema, which changes with the code and has no version history until records are stored outside a run, and a Markdown report rendered from it. For each selected unit, they SHALL give its position and outcome: integrated, apply failed, check failed, verification failed, verification unknown, refused hosts unknown, CI failed, no applier yet, already attempted, deferred, held or closed by the maintainer, and for an integrated unit whether it was kept, carried or built. They SHALL give the integration's tip, its CI with the failed checks grouped as new or base unknown, pre-existing and unreadable, the integration repair, the search, the dry run, whether it is releasable and why not, the release PR and what the run did with it, and the escalations. A held unit without its escalation, or a CI-failed unit without the search that found it, SHALL make the record invalid. A push or PR that failed SHALL be recorded as delivery failed, with the error, never as delivered.

#### Scenario: A run with mixed outcomes

- **WHEN** a run integrates one unit, leaves out another whose check failed, and finds no applier for a third
- **THEN** the record and the report list all three, each with its position and outcome

#### Scenario: The PR can't be opened

- **WHEN** `sdlc/release` is pushed, but GitHub refuses to open the PR
- **THEN** the record and the report give the release PR as delivery failed, with GitHub's answer, and the next run tries again

#### Scenario: A unit that fails verification

- **WHEN** a unit's change fails `go build ./...` in its verification, and its repair fails too
- **THEN** the record and the report give the unit as verification failed, with the failed command and the repair

### Requirement: Keep one release PR

The system SHALL have at most one open release PR on the subject, from `sdlc/release` on the fork into the subject's `main`. When the integration's tip is releasable, as `update-integration` decides, and differs from `sdlc/release`, the run SHALL push the tip to `sdlc/release` and open the release PR, or update the open one. Only a releasable commit SHALL ever be pushed to `sdlc/release`. The PR SHALL be opened ready for review. Delivery SHALL NOT approve or merge it.

#### Scenario: The integration becomes releasable

- **WHEN** the integration's tip holds `go-proxy`, its CI on the fork passed and its release dry run succeeded, and no release PR is open
- **THEN** the tip is pushed to `sdlc/release`, and one PR into `main` is opened from it, ready for review

#### Scenario: A newer releasable commit

- **WHEN** a release PR is open, and the integration's tip is releasable with a unit the PR doesn't hold yet
- **THEN** `sdlc/release` is moved to the tip, and the PR's title and body are rewritten from the record

#### Scenario: The integration isn't releasable

- **WHEN** a release PR is open, and the integration's CI on its new tip failed after `main` moved
- **THEN** `sdlc/release` and the PR are left as they are

### Requirement: Title and describe the release PR from the record

The release PR's title SHALL start with the gitmoji `⬆️ ` and SHALL NOT say "needs review", since it becomes the squash commit's subject on the subject's `main`; then `Update <package> to <version>`, naming the first package among its units' targets in order of package name, the Go directive as `Go`, with `and <n> more` counting the other distinct packages; derived targets SHALL NOT count. Names, versions and the title SHALL be bounded and limited to a safe set of characters. The body SHALL be rendered from the record, opening with a "Needs review" heading and each "needs review" reason when any applies: each unit with its reasons, evidence, targets and derived targets, who made the change; the modules added transitively, under "Review: supply chain", one line per unit with the count and the names; the validation; the units left out with their outcomes; and the held escalations.

#### Scenario: The title of a release with one module unit

- **WHEN** the release PR holds only `go-proxy`, which moves Go to 1.27.5 and three Go modules and needs review
- **THEN** it is titled `⬆️ Update Go to 1.27.5 and 3 more`, and its body names the unit `go-proxy`

#### Scenario: The title of a routine release

- **WHEN** the release PR holds one routine unit that moves only `golang.org/x/net` to `v0.64.0`
- **THEN** it is titled `⬆️ Update golang.org/x/net to v0.64.0`

#### Scenario: The body lists what was left out and what is held

- **WHEN** `gomod-minor-patch` was left out because its verification failed, and a unit is held for a host the sandbox refused
- **THEN** the body lists `gomod-minor-patch` as verification failed, and the held unit under supply chain without the refused host, pointing to the run's prepare report

#### Scenario: The body names the validation

- **WHEN** the release PR is opened
- **THEN** its body links the PR inside the fork that ran CI and the release dry run on the fork, names the outputs the dry run built, and gives each unit's local verification

### Requirement: Compare failed checks with the base's CI

For a failed CI on the integration or on the release PR, the run SHALL read the CI of the scanned commit on the subject, with the read-only credential, using each check name's latest run. Each failed check SHALL be recorded as pre-existing when the same check failed on the base, new when it passed there, and base unknown otherwise; and as readable when it is a GitHub Actions check whose output the system can read, unreadable otherwise. Unreadable base CI SHALL make every failed check base unknown.

#### Scenario: A failure main already has

- **WHEN** the integration fails "Scan proxy module for reachable vulnerabilities", and its latest run on the scanned commit failed too
- **THEN** the check is recorded as pre-existing, and the report lists it apart from the new failures

#### Scenario: A check skipped on the base

- **WHEN** the integration fails "Proxy image / Build proxy image", and that job was skipped on the scanned commit
- **THEN** the check is recorded as base unknown, not as new or pre-existing

#### Scenario: A check from another app

- **WHEN** the release PR fails "Aikido Security: check code", a check of another app
- **THEN** the check is recorded as unreadable, and the report lists it in a group of its own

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
