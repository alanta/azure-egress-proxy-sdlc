# Design

## Context

The scan already gives, for each dependency, the file and location of every declaration, its candidates, and its lock-file state. `update-selection` adds units with their reasons, targets and breaking marks. The scan runs its tools in pinned containers, through docker or podman. Its throwaway checkout is in `src/sdlc/subject.py`, and the .NET and Go images in `src/sdlc/native.py`. The subject's CI runs on `pull_request`, uses no secrets, and needs a maintainer's approval for a first-time contributor's first run.

The guiding rule is the planning principle in AGENTS.md: every part is the simplest version that is still real, and grows when a run shows it needs to.

## Goals / Non-Goals

**Goals:**
- A `prepare` run that takes the real subject from scan to draft PRs, and reads their CI back on the next run.
- Every step recorded, so that a run can be understood afterwards without logs.
- The agent contained by the sandbox and the check, not by trusting what it does.

**Non-Goals:**
- Speed. Re-scanning per unit and rebuilding branches are fine at this size.
- Running unattended. Runs are started by hand from the maintainer's machine.
- Release notes, retries beyond one repair, and a richer diff policy. These come in improvement rounds once runs show what's needed.

## Decisions

### 1. One `sdlc prepare` command, writing to its own run directory

`sdlc prepare --repo <subject> --trial-policy <file>` runs the scan with selection, then takes each unit through apply, check and deliver, then reads CI for the open PRs. It writes `prepare.json` and `prepare.md` next to the scan's own record, in the scan's run directory. The prepare record references the scan record by path and commit, so it doesn't copy it.

The agent's cost is bounded per run. It gets at most `--max-agent-units` breaking units that need a change (default 2), in the selection's order; with `--agent-unit`, only the units named. Every other breaking unit that needs a change is recorded as deferred to a later run, with the reason, and isn't attempted.

**Alternative:** separate commands per step. That would need state passed between them, and the skeleton has no use for running a step alone.

### 2. A unit's change is identified by its base commit and targets

Each unit's branch is `sdlc/<unit name>`. A trailer in the branch's last commit records the scanned commit it was built on, the targets, the unit's reasons, and whether a repair was attempted, successful or not (`Sdlc-Base`, `Sdlc-Targets`, `Sdlc-Reasons`, `Sdlc-Repair`). Every commit also has an `Sdlc-Step` trailer for the step it made. Each value is one line: a commit, `true` or `false`, or ASCII JSON in canonical form. A branch with anything else is unreadable, and rebuilt. The reasons are how a later run knows a PR is a batch unit's once its unit is no longer selected. On each run:
- **Same base and targets, ending in an apply's marker:** an earlier agent attempt failed (below). The unit is recorded as already attempted, with the earlier outcome, and the agent doesn't run.
- **Same base and targets:** the branch on the fork is checked again as it is, a branch ending in a repair's marker included. If it passes, it isn't rebuilt: the run reads CI, and repairs once if CI failed and the branch carries no repair (below). If the check finds something definitely wrong and the branch carries no repair, the change is rebuilt. If the check can't tell, or the branch carries a repair, the branch and its PR are left as they are; the unit is recorded as check failed with the reason, and its PR's CI isn't read.
- **Anything else:** the change is rebuilt from the new scanned commit, and the repair budget starts again: the rebuilt branch carries no repair. A branch that carries a repair is never rebuilt silently: only a changed base or changed targets rebuild it.

This keeps the system stateless: the state is the branch on the fork, which anyone can inspect. It also gives "push only when the content changed" without comparing trees.

**A failed attempt is remembered with a marker commit.** When the agent's apply attempt fails (the agent stops itself, what it left is refused or changes nothing, or its change fails the check), the run pushes to `sdlc/<unit>` an empty commit on the scanned commit. Its tree is the base's, so nothing unchecked is ever pushed. Its trailers are the usual ones, and its `Sdlc-Step` is the agent's step with `failed` set to `agent_error`, `refused` or `check_failed`: a closed set in the system's own words, never the agent's text. For example:

