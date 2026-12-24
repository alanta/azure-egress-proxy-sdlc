# Tasks

Every task that changes logic gets a read-only review round, and the fixes that review finds, before it is ticked (AGENTS.md). Each task names its model: **opus high** for routing, applying and what may spend money or notify, implemented and reviewed with the strongest model at high effort; **sonnet** for docs and runs. Each also runs the pyright command of AGENTS.md on the files it changed, and grows an entry of `scripts/ci/code-size-baseline.json` only with a `why`.

## 1. The applier goes first

- [x] 1.1 In `prepare_unit` (`src/sdlc/prepare/__init__.py`), call `apply_unit` for every unit (design decisions 1 to 3):
  - remove the `run.withheld` gate before the apply;
  - on `Stopped`, a routine unit is left out as today. A breaking unit goes to the agent, unless the outcome is `apply_failed` and one of its targets is `nuget_transitive.nuget_locked`; then it is left out as `apply_failed`, without a marker;
  - move the agent's apply, with everything that follows from its result, out of `prepare_unit` into one function in `src/sdlc/prepare/unit.py`, beside `_repair`. It asks `run.withheld` first. Lower `prepare_unit`'s entry in the size baseline;
  - before the agent starts, report with `run.progress` why the applier didn't make the change (the outcome and `stopped["detail"]`);
  - reword `AGENT_NOT_GIVEN` and `AGENT_UNITS_SPENT` in `prepare/reasons.py`, the help of `--agent-unit`, `--max-agent-units` and the command in `cli.py`, and the module docstrings of `prepare/__init__.py`, `apply.py` and `agent.apply_unit`, which say that breaking units go to the agent.

  Requirements: "Apply every unit with the deterministic applier first", "Fall back to the agent only where it can do better", "Let the agent apply breaking units". Verify in `tests/test_prepare.py`. Its breaking unit is an image tag, which the applier now makes, so the tests that need the agent's apply get a breaking target pinned by digest:
  - a breaking tag joins with one applier step, no agent call and the review reason `breaking` alone, also with an agent limit of 0 and with the cap spent;
  - a breaking digest pin goes to the agent, and is deferred without a marker when `withheld` says so;
  - `apply_failed` on a breaking unit without a locked target goes to the agent on a clean checkout; with a locked NuGet target no agent is called and no marker is pushed;
  - a breaking unit the applier made, whose verification fails, gets one repair and counts as one agent unit.

  In `tests/test_check.py`, add that an applier step with an SDK raise, a forced raise, a pin and a required target still passes with an agent's repair step on top that changes only a `.cs` file, and fails when that step moves the forced raise. **opus high**.
- [x] 1.2 In `nuget_apply._short`, count a target that the lock file resolves in a lower major than its version as short (design decision 5). A higher major, or a version that can't be read, still raises `Failed`. Update its docstring and those of `pin` and the module. Requirement: "Pin a locked-only NuGet target across a major version". Verify in `tests/test_apply.py`: a target from 16.3.0 to 18.1.2 that the lock file still has at 16.3.0 runs `dotnet add` and one restore; the existing case with the lock file at 11.0.0 for a target 10.0.16 still fails. In `tests/test_check.py`, a pin across a major passes and is listed. **opus high**.
- [x] 1.3 Rewrite the text that says a breaking unit goes to the agent, as the current state and without a change note:
  - `docs/adr/ADR-0002-deterministic-decisions-agent-work.md`: option 2 and the decision. The applier tries every unit; the agent applies what the applier can't, and repairs. Option 1's con "a deterministic attempt that was bound to fail" no longer holds as written: `nuget-root` at `33eb4ad` is a breaking unit the applier makes;
  - `README.md` (slice 2, the first decision, "Division of responsibilities") and `docs/running-a-scan.md` ("Breaking");
  - `docs/running-a-prepare.md` ("The integration branch", "The agent and its cap", and the rows `apply_failed`, `no_applier_yet` and `deferred`);
  - `docs/code-map.md` (`prepare/__init__`, `prepare/unit`).

  Verify with `grep -rn -i breaking README.md docs src/sdlc/cli.py`: no line sends every breaking unit to the agent. **sonnet**.

