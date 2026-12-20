# Proposal

## Why

The integrated release works end to end (ADR-0004), but a watched change is slow to follow and hard to see:

- **A release takes four or five runs.** Each run stops at the first stage that waits on GitHub: the fork's CI, the release dry run, then the release PR. Whoever watches a change starts the run again by hand after each wait.
- **While it runs, the terminal shows nothing until a unit is done,** which with the agent is up to 45 minutes. The agent's work can only be watched with `podman logs` on its sandbox container, and none of it is kept: only its final JSON result.
- **The maintainer has no single place on GitHub** that says what the factory last did, where the release PR stands, and what waits on them. [ADR-0003](../../../docs/adr/ADR-0003-escalation-policy.md) names a status issue on the subject as that channel, to be designed here.
- **The record's versions are tangled, and nothing reads the old ones.** `prepare_record` (v1) and `prepare_record_v2` import each other, and adding a third version beside them would add a third validator of the same size (architecture review on [#83](https://github.com/alanta/azure-egress-proxy-sdlc/issues/83), proposal 5). No record is stored outside the run that wrote it, so an old record has no reader.

The project now builds a thin real loop first and lets runs show what to add (AGENTS.md, "Planning with OpenSpec"). This change is that thin loop for visibility: one watched run, readable while it goes, and one place on GitHub that says where things stand.

## What Changes

- **`sdlc prepare --follow`.** One run waits on each GitHub stage and carries on, until the release PR is opened, updated or kept and its CI on the subject is known (passed, failed, unknown, or pending at the time limit or awaiting approval), or an earlier stage fails, is unknown, or the time limit (`--follow-timeout`) passes. It re-runs the existing pass on the same checkout and scan; each pass writes its own record, and the last is the run's. Without `--follow` a run behaves as today. To make that a small outer loop, `releasable()` returns structured stage states besides its text, `Run` separates what holds for the whole run from what one pass reads, and the loop takes an injected clock and sleep.
- **Live progress.** A prepare prints one line per step to standard error, `HH:MM:SSZ <unit>: <what>`, and appends it to `progress.log` in the run directory, tokens redacted and control characters removed. Standard output is unchanged.
- **The agent's console log.** Claude Code runs with stream output, read line by line. Each agent run writes a readable `.log` in the run directory that `tail -f` follows, redacted and stripped of control sequences, and the record counts its tool calls by tool. The result is still read only from the stream's final result event, against the same strict schema.
- **A status issue on the subject.** At the end of each prepare, the machine account keeps one issue current: the last run, the release PR's state, and what needs the maintainer, rendered only from enumerated fields of the record. A status issue the maintainer closed is left closed. `--no-status-issue` skips it for a run.
- **An issue on the fork per new blocking need.** When something new blocks until the maintainer acts, such as a unit held for supply chain or the release PR's CI awaiting approval, the factory opens one issue on its fork that mentions the maintainer, so GitHub notifies them; one per need, never reopened or recreated while one is open or the maintainer closed it, and closed by the factory when the need is gone. The status issue links it.
- **One prepare record schema, with one owner.** The record has one schema, `schemas/prepare-record.json`, which changes with the code, and one module, `prepare_record.py`, that owns its validator and the helpers the builder and report use. The earlier versions, their validators and the report's code for them are deleted, and the import cycle goes with them. Old records are not read. A versioned history starts once records are stored outside a run.

### Deferred

Each of these was in the earlier plan; none is needed for the loop above, and a run will show whether it is worth adding.

- **A static HTML dashboard of the run history:** there are too few runs yet for trends; `prepare.json` per run holds the data when there are.
- **A decision trace in the record:** the status issue needs only outcomes and escalations, which the record already holds.
- **The agent's raw stream, prompt and proxy log as files, and excerpts of command and CI output:** the readable log covers "watch the agent"; the rest is for after-the-fact diagnosis, to add when a run needs it.
- **Step timings in the record:** the progress lines carry times; recording them is for comparing runs, which waits for the dashboard.
- **The state of every machine-account PR per run, and time to merge:** measurement for the dashboard.
- **A bounded wait for CI to start inside a pass:** `--follow` waits between passes instead.
- **A shorter `prepare.md` ([#65](https://github.com/alanta/azure-egress-proxy-sdlc/issues/65)):** independent of this loop; its own change.
- **"What needs you" as a new list:** ADR-0003's escalations already are that list; the status issue renders them.
- **A per-run spend cap:** `integrated-release` added it.

## Capabilities

### New Capabilities

- `run-progress`: what a prepare shows while it runs, on the terminal and in files in its run directory, the agent's work included.
- `status-issue`: the issue on the subject that the machine account keeps current with each run's state, and the issues on the fork that tell the maintainer about each new need that blocks until they act.

### Modified Capabilities

- `update-delivery`: a prepare can follow the integration through GitHub's stages in one run, and the prepare record has one schema that changes with the code.

## Impact

- **Code:** a new `prepare/follow.py` (the outer loop), `progress.py` (the reporter and the safe-line function), `agent_log.py` (reading and rendering the agent's stream), and `status_issue.py`. `prepare_record.py` becomes the record's one validator, and the earlier versions' modules, schemas and fixtures are deleted. `prepare/fork.releasable` returns stage states; `prepare/run.Run` splits into whole-run and per-pass state; `sandbox` hands the agent's output on line by line; `agent.command` asks for stream output. `docs/code-map.md` names each.
- **Record:** the prepare record gains `follow`, the stage states under `releasable`, the agent step's `log` and `tool_calls`, `status_issue` and `needs`. Its one schema changes in place, and `schema_version` stays in the record as a marker.
- **CLI:** `--follow`, `--follow-timeout` and `--no-status-issue`. `build_parser` and `cli.prepare` grow by the lines the options take; their size-baseline entries are raised with a why.
- **GitHub:** with `--follow`, one run reads the fork's CI and dispatches the dry run as several runs do today: the same calls, no new writes. The status issue is a new kind of write: the machine account opens and edits one issue on the subject (and on the scratch repository for scratch runs). Its classic token's `repo` scope already allows that, so no scope changes; the maintainer decided it, and the README's list of what the write credential does gains it. The need issues are written on the machine account's own fork, which needs issues enabled there once (a setup step, no new scope); the fork guard accepts that and still refuses everything it refuses today.
- **Disk:** an agent log per agent run in the gitignored run directory, capped at 20 MB.
- **Docs:** `docs/running-a-prepare.md` (`--follow`, the progress lines, the agent log, the status issue), `docs/code-map.md`, the fork setup step that enables issues, and the README's decision on the write credential.