```
Record a failed attempt at lifecycle-go-1.25 (agent)

Sdlc-Base: <scanned commit>
Sdlc-Targets: [{"current":"1.25","dependency":"github-actions:.github/workflows/ci.yml:go","version":"1.27"},...]
Sdlc-Reasons: ["lifecycle","security"]
Sdlc-Repair: false
Sdlc-Step: {"claude_code_version":"...","failed":"check_failed","image":"...@sha256:...","kind":"agent","model":"claude-sonnet-5-5","prompt_sha256":"...","result":{...},"role":"apply"}
```

No PR is opened or updated for it. A marker is always the branch's last commit, and a branch whose marker changes files, or whose step without `failed` changes nothing, is unreadable. When the unit has an open PR, its branch is a checked change from an earlier commit or for other targets. The run then pushes no marker: the PR keeps its checked change, as for any change that fails (the branch and its PR are left as they are), and the next run attempts the unit again. That repeats the cost while such a PR stays open, which `--max-agent-units` bounds. A changed base or changed targets rebuild as usual, which allows a new attempt.

A marker means "the agent tried and failed", so a failure that may be transient never pushes one. A run that ends in an error is the agent's failure only when the agent itself stopped: at its turns or its budget (`error_max_turns`, `error_max_budget_usd`), or at the run's timeout. Claude Code exits 1 for those, with its JSON result, so a non-zero exit is still read, against the same strict schema and session id. Any other error is recorded with the agent's step without `failed`, and no marker: a container that couldn't run, an API or proxy error, or a result that can't be read. So is a check that failed only with what it couldn't tell, such as during a Renovate outage. The next run then gives the unit to the agent again. The agent could fake such an error to avoid a marker, but that only buys a retry, which the cap on agent units and the budget bound, and it relaxes no gate. A unit refused before the agent runs, for its prompt or a missing token, doesn't count toward the cap.

**A PR the maintainer closed stays closed.** Before anything is built for a unit, its PRs are listed by their exact head, `<machine account>:sdlc/<unit>`, into the run's base, with the scan's token and every page read. GitHub filters a PR list by a head's owner and branch together, never by the owner alone, so this is one listing per selected unit rather than one per run. An open PR, or none, leaves the unit to the rules above, and so does a most recent PR that was merged. For the most recent PR, closed without being merged:
- **its targets** come from its head commit, fetched as `refs/pull/<n>/head` from the subject, which keeps a closed PR's head when the fork's branch moved or is gone, and read as strictly as a branch. Targets other than the unit's leave the unit to the rules above, so a newer target version gets a new PR;
- **who closed it** comes from its last `closed` event. The system's own close is one by the machine account whose closing comment, with its hidden marker, is on the PR; it leaves the unit to the rules above, so a unit selected again gets a new PR. Anyone else closed it as the maintainer.

The most recent PR (the highest number) decides, so a newer PR the system closed overrides an older one the maintainer closed. A closed PR whose head can't be read, for example because the maintainer pushed a commit to it, so that its head is no longer the one GitHub gave or no longer says what its unit was, counts as unchanged targets and blocks the unit. Deleting its branch doesn't unblock it, as its head stays at `refs/pull/<n>/head`. What does is the maintainer reopening or merging that PR, or a newer PR for the branch, since the most recent one then decides.

Otherwise the unit is recorded as `closed_by_maintainer`, with the PR and the targets compared, and nothing runs for it: no rebuild, no agent, no marker, no push and no PR. Unknown is respected: PRs that can't all be listed, events that name no closer or can't be read, a close by the machine account without its comment, and targets that can't be read each keep the unit alone, and the record says which. That covers the marker too, which never overwrites a closed PR's branch for the same targets. `closing.py` only considers open PRs, so it never touches a closed one.

