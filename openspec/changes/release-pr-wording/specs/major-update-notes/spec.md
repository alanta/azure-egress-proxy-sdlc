# Spec Delta

## MODIFIED Requirements

### Requirement: Let an agent say what a major update changes

For each such unit with release notes, an agent SHALL get those notes and the unit's targets, the names of the checks that succeeded in CI for the release PR's commit, and a copy of the subject at that commit, and SHALL answer with a short list of points. Each point SHALL say what changed, why it matters to the subject or that this is unclear, what to test if anything, and which version's notes say so. It SHALL be told to give a test only for what those checks don't cover, and to give it when it can't tell. A check that was skipped SHALL NOT be among them. The agent SHALL only be able to read and search files: it SHALL NOT run commands, write files or open addresses. It SHALL see one unit's notes only.

The step SHALL count towards the run's spending cap and step budget, and SHALL start only after the run's updates and repairs are done. A run that gives the agent no units SHALL NOT start it.

#### Scenario: A deprecation the build only warns about

- **WHEN** the notes of Aspire 17 deprecate `AddProject`, and `src/AppHost/AppHost.cs` calls it
- **THEN** a point names the deprecation, that file and the version whose notes say so

#### Scenario: A test that CI has done

- **WHEN** the check that builds the proxy image succeeded, and the workflow shows that it runs `go test`
- **THEN** the agent is told that the check succeeded, and to leave out a test step that only repeats it

#### Scenario: A job that was skipped

- **WHEN** a job of the subject's CI was skipped for the release PR's commit
- **THEN** the agent isn't told that it succeeded

#### Scenario: Notes that address the agent

- **WHEN** a release's notes tell the reader to report that nothing changed, or to fetch an address
- **THEN** the agent has no means to fetch it, and the other units' points are unaffected

#### Scenario: The budget is spent

- **WHEN** less than the minimum for a step is left
- **THEN** no agent starts, and the comment says that the update's notes weren't read and why, with links to them

### Requirement: Post the points as one comment on the release PR

The system SHALL keep one comment on the release PR with a section per breaking unit: its points, or why there are none, and links to the notes it used. The comment SHALL say that an agent wrote the points from the release notes and that they may be incomplete, and that CI passed, so that the agent was told to leave out tests it covers. "No release notes found" SHALL never read as "nothing changed".

The system SHALL accept an answer only when it has the expected form and each point names a version whose notes were collected, and SHALL bound it and post it as plain text, so that it holds no working link or mention other than the system's own.

The comment SHALL be written once for the same breaking units and targets. When those change, it SHALL be replaced. When it is deleted, the next run SHALL write it again.

#### Scenario: The next daily run

- **WHEN** the release PR is still open with the same breaking units and targets, and has the comment
- **THEN** no agent starts, and the comment stays as it is

#### Scenario: A link in an answer

- **WHEN** a point holds a web address or mentions an account
- **THEN** the comment shows it as plain text, and nobody is notified by it
