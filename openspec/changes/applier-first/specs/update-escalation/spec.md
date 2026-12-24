# Spec Delta

## MODIFIED Requirements

### Requirement: Defer agent work above the spending cap

The run's agent spending SHALL be the sum of the cost of its agent steps so far, and what is left SHALL be the cap minus that. The cap SHALL be $5 per run, and the step budget $1.50. An agent step SHALL start only when at least $0.50 is left, with a budget of the smaller of the step budget and what is left. Once no step can start, each unit that still needs the agent SHALL be deferred for this run, without a marker or an escalation, saying why. A step whose cost can't be read SHALL make spending unknown, and no further agent step SHALL start. The record SHALL name the cap, the step budget, the minimum and the spending.

#### Scenario: Less than a step's budget is left

- **WHEN** the run's agent steps so far cost $1.50, $1.50 and $1.40, and `gomod-minor-patch`'s verification then fails and would need a repair
- **THEN** the repair gets a budget of $0.60

#### Scenario: Too little is left

- **WHEN** the run's agent steps so far cost $4.60, and a breaking unit the applier has no plan for comes next
- **THEN** no agent step starts, and the unit is deferred for this run, saying why, without a marker or an escalation

#### Scenario: A step's budget

- **WHEN** nothing has been spent, and the agent applies or repairs a unit
- **THEN** its budget is $1.50

#### Scenario: Routine units go on

- **WHEN** the cap is reached, and a routine unit comes next
- **THEN** the routine unit is applied, checked and verified as usual
