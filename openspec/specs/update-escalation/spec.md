# update-escalation Specification

## Purpose
Update escalation decides, deterministically and from what the run observed, which items need the maintainer under the escalation policy of ADR-0003, holds them out of the release, and lists them, so that the factory decides everything else on its own.

## Requirements

### Requirement: Raise escalations from observed facts only

Each run SHALL derive its escalations from the prepare record alone, each with its category (supply chain, permissions or review), what it concerns (a unit or a setting), the reason and the evidence. An escalation SHALL be raised only from facts the system's code observed, and never from agent or upstream text. The same record SHALL always give the same escalations.

#### Scenario: Two runs with the same record

- **WHEN** the escalations are derived twice from the same prepare record
- **THEN** both give the same items in the same order

#### Scenario: The agent asks for the maintainer

- **WHEN** the agent's output says a change needs the maintainer's approval
- **THEN** no escalation is raised from it

### Requirement: Hold a unit whose work reached for a refused host

A unit SHALL be held, as a supply chain escalation, when the sandbox proxy refused a host during its agent step or verification. A held unit SHALL NOT join the integration, and SHALL get a marker that says it is held, so that later runs for the same scanned commit, targets and reasons don't attempt it and keep listing it. When the sandbox proxy's log can't be read, the hosts it refused SHALL be unknown, never taken as none: the unit SHALL NOT join the integration in this run, and SHALL get no marker, so that a later run tries again.

A change that adds a declaration of a dependency, image or action fails its check, as `update-application` says, and is left out with a marker as check failed, not held. A module that asks for a Go release the check didn't accept leaves the unit's verification unknown, as `update-verification` says.

#### Scenario: The agent adds a package

- **WHEN** the check names a `PackageReference` as added by a unit's change
- **THEN** the unit is left out as check failed, naming the package, with a marker, no escalation is raised, and the release goes on without it

#### Scenario: A refused host

- **WHEN** the sandbox proxy refused `dl.example.org` during a unit's verification
- **THEN** the unit is held as supply chain, naming the host

#### Scenario: The proxy's log can't be read

- **WHEN** the sandbox proxy's log couldn't be read after a unit's agent step
- **THEN** the hosts it refused are recorded as unknown, the agent gets no further step for the unit, and the unit doesn't join the integration in this run, gets no marker and no escalation, even when the step's change was refused, and is recorded as refused hosts unknown, with the reason, so that the next run tries it again

### Requirement: Stop pushing on a permissions problem

A permissions escalation SHALL be raised, and nothing SHALL be pushed to the fork in the run once it is found, when the fork's guard check fails or a setting can't be read, or when the machine account token's scopes differ from the expected ones. The escalation SHALL name the setting or scope.

#### Scenario: A broader token

- **WHEN** GitHub reports the machine token's scopes as `repo, workflow, admin:org`
- **THEN** nothing is pushed, and a permissions escalation names the token's scopes and `admin:org`

### Requirement: Show breaking and functional changes for review

Each "needs review" reason of a unit in the integration SHALL be a review escalation: a breaking unit, an agent's change, a Go directive raise, a pseudo-version target, a target Go's version selection raised past its plan, a path the diff policy flags, and modules added transitively. Such a unit SHALL stay in the integration and the release, and the release PR's body SHALL open with the reasons under "Needs review".

A module that a change adds transitively (a new `// indirect` requirement, a new go.sum module, a new transitive lock-file package) SHALL NOT hold the unit. Each unit that adds such modules SHALL give one review item, with the count of distinct modules, a module counted once per ecosystem and name, and their names as evidence. The release PR's body SHALL list them under "Review: supply chain", one line per unit with the count and the names.

#### Scenario: A module comes along transitively

- **WHEN** `gomod-minor-patch`'s `go mod tidy` adds `golang.org/x/sync` as a new `// indirect` requirement and to `go.sum`
- **THEN** the unit isn't held and joins the integration, one review item names `golang.org/x/sync` with a count of 1, and the release PR's body lists it under "Review: supply chain" on `gomod-minor-patch`'s line

#### Scenario: A lifecycle move

- **WHEN** `go-proxy` joins the integration with the lifecycle reason, applied by the agent
- **THEN** it stays in the release, the release PR's body opens with them under "Needs review", and lists the breaking unit and the agent's change as reasons

### Requirement: Defer agent work above the spending cap

The run's agent spending SHALL be the sum of the cost of its agent steps so far, and what is left SHALL be the cap minus that. The cap SHALL be $5 per run, and the step budget $1.50. An agent step SHALL start only when at least $0.50 is left, with a budget of the smaller of the step budget and what is left. Once no step can start, each unit that still needs the agent, and a repair of the integration that is due, SHALL be deferred for this run, without a marker or an escalation, and the record SHALL say in a field of its own that it waits for the budget. In a followed run, the record of a later pass SHALL keep saying so for a unit that this pass left out without a result: deferred, with its verification or proxy refusals unknown, or left alone for a closed PR whose closer or targets couldn't be read. Work that a limit on agent units puts off SHALL NOT be said to wait for the budget. The `status-issue` capability says how the maintainer is told. A step whose cost can't be read SHALL make spending unknown, and no further agent step SHALL start. The record SHALL name the cap, the step budget, the minimum and the spending.

#### Scenario: Less than a step's budget is left

- **WHEN** the run's agent steps so far cost $1.50, $1.50 and $1.40, and `gomod-minor-patch`'s verification then fails and would need a repair
- **THEN** the repair gets a budget of $0.60

#### Scenario: Too little is left

- **WHEN** the run's agent steps so far cost $4.60, and a breaking unit the applier has no plan for comes next
- **THEN** no agent step starts, and the unit is deferred for this run, recorded as waiting for the budget, without a marker or an escalation

#### Scenario: A step's budget

- **WHEN** nothing has been spent, and the agent applies or repairs a unit
- **THEN** its budget is $1.50

#### Scenario: Routine units go on

- **WHEN** the cap is reached, and a routine unit comes next
- **THEN** the routine unit is applied, checked and verified as usual

#### Scenario: The agent may take no more units

- **WHEN** the run has given the agent as many units as it may, and another unit needs it
- **THEN** the unit is deferred, and isn't recorded as waiting for the budget

### Requirement: List what needs the maintainer

The prepare record and its report SHALL list every escalation in a "Needs the maintainer" section, by category, with what is held. The release PR's body SHALL name the held units. The list SHALL be the input for the maintainer's status issue. The system SHALL NOT resolve an escalation itself; an item SHALL be listed until the inputs that raised it change.

#### Scenario: A held unit in a later run

- **WHEN** a unit was held as supply chain, and the next run has the same scanned commit, targets and reasons
- **THEN** it is listed again as held, and isn't attempted
