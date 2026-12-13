# Tasks

This change builds on `end-to-end-update`. Stack on its branch until it merges.

Every task that changes logic gets a read-only review round after its implementation, with the strongest model for the selection, the check, the trailers, the copy-back and the CI classification. Fix what the review finds before ticking the task.

## 1. Prerequisites

- [ ] 1.1 Once `end-to-end-update` has merged, archive it in a PR of its own, then rebase this branch on `main`. Verify that `openspec validate green-update-prs --strict` no longer says archive would refuse the `update-application` and `update-delivery` deltas.
- [ ] 1.2 The maintainer answers the open questions in design.md. Rewrite the specs, design and tasks for each answer that differs from the recommendation, before group 3 starts. Verify that design.md's open questions each state the decision taken.

## 2. Records

- [ ] 2.1 Define `scan-record.v4` and `prepare-record.v2` (design decision 11).
  - **scan-record.v4:** unit scopes, `pseudo_version` on targets, and the selection's plan.
  - **prepare-record.v2:** the outcomes `verify_failed` and `waiting`, the failed-attempt value `verify_failed`, `stack`, `verify`, derived targets, the base CI and each failed check's group, and the reason a repair didn't run.

  Keep the earlier versions readable. Verify with schema tests that a record with each new field and outcome is accepted, and that these are rejected: a `waiting` unit without the units it waits for, a `verify_failed` unit without a verification, and a failed check without its base class.

## 3. Selection

- [ ] 3.1 Give targets their scopes, and merge security and lifecycle units per scope, transitively (decision 1). Name a scoped unit `<ecosystem>-<scope>`; mark it breaking when any part is; take the union of its reasons and evidence. Leave batch units alone. Verify with selection tests:
  - the committed `e93d706` record gives `go-proxy`, with the lifecycle and security reasons and the targets of the four Go units, and `nuget-root`;
  - a batch unit in the same module stays apart;
  - a unit without a scope isn't merged;
  - the same module's unit keeps its name when a lifecycle reason joins;
  - the same inputs give the same units.
- [ ] 3.2 Order tagged releases before Go pseudo-versions among the candidates that reach a fix, with pseudo-versions recognised by Go's own syntax. Flag a pseudo-version target (decision 2). Verify with tests:
  - `x/crypto` with a pseudo-version and a tagged fix gets the tagged one;
  - only a pseudo-version gives a flagged target;
  - a NuGet or Docker version is never taken for a pseudo-version.
- [ ] 3.3 Work out each unit's footprint, the order, and the planned stack or wait (decision 3), as pure functions on the selection. Record the plan and render it in "Would prepare". Verify with tests:
  - `go-proxy`, `gomod-minor-patch` and `actions-minor-patch` give a chain in that order;
  - two lowers that aren't chained make the unit wait;
  - units without overlaps are built on `main`;
  - the report shows each unit's position and stack.
- [ ] 3.4 Describe scopes, merged units, pseudo-version targets and the plan in `docs/running-a-scan.md`, where it explains "Would prepare". Verify that each new field of the section is explained, with the `e93d706` example.

## 4. Derived toolchain targets

- [ ] 4.1 Write the derivation as one pure function (decision 5), from the accepted raises and a base inventory. In the applier, right after `go mod tidy`, edit each derived target's recorded line in the same step, and list the derived targets in the step. Stop as `no_applier_yet` for a derived declaration pinned by digest, and as `apply_failed` for raises to different lines. Verify with tests on a fixture copy of the subject:
  - raising `x/net` so that tidy writes `go 1.26.0` moves `golang:1.25-alpine` and both `go-version: '1.25'` lines to 1.26, and nothing else;
  - a `1.24` declaration is left alone;
  - a digest-pinned image stops the unit;
  - two different raises stop it too.
- [ ] 4.2 Have the check work out the derived targets itself, and require each at its derived version. Treat derived lines as target lines in the content-exact rule. List them in the record, the report and the PR body. Verify with tests:
  - the case in 4.1 passes, and lists the image as derived;
  - a derived declaration at another version fails, naming it;
  - one left behind fails;
  - the Dockerfile isn't marked for its tag line;
  - an agent's directive raise still fails.

  Then run a prepare on the scratch repository: the routine `x/net` unit's change now moves the Dockerfile and workflows with the raise, and passes `check-go-toolchain.py`.

