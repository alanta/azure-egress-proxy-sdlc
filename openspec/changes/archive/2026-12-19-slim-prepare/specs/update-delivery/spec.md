## MODIFIED Requirements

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
