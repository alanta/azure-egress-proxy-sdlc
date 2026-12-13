# Proposal

## Why

The prepare run works end to end, but what it does is hard to see, and what it keeps isn't enough to fix it or improve it:

- **While it runs,** the terminal shows nothing until a unit is done, and the agent's work can only be watched with `podman logs` on its sandbox container.
- **After a failure,** the evidence is gone. Only the agent's final JSON is kept, so the first runs on the subject couldn't show why the agent never ran `go build`. The CI logs a repair read and the output of the applier's commands are dropped. No step has a time. The first read of a fresh PR's CI always records `checks_unknown`, because CI is read right after the PR is opened, before GitHub has started anything.
- **Why a unit was selected, skipped, deferred or held** is spread over the scan record, the prepare record and the code.
- **Across runs,** nothing shows how the factory does: whether repairs work, what the agent costs per outcome, what fails most, or whether its PRs get merged and how fast. Merges aren't recorded at all.
- **`prepare.md` is 250 to 380 KB,** because each unit's check lists every compared dependency ([#65](https://github.com/alanta/azure-egress-proxy-sdlc/issues/65)), so what needs the maintainer is buried.
- **The maintainer has no single place** that says what the factory did and what waits on them. The maintainer wants to be involved only for new tools or supply chain, permissions and tokens, breaking or functional changes, and agent spend above a cap, plus what only they can do (approving CI, merging). Everything else the factory decides and records.

It builds on `end-to-end-update`, which adds the prepare run, its record and its report.

## What Changes

- **Live progress.** A prepare prints one plain line per step as it starts, naming the unit and what the step is for (for example `lifecycle-go-1.25: agent applying Go 1.25 to 1.27.5`), and writes the same lines to `progress.log` in the run directory.
- **Agent logs, readable and raw.** Claude Code runs with its stream output. Each agent run keeps its stream as it came (`.jsonl`, redacted) and rendered as readable lines (`.log`) that can be followed with `tail -f`, plus the prompt it was given and the proxy's log. The record counts the agent's tool calls by tool. Nothing in these files is read back by the system.
- **Evidence kept for diagnosis.** Every step's start and duration go into the record. The CI logs read for a repair, the applier's command output and, once `green-update-prs` adds it, the local verification's output are kept as redacted, size-capped excerpts in the run directory, named by the record.
- **A decision trace.** The record lists, per unit, each decision the run took about it and why, from the scan's selection to the delivery, in one place. The report shows it per unit.
- **CI read after a short wait.** After a push, the run waits up to 60 seconds for GitHub to start CI before it reads it. A head on which nothing has started by then is `not_started`, a pending state that says so, not `unknown`.
- **PR states per run.** Each run records the state of every PR the machine account opened on the subject (open, closed or merged, with times), so merges and time to merge can be measured.
- **An agent spend cap of $5 per run,** as the maintainer decided. Each agent step gets at most what is left of it, and no step starts when too little is left. The units wait, and the maintainer is told.
- **What needs you, by the autonomy policy.** One deterministic list, derived from the prepare record, holding only: CI to approve, green PRs to merge, breaking or functional changes to review, changes that add a dependency, permission and token failures, and the spend cap. Everything else the factory holds is shown apart, as information, not as a request. The terminal ends with the list, the report starts with it, and the status issue shows it.
- **A short `prepare.md`** (#65). The summary and "What needs you" come first, then one table row per unit, then each unit's details with its decisions and its check given as counts and the dependencies that changed. The full detail stays in `prepare.json`. PR bodies use the same short check, so every open PR's body changes once.
- **A status issue on the subject.** One issue, opened and kept up to date by the machine account at the end of every prepare run, like Renovate's dependency dashboard. It is the escalation channel: what needs you, what the factory holds, each unit, and, when the record has one, the integration branch, its units held out and the release PR. A comment is added only when a new item needs the maintainer. It is found again by its author and a hidden marker, rendered only from enumerated fields of the record, and sanitised like PR bodies, so it mentions no one and quotes no upstream or agent text. A status issue the maintainer closed is left closed.
- **A run history dashboard.** `sdlc dashboard` builds one static HTML file from the prepare records under `runs/`: outcomes, cost, CI, PRs, merges and time to merge, and a section that points at improvement areas (repair success, cost per outcome, the most common failure and refusal reasons, the slowest steps). It is local only, with no script and nothing loaded from the network.
- **The prepare record** gains a schema version with all of the above; the dashboard reads every version.

## Capabilities

### New Capabilities

- `run-progress`: what a run shows while it runs, on the terminal and in log files in its run directory, the agent's work included.
- `run-evidence`: what a run keeps for diagnosis after the fact: step timings, the decision trace, the agent's raw stream and prompt, tool call counts, kept log excerpts, and the state of the machine account's PRs.
- `status-issue`: the issue on the subject that the machine account keeps up to date with each run's state, and through which it escalates to the maintainer.
- `run-dashboard`: a local, static page of the history of prepare runs and of where the factory can improve.

### Modified Capabilities

- `update-delivery` (added by `end-to-end-update`): what needs the maintainer follows the autonomy policy; the report and the terminal show it first; the report gives a unit's check as counts and changes; CI is read after a bounded wait.
- `update-application` (added by `end-to-end-update`): agent steps respect a spend cap per run.

## Impact

- **Code:** a progress reporter that also times the steps; the sandbox runner reads Claude Code's stream line by line; an evidence module for kept files and the decision trace; `ci` waits for CI to start; a PR state reader; a per-run spend cap before each agent step; new modules for what needs you, the status issue and the dashboard; `prepare_report.py` and `deliver.body` render the short check; the CLI gets `sdlc dashboard`, `--no-status-issue` and `--agent-spend-cap`.
- **Record:** a new prepare record schema version. `green-update-prs` also bumps it; whichever change lands second takes the next number and carries the other's fields. Older records stay readable by the dashboard.
- **GitHub:** the machine account opens, edits and comments on one issue on the subject (and on the scratch repository for scratch runs). Its classic token already allows it; this is a new use of it. The PR states are read with the scan's read-only token. The subject must have issues enabled, which it has.
- **Disk:** a run directory keeps more: the agent's raw stream (up to 50 MB per agent run) and excerpts (up to 1 MB each). All stays in the gitignored `runs/` on the maintainer's machine.
- **Docs:** `docs/running-a-prepare.md` (the terminal, the logs and evidence, the shorter report, the status issue, the spend cap, the dashboard), and the README's decisions (the autonomy policy, the status issue).
- **Independent of `green-update-prs`:** the views take each unit's PR from the record. The record gains an optional `integration` part (branch, units in and held out, release PR) that the status issue and dashboard show when it is there; `green-update-prs` fills it. Its verification output uses the excerpt helper defined here.