## 5. Verification

- [ ] 5.1 Add `python3` to the agent image, pinned to its Debian package version, and set `GOTOOLCHAIN=auto`. Verify against the built image:
  - in a container without any token, `go build ./...` of a module with `go 1.27.5` fetches go1.27.5 through the proxy and succeeds;
  - `python3 --version` runs;
  - `curl https://example.com` still fails;
  - the record names the new image digest.

  Note on #54 that the verification and the agent now run builds, as the maintainer accepted, and what the verification container holds.
- [ ] 5.2 Load the verification policy (decision 6): from `.github/update-verify.json5` at the scanned commit, or from `--trial-verify <file>`, strictly, failing the run before anything is applied on an unknown key or a wrong type. Add the trial `policies/azure-egress-proxy.verify.json5` with `check-go-toolchain.py`. Verify with tests:
  - the trial file loads;
  - an unknown key fails before any apply;
  - a policy changed on the branch is ignored.
- [ ] 5.3 Implement verification: the Go and .NET commands for the paths changed since the commit the change was built on, and the declared checks whose globs match. Run each as an argument list in the sandbox image without a credential, on a disposable copy, with the time limits. Record each command's state, its excerpt (cleaned, redacted and bounded), and the Go version, and render them in the report. Verify with tests on a fake runner for passed, failed, timeout and a container that didn't start, and on which commands are chosen for a Go-only, a .NET-only and a workflow-only change. Also verify with one container test: a fixture Go module whose `go.sum` is incomplete fails `go mod tidy -diff`.
- [ ] 5.4 Verify every change before it is pushed in `prepare`: a new or rebuilt change, and a repair, but never a kept branch. When verification is unknown, push nothing and no marker. Verify with tests: a failing verification pushes nothing and opens no PR, an unknown one pushes no marker, and a kept branch isn't verified.
- [ ] 5.5 List the unit's verification commands in the `apply` and `repair` prompts. Ask the agent to run them before it stops, and to update comments next to the versions it changes. Verify with prompt tests that a Go unit's prompt lists its commands and the comment instruction, and that the prompt's hash changes.

## 6. Repair

- [ ] 6.1 Implement the local repair (decision 7). After a definite verification failure, give the agent the `repair` prompt with the failed commands, then check and verify its result. Push the change and the repair together when they pass. Otherwise push a `verify_failed` or other failed repair marker on the commit the change was built on; when the unit has an open PR, push none. Share the one repair with CI, defer when the run gives no agent unit, and verify a CI repair before pushing it. Verify with tests on a local git repository and a fake agent:
  - a repaired change is pushed with both commits;
  - a failed local repair leaves only the marker, and the next run records `already_attempted`;
  - a change repaired locally gets no CI repair;
  - a deferred repair pushes nothing;
  - a CI repair that fails verification leaves its marker on top of the delivered change.
- [ ] 6.2 Read the base CI, classify the failed checks, and start a repair only on a readable failure that isn't pre-existing (decision 8). Give the repair the other failed checks by name and group only, and render the three groups in the report. Verify with tests on recorded API responses:
  - `e93d706`'s base, with govulncheck and "CI result" failed and the path-gated jobs skipped, and several runs per name, of which the latest counts, gives #139's failures as pre-existing and no repair;
  - #140's "Proxy image" is base unknown and starts a repair;
  - Aikido alone is unreadable and starts none;
  - an unreadable base makes every failure base unknown;
  - a stacked unit is compared with its lower's change.
- [ ] 6.3 Allow comment lines in workflows to change by version replacement in the copy-back's workflow rule (decision 9). Verify with tests:
  - `the 1.25 line` becoming `the 1.27 line` is taken back;
  - any other change to a comment refuses the unit;
  - versions match only whole, so `11.25` and `1.250` don't count;
  - an added or removed comment line refuses the unit.

## 7. Stacking