**A delivered change whose CI failed is repaired once.** The repair runs only for a kept branch, one with the scanned base and targets that passed its check again, whose PR's CI the run read as definitely failed (`failed`, never pending or unknown), and which carries no repair and no repair's marker. A `cancelled` conclusion counts as failed, as do `failure`, `timed_out` and `startup_failure`, so a cancelled run uses up the one repair. A PR the maintainer closed is left alone before this point, so it is never repaired. A branch pushed this run isn't repaired either: its CI is read again by the next run. The repair counts toward `--max-agent-units` and `--agent-unit` like an apply; one the run can't give the agent is recorded as deferred, with the reason.

The agent gets the `repair` prompt, with the unit, the delivered change's diff against the scanned commit and the failed checks' output (decision 5). It works on the delivered change, in the same sandbox, and the host takes back and commits what it left through the same code as an apply, as a step with role `repair` and `Sdlc-Repair: true`. The repaired change then goes through the same check:
- **it passes:** the repair commit is pushed on top of the delivered change and the PR updated; the next run reads its CI;
- **it fails** by the agent's own stop, a refusal, or a check that failed definitely: the run pushes an empty marker commit on top of the delivered change, with role `repair`, `failed` set and `Sdlc-Repair: true`. The PR's diff stays the delivered change, and no PR is updated for it;
- **an error that may be transient**, as for an apply, leaves no marker, and the next run repairs again, bounded per run by `--max-agent-units` and the budget.

`Sdlc-Repair` thus means "a repair was attempted, successful or not". A later run that finds it, from a repair commit or a marker, with CI failed, reports the unit as checks failed and makes no further repair. The unit's outcome after a failed repair is checks failed as well: the PR still holds the change whose CI failed.

### 3. The generic applier edits recorded locations, then lets each ecosystem refresh its lock files

For each target, the applier replaces the exact current value at the recorded file and line, and nowhere else. If the current value isn't on that line, the unit fails to apply rather than guessing. Then it refreshes the lock files in the same pinned images that `native.py` uses:
- **NuGet:** `dotnet restore --force-evaluate`, for the solution that contains the changed file;
- **Go:** `go mod tidy`, in each changed module.

These targets are reported as "no applier yet":
- digest pins (`update_type: digest`, or a value with `@sha256:` or a 40-character SHA);
- a dependency that only appears in a lock file and has no declaration line.

**Alternative:** each ecosystem's own update command, such as `dotnet add package` or `go get`. These are more exact for their own ecosystem, but each needs its own code, and the recorded location already says where the version lives. They can replace the line edit one ecosystem at a time, once a run shows the line edit isn't enough.

### 4. The check reuses the scan's inventory, without lookups

