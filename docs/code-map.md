# Code map

The modules of `src/sdlc`, by the stage of the pipeline that uses them. Each module's docstring says more.

## Scan: `sdlc scan`

- `cli` — the commands. `subject` — resolve a ref, check out a commit, run git (`commit_as` for every commit a prepare run makes, `git_blob` for a file's bytes).
- `renovate`, `native`, `osv`, `govulncheck`, `dependabot`, `lifecycle`, `coverage`, `consistency` — the sources an inventory and its candidates come from.
- `policy` — the subject's update policy. `selection` — which units to prepare, why and to which versions; `pseudo`, `gover`, `gomodver`, `scope` help it.
- `record`, `report`, `outputs` — the scan record (its one schema, `schemas/scan-record.json`, and the checks a schema can't express), its report (also how the need issues name and escape a value) and the run directory.

## Prepare: `sdlc prepare`

- `prepare/__init__` — the orchestrator: `prepare_units` builds the integration, `prepare_unit` one unit on it, which tries the applier first and decides whether a unit it didn't make goes to the agent or is left out.
- `prepare/follow` — `--follow`: the pass made again while a stage waits on GitHub, and `decide`, whether to stop after a pass.
- `progress` — the run's progress lines on standard error and in `progress.log` (`Progress`, a field of `Run`), and `safe`, which every line shown or kept passes: tokens redacted, escapes and control characters removed.
- `prepare/run` — `Run`, what a run works with (fork, tokens, budget, progress), `Pass`, what one pass of it reads (the fork, its guard, the identity, the release PR), and `_State`, the integration as it is built.
- `prepare/reasons` — outcomes, reasons and limits.
- `prepare/relocate` — where an inventory line moved to in a change, and the toolchain declarations a change is built on.
- `prepare/unit` — the agent's apply of a breaking unit the applier didn't make; check, verify, repair once, stamp, and the marker of a unit left out.
- `apply` (the generic applier), `agent` and `sandbox` (the agent's work), `agent_log` (the agent's stream: its result line, its readable log in `logs/`, its tool calls; `Run.start_agent` names the log), `check`, `footprint`, `derive`, `goimport`, `msbuild`, `gotoolchain`, `shown`, `verify`, `verify_policy`, `repair`.
- `nuget_transitive` — how a NuGet package that a lock file names but nothing declares is reached: by restore, by raising its MSBuild SDK, or by a pin; which `locked:` ids are a NuGet lock file's (`nuget_locked`); and the highest minimum lock files require of a package (`highest_minimum`), which the check and the applier share. `nuget_check` — what a NuGet unit's change may move beyond its targets, as the check works it out: that MSBuild SDK raise, the packages an SDK it raises or targets references implicitly, the central versions the raise forces, the pins it adds, and the locked targets it holds to another version than their plan, as required or superseded. `nuget_apply` — the applier's .NET commands, for `apply`: how a unit's locked NuGet targets are reached, read from the commit it is built on as the check reads it (`plan`), `dotnet restore`, which, when it fails after an MSBuild SDK raise with NU1109, raises the central versions that raise forces and restores once more; and the pins, with `dotnet add package`, of the targets the lock files still resolve below their version after that (`pin`). `nuget_lock` — a NuGet lock file, parsed as NuGet writes it, the one reader of lock files: by framework for `nuget_transitive`, by package for `check` and `nuget_check`. `semver` — the version order they and `check` share.
- `prepare/carry` — keep a found group that still holds, or carry it onto a new scanned commit.
- `integration_branch` — `sdlc/integration`: trailers, reading it back as groups, stamping, and `reusable`, whether a found group may be reused. `branch` — a step's trailers. `provenance` — who made a move in a change, read from its steps' trailers: only the applier's first step may make the moves its tooling makes. `marker` — the marker on `sdlc/<unit>`.
- `prepare/fork` — push to the fork, its CI, the PR inside the fork, the dry run, the release CI, and `releasable` with the state of each stage. `deliver` (pushes and PRs, behind `guard`), `fork_guard`, `fork_ci`, `ci`.
- `prepare/integration_repair` — one repair of a failed integration.
- `search` — the search for the unit that breaks CI, and its stages.
- `release` — the release PR. `closed` — respect a PR the maintainer closed.
- `status_issue` — the status issue on the subject: rendering it from the record, and keeping it and the need issues current (`keep`, which `Records.finish` calls once, after the last pass). `need_issues` — the needs of a record (its escalations, the release PR's CI awaiting approval, the stuck units, and what waits for the agent's budget), and when the issue on the fork about each is opened, left open or closed. `need_issue_text` — what such an issue says: its title, its body with the tables, and a need's line in the status issue, with what else it takes from the run (`Background`). `issues` — the machine account's own issues: listing them, who closed one, opening and editing; and its own comments on a PR.
- `release_notes` — the release notes of a major update (`collect`): what the publisher gave on nuget.org, the changelog that links, or the source repository's GitHub releases, and what couldn't be read.
- `notes_agent` — the read-only agent that turns one breaking unit's release notes into a few points about the subject (`explain`): its prompt, cut to fit one argument, the flags that let it only read, and the check of its answer.
- `prepare/notes_comment` — the release PR's one comment on what its breaking updates change (`keep`): when it is written, replaced or left, reading each unit's notes once per run, and its text (`render`), which shows what the agent and upstream wrote as plain text.
- `prepare/records`, `prepare_report` — the prepare record a run writes (`records.write` validates and writes it, `records.Records` each pass's of a followed run and the run's, and the attempts of earlier passes), and its report. `prepare_record` — the record's one validator, `validate_prepare_record`, of `schemas/prepare-record.json`: the checks a schema can't express, and what the builder shares with it (the diff policy, CI states, step order, `added_modules`, `agent_steps`, and `holds_tip`, whether the release PR holds the integration's tip).
- `scripts/ci/write-run-summary.py` (outside `src/sdlc`) — the reports and agent logs on the run's page, run by `factory.yml`.

## For X, read Y

- Whether a found group is kept, carried or built again: `prepare/run.py` (`_State.keepable`, `carriable`) and `integration_branch.reusable`.
- Commit identity: `prepare/run.py` (`Run.identity`), `subject.commit_as`, and `branch.IDENTITY` for the placeholder.
- What may be pushed, and where: `deliver.guard`, `fork_guard`.
- Why the integration isn't releasable, and the state of each stage: `prepare/fork.py` (`releasable`, `ci_stage`).
- Why a followed run stopped or waits: `prepare/follow.py` (`decide`).
- Spending and the agent's budget: `prepare/run.py` (`Run.spend`, `counted_runner`) and `prepare/reasons.py`.
- A field of the prepare record: `src/sdlc/schemas/prepare-record.json`, then `prepare/records.py` and `prepare_record.py`.

## Design citations

A citation such as "(integrated-release, design decision 8)" refers to `openspec/changes/archive/<date>-integrated-release/design.md`. A bare "decision N" in `prepare/` and `search.py` is integrated-release's: [design.md](../openspec/changes/archive/2026-12-18-integrated-release/design.md). "The maintainer's decision N" is item N under "Decisions the maintainer took" in the same design. The earlier per-unit design is [end-to-end-update](../openspec/changes/archive/2026-12-13-end-to-end-update/design.md).

## Not reached by a real run so far

Carrying a group (`prepare/carry.py`), the integration repair (`prepare/integration_repair.py`) and the search (`search.py`) are specified and tested on fakes, but none of the 29 prepare runs with a version 2 record up to 2026-12-18 reached them.
