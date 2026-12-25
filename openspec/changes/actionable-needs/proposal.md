# Proposal

## Why

The issue that tells the maintainer the factory needs them can't be acted on ([#110](https://github.com/alanta/azure-egress-proxy-sdlc/issues/110)). The first `stuck` issue was "pretty much useless": it doesn't say that five security fixes were stuck or why the attempt failed, and it points to a record without a link. Even with a link, what happened is inside an artifact that has to be downloaded.

## What Changes

- **A need issue is short and can be acted on.** It says what is at stake, why, and the options, one line each with a direct link. The [design](design.md) holds each issue in full.
- **The title says what is at stake,** such as "5 security fixes for azure-egress-proxy are stuck (nuget-root)".
- **An issue about an update has a bounded table** of its packages, versions and advisories.
- **The reason comes from a fixed list.** What an earlier run no longer tells is said to be unknown.
- **The run's page shows what happened:** its reports and the agent's logs, without a download. The issue links that page, and the artifact for all files.
- **The maintainer is told when updates wait for the agent's budget.** Today such updates are only recorded as deferred, and no run raises the `spending` need. A run now raises one, with one issue for all updates that wait.

Not in this change: when the other issues are opened, left alone or closed, what identifies their needs, and the text of open issues.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `status-issue`: what a need issue says, which values it may show, and the need for updates that wait for the agent's budget, on the status issue too.
- `update-escalation`: the record says which work waits for the budget.
- `factory-hosting`: what the run's page shows, behind the same token search as the artifact.

## Impact

- **Code:** the texts in `need_issue_text.py`, and when their issues are opened and closed in `need_issues.py`; `cli.py`, `prepare/records.py` and `status_issue.py` pass on what they need: the scan record, the attempts of the run's earlier passes, and the run's address.
- **Hosting:** one step in `factory.yml` and a small script in `scripts/ci`.
- **Records:** the prepare record says that a unit, or the integration's repair, waits for the budget. The per-unit `spending` escalation, which no run raised, goes from the schema and the validator.
- **Decisions:** ADR-0003 described that escalation. Its text is rewritten.
- **Public:** issues show versions and advisory ids, as the release PR does. The run's page shows what its public artifact already holds.
- **Permissions, tools, hosts and settings:** nothing new.