## 2. Tell the maintainer about a stuck unit

- [x] 2.1 Add the need `stuck` in `src/sdlc/need_issues.py` (design decision 6):
  - `needs_of` adds one for each unit whose marker's state is `pushed` or `found` and whose outcome isn't `held`, concerning `{"unit": <name>, "targets": canonical_targets(<targets>)}`;
  - `keep` counts it as blocking, as it does `approval`;
  - `_unsettled` also covers the stuck key of a unit whose outcome is in `UNSETTLED`, or that failed without a marker that was pushed;
  - `CATEGORIES`, `TITLE_CATEGORIES` and `TO_DO` get fixed text: the unit's attempt failed and isn't repeated until `main` or its targets change; the prepare record says why; deleting the unit's branch `sdlc/<unit>` on the fork makes the next run try again. The name goes through `text` like the others, and no detail, target or version is shown;
  - add `stuck` to the category of `need` in `schemas/prepare-record.json`, in place;
  - `prepare_report.render` lists stuck units under "Needs the maintainer", with `need_text`.

  `status_issue` needs no change: it renders `needs_of`. Update "The status issue" and "The need issues" in `docs/running-a-prepare.md`, `need_issues` in `docs/code-map.md`, and "The channel" in ADR-0003, which should say that a stuck unit is a notice and not an escalation. Requirement: "Tell the maintainer about a stuck unit". Verify in `tests/test_need_issues.py` one test per scenario of that requirement, and that a held unit gives only its `supply_chain` need. In `tests/test_status_issue.py`, a record with an `already_attempted` unit lists it with its link and doesn't say "Nothing." In `tests/test_prepare_report.py`, the report does the same. **opus high**.

## 3. End to end

After the PR has merged, since the `factory` environment admits only `main`. These tasks cover transitive-nuget's 5.1 to 5.3: when 3.2 passes, tick 5.1 and 5.2 there, and when 3.3 passes, 5.3. Don't run those separately. Archive transitive-nuget before this change, whose delta builds on its pin requirement. Record each surprise as a task or an issue.

- [x] 3.1 See the need issue open. With the marker still on the scratch fork, run `gh workflow run factory.yml -f repository=alanta/azure-egress-proxy-scratch`. It starts no agent. Verify that `nuget-root` is `already_attempted`, that one issue "Needs you: stuck, nuget-root" is open on `alanta-factory/azure-egress-proxy-scratch`, that the scratch status issue links it, and that the maintainer was notified. If the scan now selects other targets, the marker doesn't match and the unit is attempted: go on with 3.2 and verify the need on the subject instead. **sonnet**.

  Evidence: run 51563183370.
- [x] 3.2 Once 3.1 has passed, delete the branch `sdlc/nuget-root` on the scratch fork, which the maintainer agreed to, and run the same workflow again. Verify in the run's artifact:
  - `nuget-root` has one applier step and no agent step, and its check and verification passed;
  - the derived targets are `Aspire.AppHost.Sdk` at 13.6.5, which sets the Aspire targets, and Microsoft.Extensions.Http at 10.0.14, required by Aspire.Hosting.AppHost;
  - Microsoft.Bcl.Cryptography is pinned in ControlPlane and ControlPlane.Tests, YamlDotNet is pinned in AppHost, and MessagePack is listed as raised past its target;
  - the review reasons name `breaking`, the raises and the pins, and not `agent`.

  Then verify that the fork's CI and the dry run passed, that the release PR's body says the same, and that the need issue is closed. A newer advisory may have changed the versions: compare with the run's own scan record. If the agent repaired the unit, read why, and check that the applier's raises and pins are still in the record. **sonnet**.

  Evidence: run 51563726205.
- [x] 3.3 Once 3.2 has passed, delete `sdlc/nuget-root` on `alanta-factory/azure-egress-proxy`, which the maintainer agreed to, before a scheduled run. Verify the same on that run for the subject: `nuget-root` applied by the applier, its check and the fork's CI passed, the release PR on the subject says why it needs review, and the status issue lists no stuck unit. **sonnet**.

  Evidence: run 51577828316, release PR alanta/azure-egress-proxy#158.
