## ADDED Requirements

### Requirement: Cap the agent's spend over 30 days

Before each agent step, apply or repair, the run SHALL work out the agent's spend over the last 30 days from the subject's prepare records on the machine, this run's steps included, counting a step of unknown cost at its budget. When that spend plus the step's budget would pass the cap, the step SHALL NOT start, and its unit SHALL be recorded as deferred for the spend cap. When a record within the 30 days can't be read, the spend SHALL be unknown, and no agent step SHALL start. The record SHALL hold the cap and the spend read.

#### Scenario: Below the cap

- **WHEN** the agent spent $20 in the last 30 days, the cap is $50 and a step's budget is $5
- **THEN** the step starts

#### Scenario: The cap would be passed

- **WHEN** the agent spent $47 in the last 30 days, the cap is $50 and a step's budget is $5
- **THEN** the step doesn't start, the unit is deferred for the spend cap, and what needs the maintainer says so

#### Scenario: A step whose cost is unknown

- **WHEN** an earlier agent step in the window ended in an error without a cost
- **THEN** it counts at its budget, never as free

#### Scenario: An unreadable record

- **WHEN** a prepare record within the 30 days can't be read
- **THEN** no agent step starts, and what needs the maintainer says the spend couldn't be read, naming the record
