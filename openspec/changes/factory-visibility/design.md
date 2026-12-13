# Design

## Context

What a prepare run shows today (see the proposal for why that isn't enough):
- **Terminal:** the scan's output, then `<unit>: <outcome>` as each unit ends, the PRs closed or left open, and the paths of `prepare.json` and `prepare.md` (`cli.prepare`, `prepare.prepare_units`). Nothing is printed while a unit is in progress, which with the agent is up to 45 minutes.
- **The agent:** `agent.command` runs `claude -p ... --output-format json`, and `sandbox.Sandbox.run` captures its stdout and stderr with `subprocess.run`, redacts every token, and hands back only the JSON result for `agent.parse_result`. The agent's turns are never kept; the only way to watch them is `podman logs` on the container while it runs.
- **The report:** `prepare_report.render` lists each unit in full. `_check` lists every compared dependency (836 per unit on the subject at `e93d706`), and `deliver.body` reuses `_check`, so PR bodies are long too (cut by `deliver.cut`). Runs `20261213T071159Z` and `20261213T072347Z` wrote 250 and 380 KB.
- **Runs:** `runs/<owner>/<repo>/<commit>/<UTC time>/`, gitignored, local to the maintainer's machine. Each holds the scan's `record.json` and `report.md`, and for a prepare `prepare.json` and `prepare.md` (`prepare-record.v1.json`).
- **Sanitising:** `report.text` already makes untrusted text plain Markdown on one line: no HTML, no links, and a zero-width space after every `@`, `#` or `GH` that would mention someone or reference an issue. PR bodies go through it.
- **The machine account** `alanta-factory` has a classic token with `repo` and `workflow`. It is no collaborator on the subject, so it can open, edit and comment on its own issues there (the subject is public, with issues on) but can't set labels.

### What a run keeps, and what's missing

Measured against two needs: (a) diagnose a failure after the fact without running again, and (b) find improvement areas across runs. The evidence is from the first runs on the subject.

| Evidence | Kept today | Missing for (a) or (b) | This change |
|---|---|---|---|
| Agent's turns | Only the final result: cost, turns, session id, subtype, as the step's `result` | Why the agent did what it did; the runs couldn't show why it never ran `go build` | Raw stream `.jsonl` and readable `.log` per agent run, the prompt it was given, tool call counts in the record (decision 3) |
| Agent's network | `refused_hosts`, host names only | What it did reach, and in what order | The proxy's log, redacted and capped, kept beside the agent log (decision 3) |
| Copy-back refusal | A detail naming the file when its name is plainly a path (fixed in `end-to-end-update` after a 20 MB refusal named no file) | Grouping refusals across runs | A refusal id with each refusal (decision 5) |
| Applier and lock refresh | A stopped detail, cut | The command's output | Kept excerpt (decision 4) |
| CI | Each read's check run names, statuses, conclusions, `awaiting_approval` | When it was read; a first read always `checks_unknown` because CI hadn't started | Read time; a bounded wait and a `not_started` state (decision 6) |
| CI logs read for a repair | Given to the agent, then dropped; the record says read, partial or unavailable | What the agent was told failed | Kept excerpt, the exact text the agent got (decision 4) |
| Local verification (`green-update-prs`) | Not there yet | Its output | Kept excerpt through the same helper (decision 4) |
| Timing | `prepared_at` only | Where a run spends its time; slow steps across runs | A timing per step, from the progress reporter (decision 1) |
| Decisions | Selection reasons in the scan record; branch state, deferral reasons, repair state and outcome in the prepare record; grouping and ordering in code | Why a unit was selected, skipped, grouped, deferred or held, in one place | A decision trace in the record, shown per unit (decision 5) |
| PRs | Each unit's PR as of this run; PRs the run closed | Merges and time to merge; PRs closed outside a run show as "no longer seen" | Every machine-account PR's state and times, each run (decision 7) |
| Agent spend | Cost per step | A limit, and the run's total against it | A per-run spend cap of $5 (decision 8) |
| Scan output | `record.json`, `report.md` | Enough today | Unchanged |

Everything added stays in the gitignored run directory. Nothing secret or non-public is logged: every kept file goes through the same redaction as the proxy log, and none is ever published, put in a commit, a PR or the status issue.

Constraints from AGENTS.md and ADR-0002 apply throughout: this repository and its Actions logs are public; upstream and agent text is untrusted; unknown is reported as unknown; each part starts as the simplest version that is still real.

### The autonomy policy

The maintainer wants to be involved only for:
- new tools or supply chain;
- permissions and tokens;
- breaking or functional changes;
- agent spend above a cap;
- and what only they can do: approve CI for the machine account, and merge into `main` (one release PR once `green-update-prs` lands, each green PR until then).

Everything else the factory decides and records. The status issue is the escalation channel, so "what needs you" holds exactly those items and nothing else (decision 9).

## Goals / Non-Goals

**Goals:**
- See, while a run goes, which step runs and what it is for, and follow the agent's turns in a file.
- Keep enough of every run to diagnose a failure without running again, and to compare runs.
- One deterministic answer to "what needs me?", by the autonomy policy, shown the same way in the terminal, the report and the status issue.
- A `prepare.md` that is read in a minute; the record keeps everything.
- A status issue on the subject that is safe to render in public, and that notifies the maintainer only when something new needs them.
- A local dashboard of the run history that points at what to improve.

**Non-Goals:**
- A TUI, spinners, colours or an interactive viewer. Plain lines and `tail -f` are the simplest real version.
- Publishing the dashboard, the logs or the evidence anywhere, or running in CI. Runs stay on the maintainer's machine.
- Pruning old run directories. The caps bound one run; how long runs are kept is the maintainer's disk.
- Changing what units, outcomes or PRs are, beyond the `not_started` CI state and the spend cap's deferral. `green-update-prs` changes grouping, stacking and the release PR; this change shows what the record says.

## Decisions

### 1. Progress is a line per step, on stderr and in `progress.log`, and it times the steps

A small reporter (`sdlc/progress.py`) takes `(unit or None, step, what)` and prints `HH:MM:SSZ <unit>: <what>` to standard error, and appends the same line to `progress.log` in the run directory. Standard output keeps exactly the lines it has today, so nothing that reads it changes.

- **Where it's called:** the scan's stages (checkout, Renovate, the native reads, OSV, govulncheck, the alerts, writing), and for each unit: deciding from the fork's branch, applying (applier, or agent with its role), refreshing lock files, checking, pushing, the PR, waiting for and reading CI, repairing, the marker; then closing gone PRs, reading the PR states, the status issue and writing. `prepare.Run` and the scan get the reporter as a field with a no-op default, so tests and callers that don't care pass nothing.
- **What a line says:** the step in the system's words, and the unit's goal from its record entry: for one target `agent applying Go 1.25 to 1.27.5`, for more `applier applying 3 targets (golang.org/x/net 0.59.0 to 0.60.0, ...)`, cut to 300 characters. Names and versions come from the scan, so they are untrusted: each line has every token the run holds redacted, and ANSI escapes and control and format characters removed (decision 3), before it reaches the terminal or the file.
- **Timings:** `step` is a short id (`[a-z][a-z0-9_]*`, such as `apply`, `agent_apply`, `check`, `ci_wait`). The reporter keeps, per unit and for the run, when the current step started; a new step, or `end(unit)`, ends it. Each ended step becomes a timing `{unit, step, started_at, seconds}`, and the record holds them all, with the run's `started_at` and `finished_at` (decision 11). Steps are ids, not an enum, so `green-update-prs` adds its own (`verify`, `integrate`) without a schema change. The scan's stages are timed too, when the scan runs as part of the prepare.
- **Before the run directory exists:** the scan only knows it once it has resolved the commit and its time. Lines until then are kept in memory and written to `progress.log` first thing when it exists.
- **The outcome line** `<unit>: <outcome>` stays on stdout as today.

**Alternative:** Python's `logging`. It brings handlers and levels this doesn't need, and its formatting makes the plain line harder to keep exact in tests. The reporter is a few dozen lines and can be swapped later.

### 2. The agent runs with stream output, read line by line

`agent.command` switches to `--output-format stream-json --verbose` (Claude Code needs `--verbose` for stream output in print mode). Its stdout is then one JSON event per line: the session's `system` init, `assistant` messages (text, tool calls), `user` messages (tool results), and a final `result` event whose fields are those of today's JSON result.

`Sandbox.run` starts the container with `subprocess.Popen` instead of `subprocess.run`, reads stdout line by line on a thread, and waits with the same timeout. For each line it:
- redacts every token's value (as today, but per line);
- hands it to the agent's files (decision 3);
- keeps it as the candidate result when it parses as an object with `"type": "result"`. Only the last such line counts, and only if it is the stream's last non-empty line: a result the agent's text imitates in the middle is not a result.

`Result.stdout` becomes that last result line, or empty when there is none, so `agent.parse_result` reads it against the same strict schema and session id as today, and an empty or missing result is the same "isn't a JSON result" error. A line longer than a set bound (1 MiB) is not buffered: it is counted, logged as unreadable with its length, and can't be the result. Stderr is read on its own thread, bounded as today, and written to the readable log as `stderr: ...` lines. On a timeout the container is removed as today; what was kept stays.

**Alternative:** keep `--output-format json` and follow the container with `podman logs -f` into the log. Two readers of one container, and the result and the log would come from different streams. One stream read once is simpler and leaves no doubt about which line is the result.

### 3. Each agent run keeps its stream, a readable log, its prompt and the proxy's log

Each agent run writes, in `logs/` in the run directory, under one base name `<unit>-<role>` (`apply` or `repair`):

| File | Holds | Cap |
|---|---|---|
| `<base>.jsonl` | the stream as it came, one event per line, tokens redacted | 50 MB |
| `<base>.log` | the stream rendered as readable lines, through `progress.safe` | 20 MB |
| `<base>.prompt.txt` | the prompt the agent was given (the unit, the targets and, for a repair, the CI output and diff), tokens redacted | 1 MB |
| `<base>.proxy.log` | the proxy's log for the run, tokens redacted, through `progress.safe` | as read today (`PROXY_LOG_BYTES`) |

A unit name is used as it is when it matches `[A-Za-z0-9._-]+` (every name the selection makes does), else as a hash; an existing base gets a numeric suffix. The `.jsonl` and `.log` are opened before the container starts and flushed per line, so `tail -f` follows them. The progress line that starts the agent names the `.log`. The agent step in the record names all four, relative to the run directory, as its `files` (decision 11).

The `.log` renders each event as one or more lines, prefixed with the time:
- `system` init: `session started, model <model>`;
- assistant text: `agent: <text>`, its lines indented;
- a tool call: `tool <name>: <short input>`, where the short input is the command for `Bash`, the path for `Read`, `Edit` and `Write`, and compact JSON for anything else;
- a tool result: `result: <text>`, its first 2,000 characters, and `[<n> more characters]`;
- thinking: `thinking (<n> characters)`, not its text;
- the final result: `result: <subtype>, <turns> turns, $<cost>`;
- anything else, or a line that isn't JSON: `event <type>` or `unreadable line (<n> bytes)`.

After the run, the proxy's refused hosts are appended (`proxy refused: ...`, or that they are unknown), as the record has them.

The `.jsonl` keeps what the readable log leaves out: whole tool results, thinking, timestamps per event. It is what a diagnosis goes back to, and what a later analysis can count from. Its lines are JSON, so control characters in it are escaped already; it is not meant for a terminal.

**Tool call counts.** While the stream is read, each tool call's name is counted, and the agent step records `tool_calls`: a count per tool name. A name that doesn't match `[A-Za-z0-9_.:-]{1,64}` counts as `other`. This is the only thing the record takes from the stream besides the final result, and it is a count: it decides nothing and can't raise or lower any gate (ADR-0002). "The agent never ran `go build`" then shows as a `Bash` count, and the `.log` shows which commands.

**Safe lines.** Every rendered line goes through one function, `progress.safe`: tokens redacted, then ANSI escape sequences, C0 and C1 control characters (but newline, used to split lines, and tab), and Unicode format characters (bidi controls, zero-width characters) removed. That keeps `tail -f` and the terminal from being steered by what the agent or a tool printed.

**Caps.** A file stops at its cap with a closing `[cut at <cap>]` line (in the `.jsonl`, a `{"type":"sdlc_cut"}` line); the stream is still read to its end for the result and the counts, and the record says the file was cut.

**Never read back.** These files hold the agent's untrusted text and a public subject's files and CI output. They stay in the gitignored run directory on the maintainer's machine. No code reads them back: the record, the report, commits, PR bodies and the status issue never take anything from them. Redaction is the last line of defence, as for the proxy log (`end-to-end-update` decision 5): an agent can encode or split a token, so these files must never be published.

### 4. Command output and CI logs are kept as excerpts

One helper, `evidence.keep(run_dir, unit, kind, text)`, writes `logs/<unit>-<kind>.txt` (with a numeric suffix when it exists): tokens redacted, through `progress.safe`, cut to its last 1 MB with a first line that says how much was left out (errors are at the end). It returns the path and whether it was cut, which the step that called it records as an `output` `{kind, path, bytes, cut}`.

Its uses:
- **`apply`:** the applier's and the lock refresh's command output (stdout and stderr), when the step fails, and when it succeeds but the check then fails.
- **`ci-failures`:** for a repair, the failed checks' output exactly as `repair` gave it to the agent (already cut to 32,000 characters, redacted and stripped). Also kept as part of the prompt; the excerpt makes it findable per unit without opening the prompt.
- **`verify`:** the local verification's output, once `green-update-prs` adds that step. Whichever change lands second wires it.

Excerpts are only written for steps that ran a command or read a log. Like the agent's files, they are never read back.

### 5. A decision trace in the record

The prepare record gains `decisions`: an ordered list of `{unit, stage, decision, because}`:
- `unit`: the unit's name, or absent for a run-wide decision;
- `stage`: one of `select`, `not_prepared`, `group`, `order`, `branch`, `apply`, `check`, `verify`, `deliver`, `ci`, `repair`, `close`, `release`, `spend`;
- `decision`: a short id (`[a-z][a-z0-9_]{0,40}`), such as `security_fix`, `deferred_agent_limit`, `reuse_branch`, `already_attempted`, `no_applier`, `refused_too_big`, `repair_started`, `repair_used_up`, `spend_cap`;
- `because`: one line in the system's own words, at most 500 characters, tokens redacted. It can hold names and versions, as the report does today.

At the start of a prepare, the scan record's selection is copied in: each unit's reasons as `select` entries, and each `not_prepared` entry. Each prepare step then appends its decision where it takes it today: the branch state, the agent limit, the applier chosen or missing, a copy-back refusal (with its refusal id: `refused_too_big`, `refused_not_regular`, `refused_steering`, `refused_token`, ...), the check's result, the push and PR, the CI state, why a repair ran or didn't, closing, and the spend cap. `green-update-prs` adds `group`, `order`, `stack`, `verify` and `release` entries from its own code. Stages are an enum so a report can order them; decision ids are a pattern so each change adds its own.

The trace repeats what other fields say; it doesn't replace them, and no code decides from it. The report shows it per unit as **Why** (decision 10), the dashboard counts decision ids across runs (decision 15). The status issue doesn't show it: `because` is free text.

### 6. CI is read after a short, bounded wait

The first read of a fresh PR's CI always found no check runs, because the run reads it right after opening the PR. Now, for a head pushed in this run, `ci.read` first polls the head's check suites every 10 seconds, for at most 60 seconds after the push, until one exists. Then it reads as today. When still none exists, the state is `not_started`: "pushed in this run; CI hadn't started when it was read 60 seconds later". The unit's outcome is `checks_pending`, the next run reads it again, and nothing is repaired or listed for the maintainer. A head pushed in an earlier run is read at once, as today; one with no runs is still `unknown`, since CI should have started.

The wait is a timed step (`ci_wait`), so the dashboard shows what it costs. Sixty seconds covers GitHub's usual start; a unit whose CI awaits approval shows its `action_required` suite within it.

**Alternative:** read all units' CI in one pass at the end of the run. One wait instead of one per unit, but it moves CI reading, repairs and markers out of the per-unit flow that `end-to-end-update` built, for a minute per unit at most. The per-unit wait is simpler; the timings will show whether the pass is worth it.

### 7. Each run records the state of the machine account's PRs

After closing gone PRs, the run lists the subject's PRs whose head is on the machine account's fork, every page, with the scan's read-only token (the subject's PRs are public). The record's `prs` holds each: `number`, `head` (branch name), `base`, `state` (`open`, `closed` or `merged`), `draft`, `created_at`, `closed_at`, `merged_at`, and `unit` when the head is `sdlc/<unit>`. A page that can't be read makes `prs_state` `unknown` with the reason, and `prs` absent: never a partial list presented as whole.

