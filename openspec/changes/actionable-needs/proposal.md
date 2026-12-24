# Proposal

## Why

The issue that tells the maintainer the factory needs them can't be acted on ([#110](https://github.com/alanta/azure-egress-proxy-sdlc/issues/110)). The first `stuck` issue was "pretty much useless": it doesn't say that five security fixes were stuck or why the attempt failed, and it points to a record without a link. The other categories have the same gaps.

## What Changes

- **Every need issue answers three questions:** what is at stake, why it happened, and what the maintainer can do, with a direct link for each action. This covers all five categories: `stuck`, `supply_chain`, `permissions`, `spending` and `approval`. The [design](design.md) holds each issue in full.
- **The title says what is at stake,** such as "5 security fixes for azure-egress-proxy are stuck (nuget-root)", instead of a category name.
- **An issue about an update shows its packages,** with the version on `main`, the version to go to and the advisories, in a bounded table.
- **The reason comes from a fixed list.** An issue about an earlier run's failure says what is still known, and that the rest isn't.
- **The issue links the run that made it,** when that ran on GitHub Actions, and says so when it didn't.
- **It says what closing it does,** which differs per category.

Not in this change:

- When an issue is opened, left alone or closed, and what identifies a need.
- Issues that are already open. They keep their text.
- The status issue.
- Raising the `spending` need. No run raises it yet.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `status-issue`: what a need issue says, and which values of the run's records it may show.

## Impact

- **Code:** the texts move from `need_issues.py` to a module of their own. `cli.py`, `prepare/records.py` and `status_issue.py` pass on what the texts need: the scan record, the attempts of the run's earlier passes, and the run's address.
- **Records:** no schema changes.
- **Public text:** versions and advisory ids, which the public release PR already shows.
- **Permissions, tools, hosts and settings:** nothing new.
