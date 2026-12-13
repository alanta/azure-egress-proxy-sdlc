# Proposal

## Why

The prepare run works end to end, but what it does is hard to see. While it runs, the terminal shows nothing until a unit is done, and the agent's work can only be watched with `podman logs` on its sandbox container. Afterwards, `prepare.md` is 250 to 380 KB, because each unit's check lists every compared dependency ([#65](https://github.com/alanta/azure-egress-proxy-sdlc/issues/65)), so what needs the maintainer is buried. Between runs, the subject's maintainer has no single place that says what the factory did and what waits on them, and nothing shows how the factory does over time. The next improvement rounds (green PRs, more agent work) need that visibility to be judged.

It builds on `end-to-end-update`, which adds the prepare run, its record and its report.

## What Changes

- **Live progress.** A prepare prints one plain line per step as it starts, naming the unit and what the step is for (for example `lifecycle-go-1.25: agent applying Go 1.25 to 1.27.5`), and writes the same lines to `progress.log` in the run directory.
- **Agent logs.** Claude Code runs with its stream output. Each agent run's stream is rendered as readable lines (the agent's text, each tool call, a short form of each tool result, the final result) into a log file of its own in the run directory, which can be followed with `tail -f`. The run's terminal names the file when the agent starts. Tokens are redacted and control characters stripped, and nothing in the log is read back by the system.
- **What needs you.** One deterministic list, derived from the prepare record, of what waits on the maintainer: CI to approve, PRs to review, failed PRs whose repair is used up, units to do by hand, setup to fix, PRs not closed. The terminal ends with it, the report starts with it, and the status issue shows it.
- **A short `prepare.md`** (#65). The summary and "What needs you" come first, then one table row per unit, then each unit's details with the check given as counts and the dependencies that changed, never every one compared. The full detail stays in `prepare.json`. PR bodies use the same short check, so every open PR's body changes once.
- **A status issue on the subject.** One issue, opened and kept up to date by the machine account at the end of every prepare run, like Renovate's dependency dashboard: the last run, what needs you, each unit with its targets, outcome, PR and CI, and the PRs closed. It is found again by its author and a hidden marker. It is rendered only from enumerated fields of the prepare record, through the same sanitising as PR bodies, so it mentions no one and quotes no upstream or agent text. A status issue the maintainer closed is left closed.
- **A run history dashboard.** `sdlc dashboard` builds one static HTML file from the prepare records under `runs/`: outcomes over time, agent cost, repair results, CI pass rates and PRs per subject. It is local only, with no script and nothing loaded from the network, and nothing is published.
- **The prepare record** gains its status issue result and each agent step's log file name (`prepare-record.v2.json`); the dashboard reads v1 and v2.

## Capabilities

### New Capabilities

- `run-progress`: what a run shows while it runs, on the terminal and in log files in its run directory, the agent's work included.
- `status-issue`: the issue on the subject that the machine account keeps up to date with each run's state and what waits on the maintainer.
- `run-dashboard`: a local, static page of the history of prepare runs.

### Modified Capabilities

- `update-delivery` (added by `end-to-end-update`): the report and the terminal say what needs the maintainer first, and the report gives a unit's check as counts and changes rather than every compared dependency.

## Impact

- **Code:** a progress reporter used by the scan and the prepare; the sandbox runner reads Claude Code's stream line by line instead of capturing one JSON result; new modules for what needs you, the status issue and the dashboard; `prepare_report.py` and `deliver.body` render the short check; the CLI gets `sdlc dashboard` and `--no-status-issue`.
- **Record:** `prepare-record.v2.json`; v1 records stay readable by the dashboard.
- **GitHub:** the machine account opens and edits one issue on the subject (and on the scratch repository for scratch runs). Its classic token already allows it; this is a new use of it. The subject must have issues enabled, which it has.
- **Docs:** `docs/running-a-prepare.md` (what the terminal shows, the logs, the shorter report, the status issue, the dashboard), and the README's decisions.
- **Independent of `green-update-prs`:** the views take the PR of each unit from the record, so grouped and stacked PRs can be shown once that change records them.