The dashboard then counts merges and time to merge from the latest record, instead of "no longer seen" (decision 15). The release PR of `green-update-prs` is one of these PRs, so it is measured the same way.

### 8. Agent spend is capped per run

The maintainer decided the cap: $5 of agent cost per prepare run, in total. Before each agent step, apply or repair, the run adds up the cost of this run's agent steps so far; a step whose cost is unknown counts at the budget it was given, never as free. The step starts only when at least `MIN_STEP_USD` ($0.50) of the cap is left, and its `--max-budget-usd` is the smaller of the per-step budget ($5) and what is left, so Claude Code's own budget stop keeps the run's total within the cap. A step that doesn't start defers its unit with decision `spend_cap`, and "what needs you" says so (decision 9).

The cap is `--agent-spend-cap` in dollars, default 5, and the record's `spend` holds the cap, this run's spend, and the units deferred for it. The agent unit limit per run stays as it is. With a $5 cap, a first agent step can use the whole budget, so a run often has room for one agent step; the dashboard shows how often the cap defers units (decision 15).

The cap is per run because runs are started by hand, and the run is the unit the maintainer approves spend for. It needs no other run's record, so nothing outside the run can make it unknown.

### 9. "What needs you" follows the autonomy policy

`sdlc/attention.py` derives, from a prepare record alone, an ordered list of items, each with a kind, its category, the unit or PR, and fixed text for what to do. Only these kinds exist:

| Kind | Category | From the record | What to do |
|---|---|---|---|
| `approve_ci` | only the maintainer | a unit or release PR whose `ci.awaiting_approval` is true | approve the PR's runs |
| `merge` | only the maintainer | the release PR when the record has one and its CI passed; until then a PR whose CI passed and that no other item asks to review | merge it, or close it |
| `review_breaking` | breaking or functional | a PR whose CI passed and whose unit is breaking or marked `[needs review]` | review it, then merge or close it |
| `review_supply_chain` | supply chain | a PR whose CI passed and whose check lists a dependency the base doesn't have (a transitive change without `from`) | review the new dependencies, then merge or close it |
| `permission` | permissions and tokens | an access the run was denied (401 or 403) on a push, a PR, a CI read, the PR states or the status issue; or hosts the proxy refused the agent | fix the token or permission, or decide on the hosts (named in the local report only) |
| `spend` | spend | a unit deferred by `spend_cap` | raise the cap for a run, or let them wait for the next run |

The review kinds take the place of `merge` for their PR; one PR is one item, naming its units when several share it. Items are grouped by kind in that order.

Everything else the factory decides and holds, and shows apart as **What the factory holds**, without asking for anything: CI failed after its repair, no applier yet, already attempted, apply or check failed, delivery failed for anything but a denied access, PRs not closed, units deferred by the agent limit, units held out of an integration branch, and CI that is pending, `not_started` or unknown. Each is shown with its outcome in fixed text, so the maintainer can see it without being asked to act.

