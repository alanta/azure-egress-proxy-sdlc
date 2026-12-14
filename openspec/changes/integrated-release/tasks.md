# Tasks

This change builds on `end-to-end-update`. Stack on its branch until it merges.

Every task that changes logic gets a read-only review round after its implementation, with the strongest model for the selection, the check, the trailers, the integration's keep-and-carry, the search, the releasable decision, the escalations, the fork guard, the CI classification, and the evidence rules: the agent's footprint, the protected paths, and where every gate result comes from. Fix what the review finds before ticking the task.

## 1. Prerequisites

- [x] 1.1 Once `end-to-end-update` has merged, archive it in a PR of its own, then rebase this branch on `main`. Verify that `openspec validate integrated-release --strict` no longer says archive would refuse the `update-application` and `update-delivery` deltas.
- [x] 1.2 The maintainer decides the questions in ADR-0003's categories (fork Actions, Go toolchain downloads, `python3` in the image, the agent's step budget), before groups 5 and 6 start. Verify that design.md records each as a decision with its reason and the options set aside, and that the specs and tasks follow it.
- [x] 1.3 Write the commands that apply the fork guard (design decision 8) in `docs/running-a-prepare.md`, and apply them to `alanta-factory/azure-egress-proxy` and `alanta-factory/azure-egress-proxy-scratch`. Verify through the API, with the machine token, that only `ci.yml` and `release.yml` are active, the default workflow token is read-only, Actions can't approve PRs, and there are no secrets, variables or environments.
  - Evidence: the doc's read-back on both forks. On `alanta-factory/azure-egress-proxy`, `ci.yml` and `release.yml` are active and `allowlist.yml`, `deploy.yml` and `images.yml` are `disabled_manually`. On the scratch fork, `ci.yml` is its only workflow. Every count is 0 on both.
  - The scratch fork gets `release.yml` and `images.yml` once alanta/azure-egress-proxy-scratch#29 has merged and its `main` is synced; then the third step and the read-back run again there.
- [x] 1.4 Open a PR on the subject, from a worktree branched from `origin/main`, that makes a snapshot build of `release.yml` run the `images` job with `push: false` instead of skipping it. The maintainer reviews it. Verify, on the subject's fork once 1.3 is done, that a dispatched snapshot builds every image and pushes none. (The scratch repository had no `release.yml` then.)
  - Evidence: alanta/azure-egress-proxy#147, merged as `19ea819`. A snapshot dispatch on `alanta-factory/azure-egress-proxy`, on `fc55c9f` (the #147 change on `e93d706`), succeeded: [run 49166236782](https://github.com/alanta-factory/azure-egress-proxy/actions/runs/49166236782).
  - It built the binaries and all four images for amd64 and arm64. It skipped the GHCR login, the push job `images` and the GitHub Release. The fork has no tags or releases afterwards.

## 2. Records

