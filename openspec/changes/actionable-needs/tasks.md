# Tasks

Every task that changes logic gets a read-only review round, and the fixes that review finds, before it is ticked (AGENTS.md). Each task ends with its model: **opus high** for logic and untrusted values, implemented and reviewed with the strongest model at high effort; **sonnet medium** for docs and runs. Each also runs the pyright command of AGENTS.md on the files it changed, and `python3 scripts/ci/check-code-size.py`.

## 1. See what happened

- [x] 1.1 Show the reports and the agent's logs on the run's page (design decision 1). Requirements of `factory-hosting`: "Show what a run did on its page", "Show agent logs as inert text", "Keep the run's page within GitHub's limit", "Publish nothing that holds a token's value":
  - `scripts/ci/write-run-summary.py <dir>`, stdlib only, finds the run directory under `<dir>` by its `prepare*.md` or `logs/`. It appends to the file named by `GITHUB_STEP_SUMMARY`, and prints nothing of what it read. The last report is `prepare.md`, or the highest pass's when that is missing. Passes are ordered by number, not by name;
  - a step in `.github/workflows/factory.yml` after the upload, with the upload's condition;
  - `docs/running-a-prepare.md`: "Finding a run and its output", "A failed search for token values" and "Publish an agent log only through the hosted run".

  Verify in `tests/test_write_run_summary.py`, one test per scenario, with a log that has fences of 3 and of 30 backticks, `</details>`, `::add-mask::`, invalid UTF-8 and more than 1 MiB; 11 passes; many logs at once; a directory with only `progress.log`. Run it on the artifact of run 51049905377: the log's end says why the agent changed nothing. **opus high**.

## 2. The need issues

