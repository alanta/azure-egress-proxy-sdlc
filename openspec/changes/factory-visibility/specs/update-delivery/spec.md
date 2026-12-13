## ADDED Requirements

### Requirement: Say what needs the maintainer

Each run SHALL derive from its prepare record alone, deterministically, the list of what waits on the maintainer: CI that awaits approval, PRs whose CI passed and await review, PRs whose CI failed after their one repair, units to do by hand, units whose apply or check failed, deliveries that failed, and PRs not closed whose state the run couldn't establish. The terminal SHALL show it at the end of the run, and the report SHALL show it right after its summary. An empty list SHALL say that nothing needs the maintainer.

#### Scenario: CI awaits approval

- **WHEN** a unit's CI is pending because it awaits approval
- **THEN** the list names its PR and says to approve its runs, then run again

#### Scenario: A unit without an applier

- **WHEN** a unit's outcome is no applier yet
- **THEN** the list names the unit and its targets, and says to update it by hand

#### Scenario: Nothing waits

- **WHEN** every unit's CI is pending without awaiting approval, and no other item applies
- **THEN** the list says nothing needs the maintainer

### Requirement: Keep the report short

The report SHALL start with its summary and what needs the maintainer, then give one table row per unit with its outcome, PR, CI state and review mark, then each unit's details. A unit's check SHALL give the count of dependencies compared, the targets and the dependencies that changed, never every dependency compared; long lists of transitive changes and changed paths SHALL be cut, saying how many more the record holds. The full detail SHALL stay in the prepare record. A PR body SHALL give its check the same way.

#### Scenario: A unit that compared 836 dependencies

- **WHEN** a unit's check compared 836 dependencies, two of which are its targets
- **THEN** the report's check line says 836 were compared and names the two targets, and the record still lists all 836

#### Scenario: Many transitive changes

- **WHEN** a unit's check lists 120 transitive changes
- **THEN** the report shows the first of them and says how many more the record holds
