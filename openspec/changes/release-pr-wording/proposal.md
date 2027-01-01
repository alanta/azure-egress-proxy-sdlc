# Proposal

## Why

The first monthly batch, release PR #165 of 1 January 2027, showed two places where the release PR tells the maintainer the wrong things:

- **Its title** was "Update Aspire.AppHost.Sdk to 17.0.2 and 53 more". The subject's release notes are GitHub's generated list of PR titles, so that line would have told its users about a development tool and left out smokescreen 1.0, which changes how the proxy behaves. The title names the alphabetically first package, whatever it is.
- **The test steps in its comment** repeat what CI has done. Of 12 steps, CI covered 4 in full and 4 in part, such as "run `go test`". That hides the few the maintainer has to do, such as rebuilding the dev container.

## What Changes

- The title names up to four updates, the ones that matter most first: security and end-of-life updates, then major updates of packages and images, before the rest.
- The agent that reads the release notes is told which checks passed on the release PR's commit, and gives a test step only for what they don't cover.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `update-delivery`: which packages the release PR's title names.
- `major-update-notes`: what the agent gets, and which test steps it gives.

## Impact

- Code: `release.title`, `notes_agent`, its prompt `prompts/notes.md`, and `prepare/notes_comment`.
- No new tool, permission, record field or agent step.