- [x] 2.1 Give the need issues their background (design decisions 2, 3 and 6). Requirement: "Link what happened when there is a run to link", and the scenario "A followed run":
  - `need_issue_text.Background`, a frozen dataclass: the scan record, `attempts` (unit name to the unit's entry) and `run_url` (or None);
  - `need_issue_text.run_url(environ)`: `https://github.com/<GITHUB_REPOSITORY>/actions/runs/<GITHUB_RUN_ID>` when `GITHUB_ACTIONS` is `true` and the result matches `fork_ci._RUN_URL`, made public; else None;
  - `Records` (`src/sdlc/prepare/records.py`): `__call__` adds to `attempts` the entry of each unit with a marker in any state but `found`, for every pass, a later attempt replacing an earlier one, and `finish` calls `keep(prepared, attempts)`. The texts of 2.2 use a kept entry only for a unit whose marker the last record says was `found`; without one, an earlier run made the attempt. For any other state, the last record's own entry is this run's;
  - `cli.prepare` builds the `Background`; `status_issue.keep` passes it on to `need_issues.keep`, and that to `title` and `body`.

  Verify in `tests/test_need_issues.py`: `run_url` with the variables, without them, and with a repository or run id that doesn't match. In the tests of `Records`: two passes, the first with a `pushed` marker, or a `failed` one that did reach the fork, and the second with it `found`, hand `keep` the first pass's entry; a single pass that only finds the marker hands it none. **opus high**.
- [x] 2.2 Write the issues in `need_issue_text.title` and `body`, exactly as in the design, in place of `TITLE_CATEGORIES`, `TO_DO` and `CLOSING`. Requirements: "Say what is at stake, why, and what the maintainer can do", "Show an update's versions and advisories in a bounded table", "Give the reason from a fixed list, and say when it isn't known", "Tell the maintainer about each new blocking need with an issue on the fork":
  - move `package`, with `_REPEAT` and `_GO_DIRECTIVE`, from `release.py` to `report.py`, for the table (design decision 4);
  - "the agent changed nothing" becomes a constant in `prepare_record.py`, next to `FAILED_ATTEMPTS`, that `agent.py` also uses. No other `stopped.detail` is read;
  - the settings by the design's table; one without an entry gets the general text;
  - the per-unit `spending` need, which no run raises, loses its entry in `UNIT_CATEGORIES` and its tests. Its new text comes in 2.4.

  Verify in `tests/test_need_issues.py`: each issue in the design but spending equals what is rendered from a record with its values, and has at most 100 words outside the table, or 125 with a variant's sentence; one test per scenario of the first three requirements; every reason and both variants; a refused host in the evidence and in a step never shows; each setting `fork_guard.check` names has an entry or gets the general text; and for "A hostile value", `@someone`, `#12`, a URL, `|`, a newline and 500 characters as name, version and advisory id. **opus high**.
- [x] 2.3 Record that work waits for the agent's budget (design decision 7). Requirement: "Defer agent work above the spending cap":
  - `Run.withheld` (`src/sdlc/prepare/run.py`) says, besides why, whether the budget is the cause. `_apply_by_agent` and `_repair` (`prepare/unit.py`) and `_repair_integration` (`prepare/integration_repair.py`) then set `waits_for_budget: true` on the unit, or on the integration's repair;
  - `schemas/prepare-record.json`: that field, only on a unit left out without a result, or a `deferred` integration repair. Remove the escalation category `spending`, `integration` as an escalation's unit, and the state `held` of both repairs;
  - `prepare_record.py`: `_spending_problems` refuses the field when enough was left for a step, in place of its check on the escalation. Remove what `_escalation_problems`, `_holding`'s callers and the repair states do for spending alone.

  Verify in `tests/test_prepare.py`, with whole runs and a fake agent runner that reports costs: its steps reach the cap and the next two breaking units have the field; an unread cost gives it too; a run whose last agent step reaches the cap, with nothing after it, has it nowhere; `max_agents` and `agents` don't give it. In `tests/test_integration_repair.py`, the same for the repair. In `tests/test_prepare_record.py`, the field on another outcome, and with enough left, is refused. **opus high**.
- [x] 2.4 Raise the `spending` need and write its issue, exactly as in the design (design decision 7). Requirements: "Tell the maintainer when updates wait for the agent's budget", "Show the last run, the release PR and what needs the maintainer", "Tell the maintainer about each new blocking need with an issue on the fork":
  - `need_issues.needs_of` adds the one need, concerning `{"waiting": [{"unit", "targets"}, ...]}` in the order of the names, with `integration` for the repair. `keep` counts it among those that get an issue, and `_unsettled` follows the design's rule for its category;
  - `need_text` names the waiting updates, at most 5 and how many more, for the status issue; `prepare_report.render` lists the need under "Needs the maintainer", as it does the stuck units;
  - `title` and `body`: a row per update, 20 rows, 3 package names a row, and the amounts from `follow`, else from `spending`;
  - `Records` keeps a unit's `waits_for_budget` from the pass before when a later pass left it out without a result (design decision 7).

  Verify in `tests/test_need_issues.py`: the design's issue, and one test per scenario of the first requirement, with its three variants. In `tests/test_follow.py`, a followed run with a fake agent whose costs reach the cap in the first pass opens one issue after its last pass, with the whole run's spending; a second run with the same units opens none; one whose last pass can't read the waiting unit's marker, or can't verify it, still opens it; and one whose last pass integrates the unit, fails it or has no applier for it opens none. In `tests/test_integration_repair.py`, a run that can't read `sdlc/trial` leaves the issue about a waiting repair open. In `tests/test_status_issue.py`, one line without an amount. **opus high**.
- [x] 2.5 Bring the documents in line:
  - `docs/running-a-prepare.md`, "The need issues": what an issue says, what closing one silences per category, and the issue about the agent's budget. Under "Escalations" and in the row `held`: after the allowlist is changed, a held unit also needs its branch `sdlc/<unit>` deleted, or a new commit on `main`;
  - `docs/running-a-prepare.md`, the agent's budget: "Escalations" loses its `spending` row, and "The agent and its cap" and the row `deferred` say that the maintainer is told;
  - `docs/adr/ADR-0003-escalation-policy.md`: "Resolving an item" gets the same correction. Agent spending stays one of the four reasons to involve the maintainer, but as one notice per run, like a stuck unit, that holds nothing: "How an escalation is raised", "What happens to the item", "The channel" and "The spending limits";
  - `docs/code-map.md`: `need_issues`, `report` and the new script.

  Verify: a fresh agent that reads only "Escalations" and "The need issues" says correctly how to release a unit held for a refused host, and what closing a `permissions` issue does. **sonnet medium**.

## 3. End to end

- [ ] 3.1 Let the maintainer judge a real `permissions` issue on the scratch repository, never the subject (design decision 8). Do this after the merge, since the `factory` environment admits only `main`. No agent runs, and nothing is spent:
  - as the machine account, add an Actions variable `NEED_TEST` to `alanta-factory/azure-egress-proxy-scratch`, empty, or `x` if GitHub refuses that. The factory then pushes nothing there;
  - run `gh workflow run factory.yml -f repository=alanta/azure-egress-proxy-scratch -f max-agent-units=0`;
  - give the maintainer the issue without explanation, and ask: can you decide and act from this and its links alone? They judge the run's page it links to as well;
  - delete the variable, also when something fails, and run the workflow again.

  Verify: the maintainer says yes, every link works, the second run closes the issue, and the variable is gone. A no becomes a task here. Then say on #110 that the `stuck` issue, with the agent's log on the page, is judged when a real one occurs. **sonnet medium**.
