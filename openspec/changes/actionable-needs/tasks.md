# Tasks

Every task that changes logic gets a read-only review round, and the fixes that review finds, before it is ticked (AGENTS.md). Each task ends with its model: **opus high** for logic and untrusted values, implemented and reviewed with the strongest model at high effort; **sonnet medium** for docs and runs. Each also runs the pyright command of AGENTS.md on the files it changed, and `python3 scripts/ci/check-code-size.py`.

## 1. What an issue needs to know

- [ ] 1.1 Move what a need says into `src/sdlc/need_message.py`, without changing any text (design decisions 1 and 4):
  - from `need_issues.py`: `Need`, `CATEGORIES`, `TITLE_CATEGORIES`, `TO_DO`, `CLOSING`, `MARKER`, `MAINTAINER`, `need_text`, `setting`, `title`, `body` and the constants only they use. `need_issues.py` keeps `needs_of`, `awaits_approval`, `keep` and what they call. `status_issue.py` and `prepare_report.py` import from where each name now lives;
  - `release.package`, with `_REPEAT` and `_GO_DIRECTIVE`, to `report.py`. `release.title` uses it from there;
  - both modules in `docs/code-map.md`, and the docstring of `need_issues.py`, split over the two.

  Verify: `uv run pytest -m "not image"` passes with changes to imports only. **sonnet medium**.
- [ ] 1.2 Give the need issues their background (design decisions 2, 3 and 6). Requirements: "Link the run only when there is one", and the scenario "A followed run" of "Give the reason from a fixed list, and say when it isn't known":
  - `need_message.Background`, a frozen dataclass: the scan record, `attempts` (unit name to the unit's entry) and `run_url` (or None);
  - `need_message.run_url(environ)`: `https://github.com/<GITHUB_REPOSITORY>/actions/runs/<GITHUB_RUN_ID>` when `GITHUB_ACTIONS` is `true` and the result matches `fork_ci._RUN_URL`, made public; else None;
  - `Records` (`src/sdlc/prepare/records.py`) keeps `attempts`: `__call__` adds the entry of each unit whose marker's state is `pushed`, for every pass. `finish` calls `keep(prepared, attempts)`;
  - `cli.prepare` builds the `Background` from its scan record, those attempts and `run_url(os.environ)`. `status_issue.keep` passes it on to `need_issues.keep`, and that to `title` and `body`.

  Verify in `tests/test_need_issues.py`: `run_url` with the variables, without them, with `GITHUB_ACTIONS` unset, and with a repository or run id that doesn't match. In the tests of `Records`: two passes, the first with a `pushed` marker and the second with it `found`, hand `keep` the first pass's entry; a single pass that only finds the marker hands it none. **opus high**.

## 2. What an issue says

- [ ] 2.1 Write the `stuck` issue in `need_message.py`, exactly as under "Stuck" in the design. Requirements: "Show an update's versions and advisories in a bounded table", "Give the reason from a fixed list, and say when it isn't known", and the scenario "A stuck unit with security fixes":
  - the table, for any selected unit: rows merged by package and versions, those with advisories first and then by name; names by `report.package`, values cut to 100 characters and then through `report.text` or `report.version`; an advisory linked only when its id is letters, digits and hyphens; 20 rows and 3 advisories a row, each with how many are left out; no advisories column when there are none;
  - the reason, by the table in the design. "the agent changed nothing" becomes a constant in `prepare_record.py`, next to `FAILED_ATTEMPTS`, that `agent.py` also uses. No other `stopped.detail` is read;
  - the paragraphs shared by the categories: the run's report, the run without a page, an earlier run, how to try again, and the closing lines with the status issue, left out when there is none.

  The other categories keep their text until 2.2. Verify in a new `tests/test_need_message.py`: the design's stuck issue, title and body, equals what is rendered from a record with its values; one test per scenario of the three requirements; every reason in the design's table; a repair spent; both run variants; and in "A hostile value", `@someone`, `#12`, a URL, `|`, a newline and 500 characters as name, version and advisory id. **opus high**.
- [ ] 2.2 Write `supply_chain`, `permissions`, `spending` and `approval` the same way, exactly as in the design, and remove `TITLE_CATEGORIES`, `TO_DO` and `CLOSING`. Requirements: "Say what is at stake, why, and what the maintainer can do", "Tell the maintainer about each new blocking need with an issue on the fork", and the scenario "A refused host" of the reasons:
  - the settings of `fork_guard` with what each must be and its link, by the design's table. A setting without an entry gets the general text;
  - `spending` for the integration's repair, without a table.

  Verify in `tests/test_need_message.py`: each issue in the design equals what is rendered; a refused host in an escalation's evidence and in a step never shows; a hold that an earlier run made doesn't claim this run was refused anything; each setting `fork_guard.check` names has an entry or is one the design leaves to the general text; and a body with the largest table stays under `deliver.BODY_LIMIT`. In `tests/test_need_issues.py`, change what asserted the old texts. **opus high**.
- [ ] 2.3 Bring the documents in line:
  - `docs/running-a-prepare.md`: "What it says" and "A stuck unit" under "The need issues", and what closing an issue silences per category. Under "Escalations" and in the row `held`: after the allowlist is changed, a held unit also needs its branch `sdlc/<unit>` deleted, or a new commit on `main`;
  - `docs/adr/ADR-0003-escalation-policy.md`, "Resolving an item": the same correction to "The factory picks up the changed inputs on its next run".

  Verify: a fresh agent that reads only "Escalations" and "The need issues" says correctly how to release a unit held for a refused host, and what closing a `permissions` issue does. **sonnet medium**.

## 3. End to end

- [ ] 3.1 Let the maintainer judge two real issues on the scratch repository, never the subject. Do this after the merge, since the `factory` environment admits only `main`. Ask the maintainer's agreement first: it changes a setting of the scratch fork and the scratch repository's `main`, and may cost one agent repair of at most $1.50.
  - **A setting.** As the machine account, add an Actions variable `NEED_TEST` to `alanta-factory/azure-egress-proxy-scratch`. It holds nothing, and makes the factory push nothing. Run `gh workflow run factory.yml -f repository=alanta/azure-egress-proxy-scratch -f max-agent-units=0`. Then delete the variable.
  - **A stuck update.** Open a PR on `alanta/azure-egress-proxy-scratch`, for the maintainer to merge, that adds a target to `src/AppHost/AppHost.csproj` which runs before the build and fails it when that project's `packages.lock.json` contains the version of Aspire.Hosting that the last scan wants to update to. `main` still builds, the update doesn't, and the agent may not edit that file. Run the workflow again with `max-agent-units=1`. This run also closes the issue about the setting.
  - **The judgement.** Give the maintainer each issue without explanation, and ask: can you decide and act from this and its links alone? Follow every link, and check each value against the run's `prepare.json` and `record.json`.
  - **Clean up.** Revert that PR, which the maintainer merges, and run the workflow once more with `max-agent-units=0`. `nuget-root` joins again, and the factory closes the stuck issue.

  If `nuget-root` is no longer selected on scratch, use another update that is built from a project there. Verify: the maintainer says yes for both issues, both are closed by the factory, and the variable and the failing target are gone. A no becomes a task here. Record the runs as evidence. **sonnet medium**.
