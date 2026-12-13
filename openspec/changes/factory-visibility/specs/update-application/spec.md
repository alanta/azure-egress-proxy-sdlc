## ADDED Requirements

### Requirement: Cap the agent's spend per run

A prepare run SHALL keep the agent's total cost within a cap, $5 unless the run says otherwise. Before each agent step, apply or repair, the run SHALL add up this run's agent cost so far, counting a step of unknown cost at the budget it was given. The step SHALL start only when at least a set minimum of the cap is left, with a budget no larger than what is left. A step that doesn't start SHALL defer its unit for the spend cap. The record SHALL hold the cap, the run's spend and the units deferred for it.

#### Scenario: The first agent step

- **WHEN** a run with the $5 cap reaches its first agent step
- **THEN** the step starts with a budget of $5

#### Scenario: Some of the cap left

- **WHEN** the run's agent steps so far cost $3.20, and the cap is $5
- **THEN** the next step starts with a budget of $1.80

#### Scenario: The cap is used up

- **WHEN** the run's agent steps so far cost $4.80, and the cap is $5
- **THEN** the next step doesn't start, its unit is deferred for the spend cap, and what needs the maintainer says so

#### Scenario: A step whose cost is unknown

- **WHEN** an earlier agent step of the run ended in an error without a cost, after being given $5
- **THEN** it counts as $5, never as free, and no further step starts