The check runs the scan's inventory stage on the branch: Renovate in `extract` mode, plus the native lock-file reads. It compares the result with the base scan's inventory. It passes only when every dependency in the unit is at its target in every declaration, and every other declared dependency is unchanged. Transitive entries that the lock refresh moves (lock-file packages, `go.sum`, indirect `go.mod` requirements) may change; the record and the PR body list each one. Every other `go.mod` directive must stay as it was, with one exception: Go's tooling may raise the `go` directive, and add or raise `toolchain`, when an updated module needs a newer Go. On the scratch repository, `golang.org/x/net` v0.60.0 made `go mod tidy` raise `go` from 1.25.14 to 1.26.0. Failing that would hold back security updates until a lifecycle move. So:
- **Direction:** a raise in Go's own version order (1.26 < 1.26rc1 < 1.26.0 < 1.26.1, `go1.26.0` for a toolchain) passes. So does removing `toolchain` as Go's tooling removes it, once it is redundant: only when `go` in the same file is raised, to at least the toolchain's version. With golang:1.25, a base with `go 1.21.0` and `toolchain go1.22.3` and a dependency that needs `go 1.24.0` makes `go mod tidy` write `go 1.24.0` and drop the toolchain line. Lowering either directive, any other removal of `toolchain`, two lines of one, or any other directive change fails. A version that order doesn't know is unknown. The order is stricter than Go's: Go holds `1.20` and `1.20.0` equal, this order puts `1.20` first. That is conservative, as a lowering in Go's order is never a raise in this one.
- **Cause:** every commit of the change that moves the directive must be the applier's step, read from its `Sdlc-Step` trailer, and that step must be the change's first. The applier edits only its targets' recorded lines and leaves the rest to `go mod tidy`, which raises the directive only as far as the updated module graph needs. A raise by the agent fails, and a commit that isn't a step is unknown. The trailers can be trusted because only the host writes commits: the agent never commits, since the sandbox gives back only regular files, never `.git` (decision 5), and the host commits every step with its trailers. Earlier steps come from the fork's branch, which only the machine account pushes to. So the agent can't forge an applier trailer. The step rules already keep an applier step from following an agent step: a branch has one apply at most, and it comes first. The check doesn't rely on that: an applier step that moves the directive after another step fails, since its tidy would follow requirements the other step changed. The check doesn't read the go.mod files of the modules in the graph to confirm the version, since that needs the module proxy, and the check makes no registry queries.
- **Known limit:** a base go.mod without a `go` directive, to which `go mod tidy` adds one, fails the check: only a raise of an existing `go` line passes.
- **Mark:** the record lists each raise, with the file, the directive and the old and new versions (a removed toolchain has no new version, and the report and PR body say it was redundant after the `go` raise), and a raise marks the change "needs review": CI, the Dockerfiles' Go images and developers' machines all need the newer Go.

A unit whose target is the directive itself, a lifecycle move, compares it as its target. The check also checks that the lock files show no drift the base didn't have. Lookups are skipped, so the check makes no registry queries and is fast enough to run per unit.

Besides a Go directive raise, the diff policy marks the change "needs review" when a changed path (both sides of a rename) is:
- anything under `.github/` or `infra/`, or `CODEOWNERS` anywhere;
- a file that steers resolution or the build: `nuget.config` (any case, any directory), `global.json`, `.gitmodules`, `.gitignore`, `.gitattributes`;
- anything under `scripts/`;
- a Dockerfile (`Dockerfile`, `Dockerfile.*`, `Dockerfile-*`, `*.Dockerfile`, `Containerfile`), `.dockerignore`, or an MSBuild input (`*.csproj`, `*.fsproj`, `*.vbproj`, `*.proj`, `*.props`, `*.targets`, `*.rsp`, `*.user`, `*.sln`, `*.slnx`), unless the only change is the unit's targets' versions replaced on their recorded declaration lines: each changed line must equal its base line with the old version text replaced by the new. So a routine tag or package update isn't marked, but an edited build step, a new restore source or an import is. Until the path allowlist of [issue #50](https://github.com/alanta/azure-egress-proxy-sdlc/issues/50) exists, every unit whose branch carries an agent step (apply by the agent, or a repair) is also marked, whatever paths it changes. #50 will be built from what real runs show agent changes touch. The machine account isn't a collaborator on the subject, so it can't set labels there. The mark therefore goes into the PR title, as a `[needs review]` prefix, and into its body, which says why: the paths, the Go directive raise, or the agent's step.

### 5. The agent is Claude Code headless, in a container behind an allowlisting proxy