- [ ] 7.1 Write and read the `Sdlc-Stack` trailer strictly (decision 4):
  - the reader walks down to the commit the change was built on, and requires the scanned commit among its ancestors;
  - a branch without the trailer is unstacked;
  - `decide` keeps a branch only for the same base, targets, reasons and stack.

  Verify with tests on a local git repository: a stacked branch reads back; a changed lower commit rebuilds; a malformed trailer, or a commit it was built on that doesn't descend from the base, is unreadable; an old branch reads as unstacked.
- [ ] 7.2 Take units in plan order in `prepare`. Work out each unit's lowers from this run's outcomes, and build a stacked unit on its lower's change. Compare the check, the diff policy and the Go directive's cause with the commit it was built on, and put markers on that commit. Record `waiting` units without attempting them. Verify with tests on local git repositories and a fake fork:
  - a batch unit is built on `go-proxy`'s change, and its check ignores `go-proxy`'s raises;
  - a lower without a change makes the unit drop to the next lower or `main`;
  - two unchained lowers record `waiting`;
  - a failed stacked apply's marker sits on the lower's change.
- [ ] 7.3 Deliver a stacked unit into `main` with the body that names its lower PR, and rebuild it when its lower merges, is closed or moves. Verify with fake-API tests: the body names the lower PR; after the lower merges, the upper is rebuilt from the new `main` and its body loses the note; after the maintainer closes the lower, the upper is rebuilt on `main`; a repair pushed on the lower rebuilds the upper; a failed repair's marker on the lower doesn't.

## 8. Delivery

- [ ] 8.1 Title PRs from their targets (decision 9), with the unit's name in the body. Verify with tests: one package, `go-proxy`'s `[needs review] Update Go to 1.27.5 and 3 more`, a package declared in two files counted once, derived targets not counted, unsafe characters replaced, and long names and titles cut.
- [ ] 8.2 Close a gone unit's PR as replaced when a selected unit targets every one of its dependencies, naming that unit and its PR. Verify with tests:
  - `security-go-golang.org-x-net`'s PR closes as replaced by `go-proxy`;
  - a gone unit without a replacement keeps today's reason;
  - every rule that keeps a PR open still applies.
- [ ] 8.3 Add `--date <YYYY-MM-DD>` to `sdlc prepare`, standing in for the scan's date in selection, and record the date used. Verify with CLI tests: the date reaches selection and the record, and it defaults to today.

## 9. Documentation

- [ ] 9.1 Update `docs/running-a-prepare.md`: merged units, the plan and stacked PRs (and what to merge first), verification and its policy and `--trial-verify`, the local repair, the failed check groups, the new outcomes, and `--date` for the scratch repository. Verify by having a fresh agent follow only that document to run a prepare on the scratch repository and explain a stacked unit's report entry.
- [ ] 9.2 Write ADR-0003 from the template, on grouping updates per module and sequencing them with stacked PRs from the fork. It covers the options of design decisions 1, 3 and 4, and the maintainer's decisions. Update the README's decisions to match. Verify that the ADR links the evidence runs and that the README no longer states anything it changes.

## 10. End-to-end

- [ ] 10.1 On the scratch repository, run `sdlc prepare --date` inside a batch window. Then:
  - verify that its Go module unit is delivered after a local verification, that `gomod-minor-patch` is delivered stacked on it with the body naming its PR, and that a second run changes nothing;
  - close the module unit's PR as the maintainer and run again: the batch unit is rebuilt on `main`, and the module unit is recorded as closed by the maintainer.
- [ ] 10.2 Run `sdlc prepare` against the subject's `main` with the trial policy and the trial verification policy, and approve CI if it awaits approval. Then run again. Verify that:
  - #139 to #142 are closed as replaced by `go-proxy`;
  - `go-proxy` was verified locally before its push, with the record naming the Go version;
  - its PR is titled from its targets;
  - its CI result is in the record, with failures, if any, grouped against `main`'s CI.

  The goal is a green `go-proxy` PR, apart from checks the system can't read. Record whatever stops that, and every other surprise, as issues for the next round, not as silent fixes.
