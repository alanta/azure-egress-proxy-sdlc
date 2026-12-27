# Proposal

## Why

The factory makes most major updates by changing the version, and accepts them when they build and CI passes. Nobody reads the release notes: the release PR only says "a breaking update". The January rehearsal (26 December 2026) put a major of smokescreen, the core of the proxy, in the release PR that way. Its Aspire 17 update builds too, but deprecates the way the subject's AppHost is set up, and CI never starts the AppHost.

A build doesn't show changed behaviour or deprecations. The maintainer has to find those before merging, for several packages at once.

## What Changes

- When the release PR is open, an agent reads the release notes of each major update in it, looks up how the subject uses the package, and says what to look at.
- The factory posts that as one comment on the release PR, with links to the notes. It says so when an update has no release notes it can find.
- The comment only informs. It changes no gate, and a failure to write it doesn't hold up the release PR.

## Capabilities

### New Capabilities

- `major-update-notes`: what the maintainer is told about the major updates in a release PR, and how the agent that writes it is contained.

### Modified Capabilities

- `dependency-scan`: the inventory names a dependency's source repository on GitHub.

## Impact

- Code: `renovate` and the scan record, a new module for the release notes and the comment, the agent's command line and a prompt, the prepare record and its report.
- The machine account also comments on its own release PR. Its token already allows that.
- Agent spending: at most one step per major update that has release notes, from the same $5 cap.
