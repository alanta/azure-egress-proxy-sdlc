# Design

## Context

What a prepare does and shows today, on `main` after `integrated-release` and `slim-prepare`:
- **One pass per run.** `prepare.prepare_units` builds `sdlc/integration`, pushes it, reads the fork's CI, reads or dispatches the release dry run, judges it with `prepare/fork.releasable`, and opens, updates or keeps the release PR (`release`). A stage that waits on GitHub leaves its state pending, and the next run, started by hand, reads it again. A watched change takes four or five runs.
- **`releasable()`** returns `{value, waits_for}`, where `waits_for` is text for the report. Code can't tell from it whether a stage is pending, failed or unknown.
- **`Run`** (`prepare/run.py`) holds the run's inputs and spending (`given`, `spent`, `tools`) beside what one pass reads: `unexpected`, `release_pr`, and the cached `_verified`, `_guard`, `_identity` and `_workflows`. Nothing in `prepare/` takes a clock or a sleep.
- **The terminal** shows the scan, then `<unit>: <outcome>` through `report=print` as each unit ends, then the record's paths. `cli.prepare` passes no reporter.
- **The agent:** `agent.command` runs `claude -p ... --output-format json`; `sandbox.Sandbox.run` captures its output with `_bounded_run`, redacts every token, and hands back the JSON result for `agent.parse_result`. The turns are never kept.
- **Escalations:** the record's `escalations` (`prepare/records.escalations`) are ADR-0003's "Needs the maintainer" list, with a category and what they concern. ADR-0003 names a status issue on the subject as the channel that carries them.
- **The record:** v2 (`schemas/prepare-record.v2.json`), validated by `prepare_record_v2`, which imports v1's helpers from `prepare_record`, which imports v2 back lazily to dispatch by version.
- **The machine account** `alanta-factory` has a classic token with `repo` and `workflow`. It is no collaborator on the subject, so on the public subject it can open, edit and comment on its own issues, but can't set labels. It owns its fork, `alanta-factory/azure-egress-proxy`, where issues are off, as GitHub sets them on a new fork.
- **The fork guard** (`fork_guard`) reads the fork's Actions settings, workflows, secrets, variables, environments and the token's scopes. It doesn't read whether issues are enabled.
- **Code size:** `cli.py` (602 lines), `cli.prepare` (100), `cli.build_parser` (88), `sandbox.py` (853) and `Sandbox.run` (82) are in `scripts/ci/code-size-baseline.json`, and an entry may not grow past its size without a reason.

Constraints from AGENTS.md and ADR-0002 apply throughout: this repository is public; upstream and agent text is untrusted; unknown is reported as unknown; each part starts as the simplest version that is still real.

## Goals / Non-Goals

**Goals:**
- One watched run takes a change from building the integration to a release PR whose CI on the subject is known, or stops at the first stage that fails or can't be read.
- See, while a run goes, which step runs and for which unit, and follow the agent's turns with `tail -f`.
- One issue on the subject that says what the factory last did, where the release PR stands, and what needs the maintainer, safe to render in public.
- A notification to the maintainer when something new needs them, and only then.
- One module owns the current record version.

**Non-Goals:**
- A TUI, colours or an interactive viewer. Plain lines and `tail -f` are the simplest real version.
- Everything the proposal lists as deferred.
- Scheduling or running in CI. Without `--follow` a run behaves as today, which suits a scheduled run later.
- Pruning old run directories.

## Decisions

### 1. `--follow` is an outer loop that runs the existing pass again

`prepare/follow.py` holds `follow(checkout, run, entries, timeout, clock, sleep, keep)`. It calls `prepare_units` on the same checkout and scan record, reads the pass's stage states (decision 2), the release PR's action and its CI on the subject, and decides (`decide`), in this order:

| After a pass | Then |
|---|---|
| an unexpected error stopped a unit or the release PR (`run.unexpected`) | stop: `unexpected` |
| the release PR couldn't be read, pushed or opened (`failed`) | stop: `failed` on `release_ci` |
| the release PR was opened or updated, or kept holding the integration's tip, and its CI on the subject passed, failed, can't be read or awaits the maintainer's approval | stop: `release_pr` on `release_ci` (approval is a need for the maintainer, decision 8) |
| the same, its CI pending or not started | wait for `release_ci` |
| the fork's CI failed while a search for the culprit is under way | wait for `ci` on the prefix the search tests |
| a stage is `failed` or `unknown` | stop: `failed` or `unknown`, naming the stage |
| a stage is `pending` or `not_started` | wait for it |
| nothing waits (no unit, or a release declined; `release_ci` doesn't count without a release PR) | stop: `nothing_to_release` |

A wait sleeps `FOLLOW_INTERVAL` and makes another pass, unless the time limit would pass first: then it stops with `time_limit` on the stage it waits for. A release PR kept on an older head while the integration moved on doesn't stop the run: the stages decide.

- **The release PR's CI:** after the release PR is opened or updated, a pass keeps it and reads its CI on the subject (`_with_release_ci`, as today), so the run waits for that CI like any other stage and ends with it known: passed, failed, unknown, or pending at the time limit or while it awaits approval.
- **Limits:** `--follow-timeout` in minutes, default 90, ends the run. `FOLLOW_INTERVAL` (120 seconds) and `START_LIMIT` (10 minutes) are constants. A pass reads the fork's settings, branches and CI, so 30 passes an hour stay well inside the read token's rate limit.
- **`not_started`:** CI with no check runs yet on a tip, on the fork, on the release PR or on the search's prefix, or a dry run the run dispatched that GitHub doesn't list yet. Right after a push or a dispatch that is normal, so `follow` waits on it, but only for `START_LIMIT` from the first pass that saw it on that commit; after that it is `unknown` and the run stops. A dry run dispatched in an earlier pass isn't dispatched again (`Run.dispatched`). Without `--follow` it is reported as today.
- **What each pass does:** exactly what a run does today. A pass that finds the integration on the fork keeps its groups without building them again (91 groups were kept in the real runs so far), so a pass that only waits changes nothing and spends nothing. The guard is read again in each pass, as it is before each push.
- **The cap and the agent limit count over the whole run** (decision 3): a repair in a later pass gets what is left of the run's cap.
- **Each pass writes its own record,** as it ends, exactly as a run without `--follow` writes its one: its units, its own agent steps, and its own spending, whose cap is what the earlier passes left of the run's (none once their cost is unknown, since no step starts then). So every record holds version 2's checks unchanged, and no pass's evidence is lost when a later pass keeps a group or finds a unit already attempted. The records are `prepare.pass-<n>.json` and `.md` in the run directory, and the last is also `prepare.json` and `prepare.md`. Each has `follow`: the pass's number, the stage the next pass waits for or why the run stopped and on which stage, the seconds so far, and the run's spending so far against its cap, so a reader needn't add the passes up. The report shows the last pass as before, with a line per earlier pass naming its record. The status issue and the need issues (decisions 7 and 8) are written once, after the last pass.
- **The clock and the sleep are injected,** so the tests run a whole followed run on the fake GitHub without waiting.

**Alternative:** wait inside each stage (`_on_fork`, `_dry_run`, the release PR). That threads polling through three stages, each with its own time limit, and a stage that waits can't let the next pass build again when the fork moved. The outer loop is about a hundred lines and leaves the pass as it is (architecture review, proposal 4).

### 2. `releasable()` returns structured stage states

`releasable()` returns, besides `value` and `waits_for`, `stages`: one entry per condition it checks, in order, `{stage, state}`:
- `stage`: `unit` (a unit on the branch), `push`, `ci` (the fork's CI on the tip), `dry_run`, or `release_ci` (the release PR's CI on the subject, for the same tip);
- `state`: `passed`, `pending`, `not_started`, `failed`, `unknown`, or `not_needed`; `release_ci` also says when it awaits approval.

The text of `waits_for` is derived from `stages` and the record fields it reads today, so the report doesn't change. The mapping is one table in `prepare/fork.py`: for instance a CI that failed only on pre-existing checks is `failed`, since it blocks the release and the dry run is never dispatched; a dry run that passed on another commit or built nothing is `unknown`, and one not started is `pending`, waiting on the stages before it; a push that wasn't needed is `not_needed`, and one not attempted is `unknown` while the guard is, else `failed`; CI not read on the tip is `pending` when the tip or `sdlc/base` was pushed this pass, else `unknown`. The record keeps `stages` under `integration.releasable` (decision 6). `follow` decides from `stages` only, never from text.

### 3. `Run` separates the whole run from one pass

What one pass reads moves into a `Pass` dataclass that `Run` holds as `run.this_pass` and that `follow` replaces before each pass: `release_pr`, `verified`, `guard`, `identity` and `workflows`, and `spent_before`, what the run had spent when the pass started, from which the pass's record takes its own spending and cap (decision 1). What holds for the whole run stays on `Run`: the inputs, `given`, `spent`, `tools`, `dispatched` (the tips whose dry run this run dispatched), `unexpected` (an unexpected error in any pass fails the run), the caches keyed by commit or module (`_base_inventories`, `_go_mods`), and the progress reporter (decision 4). A run without `--follow` has one pass, so it behaves as today, and every existing test passes unchanged apart from where it reads a moved field.

### 4. Progress is a line per step, on standard error and in `progress.log`

`progress.py` holds the reporter and `safe(text, tokens)`:
- **`safe`:** every token's value replaced by `[redacted]`, then ANSI escape sequences, C0 and C1 control characters other than tab, and Unicode format characters (bidi controls, zero-width characters) removed; a line is cut at 300 characters. Every line that reaches the terminal or a log file passes through it, so a name, a version or a tool's output can't steer the terminal of whoever runs `tail -f`.
- **The reporter** prints `HH:MM:SSZ <unit>: <what>` (or `HH:MM:SSZ <what>` for a run-wide step) to standard error, and appends it to `progress.log` in the run directory, which exists once the scan has written its record. It is a field of `Run` with a no-op default, so tests that don't care pass nothing.
- **Where it's called,** the steps of a pass: per unit, deciding from the branch, applying (the applier, or the agent with its role and the unit's goal: `agent applying Go 1.25 to 1.27.5`, more targets as their count and the first ones), checking, verifying, repairing; then pushing, reading the fork's CI, the dry run, the release PR; and with `--follow`, each pass and each wait (`waiting 120s for ci (pending); pass 3`) and why it stopped.
- **Standard output holds only how the run ended,** printed once by `Records.finish` after the last pass: a `<unit>: <outcome>` line per unit, then `status issue: …` and `need issues: …`, what came of the issues (decisions 7 and 8). A run that an error stops prints none of them; the error goes to standard error with whether earlier passes' records were kept.