- [x] 2.1 Define `scan-record.v4` and the next prepare record version (design decision 14; `v2`, or `v3` when `factory-visibility`'s `v2` has landed).
  - **scan-record.v4:** unit scopes, `pseudo_version` on targets, and the order.
  - **prepare record:** per unit its position, outcome, how it joined, the commit it was built on, derived targets, verification, repair and marker; the integration with its CI and failed-check classes, its repair, the search, the dry run and the releasable decision; the release PR; the escalations; the run's agent spending, the cap, the step budget and the minimum.

  Keep the earlier versions readable. Verify with schema tests that a record with each new field and outcome is accepted, and that these are rejected: a `held` unit without its escalation, a `verify_failed` unit without a verification, a `ci_failed` unit without the search that found it, and a releasable integration without a passed CI and dry run.

## 3. Selection

- [x] 3.1 Give targets their scopes, and merge security and lifecycle units per scope, transitively (decision 1). Name a scoped unit `<ecosystem>-<scope>`; mark it breaking when any part is; take the union of its reasons and evidence. Leave batch units alone. Verify with selection tests:
  - the committed `e93d706` record gives `go-proxy`, with the lifecycle and security reasons and the targets of the four Go units, and `nuget-root`;
  - a batch unit in the same module stays apart;
  - a unit without a scope isn't merged;
  - the same module's unit keeps its name when a lifecycle reason joins;
  - the same inputs give the same units.
- [x] 3.2 Order tagged releases before Go pseudo-versions among the candidates that reach a fix, with pseudo-versions recognised by Go's own syntax. Flag a pseudo-version target (decision 2). Verify with tests:
  - `x/crypto` with a pseudo-version and a tagged fix gets the tagged one;
  - only a pseudo-version gives a flagged target;
  - a NuGet or Docker version is never taken for a pseudo-version.
- [x] 3.3 Order the units (decision 3), reserve the names of the factory's own branches (`integration`, `base`, `trial`, `release`), record the order and render each unit's position in "Would prepare". Verify with tests: security before lifecycle before batch, then by name; the same selection gives the same order; a policy group with any of those names is reported as unpreparable; the report shows the positions.
- [x] 3.4 Describe scopes, merged units, pseudo-version targets and the order in `docs/running-a-scan.md`, where it explains "Would prepare". Verify that each new field of the section is explained, with the `e93d706` example.

## 4. Derived toolchain targets and the check

- [x] 4.1 Write the derivation as one pure function (decision 5), from the accepted raises and a base inventory. In the applier, right after `go mod tidy`, edit each derived target's recorded line in the same step, and list the derived targets in the step. Stop as `no_applier_yet` for a derived declaration pinned by digest, and as `apply_failed` for raises to different lines. Verify with tests on a fixture copy of the subject:
  - raising `x/net` so that tidy writes `go 1.26.0` moves `golang:1.25-alpine` and both `go-version: '1.25'` lines to 1.26, and nothing else;
  - a `1.24` declaration is left alone;
  - a digest-pinned image stops the unit;
  - two different raises stop it too.
- [x] 4.2 Have the check compare with the commit the change was built on, work out the derived targets itself and require each at its derived version, treat derived lines as target lines in the content-exact rule, and name an added declaration as added. Check the integration repair for no changed dependency. Verify with tests:
  - the case in 4.1 passes, and lists the image as derived;
  - a derived declaration at another version fails, naming it; one left behind fails too;
  - a unit built on another unit's change isn't charged with that unit's targets or raises;
  - an added `PackageReference` fails as added;
  - an agent's directive raise still fails;
  - an integration repair that moves a dependency fails.

  Then, on the scratch repository, the routine `x/net` unit's change moves the Dockerfile and workflows with the raise, and passes `check-go-toolchain.py`. A prepare on the scratch repository selects no routine `x/net` unit (`x/net` is in the breaking `go-proxy`, and the batch window was closed), and the v1 delivery path is being replaced, so this was verified with the real `apply_unit` and the real check on a fresh clone of the scratch repository, with a routine unit of the `x/net` target alone; the real end-to-end run comes in 10.1 and 10.2. On scratch commit `5b53cc3`, `x/net` v0.58.0 to v0.64.0: tidy raised `proxy/go.mod` from `go 1.25.14` to `go 1.26.0`; the applier moved `golang:1.25-alpine` in `proxy/Dockerfile` to `1.26-alpine` and `go-version: '1.25'` in `ci.yml` and `release.yml` to `'1.26'`, and nothing else; the check passed and listed those three as derived targets of that raise; the subject's `scripts/ci/check-go-toolchain.py` printed "All 4 declarations are on Go 1.26."

## 5. Verification

- [x] 5.1 Add `python3` to the agent image, pinned to its exact package version, and set the Go toolchain per module from the code (decision 6; the maintainer's decisions 2 and 3). Verify against the built image:
  - in a container without any token, `go build ./...` of a module with `go 1.27.5` that the check accepted runs with go1.27.5, fetched through the proxy;
  - a module asking for a version the code didn't accept doesn't fetch it, and the result names the version;
  - `python3 --version` runs; `curl https://example.com` still fails;
  - the record names the image digest and the `python3` package version.

  Note on #54 what the verification container holds.
  - Evidence: `tests/test_gotoolchain.py`'s container tests against the built image, under podman. With credentials in the host's environment and none in the container, `go build ./...` of a `go 1.27.5` module ran with go1.27.5, fetched through the sandbox's proxy, which refused nothing. A `go 1.27.9` module that the check didn't accept gets no setting, and the go command fetches nothing and names 1.27.9. `python3 --version` gives Python 3.12; `curl https://example.com` fails, refused as `example.com:443`. The image's packages beyond the .NET SDK base are exactly the pinned ones. `sandbox.tools()` names the image by digest with `python3` and `python3.12`, and the prepare record's `tools` holds them. The note on #54 is [this comment](https://github.com/alanta/azure-egress-proxy-sdlc/issues/54#issuecomment-7692197100).
- [x] 5.2 Load the verification policy (decision 6): from `.github/update-verify.json5` at the scanned commit, or from `--trial-verify <file>`, strictly, failing the run before anything is applied on an unknown key or a wrong type. Add the trial `policies/azure-egress-proxy.verify.json5` with `check-go-toolchain.py`. Verify with tests: the trial file loads; an unknown key fails before any apply; a policy changed on the branch is ignored.
  - Evidence: `tests/test_verify_policy.py` and `tests/test_cli.py`. The trial file loads with its one check. An unknown key, a key given twice or a wrong type fails: a trial file before anything is scanned, the subject's file before any unit is applied, with no prepare record. The policy is read from the scanned commit's blob, whatever the branch and the working tree hold.
- [x] 5.3 Implement verification: the Go and .NET commands for the paths changed since the commit the change was built on, and the declared checks whose globs match. Run each as an argument list in the sandbox image without a credential, on a disposable copy of the whole tree, with the time limits. Copy each file a declared check's command names from the scanned commit into the disposable tree before the check runs (decision 15). Run verification in its own container after the copy-back, whatever the agent ran. Record each command's state, its excerpt (cleaned, redacted and bounded), the Go version and the hosts the proxy refused, and render them in the report. Verify with tests on a fake runner:
  - passed, failed, timeout and a container that didn't start;
  - which commands are chosen for a Go-only, a .NET-only and a workflow-only change;
  - a tree whose `scripts/ci/check-go-toolchain.py` differs from the scanned commit's runs the scanned commit's copy;
  - a fake agent that says its build passed, and leaves a file claiming every check passed, still gets the system's own verification, and the result comes only from it.

  Also verify with one container test: a fixture Go module whose `go.sum` is incomplete fails `go mod tidy -diff`.
  - Evidence: `tests/test_verify.py` on a fake runner, `tests/test_sandbox.py`, `tests/test_verify_policy.py` and `tests/test_prepare_record_v2.py`; every record of the fake runs is valid against the record schema and its checks. Go-only, .NET-only and workflow-only changes choose their commands, as do workspace, vendored, F#, VB, `nuget.config` and `global.json` files; a file outside any module or solution leaves verification unknown. Passed, failed, a timeout, a container that didn't start, a container that couldn't be removed, a sandbox that didn't start (no image) and a teardown error each give their result. A changed or deleted `check-go-toolchain.py`, one named after `=`, and one an earlier command wrote over all run as the scanned commit's copy, on a fresh tree with a fresh home; a script the scanned commit lacks is removed. A fake agent's claims leave the result to the system's own commands. The container test, under podman: a module with an incomplete `go.sum` fails `go mod tidy -diff`, naming `github.com/google/uuid`, with go1.27.4 and nothing refused. `verify()` is wired after the copy-back by 6.2.
- [ ] 5.4 List the unit's verification commands in the `apply` and `repair` prompts. Ask the agent to run them before it stops, and to update comments next to the versions it changes. Name the unit's footprint and the protected paths, and say that a write outside the one or to the other refuses the attempt. Give the agent's sandbox the same Go toolchain setting. Verify with prompt tests that a Go unit's prompt lists its commands, the comment instruction, its footprint and the protected paths, and that the prompt's hash changes.
- [x] 5.5 Allow comment lines in workflows to change by version replacement in the copy-back's workflow rule (decision 12). Verify with tests:
  - `the 1.25 line` becoming `the 1.27 line` is taken back;
  - any other change to a comment refuses the unit;
  - versions match only whole, so `11.25` and `1.250` don't count;
  - an added or removed comment line refuses the unit.
  - Evidence: `tests/test_agent.py` and `tests/test_check.py`. `# Go: the 1.25 line` becoming `the 1.27 line` is taken back, by apply and by repair, as is a comment in any workflow the footprint holds following any target, and a repair's comment following a derived target it is given. A partial, longer or other version, more words, a `#` that isn't a comment, a line added or removed, a `#` line inside a `run: |` block or a quoted scalar, a version that isn't plain, an old version with two new ones, and an end-of-file newline alone each refuse the unit; `11.25`, `1.250`, `1.1.25` and `1.25.3` don't count. The check takes time in proportion to the line.
- [x] 5.6 Limit what the copy-back takes from the agent to the unit's footprint, and refuse the protected paths (decision 15, "Contain the agent"): compare with the commit the change was built on; work out the footprint from the unit's targets, derived targets, scopes and the base inventory, and for the integration repair from the units below it; refuse an attempt that adds, changes or removes a path outside it or a protected one, naming the path, as a failure no repair may address. Verify with tests on a fixture copy of the subject:
  - `go-proxy` changing `proxy/go.mod`, `proxy/go.sum`, `proxy/Dockerfile`, a `go-version` line and `proxy/server.go` is taken back;
  - a `.cs` file, or a `.go` file outside `proxy/`, for `go-proxy` is refused;
  - `proxy/config_test.go`, a file under `testdata`, `src/ControlPlane.Tests/ApiTests.cs`, `scripts/ci/check-go-toolchain.py` and `.github/update-verify.json5` are each refused as protected; an added or deleted file there too;
  - a target's `Portal.Tests.csproj` line and its `packages.lock.json` are taken back;
  - a batch unit without a scope may change only its declarations and lock files;
  - an integration repair may change the source of any unit's scope below it, and nothing else;
  - a refused unit is left out with its marker and gets no repair; a refused integration repair leaves nothing on the branch.
  - Evidence: `tests/test_footprint.py` on the scan of `e93d706` and a fixture copy of the subject at `064aa09`, `tests/test_agent.py` and `tests/test_prepare.py`. `go-proxy`'s change to `proxy/go.mod`, `proxy/go.sum`, `proxy/Dockerfile`, `go-version` in `ci.yml` and `proxy/server.go` is taken back. A `.cs` file, a `.go` file outside `proxy/`, a vendored file, `go.work` and an undeclared workflow are outside its footprint; `proxy/config_test.go`, a `testdata` file, `src/ControlPlane.Tests/ApiTests.cs`, `scripts/ci/check-go-toolchain.py` and `.github/update-verify.json5` are protected for any unit, added, changed or removed; each refuses the attempt, naming the path, with the step's `failed` as `refused` and the checkout as it was. A target's `Portal.Tests.csproj` and its `packages.lock.json` may change, the project's tests not. Another module below the scope, vendored code and a nested central package directory are apart; everything below a directory a check names is protected; an ending or a lock file's name matches in ASCII case only, while test names are protected in any case. A repair outside its footprint is refused, and a repair's derived target widens its footprint, also in a test directory. A batch unit without a scope gets only its declarations; an integration repair's footprint is its units' source and lock files, and nothing else. In `prepare`, a unit whose agent wrote outside its footprint is left out with its marker and no repair. The integration repair itself comes with 6.7, which verifies that a refused one leaves nothing on the branch.

  Also verify with a test on the container's command line that it mounts only the workspace, the home volume, the memory `/tmp` and the hosts file, and never the run folder.

## 6. Integration

- [ ] 6.1 Write and read the integration branch (decision 3): the `Sdlc-Unit` trailer on every unit commit, groups, prefixes, and the reserved `integration` group. Define, with `Sdlc-Unit`, the trailers that carry the change's derived targets (each with its raise) and its "needs review" reasons, written by the host from its own check, so that a kept unit, which isn't checked again, still gives them to the record and the release PR's body. Verify with tests on a local git repository: a branch of two units with a repair reads back as two groups; a kept group reads back its derived targets and review reasons; a commit without trailers, a repeated unit, or a base that isn't an ancestor makes it unreadable; the prefixes are the groups' top commits.
- [ ] 6.2 Build the integration in `prepare` (decisions 3 and 4): candidates in order, each applied, checked and verified on the state so far, the applier given the Go toolchain declarations of the commit it builds on (with what earlier units moved), not the scan's; one repair on a definite check or verification failure, given the change's derived targets for its workflow comments (decision 12); a unit that fails left out with a marker on `sdlc/<unit>`, and the next built without it; unknown results left out without a marker. Verify with tests on local git repositories, a fake agent and a fake fork:
  - two routine units give a branch of two groups in order;
  - a unit whose verification fails is repaired and joins with its repair;
  - a failed repair leaves a marker, the next unit builds on the state without it, and the next run records `already_attempted`;
  - a change outside the unit is left out without a repair;
  - an unknown verification leaves no marker;
  - `--max-agent-units` defers a repair without a marker.
- [ ] 6.3 Keep and carry (decision 7): keep the matching bottom groups for the same scanned commit; carry groups onto a moved `main` by cherry-picking, then check and verify; build from scratch what can't be carried; carry the integration repair only when every unit below it was kept or carried; push only a changed branch. Verify with tests: an unchanged run pushes nothing and verifies nothing; a new batch unit builds on the kept ones; a moved `main` carries an agent unit without starting the agent; a conflict rebuilds the unit; a changed unit list drops the integration repair.
- [ ] 6.4 Check the fork guard before any push (decision 8), replacing the "Actions disabled" check: active workflows, default token permissions, PR approval by Actions, secrets, variables and environments, and the machine token's scopes. Verify with fake-API tests: the guarded settings pass; another active workflow, a write default token, a secret, an unreadable setting or a broader token scope each push nothing and raise a permissions escalation naming it.
- [ ] 6.5 Run CI and the dry run on the fork (decision 8): keep `sdlc/base` at the scanned commit, the PR inside the fork from `sdlc/integration` into `sdlc/base`, and dispatch `release.yml` with `snapshot: true` once CI passed on the tip, unless a dry run for it exists. Read the tip's checks and the dry run with the read-only token, the latest run per name counting, and record which outputs the dry run built. Verify with fake-API tests: a first push opens the fork PR; a moved `main` moves `sdlc/base` first; a passed CI dispatches once; a pending dry run isn't dispatched again; the fork's `main` is never written.
- [ ] 6.6 Read the scanned commit's CI on the subject and classify the integration's failed checks (decision 9): pre-existing, new or base unknown, and readable or unreadable. A pre-existing failure blocks the release and goes on the maintainer's list. Verify with tests on recorded API responses: `e93d706`'s base with govulncheck and "CI result" failed, the path-gated jobs skipped, and several runs per name of which the latest counts; Aikido alone on the release PR is unreadable; an unreadable base makes every failure base unknown; a pre-existing failure blocks without a repair or a search.
- [ ] 6.7 Repair a failed integration once (decision 9): the `repair` prompt with the readable new or base-unknown failures as data and the others by name and group, a group of its own named `integration`, its footprint the union of the units' below it (`footprint.of_units`), checked and verified, then pushed. Verify with tests on a fake agent: a new failure starts one repair; a branch with a repair gets no second; a failed repair, and one that writes outside its footprint, leaves nothing on the branch; pending or unknown CI starts nothing.
- [ ] 6.8 Search for the unit that breaks CI (decision 9): work out the highest known passing and lowest known failing prefix from the prefixes' CI, move `sdlc/trial` to the prefix halfway (with its PR inside the fork into `sdlc/base`), one per run, and leave the culprit out as `ci_failed` with a marker naming the checks. Verify with tests on recorded CI per prefix: four units with the second breaking take two rounds and blame the second; a pending prefix tests nothing else; a passing unit prefix under a failing tip blames the integration repair; skipped checks count as passing; the same CI results always give the same next prefix.
- [ ] 6.9 Decide releasability (decision 10): at least one unit, every check on the tip complete without a failure, the dry run passed, and no blocking failure; otherwise record what it waits for. Verify with tests for each condition alone, and for pending and unknown results.

- [ ] 6.10 Review the evidence path as a whole, read-only, with the strongest model, once 5.3, 5.6, 6.5, 6.6 and 6.8 are done (decision 15): for each gate (check, verification, CI, dry run), where its result comes from, whether any text the agent wrote reaches a decision, whether the agent can change what judges it, and whether anything outside the footprint is taken back. Add a test for each gap it finds, then fix it. Verify with a test where a fake agent's result text, log and a file in the checkout all claim success while the change fails its verification and its CI: the unit is left out, and the record holds no word of the agent's claim.

## 7. Escalation

- [ ] 7.1 Derive the escalations from the record (decision 11, `update-escalation`): supply chain from added declarations, refused hosts and refused toolchains; permissions from the guard and token scopes; review from each "needs review" reason, and one item per unit or integration repair for the modules it adds transitively (maintainer's decision 5: counted by ecosystem and name, not held), where "no tagged release reaches the fix" is the reason only for a security target's pseudo-version, and any other pseudo-version target's reason says it pins a commit (decision 2); spending from the cap. Hold supply chain units with a `held` marker, and render "Needs the maintainer" in the report. A unit whose agent step left the sandbox proxy's log unreadable is left out as `refusals_unknown`, with the reason, without a marker or an escalation, so the next run tries it again. Verify with tests: each detector on a fixture record; a unit adding a module in `go.mod` and `go.sum` gives one review item with a count of 1 and isn't held; an unreadable proxy log after an agent step gives `refusals_unknown`, no marker and no escalation; a held unit doesn't join and is listed again on the next run without being attempted; the same record gives the same list; agent text raises nothing.
- [ ] 7.2 Enforce the spending limits (decision 11; the maintainer's decision 4): $5 per run and $1.50 per step. Start an agent step only when at least $0.50 is left, with a budget of the smaller of $1.50 and what is left; hold the units that still need the agent for this run without a marker; stop agent work when a cost can't be read; add `--agent-cap-usd` (default 5) and `--agent-step-usd` (default 1.50), replacing the fixed $5 step budget. Verify with tests on a fake agent:
  - the first step's budget is $1.50;
  - after steps of $1.50, $1.50 and $1.40, a repair gets $0.60;
  - with $4.60 spent, the next agent unit is held and a routine unit goes on;
  - an unreadable cost stops agent work;
  - the record shows the spending, the cap, the step budget and the minimum.

## 8. Delivery

- [ ] 8.1 Open, update and close the release PR (decision 10): push a releasable tip to `sdlc/release`, open one PR ready for review or update the open one, leave it while the integration isn't releasable, and close it when no unit it holds is still selected and nothing replaces it. Read its CI on the subject, with a readable failure counting against the tip. Verify with fake-API tests: a first releasable tip opens one PR; a newer one updates it; a failing tip leaves it; gone units close it with the reason; a batch unit outside its window doesn't count as gone; an unreleasable commit never reaches `sdlc/release`.
- [ ] 8.2 Title and body from the record (decision 10). Say "no tagged release reaches the fix" only for a security target's pseudo-version, and that any other pseudo-version target pins a commit (decision 2). List the modules added transitively under "Review: supply chain", one line per unit with the count and the names (decision 11). Verify with tests: one package; `go-proxy`'s `[needs review] Update Go to 1.27.5 and 3 more`; a package in two files counted once; derived targets not counted; unsafe characters replaced; long names and titles cut; the body lists units, needs-review reasons, the modules added transitively per unit with their count, the validation and dry-run outputs, what was left out and what is held.
- [ ] 8.3 Respect the maintainer's close of a release PR (decision 10): decline the units on its head for their targets, the most recent release PR deciding, unknowns respected; never reopen. Close the factory's open unit PRs with a comment naming the release PR. Verify with fake-API tests: a closed release PR declines its units; new targets bring a unit back; a reopened PR is handled as open; an unknown closer is respected; an open unit PR is closed naming the release PR.
- [ ] 8.4 Add `--date <YYYY-MM-DD>` to `sdlc prepare`, standing in for the scan's date in selection, and record the date used. Verify with CLI tests: the date reaches selection and the record, and it defaults to today.

## 9. Documentation

- [ ] 9.1 Update `docs/running-a-prepare.md`: merged units and the order, the integration branch and its groups, verification and its policy and `--trial-verify`, leaving out and markers, CI and the dry run on the fork and the guard, the search, releasability, the release PR and declining it, escalations and the cap, the new outcomes, and `--date` for the scratch repository. Verify by having a fresh agent follow only that document to run a prepare on the scratch repository and explain the integration's state and a left-out unit from the report.
- [ ] 9.2 Write ADR-0004 from the template, on integrating units on the fork and delivering one release PR, with the options of design decisions 3, 8 and 10 (PR per unit, stacked PRs, integration branch) and the maintainer's ruling. Mark ADR-0001 as partly superseded by it, and rewrite the README's decisions, slice 2 and division of responsibilities to match. Verify that the ADR links the evidence runs, and that the README no longer states anything it changes.

## 10. End-to-end

- [ ] 10.1 On the scratch repository, with the guard applied, run `sdlc prepare --date` inside a batch window, then again until it stops changing. Verify that:
  - its units are integrated in order on `sdlc/integration`, each verified locally, and CI and the dry run ran on the fork;
  - one release PR opens on the scratch repository once both passed, and a further run changes nothing;
  - with a unit made to fail verification by hand, it is left out with a marker and the rest still reach the release PR;
  - closing the release PR as the maintainer declines its units on the next run.
- [ ] 10.2 Run `sdlc prepare` against the subject's `main` with the trial policy and the trial verification policy, and again until the integration is releasable or stops changing. Approve the release PR's CI if it awaits approval. Verify that:
  - the integration holds `go-proxy`, verified locally with the record naming the Go version, and any batch units in the window;
  - the subject's CI and the release dry run passed on the fork;
  - exactly one release PR is open on the subject, titled from its targets, with its units, needs-review reasons, validation and held items in its body;
  - its CI on the subject is in the record, with any failure grouped against `main`'s CI.

  The goal is one green release PR, apart from checks the system can't read. Record whatever stops that, and every other surprise, as issues for the next round, not as silent fixes.
