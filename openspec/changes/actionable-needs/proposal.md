# Proposal

## Why

The issue that tells the maintainer the factory needs them can't be acted on ([#110](https://github.com/alanta/azure-egress-proxy-sdlc/issues/110)). The first `stuck` issue was "pretty much useless": it doesn't say that five security fixes were stuck or why the attempt failed, and it points to a record without a link. Even with a link, what happened is inside an artifact that has to be downloaded.

## What Changes

- **A need issue is short and can be acted on.** It says what is at stake, why, and the options, one line each with a direct link. The [design](design.md) holds each issue in full.
- **The title says what is at stake,** such as "5 security fixes for azure-egress-proxy are stuck (nuget-root)".
- **An issue about an update has a bounded table** of its packages, versions and advisories.
- **The reason comes from a fixed list.** What an earlier run no longer tells is said to be unknown.
- **The run's page shows what happened:** its reports and the agent's logs, without a download. The issue links that page, and the artifact for all files.
- **Proposal: no need issue for `spending`.** No run raises that need.

Not in this change: when an issue is opened, left alone or closed, what identifies a need, the text of open issues, and the status issue.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `status-issue`: what a need issue says, which values it may show, and which needs get one.
- `factory-hosting`: what the run's page shows, behind the same token search as the artifact.

## Impact

- **Code:** the texts in `need_issues.py`; `cli.py`, `prepare/records.py` and `status_issue.py` pass on what they need: the scan record, the attempts of the run's earlier passes, and the run's address.
- **Hosting:** one step in `factory.yml` and a small script in `scripts/ci`.
- **Records:** no schema changes.
- **Public:** issues show versions and advisory ids, as the release PR does. The run's page shows what its public artifact already holds.
- **Permissions, tools, hosts and settings:** nothing new.
