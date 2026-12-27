# Proposal

## Why

The rehearsal of the January batch on the scratch repository (26 December 2026, commit `c32ae70`) delivered 14 of 18 updates at no agent cost. Two of the four that were left out would also be missing from the real batch on 1 January, and from later ones:

- **`nuget-aspire.apphost.sdk`** (13.6.5 to 17.0.2) failed the factory's own check. Raising the SDK moves `Aspire.Hosting.AppHost` in the lock file and removes two packages that Aspire 17 no longer uses. The check calls these unrelated changes. It lets such packages follow an SDK only when the unit targets the packages, not when it targets the SDK itself. A minor Aspire update would fail the same way, and take the whole `microsoft` group with it.
- **`actions-minor-patch`** has no applier. The subject pins its actions by commit SHA, and one such pin stops the group, so no action is ever updated.

## What Changes

- When a unit targets an MSBuild SDK, the check lets the packages that SDK sets follow it to its new version, or disappear with it.
- The scan records the commit SHA of an action's candidate, which Renovate already looks up. The applier writes that SHA and the version comment, and the check requires both.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `dependency-scan`: a candidate for an action pinned by commit SHA carries the new SHA.
- `update-application`: the check accepts what an SDK target sets, and the applier updates actions pinned by commit SHA.

## Impact

- Code: `renovate`, `selection`, `apply`, `nuget_check` and `check`, the target fields in `prepare_record`, and both record schemas.
- No new tool, permission or agent work.
