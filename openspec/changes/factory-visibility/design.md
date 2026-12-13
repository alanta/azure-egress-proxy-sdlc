# Design

## Context

What a prepare run shows today (see the proposal for why that isn't enough):
- **Terminal:** the scan's output, then `<unit>: <outcome>` as each unit ends, the PRs closed or left open, and the paths of `prepare.json` and `prepare.md` (`cli.prepare`, `prepare.prepare_units`). Nothing is printed while a unit is in progress, which with the agent is up to 45 minutes.
- **The agent:** `agent.command` runs `claude -p ... --output-format json`, and `sandbox.Sandbox.run` captures its stdout and stderr with `subprocess.run`, redacts every token, and hands back only the JSON result for `agent.parse_result`. The agent's turns are never kept; the only way to watch them is `podman logs` on the container while it runs.
- **The report:** `prepare_report.render` lists each unit in full. `_check` lists every compared dependency (836 per unit on the subject at `e93d706`), and `deliver.body` reuses `_check`, so PR bodies are long too (cut by `deliver.cut`). Runs `20261213T071159Z` and `20261213T072347Z` wrote 250 and 380 KB.
- **Runs:** `runs/<owner>/<repo>/<commit>/<UTC time>/`, gitignored, local to the maintainer's machine. Each holds the scan's `record.json` and `report.md`, and for a prepare `prepare.json` and `prepare.md` (`prepare-record.v1.json`).
- **Sanitising:** `report.text` already makes untrusted text plain Markdown on one line: no HTML, no links, and a zero-width space after every `@`, `#` or `GH` that would mention someone or reference an issue. PR bodies go through it.
- **The machine account** `alanta-factory` has a classic token with `repo` and `workflow`. It is no collaborator on the subject, so it can open and edit its own issues there (the subject is public, with issues on) but can't set labels.

Constraints from AGENTS.md and ADR-0002 apply throughout: this repository and its Actions logs are public; upstream and agent text is untrusted; unknown is reported as unknown; each part starts as the simplest version that is still real.

## Goals / Non-Goals

**Goals:**
- See, while a run goes, which step runs and what it is for, and follow the agent's turns in a file.
- One deterministic answer to "what needs me?", shown the same way in the terminal, the report and the status issue.
- A `prepare.md` that is read in a minute; the record keeps everything.
- A status issue on the subject that is safe to render in public.
- A local dashboard of the run history, from the records alone.

**Non-Goals:**
- A TUI, spinners, colours or an interactive viewer. Plain lines and `tail -f` are the simplest real version.
- Publishing the dashboard or the logs anywhere, or running in CI. Runs stay on the maintainer's machine.
- Notifications beyond what GitHub does for a new issue (see Open questions).
- Changing what units, outcomes or PRs are. `green-update-prs` changes grouping and stacking; this change only shows what the record says.

## Decisions

### 1. Progress is a line per step, on stderr and in `progress.log`

A small reporter (`sdlc/progress.py`) takes `(unit or None, what)` and prints `HH:MM:SSZ <unit>: <what>` to standard error, and appends the same line to `progress.log` in the run directory. Standard output keeps exactly the lines it has today, so nothing that reads it changes.

- **Where it's called:** the scan's stages (checkout, Renovate, the native reads, OSV, govulncheck, the alerts, writing), and for each unit: deciding from the fork's branch, applying (applier, or agent with its role), refreshing lock files, checking, pushing, the PR, reading CI, repairing, the marker; then closing gone PRs, the status issue and writing. `prepare.Run` and the scan get the reporter as a field with a no-op default, so tests and callers that don't care pass nothing.
- **What a line says:** the step in the system's words, and the unit's goal from its record entry: for one target `agent applying Go 1.25 to 1.27.5`, for more `applier applying 3 targets (golang.org/x/net 0.59.0 to 0.60.0, ...)`, cut to 300 characters. Names and versions come from the scan, so they are untrusted: each line has every token the run holds redacted, and ANSI escapes and control and format characters removed (decision 3), before it reaches the terminal or the file.
- **Before the run directory exists:** the scan only knows it once it has resolved the commit and its time. Lines until then are kept in memory and written to `progress.log` first thing when it exists.
- **The outcome line** `<unit>: <outcome>` stays on stdout as today.

**Alternative:** Python's `logging`. It brings handlers and levels this doesn't need, and its formatting makes the plain line harder to keep exact in tests. The reporter is a dozen lines and can be swapped later.

### 2. The agent runs with stream output, read line by line

`agent.command` switches to `--output-format stream-json --verbose` (Claude Code needs `--verbose` for stream output in print mode). Its stdout is then one JSON event per line: the session's `system` init, `assistant` messages (text, tool calls), `user` messages (tool results), and a final `result` event whose fields are those of today's JSON result.

`Sandbox.run` starts the container with `subprocess.Popen` instead of `subprocess.run`, reads stdout line by line on a thread, and waits with the same timeout. For each line it:
- redacts every token's value (as today, but per line);
- hands it to the log writer (decision 3);
- keeps it as the candidate result when it parses as an object with `"type": "result"`. Only the last such line counts, and only if it is the stream's last non-empty line: a result the agent's text imitates in the middle is not a result.

`Result.stdout` becomes that last result line, or empty when there is none, so `agent.parse_result` reads it against the same strict schema and session id as today, and an empty or missing result is the same "isn't a JSON result" error. A line longer than a set bound (1 MiB) is not buffered: it is counted, logged as unreadable with its length, and can't be the result. Stderr is read on its own thread, bounded as today. On a timeout the container is removed as today; what was logged stays.

**Alternative:** keep `--output-format json` and follow the container with `podman logs -f` into the log. Two readers of one container, and the result and the log would come from different streams. One stream read once is simpler and leaves no doubt about which line is the result.

### 3. The agent log is rendered, bounded and never read back

Each agent run writes `logs/<unit>-<role>.log` in the run directory (`apply` or `repair`), opened before the container starts and flushed per line, so `tail -f` follows it. A unit name is used as it is when it matches `[A-Za-z0-9._-]+` (every name the selection makes does), else as a hash; an existing file gets a numeric suffix. The progress line that starts the agent names the file, and the agent step in the record holds its name relative to the run directory (`log`, decision 6), so the report can point to it.

Each event becomes one or more lines, prefixed with the time:
- `system` init: `session started, model <model>`;
- assistant text: `agent: <text>`, its lines indented;
- a tool call: `tool <name>: <short input>`, where the short input is the command for `Bash`, the path for `Read`, `Edit` and `Write`, and compact JSON for anything else;
- a tool result: `result: <text>`, its first 2,000 characters, and `[<n> more characters]`;
- thinking: `thinking (<n> characters)`, not its text;
- the final result: `result: <subtype>, <turns> turns, $<cost>`;
- anything else, or a line that isn't JSON: `event <type>` or `unreadable line (<n> bytes)`.

After the run, the proxy's refused hosts are appended (`proxy refused: ...`, or that they are unknown), as the record has them.

Every rendered line goes through one function, `progress.safe`: tokens redacted, then ANSI escape sequences, C0 and C1 control characters (but newline, used to split lines, and tab), and Unicode format characters (bidi controls, zero-width characters) removed. That keeps `tail -f` and the terminal from being steered by what the agent or a tool printed. A log stops at 20 MB, with a closing `[log cut at 20 MB]` line; the stream is still read to its end for the result.

The log holds the agent's untrusted text and a public subject's files and CI output. It stays in the gitignored run directory on the maintainer's machine. No code reads it back: the record, the report, commits, PR bodies and the status issue never take anything from it. Redaction is the last line of defence, as for the proxy log (`end-to-end-update` decision 5): an agent can encode or split a token, so the log must not be published.

**Alternative:** also keep the raw stream (`.jsonl`). It could be re-rendered later, but it doubles the disk use, holds every tool result in full, and is one more file that must never be published. See Open questions.

### 4. "What needs you" is one derivation from the record

`sdlc/attention.py` derives, from a prepare record alone, an ordered list of items, each with a kind, the unit or PR, and fixed text for what to do. The kinds:

| Kind | From the record | What to do |
|---|---|---|
| `approve_ci` | a unit whose `ci.awaiting_approval` is true | approve the PR's runs, then run again |
| `review` | `checks_passed`, with `[needs review]` when the check or an agent step marks it | review the draft PR, mark it ready and merge it, or close it |
| `fix_or_close` | `checks_failed` whose repair is used up: this run's repair failed with its marker pushed, or the branch carries a repair and no repair ran | fix the PR by hand, or close it |
| `by_hand` | `no_applier_yet`, or `already_attempted` | update by hand, or wait for a new base or target |
| `look_at` | `apply_failed`, or `check_failed` | read why it stopped in the report |
| `fix_setup` | `delivery_failed` | fix the cause (Actions on the fork, a token), then run again |
| `not_closed` | each entry of `prs_not_closed` | look at the PR yourself |

Everything else waits for the next run (`checks_pending` without approval, `checks_unknown`, `deferred`, a repair still to come) or for nothing (`closed_by_maintainer`), and is not listed. Items are grouped by kind in that order. When `green-update-prs` puts several units in one PR, items of the same kind and PR are merged into one, naming the units: the list is keyed by PR where there is one, so grouped and stacked PRs need no new kind.

The terminal ends with `what needs you:` and one line per item (or `nothing needs you`), on stdout before the paths. The report and the status issue render the same list.

### 5. The report is short; the record keeps the detail

`prepare_report.render` becomes, in order:
1. the title line and one line of context (scan record, fork, time, the status issue's result);
2. **Summary:** counts per outcome and of the closed and kept PRs, as today;
3. **What needs you** (decision 4);
4. **Units:** a table, one row per unit: name, breaking, outcome, PR, CI state (with "awaits approval"), review mark;
5. **Closed PRs**, **Batch PRs left open**, **PRs not closed**, as today;
6. **Unit details:** each unit as today, except the check.

The check line becomes `Check: passed; compared 836 dependencies; targets: a, b` with the failures, and `changed: ...` for the dependencies whose version changed besides the targets (empty for a passing check). Transitive changes are shown up to 20 and changed paths up to 30, each followed by `and <n> more in prepare.json`. The review mark's paths stay whole: they are why it needs review.

`deliver.body` uses the same `_check`. A PR body holds nothing that changes between runs, so after this ships every open PR's body changes once, on the next run: one PR update each, no push, no CI.

The record keeps `compared` and every list in full; the schema doesn't change for this. Against run `20261213T072347Z`, the report should drop from 380 KB to a few KB.

### 6. The prepare record becomes v2

`prepare-record.v2.json` is v1 plus:
- `status_issue`: `state` (`opened`, `updated`, `unchanged`, `left_closed`, `skipped`, `not_done`, `failed`), and `issue` (number and URL) when one was found or opened, `reason` for `not_done` and `failed` (tokens redacted, cut like other details), and `duplicates`: other open status issues;
- `log` on an agent step: the log file's path relative to the run directory, or absent for a step from an earlier run.

The schema version is bumped because the record gains a required field; v1 records stay as they are on disk, and the dashboard reads both. The report renders v2 only.

### 7. The status issue: found by author and marker, replaced each run

- **Identity:** an issue on the subject whose author is the machine account and whose body starts with `<!-- sdlc-status-issue -->`. Its title is `Factory status: dependency updates`. Labels can't be set without triage rights, and a search by title or label would let anyone add one that matches; author and marker together can only be made by the machine account.
- **Finding it:** `GET /repos/{subject}/issues?creator={account}&state=all&per_page=100`, every page, with the machine token (its own issues; the scan's read-only token keeps its permissions). Items with `pull_request` are PRs and skipped, and `user.login` is checked as well as the filter. A page that can't be read is `not_done` with the reason: nothing is opened or edited, since "none found" might not be true and would make a duplicate.
- **Which one:** the status issues, highest number first. If the highest is open, it is updated, and other open ones are recorded as `duplicates` (left as they are; the maintainer can close them). If the highest is closed, the state is `left_closed` and nothing is written (decision 8). If there is none, one is opened.
- **Updating:** `PATCH` its body, only when it differs (CRLF and a trailing newline ignored, as for PR bodies); otherwise `unchanged`. The body holds the run's time, so in practice each run edits it. No comments: an edit notifies no one, a comment notifies every participant.
- **When:** after closing gone PRs, once the record has been built and validated with `status_issue: not_done` ("the run stopped before it got there"). The body is rendered from that record, the issue updated, the result put into the record, and the record validated again and written. An invalid record updates no issue. A failure is recorded and printed, and changes no unit's outcome and not the exit code. `--no-status-issue` skips it (`skipped`).
- **Scratch runs** update the scratch repository's own status issue, so the whole path is tried there first.

### 8. A closed status issue stays closed

The run treats a closed status issue like a PR the maintainer closed: it is their decision, and the system doesn't override it. It doesn't edit, reopen or replace it; the record says `left_closed` with its number, and the report's context line says that runs don't update it and that reopening it resumes. The machine account never closes the issue itself, so a closed one was closed by someone else; the closer isn't read.

### 9. The status issue renders only enumerated fields

`sdlc/status_issue.py` renders from the prepare record only, never from the scan record, so nothing of the Dependabot alerts or advisories the scan read reaches it. It uses only:
- `prepared_at`, the scanned commit, the subject;
- per unit: name, breaking, targets (dependency, current, version), outcome, PR number, CI state, `awaiting_approval`, the review mark, and repair state;
- the closed PRs' units and numbers, and the counts of the other PR lists;
- the "what needs you" items (decision 4).

Each outcome, state and kind is shown as fixed text from a table in the module, never the record's own detail, reason or failure text, which can quote paths or upstream names. Costs, session ids, refused hosts, log names and stopped details are left out. Names and versions go through `report.text`, which neutralises mentions and issue references; PR links are built from the subject and the number (`deliver.pr_link`), never taken from the record. The body is:

```
<!-- sdlc-status-issue -->
This issue is kept by the SDLC system's machine account; its body is replaced on every prepare run. Close it to stop the updates; reopen it to resume.

**Last run:** 2026-12-13 07:23 UTC, scan of main at e93d706: 9 units.

## What needs you
- Fix by hand or close: [#139](...) (security-go-github.com-klauspost-compress): CI failed after its repair
- Update by hand: security-nuget-messagepack (MessagePack <current> to <target>)
...

## Units
| Unit | Targets | Outcome | PR | CI |
...

## PRs closed this run
...
```

The body is kept under 60,000 characters (GitHub's limit is 65,536): "what needs you" is whole first; unit rows are cut from the end with `... and <n> more units; the run's prepare.md lists them all`. A PR link in an issue body adds a "mentioned this" reference to that PR's timeline; that is GitHub's behaviour for any link to a PR and only shows on the PR.

### 10. The dashboard is one static HTML file, built from the records

`sdlc dashboard [--runs runs] [--out runs/dashboard.html]` walks `<runs>/<owner>/<repo>/<commit>/<time>/`, reads each `prepare.json` (v1 or v2) and validates it against its schema version, and notes each `prepare.invalid.json` and each record it can't read or validate. Scan-only runs are left out.

For each subject, newest run first:
- **Outcomes over time:** a stacked bar per run of the units per outcome.
- **Agent cost:** per run, the sum of `cost_usd` of the agent steps with `this_run` (applies and repairs), and the count of agent steps whose result is an error without a cost, shown as unknown. A running total.
- **Repairs:** per run, the repairs by state; and per repair, whether a later run read that unit's CI as passed on a branch that carries a repair ("followed by green CI"), failed, or hasn't yet.
- **CI:** per run, the units by CI state; the pass rate is passed over passed plus failed, with pending and unknown counted beside it, never in it.
- **PRs:** from the latest run, open PRs (each unit's PR, with outcome and CI); over all runs, PRs closed by the system (`closed_prs`) and units closed by the maintainer; PRs seen in an earlier run and in neither list of the latest are "no longer seen (merged, or closed outside a run)". Merged isn't recorded, so it isn't claimed.
- **Runs:** a table with the time, commit, counts and a relative link to each `prepare.md`; unreadable and invalid records listed by path.

The HTML is generated with the standard library: every value through `html.escape`, charts as inline SVG computed in Python, no script, and a `Content-Security-Policy` meta of `default-src 'none'; style-src 'unsafe-inline'; img-src data:`. PR links are built from the subject and the number. The default output sits in the gitignored `runs/`. It never calls GitHub.

**Alternative:** a JS charting library or a notebook. Either brings a dependency or a network load for a page read once a week; inline SVG for bars and lines is enough.

## Risks / Trade-offs

- [The agent log holds a token the agent encoded or split] → Redaction catches whole values only, as for the proxy log. The log stays in the gitignored run directory, never in the record, a commit, a PR or the issue, and the docs say never to publish it. The token can be revoked.
- [A tool result prints escape sequences that attack the terminal running `tail -f`] → Every line passes `progress.safe`, which removes ANSI escapes, control and format characters before writing.
- [Stream output changes how the result is read] → The result is still the strict, session-checked JSON of today, taken only from the stream's last line. Tests feed streams with no result, a fake result mid-stream, an oversized line and a timeout.
- [The status issue is public, and states which security units have no PR yet] → The information is derived from the public code and public advisories, and the issue holds nothing from Dependabot alerts. See Open questions for the alternative.
- [The machine token now writes issues on the subject, beyond the fork and PRs that ADR-0001 names] → The token already has the scope; the use is limited to the one issue the account authors, found by author and marker. The README's decisions say so. If the subject later restricts interactions, the issue fails and the record says so.
- [Every open PR's body changes once when the short check ships] → One PR update each, no push and no CI; the next run shows `updated` for them.
- [The status issue's edit history grows with each run] → Edits notify no one; the history is GitHub's, and the maintainer can close the issue to stop it.

## Migration Plan

- Ship behind no flag: the first run after the change writes v2 records, the short report, the logs, updates every open PR body once, and opens the status issue (on the scratch repository first, then the subject).
- Rollback: `--no-status-issue` stops the issue; reverting the change returns to v1 records, which the old code writes as before. A status issue left behind can be closed by the maintainer.

## Open questions

These are for the maintainer. The specs and tasks follow the recommendation; choosing another option changes a detail of one task, not the approach.

1. **A status issue the maintainer closed.**
   - (a) Leave it closed, write nothing, open no new one; reopening resumes. *Recommended*: it matches how a closed PR is respected, and closing is the obvious "stop" switch.
   - (b) Keep editing its body while closed: it stays current for whoever looks, without notifying.
   - (c) Reopen it, or open a new one, as some dashboards do: the system would override the maintainer.
2. **Security units without a PR in the public issue.**
   - (a) Show every unit, security ones included. *Recommended*: what the issue shows follows from the public code and public advisories, and hiding it from the maintainer defeats the issue's purpose.
   - (b) Show security units without an open PR only as a count, with the detail in the local report.
3. **Telling the maintainer when something new needs them.**
   - (a) No comments; the issue is only edited, which notifies no one. The maintainer looks at it, or watches the PRs. *Recommended* for the first version: runs are started by hand, so the maintainer is there.
   - (b) A comment when "what needs you" gains an item since the last run, which notifies participants. Worth it once runs are unattended.
   - Mentioning the maintainer by `@` is ruled out: the rendering neutralises every mention.
4. **Keeping the raw agent stream.**
   - (a) Only the rendered log. *Recommended*: one file to follow and to keep private.
   - (b) Also the raw `.jsonl`, to re-render or analyse later (tool use counts, time per turn). It holds every tool result whole.
5. **Showing the agent's lines on the terminal.**
   - (a) Only the progress line naming the log file; follow it with `tail -f`. *Recommended*: the terminal stays readable with two agents and many units.
   - (b) A `--follow-agent` option that also prints the rendered lines to stderr.
6. **Merged PRs in the dashboard.**
   - (a) From the records only: a PR no longer seen is "merged, or closed outside a run". *Recommended* now.
   - (b) A later change records, per run, the state of each PR the system ever opened (the closed-PR lookup already reads merged and closed), so the dashboard can count merges and time to merge. That is one of the README's pilot measures, so it is likely the next step.