- **The image** is built from a Dockerfile in this repository, on pinned bases: Claude Code at a pinned version, plus the .NET SDK and Go toolchains the subject builds with.
- **How it runs:** `claude -p` with a prompt from a template in this repository (`apply` or `repair`), `--output-format json`, and `--model claude-sonnet-5-5`: the model is pinned to Sonnet 5.5, like the Claude Code version and the image digest, and the record names it for each agent step. The prompt contains:
  - the unit, its targets and the scan's evidence, as JSON data between markers. Strings from upstream are bounded: a target's dependency or version longer than 200 characters refuses the unit, and in the evidence, longer strings (aliases, versions, `last_affected`) are cut to 200 characters and lists to 50 items, each saying so;
  - for a repair, the failure, as JSON data between its own markers: the delivered change's diff against the scanned commit, from host git, cut to 60,000 characters; and the failed checks, at most 10, each with its name, its conclusion and its output. The output is untrusted, as CI ran code an agent or upstream wrote. It is a GitHub Actions job's log, read with the scan's read-only token: GitHub serves a public repository's job logs to any signed-in reader and to no anonymous one, and redirects to a signed download URL, which is used only when it is https on `*.actions.githubusercontent.com` or `*.blob.core.windows.net`, and fetched without a credential, in 30 seconds in all and 20 MiB at most. The machine token never reads it. A log is cut to the part that ends at its last `##[error]` line, then to its last 8,000 characters, and all of them to 32,000; ANSI escapes, control and format characters and the runner's timestamps are stripped, and every token's value is redacted. A log that can't be read is null: the repair still runs with the checks' names and conclusions, and the record says the output was unavailable. The placeholders are filled in one pass, so no value can fill another.
