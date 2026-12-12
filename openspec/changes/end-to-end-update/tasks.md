# Tasks

This change builds on `update-selection`. Start once that change is done, and stack on its branch if it hasn't merged yet.

## 1. Prerequisites (the maintainer)

- [x] 1.1 Create the machine account, and fork the subject into it. Create its classic token with only the `repo` and `workflow` scopes (`workflow` to push changes under `.github/workflows/`; GitHub's form forces `repo` with it), and store it in the GNOME keyring. Disable GitHub Actions on the fork, so nothing pushed there runs with the fork's token. Verify that the token can push to the fork, that `GET /repos/<fork>/actions/permissions` answers `enabled: false`, and that `GET /repos/alanta/azure-egress-proxy/collaborators/<account>` doesn't list the account.
- [x] 1.2 Run `claude setup-token` and store the token in the keyring. Add `Pull requests: read` back to the scan's read-only token. Verify with `claude -p "say ok"`, using only `CLAUDE_CODE_OAUTH_TOKEN`, and with a read of the subject's open PRs using the scan's token.

## 2. Prepare run and record

- [x] 2.1 Define `prepare-record.v1.json` (decision 7). Verify that schema tests accept a record with each outcome and reject an unknown outcome or a delivered unit without a PR link.
- [x] 2.2 Add `sdlc prepare`. It runs the scan with selection, writes an empty prepare record and report next to the scan's, and reads its tokens from the keyring the way the scan does. Verify with `tests/test_cli.py` that a run on fixtures writes both files, and that a missing token fails before anything is written.

## 3. Applying routine units

- [x] 3.1 Build a unit's change on a fresh branch from the scanned commit in a disposable checkout. Write the `Sdlc-Base`, `Sdlc-Targets` and `Sdlc-Repair` trailers, and skip rebuilding when an existing branch has the same base and targets (decision 2). Verify with tests on a local git repository: rebuild when `main` moves, skip when it hasn't.
- [x] 3.2 Implement the generic applier (decision 3): exact replacement at the recorded line, failing when the value isn't there, then the lock-file refresh for NuGet and Go in the pinned images, and "no applier yet" for digest pins and dependencies without a declaration line. Verify with tests on a fixture copy of the subject: a central NuGet version with lock files, a Go module, a Dockerfile tag, an action pinned by SHA, and a value that isn't on its recorded line.

## 4. Check

- [x] 4.1 Implement the check (decision 4): the inventory stage on the branch, compared with the base inventory, plus the lock-drift comparison, plus the `.github/workflows/` and `infra/` rule. Verify with tests: a change that reaches its targets passes, one that raises another dependency fails naming it, one that leaves new lock drift fails, and one that touches a workflow is marked "needs review".
- [x] 4.2 Allow a Go directive raise made by Go's tooling (decision 4): the `go` directive may be raised, and `toolchain` added or raised, in Go's version order, when every commit that moves it is the applier's step and the change's first; `toolchain` may also be removed when `go` in the same file is raised to at least it, as Go's tooling drops it; lowering either, any other removal of `toolchain`, a move by another step and any other directive change fail, and a version Go's order doesn't know is unknown. List each raise in the record with its file, directive and old and new versions, and mark the unit `[needs review]` with the reason in the PR body. Verify with tests: the scratch repository's raise from 1.25.14 to 1.26.0 passes, is listed and marked; tidy's drop of a redundant toolchain passes and is said as such; a lowering, any other toolchain removal and an agent's raise fail. Then run a prepare on the scratch repository: its Go units get `[needs review]` draft PRs that name the raise, and a second run changes nothing.

## 5. Delivery and CI

- [x] 5.1 Push a checked branch to the fork through the one-shot credential helper, and open or update the unit's draft PR with a body rendered from the record and a `[needs review]` title prefix where it applies. Verify against a scratch repository and fork owned by the machine account: the token is never written to disk, the PR is a draft, and an unchanged unit pushes nothing.
- [x] 5.2 Close the PR of a unit that's no longer selected, with a comment giving the reason, and leave batch PRs alone outside the window. Verify on the scratch repository, for a closed unit and for a batch PR outside the window.
- [x] 5.3 Read the check runs of each open PR's head commit with the scan's token into the record, as passed, failed, pending or unknown. Verify with tests on recorded API responses for each state, including a failed read.

- [x] 5.4 Respect a PR the maintainer closed (decision 2): for a selected unit whose most recent PR was closed without being merged by someone other than the system, push nothing, open no PR and push no marker while the unit's targets equal the `Sdlc-Targets` on the closed PR's head, read through `refs/pull/<n>/head`. Who closed it comes from the PR's last `closed` event, and the system's own close also has its closing comment. A listing, a closer or targets that can't be read are respected as unknown. Record the unit as `closed_by_maintainer` with the PR and the targets compared, in the schema, the validator and the report. Verify with fake-API tests: a close by the maintainer isn't reopened or replaced, new targets get a new PR, an unknown closer, unreadable targets or an incomplete listing are respected, a close by the system is handled as usual, and no marker is pushed over a closed PR's branch. Then, on the scratch repository, close a non-batch unit's PR as the maintainer: two runs open no PR, push nothing to its branch and record `closed_by_maintainer`.

## 6. Agent

- [x] 6.1 Build the sandbox (decision 5): the agent image on pinned bases, the internal network, and the allowlisting proxy. Verify that Claude Code answers from inside the container, that `curl https://example.com` fails, that `dotnet restore` and `go mod download` succeed through the proxy, and that the container's environment holds no GitHub token or `ANTHROPIC_API_KEY`.
- [x] 6.2 Give breaking units to the agent with the `apply` prompt, at most `--max-agent-units` (default 2) per run and the rest deferred, and record the step, the model (pinned to `claude-sonnet-5-5`), the prompt's hash and the JSON result. Its files then go to the check, after a search of every file taken back for the value of each token given to the sandbox: a file that holds one refuses the unit, and so does a workflow change beyond the targets' versions on their recorded lines (decision 5). Mark every unit whose branch carries an agent step (apply or repair) `[needs review]` whatever its paths, until the path allowlist of #50 exists. Remember a failed attempt with a marker commit, and don't attempt it again for the same base and targets (decision 2). Push nothing unless Actions is confirmed off on the fork (decision 6). Verify on the scratch repository with `lifecycle-go-1.25`, which has a target in `.github/workflows/ci.yml`: the agent's change is checked, its workflow edit follows the target-lines rule, it is delivered as a `[needs review]` draft, and its record entry is complete; or, if it fails, its marker is pushed and a second run doesn't call the agent again.
- [ ] 6.3 Repair a unit with failed CI once, with the `repair` prompt, the diff and the failed checks' output. A repair that fails is remembered with a marker commit (role `repair`, `failed` set, `Sdlc-Repair: true`) on the delivered change, so no further repair is made (decision 2). A unit that fails again is reported as failed. Verify with tests on the trailers and recorded check runs: a first failure leads to one repair, and a failure after a repair leads to none.

## 7. Report and how-to

- [x] 7.1 Render the prepare report: each unit with its outcome, PR link, steps and check result, and the "needs review" marks. Verify with `tests/test_report.py`-style tests that every part of a fixture prepare record appears.
- [ ] 7.2 Write `docs/running-a-prepare.md`: the prerequisites (the machine account, its fork with Actions disabled, the tokens), how to run a prepare and bound the agent's units, how to read its report, the first-run approval, and what to do with each outcome. Verify that a fresh agent can follow it to run a prepare on the scratch repository.

## 8. End-to-end

- [ ] 8.1 Run `sdlc prepare` against the subject's `main` with the trial policy. Approve the machine account's first CI run, then run again. Verify that each selected unit ends with a recorded outcome, that the delivered units have draft PRs with CI results in the record, and that a breaking unit went to the agent. Record what you learn as issues for the improvement rounds, not as silent fixes.