**Alternative:** Python's `logging`. Handlers and levels aren't needed, and they make the plain line harder to keep exact in tests.

### 5. The agent's stream becomes a readable log

`agent.command` switches to `--output-format stream-json --verbose`. Its standard output is then one JSON event per line, ending with a `result` event whose fields are today's JSON result.

- **Reading it:** the sandbox's bounded run reads the container's standard output line by line and hands each line, redacted, to a sink the caller gives; standard error goes to the same sink as `stderr` lines. `agent_log.py` holds the sink. It keeps the last line that parses as an object with `"type": "result"`, and only when it is the stream's last non-empty line: a result the agent's text imitates mid-stream is not a result. `Result.stdout` becomes that line, or empty, so `agent.parse_result` reads it against the same strict schema and session check as today, and a stream without a result is the same "isn't a JSON result" error. A line over 1 MiB isn't buffered and can't be the result.
- **The log:** `logs/<unit>-<role>.log` in the run directory (`apply`, `repair`, or `integration-repair` for the integration's repair), a numeric suffix when it exists, the unit's name used only when it matches `[A-Za-z0-9._-]+`, else a short hash. Opened before the container starts and flushed per line. Each event renders as lines through `progress.safe`: the session's start and model; the agent's text; each tool call with a short input (the command for `Bash`, the path for `Read`, `Edit` and `Write`, compact JSON cut short otherwise); each tool result's first 2,000 characters and how many were left out; thinking as its length only; standard error lines; the final result's subtype, turns and cost; anything else as its event type. The file stops at 20 MB with a `[cut at 20 MB]` line; the stream is still read to its end. The progress line that starts the agent names the log.
- **The record:** the agent step gets `log` (its path, relative to the run directory) and `tool_calls`, a count per tool name. Only Claude Code's own tools are counted by name, from an allowlist (`agent_log.TOOLS`: `Bash`, `Read`, `Edit`, `Write` and the others it ships); any other name counts as `other`, since a name is the agent's text and could carry a token's value past redaction as a JSON escape. The count decides nothing and can't raise or lower a gate (ADR-0002).
- **Never read back:** the log holds the agent's untrusted text and the public subject's files and CI output. No code reads it; the record, the report, commits, PR bodies and the status issue take nothing from it. Redaction catches whole token values only, so the log must never be published, and the docs say so.
- **Where it lives:** the line reading and rendering live in `agent_log.py`, because they are about the agent's stream, not about containers; `Sandbox.run` only takes the sink and passes it to the bounded run. If that grows `Sandbox.run` or `sandbox.py` past its baseline entry, the entry is raised with a why rather than split for the number.

**Alternative:** keep `--output-format json` and follow the container with `podman logs -f`. Two readers of one container, and the result and the log would come from different streams.

### 6. Prepare record v3 has one owner; v1 and v2 are frozen

- **`prepare_record.py`** keeps only what is the same for every version and what the builder uses: the diff policy, `canonical_targets`, `DETAIL_LENGTH`, loading a schema, and `validate_prepare_record(record, version)`, which picks the version's module. It holds no version's validator.
- **`prepare_record_v1.py`** takes v1's validator, as it is. **`prepare_record_v2.py`** stays as it is. Both are frozen: they validate old records and change only to fix how they read them. Neither imports a newer version's module, so the cycle goes.
- **`prepare_record_v3.py`** owns v3: its schema's validator and the checks of its new parts. A helper both v2 and the builder use (`added_modules`, `agent_steps`) moves to `prepare_record.py`, so the builder never imports a frozen module. v3 is v2 plus new parts, so its validator runs v2's checks on the part that is unchanged and adds checks for the new parts only. A new check is added only when it guards what is published or rendered (the status issue and the need issues, decisions 7 and 8); none re-proves what the builder already guarantees.
- **v3's new parts:** `follow` (when the run followed: `passes`, `stop`, `stage`, `seconds`); `integration.releasable.stages`; on an agent step, `log` (relative, no `..`, under `logs/`) and `tool_calls`; `status_issue` (decision 7); and `needs` (decision 8). The run writes v3 from the first task that adds a part, and each later task adds its part to it within this change.
- **Pruning v2's existing checks** is left out: it is a restructuring of its own, which the maintainer chooses.

### 7. The status issue: found by author and marker, its body replaced each run

- **Identity:** an issue on the subject opened by the machine account whose body starts with `<!-- sdlc-status-issue -->`, titled `Factory status`. Labels can't be set without triage rights, and a title or label search would let anyone match; author and marker together can only be made by the machine account.
- **Finding it:** the machine account's issues on the subject (`creator`, `state=all`), every page, with the machine token; pull requests skipped and `user.login` checked. A page that can't be read makes the result `not_done` with the reason, and nothing is opened or edited, since "none found" might not be true and would make a duplicate.
- **Which one:** the status issue with the highest number. Open: its body is replaced when it differs (`updated`), else `unchanged`. Closed: `left_closed`, nothing written, no new one opened: the maintainer closed it, as a closed release PR is respected; reopening it resumes. None: one is opened (`opened`). Other status issues are left as they are.
- **When:** at the end of the run, after the record is built and validated with `status_issue: not_done`; then the body is rendered from it, the issue written, the result put into the record, and the record validated again and written. An invalid record writes no issue. A failure is recorded (`failed`, the error redacted and cut) and printed, and changes no unit's outcome and not the exit code. With `--follow`, once, after the last pass.
- **The body,** from enumerated record fields only, each value as fixed text from a table in the module:
  ```
  <!-- sdlc-status-issue -->
  This issue is kept by the SDLC system's machine account. Its body is replaced on every prepare run. Close it to stop the updates; reopen it to resume.

  **Last run:** 2026-12-19 07:23 UTC, scan of main at e93d706.

  ## Release PR
  #154 opened; CI on it passed. (or: none yet; the integration waits for the release dry run)

  ## Needs the maintainer
  - Review: go-proxy (a breaking change), [alanta-factory/azure-egress-proxy#3](...)
  - Permissions: a setting of the fork's guard isn't met: <setting name>
  (or: nothing)

  ## Units
  | Unit | Outcome |
  ```
  The release PR line is built from `run.release_pr`'s action and number and from the stage states; the needs from `escalations`' category and what they concern (a unit name or a guard setting name), never their `reason` or `evidence`; the units from their name and outcome. Names go through `report.text`, which neutralises mentions and issue references; PR links are built from the subject and the number. Free text from the record (details, reasons, evidence, errors), costs, hosts, paths, and anything from the scan record beyond the commit stay out. The body stays under 60,000 characters: the needs are whole, and the unit rows are cut from the end with how many were left out.
- **The record's `status_issue`:** `state` (`opened`, `updated`, `unchanged`, `left_closed`, `skipped`, `not_done`, `failed`), `issue` (number) when there is one, and `reason` for `not_done` and `failed`. The terminal prints the result; for `left_closed` it says how to resume.
- **Scratch runs** keep the scratch repository's own status issue, so the whole path is tried there first.

### 8. A new blocking need opens an issue on the fork that mentions the maintainer

Editing the status issue notifies no one. When something new blocks until the maintainer acts, the factory opens an issue on its own fork, `alanta-factory/azure-egress-proxy`, that mentions the maintainer, so GitHub notifies them. The mention is the only notification.

- **A need** is an escalation of the record (`escalations`), or the release PR's CI awaiting approval. Only a need that blocks until the maintainer acts gets an issue: an escalation whose `holds` isn't `nothing`, or CI awaiting approval. That is a unit held for supply chain, a guard setting that stops every push (permissions), a unit or the integration's repair held for spending, and the release PR's CI awaiting approval. A review escalation blocks nothing: the unit is released, the release PR lists its reasons under "Needs review", and the status issue lists it, so it gets no issue. Its key is stable and built from enumerated fields only: the category, and what it concerns (the unit name, the guard setting, or the release PR's number), hashed to `sha256` hex. The issue's body starts with `<!-- sdlc-need: <category> <key> -->`; the category is there so that the record can name it for an issue closed when its need is gone.
- **Finding them:** the machine account's issues on the fork, every page, with the machine token; pull requests skipped, `user.login` checked, the marker at the start of the body. A page that can't be read makes the result `not_done`: no issue is opened or closed.
- **One issue per need:** for each need of this run, when no issue with its key exists, one is opened. While one with its key is open, nothing is written. When one with its key was closed by the maintainer (closed and not by the machine account, `closed_by` read from the issue), it isn't reopened or opened again; the need stays in the status issue. When an issue with the key was closed by the factory, a need that comes back opens a new one.
- **Closing:** an open need issue whose key isn't among this run's blocking needs is closed by the factory, so one an earlier run opened for a review escalation is closed as gone, with no comment. Unknown is not gone: an issue is left open when this run couldn't establish its need, one of a unit whose outcome is `deferred`, `verify_unknown` or `refusals_unknown`, or one of approval when the release PR's CI wasn't read (the release PR failed, or its CI is missing or `unknown`). Only a run whose needs were all read closes anything: a record whose escalations couldn't be built writes nothing.
- **The body and title,** like the status issue's, from enumerated fields with fixed text: the title `Needs you: <category> <what it concerns>`, the body the marker, `@alanta` as a fixed string from the configuration (`MAINTAINER`, never from the record), the category's fixed text, the concerned name through `report.text`, and a link to the status issue. Untrusted upstream text (release notes, advisories, PR bodies, dependency names beyond `report.text`) and the escalations' `reason` and `evidence` never reach a title or a body; a dependency or unit name in a title goes through `report.text` too, so it mentions no one else and references nothing.
- **The status issue links them:** each need in "Needs the maintainer" links its fork issue when there is one.
- **The record's `needs`:** `state` (`done`, `not_done`, `failed`), and per need its key, category and issue number and what was done (`opened`, `open`, `closed_by_maintainer`, `closed`). A failure changes no outcome and not the exit code.
- **Issues on the fork:** GitHub turns them off on a fork. They are enabled once, as a setup step in `docs/running-a-prepare.md`, by the machine account on its own fork: `gh api -X PATCH repos/alanta-factory/azure-egress-proxy -F has_issues=true` with the machine token. That needs no new scope: the account owns the fork, and `repo` covers it. The run doesn't change the setting; when issues are off, the listing fails and the result is `not_done` with the reason. The scratch fork gets the same step.
- **The fork guard:** it doesn't read `has_issues` today, so it already accepts issues enabled. The task adds a test that the guard is met with issues enabled and still refuses every setting it refuses today, and the guard's documentation says issues on the fork are allowed and why. Issues are not Actions: an issue can't start a workflow on the fork while only `ci.yml` and `release.yml` are active and neither runs on `issues` events; the guard's workflow check already keeps any other workflow disabled.
- **`--no-status-issue`** skips both the status issue and the need issues (`skipped`), for scratch and test runs that shouldn't write issues.

**Alternative:** a comment on the status issue per new need. It notifies the issue's participants and the subject's watchers, not the maintainer by name, and it mixes notification into the status page; the maintainer preferred a separate issue on the fork.

### 9. Where the code goes

Each new module goes into `docs/code-map.md` in the task that adds it:
- `prepare/follow.py`: the loop and the constants of decision 1.
- `prepare/fork.py`: the stage states, beside `releasable`.
- `prepare/run.py`: `Pass`.
- `progress.py`: `safe` and the reporter. `agent_log.py`: reading and rendering the stream, and the tool counts.
- `status_issue.py`: rendering and writing the status issue, and keeping both kinds of issue in order; `need_issues.py`: the needs and their issues; `issues.py`: finding, opening and editing the machine account's own issues, which both use. One module for all three passed the module budget once a need whose state is unknown had to stay open.
- `prepare_record_v1.py`, `prepare_record_v3.py`: decision 6. `prepare/records.py` builds the v3 record and keeps writing it.
- `cli.py`: `--follow`, `--follow-timeout` and `--no-status-issue` are added to `build_parser` and passed through `cli.prepare`. Both are in the size baseline; their entries are raised by the lines the options take, with a `why` that says so (`build_parser` is one linear list of options; `cli.prepare` reads top to bottom as the prepare command's steps). Splitting them only to stay under the number would be the metric-driven split AGENTS.md warns against. `cli.prepare`'s record validation and writing moves to `prepare/records.py` as `write` because the status issue needs it twice, not for size. No new module is over the budget.

## Risks / Trade-offs

- [A followed run re-reads the fork every two minutes] → Each pass reads what one run reads today; at 30 passes an hour that stays inside GitHub's limit. The interval is a constant to change once a run shows the cost.
- [A pass that builds again spends again] → Spending counts over the whole run, and the cap of $5 holds across passes. A pass only builds again when the fork's branch doesn't hold what it needs.
- [A stage stuck pending keeps the run alive] → `FOLLOW_LIMIT` ends it as a run ends today, with the stage pending; `START_LIMIT` turns CI that never starts into `unknown`.
- [Stream output changes how the result is read] → The result is still the strict, session-checked JSON of today, taken only from the stream's last line. Tests feed streams with no result, a fake result mid-stream, an oversized line and a timeout.
- [An agent log holds a token the agent encoded or split] → Redaction catches whole values only, as for the proxy log. The logs stay in the gitignored run directory, nothing reads them back, and the docs say never to publish them.
- [A tool result prints escape sequences that attack the terminal running `tail -f`] → Every line passes `progress.safe`.
- [The status issue is public] → It renders only enumerated fields as fixed text, built from the prepare record and never from the scan's Dependabot alerts or advisories; names go through `report.text`.
- [The machine token writes an issue on the subject, beyond the fork and PRs] → Its scope already allows it, and the use is limited to the one issue the account authors. The maintainer decided it; the README's list of what the write credential does names it.
- [A need issue's title or body carries untrusted text] → They are rendered like the status issue, from enumerated fields with fixed text, names through `report.text`; the mention is a fixed string from the configuration.
- [Need issues pile up or flap] → One per key, never reopened or recreated while one is open or the maintainer closed it, and closed by the factory when the need is gone.
- [`@alanta` doesn't notify] → A mention notifies a user, not an organisation. Task 5.1 checks that the maintainer gets the notification; if not, `MAINTAINER` names the maintainer's own login.

## Migration Plan

- No flag beyond `--follow`: the first run after the change writes record v3, the progress lines and the agent logs, and opens the status issue, on the scratch repository first, then the subject.
- Setup: enable issues on the fork and the scratch fork (decision 8) before the first run.
- Rollback: reverting the change returns to v2, which the old code writes as before. `--no-status-issue` stops the issues for a run. A status issue or need issue left behind can be closed.

## Decisions the maintainer took

1. **The status issue lives on the subject,** as ADR-0003 says. The README's list of what the write credential does gains this one item.
2. **A new need opens an issue on the fork that mentions the maintainer,** not a comment on the status issue (decision 8).
3. **`--follow` waits for the release PR's CI on the subject,** and ends with it known (decision 1).

## Open questions

None.