- **Permissions:** `--dangerously-skip-permissions`, because the container, not Claude Code's permission prompts, is the boundary.
- **Files:** the checkout is mounted read-write, with its git remotes removed.
- **Credential:** the only one is `CLAUDE_CODE_OAUTH_TOKEN`, read from the keyring at run time. `ANTHROPIC_API_KEY` is explicitly unset, because it would take precedence.
- **Network:** the container sits on an internal network whose only way out is a small forward proxy container (tinyproxy) with an allowlist. The list holds the model API, NuGet, the Go module proxy and checksum database, and the image registries the build needs. Every proxy variable (`HTTP(S)_PROXY`, `ALL_PROXY`, `FTP_PROXY`) points at the proxy. Traffic that ignores the proxy has no route out, and the container resolves no names itself. Its `/etc/hosts` is a fixed, read-only file that names only `localhost`, so the host's own file, with its name, internal names and LAN address, doesn't reach it.
- **What's kept:** only the checkout's regular files are taken from the run, and they go to the check. The workspace's `.git` and every file that isn't a regular one are the agent's: git config such as `core.fsmonitor` or `core.hooksPath`, hooks, symlinks, FIFOs, devices. So after a run the host never runs git in the workspace and never clones or fetches from it. Once the agent's container is gone, it copies back only regular files, checked with `lstat` and opened without following links, and nothing under a `.git`, in any directory. A symlink, FIFO, socket or device, or a file that steers git (`.gitattributes`, `.gitmodules`, `.lfsconfig`) in any directory, refuses the unit, unless it is exactly as the base has it: a symlink with the same target, or a steering file with the same content, which is kept from the base. So the subject's own root `.gitattributes` passes, and any change to it, its removal included, refuses the unit. The copy-back also refuses the unit for a name that isn't valid UTF-8, a name git won't stage, more than 20,000 files (counting those it doesn't take), a file over 20 MB or more than 200 MB in all; build output the agent leaves counts toward these. A file is committed executable only when the base has that path executable. The agent can also write its token into any file, and a file taken back ends up in a public draft PR. So the copy-back searches every file it takes, and every name, for the value of each token given to the sandbox, and refuses the unit if one holds it.
- **Workflows:** the agent may change a file under `.github/workflows/` only by replacing a target's version on that target's recorded declaration line (for a repair, compared with the delivered change, so a line the delivered change already raised can't change again), the content-exact rule the check applies to Dockerfiles and MSBuild inputs (decision 4): each changed line must equal its base line with the old version text replaced by the new. Any other workflow change, an added or removed workflow included, refuses the unit. So a lifecycle unit with a target in CI, such as `go-version` in `ci.yml`, can be delivered. Like every agent unit and every `.github/` change, it is marked `[needs review]`. Other files under `.github/`, such as composite actions under `.github/actions/`, are taken back and marked.
- **What's recorded:** the JSON result, with the model, turns, cost and session id. The agent can forge that result, since it controls its own output: its turns, cost and error flag are only what it says. They count for accounting, and the error flag for whether the attempt failed, but none of them passes a gate. What stops a unit is said in the system's own words, naming at most a count or a path that is plainly a path, never git's output or the agent's text, and is at most 1,000 characters. The agent's stdout and stderr, and the proxy's log of its requests, are text the agent controls. They are never recorded verbatim, and the Claude token's value is redacted from them. Redaction is a last line of defence, not a guarantee: the agent can encode or split the token, for example as host labels, or past the point where tinyproxy cuts a long log line. The proxy logs to a file, not to podman's default journald, which drops lines when a busy run hits its rate limit, so no refusal goes missing. The host reads at most 5 MB of each of the log's streams; a longer log makes the refusals unknown, never a clean list. Refused requests are recorded as host names only. A refusal without one, such as an IPv6 address, a target cut short in the log, or a CONNECT refused for its port, is recorded as unknown, never left out.

**Alternative:** no network limit in the skeleton. Simpler, but a sandbox that can reach anything isn't the containment ADR-0002 depends on, and the proxy is a few lines of configuration.

### 6. Delivery through git and the GitHub REST API, with the machine account's token

GitHub Actions must be disabled on the fork, a setup requirement like the machine account itself: agent-written code pushed to the fork must not run there with the fork's token. Before its first push, each run asks GitHub (`GET /repos/{fork}/actions/permissions`, readable with the machine token) and pushes nothing unless the answer says `enabled: false`; Actions on, or an answer that doesn't say, is recorded as a failed delivery, or a marker that wasn't pushed, with the reason. Both forks of the machine account, `alanta-factory/azure-egress-proxy` and `alanta-factory/azure-egress-proxy-scratch`, have Actions disabled.

The branch is pushed to the machine account's fork over HTTPS, and the token is never written to disk. The push doesn't run in the checkout, whose git config a tool run on it could have written:
- it runs in a fresh bare repository the host creates, and the unit's commit is fetched into it by local path;
- git runs with system and global config off, hooks and fsmonitor disabled, and redirects off;
- the credential helper is scoped to `https://github.com` and reads the machine token from the environment of the push alone;
- `guard()` checks the URL git will really use, not the one asked for;
- native containers mount `.git` read-only;
- no child process inherits a credential.

The PRs are opened, updated and closed through the REST API with the same token:
- a PR is found by its head, `<machine account>:sdlc/<unit name>`;
- its body is rendered from the prepare record and the scan's selection, with nothing that changes between runs, so an unchanged unit leaves its PR as it is;
- a PR whose unit the scan didn't select is closed, with a comment giving the reason derived from the scan, such as the dependency being at the target on `main`. Only open PRs from `<machine account>:sdlc/*` into the base branch are considered, and GitHub must confirm that the machine account opened the PR, still open at the head the run read, before it is commented on or closed. The fork's branch stays.
- unknown is never gone: nothing is closed when the open PRs can't all be listed. A PR stays open, with the reason in the record, when its branch doesn't say what its unit was, or the scan couldn't evaluate one of the unit's reasons, looked up one of its dependencies without success, or couldn't parse or didn't read a whole file while a dependency is missing. A line the scan can't compare, such as an unpinned install, doesn't count: it declares no version. A lookup the policy skipped isn't unknown: it counts as no in-scope update. A PR also stays open when its branch was built on a commit that isn't the scanned one or one of its ancestors, since the run may be older than the PR.
- the closing comment starts with a hidden marker. When closing fails after the comment was posted, the record says so and the PR is still open, and a later run that finds the machine account's comment with the marker only closes the PR.
- outside the batch window no batch unit is selected, so a PR whose branch records the batch reason is left as it is. Inside the window, a batch PR whose unit is gone is closed like any other.

CI results are read with the scan's read-only token, through the check runs of the PR's head commit, and so are a repair's failed job logs. Both tokens come from the keyring, like the scan's token today.

### 7. A prepare record schema of its own

`prepare-record.v1.json` holds, for each selected unit:
- its outcome and PR link. Besides the outcomes of a change, a unit can be already attempted (its marker is on the fork), deferred (the agent's cap, or `--agent-unit`), or closed by the maintainer (its last PR, with the PR and the targets compared);
- each step taken (applier or agent; for an agent step the model id, the Claude Code version, the image digest and the hash of the prompt, and `failed` when the attempt failed), and whether the marker of a failed attempt was pushed;
- the check result with the dependencies it compared, the transitive changes and the Go directive raises it accepted;
- the "needs review" mark;
- the delivery: whether the branch was pushed or already on the fork, whether the PR was opened, updated or left as it was, and the error when either failed;
- the CI state;
- for a delivered unit whose CI failed: the repair this run made or attempted, with the failed checks it was given and whether their output could be read, or why no repair ran (deferred, or not run). A unit whose CI failed has such a repair, or a repair or its marker from an earlier run; the record's validator rejects one without, and the run then writes `prepare.invalid.json` instead.

The Markdown report is rendered from it, like the scan's.

## Risks / Trade-offs

- [The agent writes outside the unit's scope, or quietly weakens a test] → The check catches version changes. The `[needs review]` mark catches changes to CI, infra, scripts and the files that steer resolution. Everything stays a draft PR for a human, and agent work never merges on its own. Weakened tests are the gap. A repair is asked to make CI pass, which raises the pull to weaken a test or a check that CI sees. CI is not a gate: a green CI after a repair proves nothing about the change. The gates are the deterministic check and the `[needs review]` mark, and a reviewer should look at the test changes in repaired PRs. The record shows which files the agent changed, and a richer diff policy is the first improvement if runs show it.
- [CI output given to a repair contains text an agent or an upstream package wrote] → The repair only gets output from the subject's own CI, never release notes, bounded, stripped of escapes and control characters, and as escaped data between markers. The sandbox holds no GitHub credential and has no route except the allowlist, and the check gates the result.
- [The agent can send data out through the allowlisted hosts, its Claude token included] → The proxy sees only host names, so anything a listed host accepts gets through: an upload to any bucket on `storage.googleapis.com`, a NuGet push with another key, an Anthropic API call with another key. The sandbox holds nothing secret but the Claude token, and the checkout is public. The token can also leave through what the system itself publishes: redaction catches it in the agent's output and the proxy's log only when it appears whole, and the scan of the files taken back keeps it out of the draft PR. The token can be revoked, and the subscription's usage shows its use. Fetching the Go modules outside the sandbox and running the agent with `GOPROXY=off` would take `storage.googleapis.com` and the Go hosts off the list.
- [The classic token has the `repo` and `workflow` scopes, so it can write to every repository the machine account can reach] → `workflow` is needed to push changes under `.github/workflows/`, and GitHub's form forces `repo` with it. The account owns nothing but the fork, and is no collaborator anywhere, so the fork is the only repository it can write to. The token lives in the keyring and only reaches git through the credential helper.
- [The subscription's usage limits are shared with the maintainer's own use] → At most two breaking units per run by default, one attempt per base and targets (the marker), and one repair per change keep the use small. The record holds each run's cost, so the next improvement can be based on it.
- [The first PRs stay pending until a maintainer approves the account's first CI run] → Pending is reported as pending, and the how-to says so.
- [The line edit misses a version that's written differently from how the scan recorded it] → The unit fails to apply, saying where. That is the signal to move the ecosystem to its own update command.