Denied accesses are recorded where they happen: each GitHub or git call that is answered 401 or 403 appends `{what, status}` to the record's `access_denied` (`what` one of `push`, `pr`, `ci`, `prs`, `issue`, `closing`). That is deterministic and needs no reading of error text.

The terminal ends with `what needs you:` and one line per item (or `nothing needs you`), on stdout before the paths. The report and the status issue render the same list.

**Why new transitive dependencies are escalated, and only when green:** a dependency the subject didn't have is new supply chain, which the maintainer reserved. Asking before CI passes would ask about changes that may never ship.

### 10. The report is short; the record keeps the detail

`prepare_report.render` becomes, in order:
1. the title line and one line of context (scan record, fork, time, the status issue's result, the spend read against the cap);
2. **Summary:** counts per outcome and of the closed and kept PRs, as today;
3. **What needs you** (decision 9), with the hosts the proxy refused named here, since the report is local;
4. **What the factory holds** (decision 9);
5. **Integration**, when the record has one (decision 14);
6. **Units:** a table, one row per unit: name, breaking, outcome, PR, CI state (with "awaits approval" or "not started"), review mark;
7. **Closed PRs**, **Batch PRs left open**, **PRs not closed**, as today;
8. **Unit details:** each unit as today, except the check, plus **Why** (its decisions, in order), its step timings, and the paths of its agent files and excerpts.

The check line becomes `Check: passed; compared 836 dependencies; targets: a, b` with the failures, and `changed: ...` for the dependencies whose version changed besides the targets (empty for a passing check). Transitive changes are shown up to 20 and changed paths up to 30, each followed by `and <n> more in prepare.json`. The review mark's paths stay whole: they are why it needs review.

`deliver.body` uses the same `_check`. A PR body holds nothing that changes between runs, so after this ships every open PR's body changes once, on the next run: one PR update each, no push, no CI.

The record keeps `compared` and every list in full. Against run `20261213T072347Z`, the report should drop from 380 KB to a few tens of KB.

### 11. The prepare record gets a new schema version

The new version is the current one plus:
- `started_at`, `finished_at`, and `timings` (decision 1);
- `decisions` (decision 5);
- `access_denied` (decision 9);
- `prs` and `prs_state` (decision 7);
- `spend`: the cap, this run's spend (with the count of steps counted at their budget because their cost is unknown), and the units deferred for the cap;
- `status_issue`: `state` (`opened`, `updated`, `unchanged`, `left_closed`, `skipped`, `not_done`, `failed`), `issue` (number and URL) when one was found or opened, `reason` for `not_done` and `failed` (tokens redacted, cut like other details), `duplicates` (other open status issues), `needs` (the keys of this run's "what needs you" items, for the next run's comparison, decision 12) and `commented` (whether a comment was added);
- on an agent step: `files` (the paths of decision 3, relative to the run directory, none absolute or with `..`), `cut` per file, `tool_calls`, `started_at` and `seconds`;
- on a step that ran a command or read a log: `outputs` (decision 4);
- on `ci`: `read_at`, and the state `not_started` (decision 6);
- optional `integration`: `branch`, `head`, `units` (in it), `held_out` (`{unit, outcome}`), and `release_pr` (`number`, CI state, `awaiting_approval`, `dry_run`: `passed`, `failed`, `unknown` or `not_run`). This change defines its shape and renders it; `green-update-prs` fills it.

`green-update-prs` also bumps the prepare record (to v2). The change that lands second takes the next number and includes the other's fields; the dashboard reads every version, and older records stay as they are on disk. The report renders the newest only.

### 12. The status issue: found by author and marker, replaced each run, a comment only for new needs

- **Identity:** an issue on the subject whose author is the machine account and whose body starts with `<!-- sdlc-status-issue -->`. Its title is `Factory status: dependency updates`. Labels can't be set without triage rights, and a search by title or label would let anyone add one that matches; author and marker together can only be made by the machine account.
- **Finding it:** `GET /repos/{subject}/issues?creator={account}&state=all&per_page=100`, every page, with the machine token (its own issues; the scan's read-only token keeps its permissions). Items with `pull_request` are PRs and skipped, and `user.login` is checked as well as the filter. A page that can't be read is `not_done` with the reason: nothing is opened or edited, since "none found" might not be true and would make a duplicate.
- **Which one:** the status issues, highest number first. If the highest is open, it is updated, and other open ones are recorded as `duplicates` (left as they are; the maintainer can close them). If the highest is closed, the state is `left_closed` and nothing is written (decision 13). If there is none, one is opened.
- **Updating:** `PATCH` its body, only when it differs (CRLF and a trailing newline ignored, as for PR bodies); otherwise `unchanged`. The body holds the run's time, so in practice each run edits it. An edit notifies no one.
- **A comment for new needs:** an item's key is its kind and its PR, or its unit when it has no PR. The run compares this run's keys with the `needs` of the newest earlier valid record of the subject that updated or opened the status issue. When keys are new, and the issue was updated (not opened, which notifies by itself), the run adds one comment listing the new items in the same fixed text as the body. When no earlier record has `needs`, every item counts as new. Items that went away add nothing. No `@` mention: the rendering neutralises it; a comment notifies the issue's participants and the repository's watchers, which is the point.
- **When:** after closing gone PRs and reading the PR states, once the record has been built and validated with `status_issue: not_done` ("the run stopped before it got there"). The body is rendered from that record, the issue updated, the comment added when due, the result put into the record, and the record validated again and written. An invalid record updates no issue. A failure is recorded and printed, and changes no unit's outcome and not the exit code. `--no-status-issue` skips it (`skipped`).
- **Scratch runs** update the scratch repository's own status issue, so the whole path is tried there first.

### 13. A closed status issue stays closed

The run treats a closed status issue like a PR the maintainer closed: it is their decision, and the system doesn't override it. It doesn't edit, comment on, reopen or replace it; the record says `left_closed` with its number, and the terminal and the report's context line say that runs don't update it and that reopening it resumes. "What needs you" is still on the terminal and in the report. The machine account never closes the issue itself, so a closed one was closed by someone else; the closer isn't read.

### 14. The status issue renders only enumerated fields

`sdlc/status_issue.py` renders from the prepare record only, never from the scan record, so nothing of the Dependabot alerts or advisories the scan read reaches it. It uses only:
- `prepared_at`, the scanned commit, the subject;
- per unit: name, breaking, targets (dependency, current, version), outcome, PR number, CI state, `awaiting_approval`, the review mark, and repair state;
- the closed PRs' units and numbers, and the counts of the other PR lists;
- the "what needs you" items, and the "what the factory holds" items (decision 9);
- the `integration` part, when there is one: the branch name, its units, the units held out with their outcome, and the release PR with its CI and dry-run state.

Each outcome, state and kind is shown as fixed text from a table in the module, never the record's own detail, reason, `because` or failure text, which can quote paths or upstream names. Costs, session ids, refused hosts, file paths, timings and decisions are left out; the `permission` item for refused hosts gives their count only, and `spend` says the cap is reached without amounts. Names, versions and the branch name go through `report.text`, which neutralises mentions and issue references; PR links are built from the subject and the number (`deliver.pr_link`), and the branch link from the fork and the name, never taken from the record. The body is:

```
<!-- sdlc-status-issue -->
This issue is kept by the SDLC system's machine account; its body is replaced on every prepare run, and a comment is added only when something new needs you. Close it to stop the updates; reopen it to resume.

**Last run:** 2026-12-13 07:23 UTC, scan of main at e93d706: 9 units.

## What needs you
- Approve CI: [#140](...) (lifecycle-go-1.25)
- Review a breaking change: [#142](...) (lifecycle-go-1.25): CI passed
...

## What the factory holds
- security-nuget-messagepack: no applier yet
- security-go-github.com-klauspost-compress: CI failed after its repair
...

## Integration
...

## Units
| Unit | Targets | Outcome | PR | CI |
...

## PRs closed this run
...
```

The body is kept under 60,000 characters (GitHub's limit is 65,536): "what needs you" is whole first; then the factory's holds, the integration and the unit rows are cut from the end with `... and <n> more; the run's prepare.md lists them all`. A PR link in an issue body adds a "mentioned this" reference to that PR's timeline; that is GitHub's behaviour for any link to a PR and only shows on the PR.

### 15. The dashboard is one static HTML file, built from the records, and points at improvement areas

`sdlc dashboard [--runs runs] [--out runs/dashboard.html]` walks `<runs>/<owner>/<repo>/<commit>/<time>/`, reads each `prepare.json` of any known version and validates it against its version, and notes each `prepare.invalid.json` and each record it can't read or validate. Scan-only runs are left out. Fields a version doesn't have are shown as not recorded, never as zero.

For each subject, newest run first:
- **Outcomes over time:** a stacked bar per run of the units per outcome.
- **Agent cost:** per run, the sum of `cost_usd` of the agent steps with `this_run`, and the count of agent steps whose result is an error without a cost, shown as unknown; the run's spend against its cap, and the units the cap deferred.
- **Repairs:** per run, the repairs by state; and per repair, whether a later run read that unit's CI as passed on a branch that carries a repair ("followed by green CI"), failed, or hasn't yet.
- **CI:** per run, the units by CI state; the pass rate is passed over passed plus failed, with pending, `not_started` and unknown counted beside it, never in it.
- **PRs:** from the latest record's `prs`: open, merged and closed, merges per week, and time to merge (median and slowest), the release PR included. For records without `prs`, a PR seen earlier and in neither list of the latest is "no longer seen (merged, or closed outside a run)", never merged.
- **What needed the maintainer:** items per category per run.
- **Where to improve:**
  - repair success: repairs followed by green CI over repairs that ended;
  - cost per outcome: agent spend summed and per unit, by the unit's outcome, so spend on units that didn't ship stands out;
  - the most common reasons, counted over all runs: decision ids of `apply`, `check`, `repair` and `deliver` that stopped a unit (refusal ids included), check failure kinds, and the names of failed CI checks (public names from the subject's workflows);
  - the slowest steps: the median and longest `seconds` per step id;
  - how often the agent ran each tool, per role, and how many agent runs never ran a build command (`Bash` count zero).
- **Runs:** a table with the time, commit, counts and a relative link to each `prepare.md`; unreadable and invalid records listed by path.

The HTML is generated with the standard library: every value through `html.escape`, charts as inline SVG computed in Python, no script, and a `Content-Security-Policy` meta of `default-src 'none'; style-src 'unsafe-inline'; img-src data:`. PR links are built from the subject and the number. The default output sits in the gitignored `runs/`. It never calls GitHub.

**Alternative:** a JS charting library or a notebook. Either brings a dependency or a network load for a page read once a week; inline SVG for bars and lines is enough.

## Risks / Trade-offs

- [An agent file holds a token the agent encoded or split] → Redaction catches whole values only, as for the proxy log. The files stay in the gitignored run directory, never in the record, a commit, a PR or the issue, and the docs say never to publish them. The token can be revoked.
- [The raw stream holds every tool result whole, including subject files and CI output] → It is public data from a public subject and the agent's own text, capped at 50 MB, redacted, local. It is the price of diagnosing without running again, which the maintainer asked for.
- [A tool result prints escape sequences that attack the terminal running `tail -f`] → Every readable line passes `progress.safe`. The `.jsonl` is JSON-escaped and not meant for a terminal; the docs say to read it with a JSON tool.
- [Stream output changes how the result is read] → The result is still the strict, session-checked JSON of today, taken only from the stream's last line. Tests feed streams with no result, a fake result mid-stream, an oversized line and a timeout.
- [The tool call counts come from the agent's stream] → They are counts, shown on the dashboard, and decide nothing. A name that isn't plainly a tool name counts as `other`.
- [The CI wait adds up to a minute per pushed unit] → It is timed, so the dashboard shows the cost; the alternative (one pass at the end) is noted in decision 6.
- [A $5 cap per run leaves room for about one agent step] → That is the maintainer's decision; deferred units say so in "what needs you" and run first in a later run, and the dashboard counts how often the cap defers.
- [A step's cost is unknown after an error] → It counts at its full budget, so unknown spend never lets the run pass the cap.
- [The status issue is public, and states which security units have no PR yet] → The information is derived from the public code and public advisories, and the issue holds nothing from Dependabot alerts.
- [The machine token now writes issues and comments on the subject, beyond the fork and PRs that ADR-0001 names] → The token already has the scope; the use is limited to the one issue the account authors, found by author and marker. The README's decisions say so. If the subject later restricts interactions, the issue fails and the record says so, as a `permission` item.
- [A comment per new need could get noisy] → Only new keys comment, one comment per run at most; the factory holds everything outside the policy without asking.
- [Every open PR's body changes once when the short check ships] → One PR update each, no push and no CI; the next run shows `updated` for them.

## Migration Plan

- Ship behind no flag: the first run after the change writes the new record version, the short report, the logs and evidence, updates every open PR body once, and opens the status issue (on the scratch repository first, then the subject).
- Rollback: `--no-status-issue` stops the issue; `--agent-spend-cap` can be raised for a run; reverting the change returns to the previous record version, which the old code writes as before. A status issue left behind can be closed by the maintainer.

## Decisions on the earlier open questions

Decided under the autonomy policy; none is a security or permission item.

1. **A status issue the maintainer closed:** left closed, nothing written, no new one; reopening resumes (decision 13). Closing is the maintainer's explicit stop switch, as a closed PR is respected; the terminal and the report still carry "what needs you", so nothing is lost locally.
2. **Security units without a PR in the public issue:** every unit is shown. What the issue shows follows from the public code and public advisories, and nothing from Dependabot alerts reaches it; hiding it would leave the maintainer without the whole picture in the escalation channel. Such a unit appears under "what the factory holds", not as a request, unless the policy's categories apply.
3. **Telling the maintainer when something new needs them:** a comment, only when "what needs you" gains an item since the last run (decision 12). With the factory deciding everything else, the status issue is the only channel through which it asks; an edit notifies no one, so without the comment a new need would go unseen until the maintainer looked.
4. **Keeping the raw agent stream:** reversed by the maintainer: kept, as `.jsonl` beside the readable log (decision 3).
5. **Showing the agent's lines on the terminal:** no; only the progress line naming the log, which `tail -f` follows. The policy keeps the maintainer out of routine work, so the terminal shows steps and needs, not turns; the files keep everything.
6. **Merged PRs in the dashboard:** reversed by the maintainer: each run records every machine-account PR's state, so merges and time to merge are measured (decision 7).

## Open questions

None. The spend cap, the last one, was decided by the maintainer: $5 of agent cost per prepare run (decision 8).
