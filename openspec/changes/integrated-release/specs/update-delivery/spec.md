## ADDED Requirements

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

The release PR's title SHALL be `[needs review] ` when any change in it needs review, then `Update <package> to <version>`, naming the first package among its units' targets in order of package name, the Go directive as `Go`, with `and <n> more` counting the other distinct packages; derived targets SHALL NOT count. Names, versions and the title SHALL be bounded and limited to a safe set of characters. The body SHALL be rendered from the record: each unit with its reasons, evidence, targets and derived targets, who made the change and each "needs review" reason; the modules added transitively, under "Review: supply chain", one line per unit with the count and the names; the validation; the units left out with their outcomes; and the held escalations.

#### Scenario: The title of a release with one module unit

- **WHEN** the release PR holds only `go-proxy`, which moves Go to 1.27.5 and three Go modules and needs review
- **THEN** it is titled `[needs review] Update Go to 1.27.5 and 3 more`, and its body names the unit `go-proxy`

#### Scenario: The title of a routine release

- **WHEN** the release PR holds one routine unit that moves only `golang.org/x/net` to `v0.64.0`
- **THEN** it is titled `Update golang.org/x/net to v0.64.0`

#### Scenario: The body lists what was left out and what is held

- **WHEN** `gomod-minor-patch` was left out because its verification failed, and a unit is held for a host the sandbox refused
- **THEN** the body lists `gomod-minor-patch` as verification failed, and the held unit under supply chain without the refused host, pointing to the run's prepare report

#### Scenario: The body names the validation

- **WHEN** the release PR is opened
- **THEN** its body links the PR inside the fork that ran CI and the release dry run on the fork, names the outputs the dry run built, and gives each unit's local verification

### Requirement: Compare failed checks with the base's CI

For a failed CI on the integration, the run SHALL read the CI of the scanned commit on the subject, with the read-only credential, using each check name's latest run. Each failed check SHALL be recorded as pre-existing when the same check failed on the base, new when it passed there, and base unknown otherwise; and as readable when it is a GitHub Actions check whose output the system can read, unreadable otherwise. Unreadable base CI SHALL make every failed check base unknown.

#### Scenario: A failure main already has

- **WHEN** the integration fails "Scan proxy module for reachable vulnerabilities", and its latest run on the scanned commit failed too
- **THEN** the check is recorded as pre-existing, and the report lists it apart from the new failures

#### Scenario: A check skipped on the base

- **WHEN** the integration fails "Proxy image / Build proxy image", and that job was skipped on the scanned commit
- **THEN** the check is recorded as base unknown, not as new or pre-existing

#### Scenario: A check from another app

- **WHEN** the release PR fails "Aikido Security: check code", a check of another app
- **THEN** the check is recorded as unreadable, and the report lists it in a group of its own

## MODIFIED Requirements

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

On each run, the system SHALL close every open PR from its `sdlc/<unit>` branches, with a comment naming the release PR when there is one, or saying the units now go through the integration branch. It SHALL close the open release PR, with a comment giving the reason, when no unit it holds is still selected and the integration has no releasable commit to replace it with. A batch unit SHALL NOT count as gone while the batch window is closed.

#### Scenario: A unit PR from before this change

- **WHEN** the PR of `security-go-golang.org-x-net` from `sdlc/security-go-golang.org-x-net` is open, and release PR #150 is open
- **THEN** the unit PR is closed with a comment saying release PR #150 replaces it

#### Scenario: The fix was merged another way

- **WHEN** the release PR holds only `go-proxy`, and `go-proxy` is no longer selected because `main` reached its targets another way
- **THEN** the release PR is closed, saying its updates are on `main` already

#### Scenario: A batch PR outside the window

- **WHEN** the release PR holds only a batch unit, and the run is outside the batch window
- **THEN** the release PR is left as it is

#### Scenario: The scan can't tell whether the unit is gone

- **WHEN** a unit of the release PR isn't selected, but the open PRs couldn't all be listed, or the scan couldn't evaluate the unit's reason, look up one of its dependencies, or parse or read a file while one of them is missing
- **THEN** the release PR is left open, and the record says why

### Requirement: Respect a PR the maintainer closed

When a release PR was closed without being merged, and the system didn't close it itself, every unit on its head SHALL be declined for the targets recorded there: it SHALL NOT join the integration while its targets equal them, and is recorded as closed by the maintainer. The most recent release PR that held a unit decides; a unit PR from before this change counts the same way for its unit. The system's own close is one by the machine account with its closing comment. When who closed the PR, or the units and targets on its head, can't be read, the close SHALL be respected, and the record SHALL say why. The system SHALL NOT reopen a closed PR.

#### Scenario: The maintainer closed the release PR

