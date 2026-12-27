# Spec Delta

## ADDED Requirements

### Requirement: Record the commit of a pinned action's candidate

For a GitHub action pinned by commit SHA, the scan SHALL record with each candidate the commit SHA that the lookup gives for its version, and selection SHALL carry it into the unit's target.

#### Scenario: A newer version

- **WHEN** a workflow uses `docker/setup-qemu-action@1f40c72289eff860ee54a304f1438e3cff362e0a # v4.3.0` and the lookup finds v4.4.0
- **THEN** the candidate has version v4.4.0 and the commit SHA of v4.4.0

#### Scenario: A major tag that moved

- **WHEN** a workflow pins an action with the comment `# v7`, and the tag v7 now names another commit
- **THEN** the candidate has version v7 and the new commit SHA
