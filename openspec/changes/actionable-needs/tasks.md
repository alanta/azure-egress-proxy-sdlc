# Tasks

Every task that changes logic gets a read-only review round, and the fixes that review finds, before it is ticked (AGENTS.md). Each task ends with its model: **opus high** for logic and untrusted values, implemented and reviewed with the strongest model at high effort; **sonnet medium** for docs and runs. Each also runs the pyright command of AGENTS.md on the files it changed, and `python3 scripts/ci/check-code-size.py`.

## 1. See what happened

- [ ] 1.1 Show the reports and the agent's logs on the run's page (design decision 1). Requirements of `factory-hosting`: "Show what a run did on its page", "Show agent logs as inert text", "Keep the run's page within GitHub's limit", "Publish nothing that holds a token's value":
  - `scripts/ci/write-run-summary.py <dir>`, stdlib only, finds the run directory under `<dir>` by its `prepare*.md` or `logs/`. It appends to the file named by `GITHUB_STEP_SUMMARY`, and prints nothing of what it read. The last report is `prepare.md`, or the highest pass's when that is missing. Passes are ordered by number, not by name;
  - a step in `.github/workflows/factory.yml` after the upload, with the upload's condition;
  - `docs/running-a-prepare.md`: "Finding a run and its output", "A failed search for token values" and "Publish an agent log only through the hosted run".

  Verify in `tests/test_write_run_summary.py`, one test per scenario, with a log that has fences of 3 and of 30 backticks, `</details>`, `::add-mask::`, invalid UTF-8 and more than 1 MiB; 11 passes; many logs at once; a directory with only `progress.log`. Run it on the artifact of run 51049905377: the log's end says why the agent changed nothing. **opus high**.

## 2. The need issues

- [ ] 2.1 Give the need issues their background (design decisions 2, 3 and 6). Requirement: "Link what happened when there is a run to link", and the scenario "A followed run":
  - `need_issues.Background`, a frozen dataclass: the scan record, `attempts` (unit name to the unit's entry) and `run_url` (or None);
  - `need_issues.run_url(environ)`: `https://github.com/<GITHUB_REPOSITORY>/actions/runs/<GITHUB_RUN_ID>` when `GITHUB_ACTIONS` is `true` and the result matches `fork_ci._RUN_URL`, made public; else None;
  - `Records` (`src/sdlc/prepare/records.py`): `__call__` adds to `attempts` the entry of each unit whose marker's state is `pushed`, for every pass, and `finish` calls `keep(prepared, attempts)`;
  - `cli.prepare` builds the `Background`; `status_issue.keep` passes it on to `need_issues.keep`, and that to `title` and `body`.

  Verify in `tests/test_need_issues.py`: `run_url` with the variables, without them, and with a repository or run id that doesn't match. In the tests of `Records`: two passes, the first with a `pushed` marker and the second with it `found`, hand `keep` the first pass's entry; a single pass that only finds the marker hands it none. **opus high**.
- [ ] 2.2 Write the issues in `need_issues.title` and `body`, exactly as in the design, in place of `TITLE_CATEGORIES`, `TO_DO` and `CLOSING`. Requirements: "Say what is at stake, why, and what the maintainer can do", "Show an update's versions and advisories in a bounded table", "Give the reason from a fixed list, and say when it isn't known", "Tell the maintainer about each new blocking need with an issue on the fork":
  - move `package`, with `_REPEAT` and `_GO_DIRECTIVE`, from `release.py` to `report.py`, for the table (design decision 4);
  - "the agent changed nothing" becomes a constant in `prepare_record.py`, next to `FAILED_ATTEMPTS`, that `agent.py` also uses. No other `stopped.detail` is read;
  - the settings by the design's table; one without an entry gets the general text.

  Verify in `tests/test_need_issues.py`: each issue in the design equals what is rendered from a record with its values, and has at most 100 words outside the table, or 125 with a variant's sentence; one test per scenario of the first three requirements; every reason and both variants; a refused host in the evidence and in a step never shows; each setting `fork_guard.check` names has an entry or gets the general text; and for "A hostile value", `@someone`, `#12`, a URL, `|`, a newline and 500 characters as name, version and advisory id. **opus high**.
- [ ] 2.3 Proposal, only when the maintainer agrees (design decision 7): drop `spending` from the need issues. `keep` takes the needs of `supply_chain`, `permissions`, `approval` and `stuck` as blocking, in place of the check on what an escalation holds; `UNIT_CATEGORIES` goes. The line in `CATEGORIES` and the schema stay. Remove the tests of spending issues, and test that a spending escalation is on the status issue and gets no issue of its own. **opus high**.
- [ ] 2.4 Bring the documents in line:
  - `docs/running-a-prepare.md`, "The need issues": what an issue says, what closing one silences per category, and no spending. Under "Escalations" and in the row `held`: after the allowlist is changed, a held unit also needs its branch `sdlc/<unit>` deleted, or a new commit on `main`;
  - `docs/adr/ADR-0003-escalation-policy.md`, "Resolving an item": the same correction;
  - `docs/code-map.md`: `need_issues`, `report` and the new script.

  Verify: a fresh agent that reads only "Escalations" and "The need issues" says correctly how to release a unit held for a refused host, and what closing a `permissions` issue does. **sonnet medium**.

## 3. End to end

- [ ] 3.1 Let the maintainer judge a real `permissions` issue on the scratch repository, never the subject (design decision 8, a proposal). Do this after the merge, since the `factory` environment admits only `main`. No agent runs, and nothing is spent:
  - as the machine account, add an Actions variable `NEED_TEST` to `alanta-factory/azure-egress-proxy-scratch`, empty, or `x` if GitHub refuses that. The factory then pushes nothing there;
  - run `gh workflow run factory.yml -f repository=alanta/azure-egress-proxy-scratch -f max-agent-units=0`;
  - give the maintainer the issue without explanation, and ask: can you decide and act from this and its links alone? They judge the run's page it links to as well;
  - delete the variable, also when something fails, and run the workflow again.

  Verify: the maintainer says yes, every link works, the second run closes the issue, and the variable is gone. A no becomes a task here. Then say on #110 that the `stuck` issue, with the agent's log on the page, is judged when a real one occurs. **sonnet medium**.
