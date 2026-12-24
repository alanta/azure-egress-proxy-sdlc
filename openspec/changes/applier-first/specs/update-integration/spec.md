# Spec Delta

## MODIFIED Requirements

### Requirement: Integrate the units one by one

Each run SHALL build `sdlc/integration` on the fork as the scanned commit with each candidate unit's change on top, in the selection's order. The candidates SHALL be the selected units, minus those closed by the maintainer, those with a marker for the same scanned commit, targets and reasons, routine units without an applier, and units that need the agent and that the run can't give it. Each change SHALL be made, checked and verified on the integration's state so far, and SHALL join the branch only when it passes.

#### Scenario: Two units in order

- **WHEN** a run's candidates are `go-proxy` and then `gomod-minor-patch`, and both pass their check and verification
- **THEN** the branch is the scanned commit, then `go-proxy`'s change, then `gomod-minor-patch`'s change built on it

#### Scenario: A unit with a marker

- **WHEN** `gomod-minor-patch` has a marker for the scanned commit with the same targets and reasons
- **THEN** it isn't attempted, and it is recorded as already attempted
