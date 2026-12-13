## ADDED Requirements

### Requirement: Say what needs the maintainer, and only that

Each run SHALL derive from its prepare record alone, deterministically, the list of what waits on the maintainer, holding only these items: CI that awaits the maintainer's approval; PRs whose CI passed, to merge; PRs whose CI passed and whose unit is breaking or marked for review, to review; PRs whose CI passed and whose change adds a dependency the base doesn't have, to review; access the run was denied and hosts the proxy refused the agent, to fix; and agent steps not started for the spend cap, or because the spend couldn't be read. A PR SHALL be one item, of the first kind that applies in that order, naming every unit it holds. The terminal SHALL show the list at the end of the run, and the report SHALL show it right after its summary. An empty list SHALL say that nothing needs the maintainer.

#### Scenario: CI awaits approval

- **WHEN** a unit's CI is pending because it awaits approval
- **THEN** the list names its PR and says to approve its runs

#### Scenario: A breaking change goes green

- **WHEN** a breaking unit's CI passed
- **THEN** the list names its PR as a breaking change to review, and not also as one to merge

#### Scenario: A change adds a dependency

- **WHEN** a unit's CI passed and its check lists a transitive dependency the base didn't have
- **THEN** the list names its PR as adding a dependency to review

#### Scenario: A push denied for permission

- **WHEN** a push was refused with 403
- **THEN** the list says to fix the token or permission for the push

#### Scenario: Nothing waits

- **WHEN** every unit's CI is pending without awaiting approval, and no other item applies
- **THEN** the list says nothing needs the maintainer

### Requirement: Show what the factory holds apart

Each run SHALL derive, from its prepare record alone, the units and PRs the factory holds without asking anything: CI failed after its repair, no applier yet, already attempted, apply or check failed, delivery failed without denied access, PRs not closed, units deferred for the agent limit, units held out of an integration branch, and CI that is pending, not started or unknown. They SHALL be shown, each with its outcome in fixed text, apart from what needs the maintainer, and SHALL NOT be listed as needing the maintainer.

#### Scenario: A unit without an applier

- **WHEN** a unit's outcome is no applier yet
- **THEN** it is shown under what the factory holds, and not under what needs the maintainer

#### Scenario: CI failed after the repair

- **WHEN** a unit's CI failed after its one repair
- **THEN** it is shown under what the factory holds, with its PR

### Requirement: Give CI a moment to start

For a head pushed in this run, the run SHALL wait for GitHub to start CI on it, at most 60 seconds after the push, before reading its CI. When no check suite exists by then, its CI state SHALL be not started, saying so, and the unit's outcome checks pending; it SHALL NOT be unknown, and SHALL NOT be repaired. A head pushed in an earlier run SHALL be read without waiting.

#### Scenario: CI starts within the wait

- **WHEN** a check suite appears on a freshly pushed head after 20 seconds
- **THEN** the run reads CI then, and records the state it finds

#### Scenario: Nothing starts

- **WHEN** no check suite appears on a freshly pushed head within 60 seconds
- **THEN** the unit's CI state is not started, its outcome is checks pending, and the next run reads it again

### Requirement: Keep the report short

The report SHALL start with its summary, what needs the maintainer and what the factory holds, then give one table row per unit with its outcome, PR, CI state and review mark, then each unit's details with its decisions. A unit's check SHALL give the count of dependencies compared, the targets and the dependencies that changed, never every dependency compared; long lists of transitive changes and changed paths SHALL be cut, saying how many more the record holds. The full detail SHALL stay in the prepare record. A PR body SHALL give its check the same way.

#### Scenario: A unit that compared 836 dependencies

- **WHEN** a unit's check compared 836 dependencies, two of which are its targets
- **THEN** the report's check line says 836 were compared and names the two targets, and the record still lists all 836

#### Scenario: Many transitive changes

- **WHEN** a unit's check lists 120 transitive changes
- **THEN** the report shows the first of them and says how many more the record holds