- **WHEN** the maintainer closed the release PR that held `go-proxy` and `gomod-minor-patch`, and both are selected again for the same targets
- **THEN** neither joins the integration, both are recorded as closed by the maintainer with the PR, and a later release PR holds only other units

#### Scenario: The maintainer closed the PR

- **WHEN** the maintainer closed a unit's PR from before this change without merging it, and the unit is selected again for the same targets
- **THEN** the unit doesn't join the integration, and it is recorded as closed by the maintainer with the PR and the targets compared

#### Scenario: The targets changed

- **WHEN** the maintainer closed a release PR that held `go-proxy`, and `go-proxy` is now selected for a newer Go
- **THEN** `go-proxy` joins the integration as usual

#### Scenario: The maintainer reopens the release PR

- **WHEN** the maintainer reopens a release PR they closed
- **THEN** it is the open release PR again, and its units are handled as usual

#### Scenario: Who closed the PR isn't known

- **WHEN** the release PR was closed without being merged, and who closed it, or the targets on its head, can't be read
- **THEN** its units don't join the integration, and the record says what wasn't known

#### Scenario: The system closed the PR

- **WHEN** the system closed a unit PR or a release PR with its closing comment, because its units were gone or the release PR replaced it, and a unit it held is selected again
- **THEN** the unit is handled as usual, and may join the integration

### Requirement: Read CI results back

Each run SHALL read the check results of the integration's tip and of the prefix under test from the fork, the release dry run of the tip, and the checks of the open release PR from the subject, with the read-only credential, the latest run of each check name counting. Each SHALL be recorded as passed, failed, pending or unknown. CI that awaits the maintainer's approval SHALL be recorded as pending, saying so, and SHALL NOT be recorded as passed because other checks passed, nor as failed because another app's check failed. A result that couldn't be read SHALL be recorded as unknown, with the reason, never as passed or pending.

#### Scenario: A check is still running

- **WHEN** the integration's tip has a check in progress on the fork
- **THEN** the integration's CI is recorded as pending, and it isn't releasable

#### Scenario: CI awaits approval

- **WHEN** GitHub holds the release PR's workflow runs until the maintainer approves them
- **THEN** the release PR's CI is recorded as pending, and the record says it awaits approval

#### Scenario: Another app's check fails while CI awaits approval

- **WHEN** GitHub holds the release PR's workflow runs until the maintainer approves them, and another app's check on the same commit failed
- **THEN** the release PR's CI is recorded as pending, saying it awaits approval, not as failed, and the other app's check is listed as unreadable

#### Scenario: The branch ends in a marker

- **WHEN** a unit's branch `sdlc/<unit>` ends in a marker
- **THEN** no CI is read on it: the run reads CI only on the integration's tip, the prefix under test and the release PR

#### Scenario: The check results can't be read

- **WHEN** reading the fork's checks fails
- **THEN** the integration's CI is recorded as unknown, with the reason

### Requirement: Report every unit's outcome

Each run SHALL produce a prepare record conforming to a versioned schema, and a Markdown report rendered from it. For each selected unit, they SHALL give its position and outcome: integrated, apply failed, check failed, verification failed, verification unknown, refused hosts unknown, CI failed, no applier yet, already attempted, deferred, held or closed by the maintainer, and for an integrated unit whether it was kept, carried or built. They SHALL give the integration's tip, its CI with the failed checks grouped as new or base unknown, pre-existing and unreadable, the integration repair, the search, the dry run, whether it is releasable and why not, the release PR and what the run did with it, and the escalations. A held unit without its escalation, or a CI-failed unit without the search that found it, SHALL make the record invalid. A push or PR that failed SHALL be recorded as delivery failed, with the error, never as delivered.

#### Scenario: A run with mixed outcomes

- **WHEN** a run integrates one unit, leaves out another whose check failed, and finds no applier for a third
- **THEN** the record and the report list all three, each with its position and outcome

#### Scenario: The PR can't be opened

- **WHEN** `sdlc/release` is pushed, but GitHub refuses to open the PR
- **THEN** the record and the report give the release PR as delivery failed, with GitHub's answer, and the next run tries again

#### Scenario: A unit that fails verification

- **WHEN** a unit's change fails `go build ./...` in its verification, and its repair fails too
- **THEN** the record and the report give the unit as verification failed, with the failed command and the repair

## REMOVED Requirements

### Requirement: Keep one draft PR per unit

**Reason**: The maintainer ruled that no partial work reaches `main`: units are integrated on the fork, and only a releasable whole is delivered, as one release PR.

**Migration**: "Keep one release PR" and "Title and describe the release PR from the record" replace it. The first run closes the open unit PRs, naming the release PR ("Close PRs whose unit is gone"). Marker commits stay on `sdlc/<unit>`, as `update-integration` says.
