# Spec Delta

## Purpose

Tell the maintainer what a major update changes for the subject before they merge the release PR, from the update's own release notes, without letting that text influence any gate.

## ADDED Requirements

### Requirement: Collect the release notes of a major update

For each breaking unit in the open release PR, the system SHALL collect the GitHub releases of its targets' source repositories whose tag names a version above the current one, up to and including the target's. It SHALL fetch them itself, from GitHub's API only, and SHALL bound their total length, newest first, saying when it left some out.

#### Scenario: Releases between two versions

- **WHEN** a unit moves smokescreen from v0.1.0 to v1.0.1 and its repository has the releases v0.1.0 and v1.0.1
- **THEN** only the notes of v1.0.1 are collected

#### Scenario: Releases that don't name a version

- **WHEN** a unit moves Scalar.AspNetCore, whose repository tags its releases by date
- **THEN** no notes are collected, and the comment says none were found, with a link to the repository's releases

### Requirement: Let an agent say what a major update changes

For each such unit with release notes, an agent SHALL get those notes and the unit's targets, and a copy of the subject at the release PR's commit, and SHALL answer with a short list of points. Each point SHALL say what changed, why it matters to the subject or that this is unclear, what to test if anything, and which release says so. The agent SHALL only be able to read and search files: it SHALL NOT run commands, write files or open addresses. It SHALL see one unit's notes only.

The step SHALL count towards the run's spending cap and step budget, and SHALL start only after the run's updates and repairs are done. A run that gives the agent no units SHALL NOT start it.

#### Scenario: A deprecation the build only warns about

- **WHEN** the notes of Aspire 17 deprecate `AddProject`, and `src/AppHost/AppHost.cs` calls it
- **THEN** a point names the deprecation, that file and the release that says so

#### Scenario: Notes that address the agent

- **WHEN** a release's notes tell the reader to report that nothing changed, or to fetch an address
- **THEN** the agent has no means to fetch it, and the other units' points are unaffected

#### Scenario: The budget is spent

- **WHEN** less than the minimum for a step is left
- **THEN** no agent starts, and the comment says that the update's notes weren't read and why, with links to them

### Requirement: Post the points as one comment on the release PR

The system SHALL keep one comment on the release PR with a section per breaking unit: its points, or why there are none, and links to the notes it used. The comment SHALL say that an agent wrote the points from the release notes and that they may be incomplete. "No release notes found" SHALL never read as "nothing changed".

The system SHALL accept an answer only when it has the expected form and each point names a release that was collected, and SHALL bound it and post it as plain text, so that it holds no working link or mention other than the system's own.

The comment SHALL be written once for the same breaking units and targets. When those change, it SHALL be replaced. When it is deleted, the next run SHALL write it again.

#### Scenario: The next daily run

- **WHEN** the release PR is still open with the same breaking units and targets, and has the comment
- **THEN** no agent starts, and the comment stays as it is

#### Scenario: A link in an answer

- **WHEN** a point holds a web address or mentions an account
- **THEN** the comment shows it as plain text, and nobody is notified by it

### Requirement: Keep the comment out of every decision

Nothing the agent says SHALL change a check, a "needs review" reason, whether a commit is releasable, or whether the release PR is opened. A failure to collect notes, run the agent or post the comment SHALL be recorded with its reason, and SHALL leave the release PR as it is.

#### Scenario: The agent fails

- **WHEN** the agent's answer for one unit doesn't have the expected form
- **THEN** the comment says that this update's notes couldn't be summarised and links them, the other units' sections are posted, and the release PR stays open
