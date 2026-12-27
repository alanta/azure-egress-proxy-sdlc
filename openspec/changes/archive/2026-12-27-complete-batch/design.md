# Design

## Context

Both gaps come from the rehearsal in the proposal. Two things were checked before writing this:

- On the rehearsal's integration branch (`3f587d6`), the whole solution restores and builds with `Aspire.AppHost.Sdk` 17.0.2 without code changes. It gives five warnings: Aspire 17 deprecates this SDK and `AddProject`.
- Renovate's report has a `newDigest` for each pinned action's update, in version updates and in moved tags. The scan drops it today.

## Goals / Non-Goals

**Goals:** the January batch includes the Aspire AppHost and the GitHub Actions updates.

**Non-Goals:**
- Images pinned by digest: the subject has none in its Dockerfiles or workflows.
- Raising a central version that an SDK *target* forces (NU1109). Aspire 17 needs `Microsoft.Extensions.Http` 10.0.15, and the `microsoft` unit before it already brings 10.0.16. Without that, restore fails and the unit isn't delivered, which is safe.
- Moving the AppHost off the deprecated SDK. That is a change to the subject's code, for the maintainer to choose.

## Decisions

1. **The SHA comes from Renovate's lookup, as the version does.** Looking it up again when applying would add a network call and a second source that can disagree.
2. **The SHA is its own field, `digest`, on candidates and targets, and only pinned actions have it.** Putting it in `version` would lose the version for the comment and the report. It joins the fields that identify a target, because `v7` to `v7` would otherwise match every earlier attempt at that tag.
3. **The check reuses the existing rule for which packages an SDK sets** (`_Lock.implicit`): locked as `Direct` at the SDK's version, with no declaration naming them. Only disappearing is new, and only for an SDK that is itself a target. New packages already pass as transitive changes or fail as today; the rehearsal needed no more.
4. **Aspire's usage data and update check are switched off in the sandbox image,** not allowed through its proxy. Aspire 17's build runs the Aspire CLI, which contacted Application Insights, `169.254.169.254` and NuGet's search service. The first rerun held the update for that, as `update-escalation` says it should. Neither is needed to build, and with Aspire's own two settings nothing is refused.

## Risks / Trade-offs

- **A moved major tag has no release date,** so the minimum age of 7 days can't protect against a tag that was just hijacked. The selection already accepts candidates of unknown age and marks them so. Every change under `.github/` is marked "needs review", and the maintainer merges.
- **CI doesn't start the AppHost,** so a green run doesn't show that Aspire 17 works locally. The unit is breaking, so the release PR asks for review.
