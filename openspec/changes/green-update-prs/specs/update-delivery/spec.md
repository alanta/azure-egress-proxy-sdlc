## ADDED Requirements

### Requirement: Compare failed checks with the base's CI

For a PR whose CI failed, the run SHALL read the CI of the commit the change was built on, with the read-only credential, using each check name's latest run. Each failed check SHALL be recorded as pre-existing when the same check failed on the base, new when it passed there, and base unknown otherwise; and as readable when it is a GitHub Actions check whose output the system can read, unreadable otherwise. Unreadable base CI SHALL make every failed check base unknown.

#### Scenario: A failure main already has

- **WHEN** a PR fails "Scan proxy module for reachable vulnerabilities", and its latest run on the scanned commit failed too
- **THEN** the check is recorded as pre-existing, and the report lists it apart from the new failures

#### Scenario: A check skipped on the base

- **WHEN** a PR fails "Proxy image / Build proxy image", and that job was skipped on the scanned commit
- **THEN** the check is recorded as base unknown, not as new or pre-existing

#### Scenario: A check from another app

- **WHEN** a PR fails "Aikido Security: check code", a check of another app
- **THEN** the check is recorded as unreadable, and the report lists it in a group of its own

#### Scenario: A stacked unit's base

- **WHEN** a stacked unit's PR fails a check
- **THEN** it is compared with the CI of the change it was built on, the lower PR's change

## MODIFIED Requirements

### Requirement: Keep one draft PR per unit

Each delivered unit SHALL have exactly one PR on the subject, from its branch on the fork, opened as a draft. A marker commit that remembers a failed attempt SHALL NOT open or update a PR, and SHALL NOT start the PR's CI. When a failed apply's unit has an open PR, no marker SHALL be pushed: the PR keeps its checked change, and the record says the marker wasn't pushed. A failed repair's marker SHALL be pushed on top of the PR's change, which it leaves as it is. Its body SHALL come from the record: the unit's name, reason and evidence, its targets and derived targets, the check result, whether the agent made changes, the "needs review" mark when it applies, and for a stacked unit the PR it is stacked on. Its title SHALL name the first package of the unit's targets and its target version, and how many other packages the unit moves, after the "needs review" mark when it applies, with names and versions bounded and limited to a safe set of characters. Delivery SHALL NOT mark a PR ready, approve or merge it.

#### Scenario: A unit is delivered for the first time

- **WHEN** a unit passes its check and has no PR yet
- **THEN** a draft PR is opened from its branch, with a body taken from the record

#### Scenario: The title of a single-package unit

- **WHEN** a routine unit moves only `golang.org/x/net` to `v0.64.0`
- **THEN** its PR is titled `Update golang.org/x/net to v0.64.0`

#### Scenario: The title of a module unit

- **WHEN** `go-proxy` moves Go to 1.27.5 and three Go modules, and is marked "needs review"
- **THEN** its PR is titled `[needs review] Update Go to 1.27.5 and 3 more`, and its body names the unit `go-proxy`

#### Scenario: A failed attempt for a unit with an open PR

- **WHEN** the agent's attempt for a unit fails, and the unit has an open PR from an earlier change
- **THEN** no marker is pushed, the branch and the PR are left as they are, and the next run attempts the unit again

#### Scenario: A failed repair

- **WHEN** the agent's repair of a unit with an open PR fails
- **THEN** an empty marker commit is pushed on top of the PR's change, so the PR's diff stays the same, its title and body aren't updated, and its CI isn't started again

#### Scenario: A unit's change is updated

- **WHEN** a unit with an open PR gets a different change
- **THEN** the branch is updated, and the PR's title and body are rewritten from the record

### Requirement: Close PRs whose unit is gone

A PR SHALL be closed when its unit is no longer selected, with a comment giving the reason. When every dependency its branch targets is a target of one selected unit, the comment SHALL name that unit, and its PR when it has one, as replacing it. A batch unit's PR SHALL be left unchanged while the batch window is closed.

#### Scenario: The fix was merged another way

- **WHEN** a security unit's vulnerability is no longer present on `main`
- **THEN** its PR is closed, saying the reason no longer holds

#### Scenario: The unit was merged into a module unit

- **WHEN** the open PR of `security-go-golang.org-x-net` targets `golang.org/x/net` in `proxy/go.mod`, and the run selects `go-proxy`, which targets it, with PR #150
- **THEN** the PR is closed with a comment saying `go-proxy` (#150) replaces it

#### Scenario: A batch PR outside the window

- **WHEN** a run outside the batch window finds an open batch PR
- **THEN** the PR is left as it is

#### Scenario: The scan can't tell whether the unit is gone

- **WHEN** a unit isn't selected, but the open PRs couldn't all be listed, or the scan couldn't evaluate the unit's reason, look up one of its dependencies, or parse or read a file while one of them is missing, or the unit's branch was built on a commit after the scanned one
- **THEN** its PR is left open, and the record says why

### Requirement: Report every unit's outcome

Each run SHALL produce a prepare record conforming to a versioned schema, and a Markdown report rendered from it. For each selected unit, they SHALL give its outcome and the link to its PR when there is one. The outcome is one of: checks passed, checks failed, checks pending, checks unknown, apply failed, check failed, verification failed, no applier yet, delivery failed, already attempted, deferred, waiting or closed by the maintainer. For an agent attempt that failed, they SHALL say whether its marker was pushed. For a unit whose CI failed, they SHALL say whether a repair was made this run and how it ended, with the failed checks the agent got and whether their output could be read, or why no repair was made, such as every failed check also failing on the base, or only unreadable checks failing; a unit whose CI failed without either, and without a repair from an earlier run, SHALL make the record invalid. For each unit, they SHALL give its planned and actual stack, its verification, and for a failed CI its failed checks grouped as new or base unknown, pre-existing, and unreadable. A push or PR that failed SHALL be recorded as delivery failed, with the error, never as delivered.

#### Scenario: A run with mixed outcomes

- **WHEN** a run delivers one unit, fails the check of another, and finds no applier for a third
- **THEN** the record and the report list all three, each with its outcome, and the delivered one with its PR link

#### Scenario: The PR can't be opened

- **WHEN** a unit's branch is pushed, but GitHub refuses to open its PR
- **THEN** the record and the report give the unit as delivery failed, with GitHub's answer, and the next run tries again

#### Scenario: A unit that fails verification

- **WHEN** a unit's change fails `go build ./...` in its verification, and its local repair fails too
- **THEN** the record and the report give the unit as verification failed, with the failed command and the repair, and no PR link

#### Scenario: A waiting unit

- **WHEN** a unit waits for two units that aren't stacked on each other
- **THEN** the record and the report give it as waiting, naming both, and a record that gives a waiting unit without them is invalid
