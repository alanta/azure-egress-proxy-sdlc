# Design

## Context

See proposal.md, "Why", for the runs this change answers and the maintainer's direction. The system as `end-to-end-update` built it:

- **Selection is pure.** It works from the scan record, the policy and the date only. One dependency is in at most one unit, and the unit's name is stable across scans.
- **Each unit is one branch and one PR.** The branch is `sdlc/<unit>` on the machine account's fork, and the draft PR goes into `main`.
  - **Trailers.** The branch's commits carry `Sdlc-Base`, `Sdlc-Targets`, `Sdlc-Reasons`, `Sdlc-Repair` and `Sdlc-Step`. Only the host writes them.
  - **Marker commits.** Empty commits with `[skip ci]` that remember a failed agent attempt or a failed repair, so a later run with the same base and targets records the unit as already attempted.
  - **Closed PRs.** A PR the maintainer closed stays closed for the same targets. A PR whose unit is gone is closed with a comment.
  - **Repairs.** A change whose CI definitely failed gets one repair.
- **The check gates every change.** It re-runs the scan's inventory on the branch, without lookups. Every target must be reached and nothing else may change. The applier may raise the Go directive through `go mod tidy`. A diff policy marks changes `[needs review]`.
- **The agent works in a sandbox.**
  - Claude Code in the agent image: Go 1.27.4 with `GOTOOLCHAIN=local`, and the .NET 10 SDK. Each step has a $5 budget, which decision 11 lowers, and a run gives the agent at most two units (`--max-agent-units`). The record keeps each step's cost.
  - An internal network whose only way out is tinyproxy with an allowlist: the model API, `api.nuget.org`, `proxy.golang.org`, `sum.golang.org` and `storage.googleapis.com`. The proxy's log names every refused host.
  - Its files come back through a strict copy-back. It may change a workflow only on a target's line, by its version. Elsewhere it may change any regular file outside `.git`, apart from the files that steer git; links and special files are refused.
  - Its container mounts only a copy of the checkout, without its remotes, a fresh home volume and a read-only hosts file.
- **Actions is disabled on the fork,** and every run confirms that before it pushes. That is the state this change starts from; decision 8 replaces it with Actions enabled under a guard, which every run checks before it pushes.

The subject's workflows, read at `e93d706`:

- **`ci.yml`** runs on `pull_request` (any base branch), on `push` to `main` only, and on a weekly schedule. Its token is `contents: read`. A `changes` job filters paths against the PR's base, and most jobs are gated on it: the proxy image and the app images (through `images.yml` with `push: false`), the mock IdP, Go toolchain consistency, actionlint, govulncheck, the .NET build and tests, Bicep and shellcheck. A change to `ci.yml` itself runs them all. "CI result" fails when any job failed. The schedule run skips the path-gated jobs.
- **`release.yml`** runs on a `v*` tag push and on `workflow_dispatch` with the inputs `tag` and `snapshot` (default true). It asks for `contents: write` and `packages: write`. A snapshot builds the Linux binaries and uploads them as a workflow artifact, and publishes nothing. Its `images` job runs only when it pushes, so a snapshot builds no image.
- **`images.yml`** is called by both, and pushes to GHCR only when its caller says so.
- **`deploy.yml`** (dispatch) and **`allowlist.yml`** (push to `main`) ask for `id-token: write` to sign in to Azure.
- `scripts/ci/check-go-toolchain.py` fails when `proxy/go.mod`, any `golang:` image in a Dockerfile and any `go-version:` in a workflow are on different Go lines. govulncheck scans the whole `proxy` module and fails on any reachable finding; on `e93d706` it fails.

The planning rule in AGENTS.md applies: each part is the simplest version that is still real.

## Goals / Non-Goals

**Goals:**
- A PR to the subject's `main` is releasable when it opens: the subject's CI passed on its commit, the release dry run succeeded, and every unit in it passed its check and local verification.
- The factory works on its fork without the maintainer, apart from ADR-0003's categories, and records every decision it takes.
- Deterministic code decides the order, what joins the integration, what is left out, when the branch is releasable, and every PR action (ADR-0002). The agent applies breaking units and makes repairs.
- The state stays on the fork's branches, the PRs and the commits' CI, with no database.

**Non-Goals:**
- Running tests locally, or a local copy of the subject's whole CI. CI on the fork is the validation of record.
- Merging, approving or tagging anything on the subject. The maintainer merges the release PR and cuts the release.
- How the maintainer is told about escalations. `factory-visibility` designs the status issue; this change only produces the list.
- NuGet packages that only appear in lock files (decision 13).
- A Go directive raise by the agent outside a lifecycle unit. It still fails the check.

## Decisions

### 1. Security and lifecycle units merge per module, in selection

Selection gives each target a **scope**, worked out from the scan record alone:
- **Go (`gomod`):** the directory of the target's `go.mod`.
- **NuGet:** the directory of the nearest `Directory.Packages.props` at or above the target's file, among the files the scan read. Without one, it's the directory of the target's file. This covers targets that only appear in a lock file too.
- **Every other source:** no scope.

**How units merge.** Security and lifecycle units that share a scope merge into one unit. Merging is transitive, so a lifecycle unit that spans two modules joins both. The merged unit takes:
- the union of the targets, which can't clash, because each dependency is already in one unit;
- the union of the reasons and the evidence;
- a breaking mark when any part is breaking.

**The merged unit's name** is `<ecosystem>-<scope>`, with the repository root as `root`: `go-proxy`, or `nuget-root`. A unit that merges more than one scope takes the first scope in sorted order. A security or lifecycle unit with a scope always takes the scope's name, even when nothing merges with it, so that its name doesn't change when a second reason arrives.

A lifecycle unit's targets without a scope, such as `go-version` in the workflows and the `golang` image, come along with it, as `lifecycle-go-1.25` already holds them.

**Batch units keep their policy groups.** They change monthly, and keeping them apart means a batch unit that breaks the integration is left out on its own, without taking a security fix with it.

On the subject at `e93d706`, the four Go units become `go-proxy`, with reasons `lifecycle` and `security`. It is breaking because of the lifecycle reason, so the agent applies it. Its targets are Go 1.27.5; the `golang` image and the three `go-version` lines at 1.27; and `klauspost/compress`, `x/crypto` and `x/net` at their fixes. The five NuGet units become `nuget-root`.

**Why still merge, now that every unit lands on one branch.** The module is the unit of work the maintainer chose. A module's fixes are only judged together, by govulncheck, so leaving one out while keeping another gains nothing. Every rule downstream works per unit (trailers, markers, the one repair, declining), and merging leaves all of them as they are.

### 2. A security target is a tagged release when one reaches the fix

Among the in-scope candidates that reach every fix on a declaration, selection orders tagged releases before pseudo-versions, then takes the smallest update, as today: the key is (pseudo-version, update type, version).

A pseudo-version is recognised by Go's own syntax, `module.IsPseudoVersion`:

```
vX.0.0-yyyymmddhhmmss-abcdef123456
vX.Y.Z-pre.0.yyyymmddhhmmss-abcdef123456
vX.Y.(Z+1)-0.yyyymmddhhmmss-abcdef123456
```

Each form may end in `+incompatible`. Only Go module versions can be pseudo-versions.

When only a pseudo-version reaches the fix, it is still the target. The target then carries `pseudo_version: true`, and the diff policy marks the change as needing review, with "no tagged release reaches the fix" as the reason. A security fix shouldn't wait for a tag, and a reviewer should see that it pins a commit.

That reason applies only to a security target, where selection looked for a tag that reaches the fix. A batch or lifecycle target that is a pseudo-version still carries `pseudo_version: true` and still needs review, since it pins a commit, but its reason says so without claiming that no tag reaches a fix. Whoever builds the diff policy's reasons (task 7.1) and the release PR's body (task 8.2) keeps the two apart.

**Go's version selection can raise a target past its plan** (#78). When a unit has several Go module targets in one `go.mod`, one target's new version can require a newer version of another than planned: `golang.org/x/net` `v0.64.0` requires `golang.org/x/crypto` `v0.60.0`, above the pseudo-version planned for `x/crypto`. The check accepts the higher version only when:
- the requirement changed its version alone, to a tagged release in the planned version's major;
- it reaches every fix the target was selected for: at or above each advisory's fixed version, or above its last affected version;
- it is exactly what another Go module target of the unit, in the same `go.mod` and reached, requires at its target version;
- neither module is replaced in the subject's `go.mod`.

The requiring `go.mod` comes from `go mod download -json` in a sandbox of its own, without a credential, through the module proxy and checked against the checksum database (the check confirms Go's settings for that with `go env`). It never comes from the change's `go.sum`, which the agent may write. A lookup that fails is unknown, never passed. An agent that picks a version itself can't meet the rule, since the version must be one an upstream `go.mod` asks for. The record lists the raise (`check.raised_targets`), and the unit gets the review reason `raised_target`.

"Reaches the fix" is an ordering here, while the scan compares a candidate with the advisory's affected ranges. A later range that affects the raised version again, or an advisory the planned version wasn't affected by, isn't seen by the check. The subject's own vulnerability scan in CI runs on the integration before any release, and the next scan sees the release.

**Alternatives:** let the agent pin the planned version back (fighting Go's own selection, and leaving `go.sum` inconsistent); trust the change's `go.sum` (the agent may write it); fetch the `go.mod` with code of our own on the host (a new host and hand-written verification).

### 3. Units are integrated one by one on `sdlc/integration`

**Order.** Selection orders the units by their most urgent reason (security, then lifecycle, then batch), then by name. The scan record keeps the order, and "Would prepare" shows each unit's position.

**Candidates.** A run's candidates are the selected units in order, minus:
- units whose PR from before the integration the maintainer closed, for the same targets (`closed_by_maintainer`, decision 14);
- units with a marker for the same scanned commit, targets and reasons: already attempted, left out or held (decisions 4 and 11);
- units the run can't give the agent: deferred by `--max-agent-units`, as today, or once the run's spending cap is reached (decision 11). A unit whose group is kept or carried (decision 7) needs no agent, so it stays a candidate;
- units without an applier (`no_applier_yet`).

**The branch.** `sdlc/integration` on the fork is the scanned commit with each candidate's change on top, in order. Each candidate's change is made on the integration's state so far, the *commit it was built on*:
1. apply: the deterministic applier, or the agent for a breaking unit;
2. check, against the commit it was built on (decision 5);
3. verify, on the whole tree (decision 6);
4. when the check or verification definitely failed: the unit's one repair (decision 4).

A unit that passes joins the branch, and the next candidate builds on it. A unit that doesn't is left out (decision 4), and the next candidate builds on the state without it. A unit whose verification is unknown is left out of this run without a marker, so the next run tries again, and recorded as `verify_unknown` (decision 4).

**Trailers.** Every commit of a unit's change carries `Sdlc-Unit: <name>` with the existing trailers. The reader walks the branch from its tip down to the `Sdlc-Base` commit and splits it into *groups*: consecutive commits with the same `Sdlc-Unit`. Each group is one unit's change, judged by the existing rules for steps, repairs and who made them. A commit without the trailers, a group that repeats a unit, or a base that isn't an ancestor makes the branch unreadable, and it is rebuilt from the scanned commit.

A kept group isn't checked again (decision 7), yet the release PR's body needs its derived targets, with the raise that caused each, and its "needs review" reasons (decision 10). So the unit's commits carry them in trailers too, which only the host writes from its own check; task 6.1 defines them with `Sdlc-Unit`. A kept unit's record takes them from the trailers, as it takes its steps.

**Reserved names.** A unit's markers go to `sdlc/<unit>`, so no unit may take a name the factory uses for its own branches: `integration`, `base`, `trial` and `release` (decisions 8 and 10). `integration` also names the integration repair's group (decision 9). Only a policy group can take such a name; selection reports it as not prepared, `reserved_name`, until the group is renamed.

**Prefixes.** The commit at the top of each group is that group's *prefix*: the scanned commit with every unit up to that one. The search of decision 9 tests prefixes.

**Markers move off the PR branches.** `sdlc/<unit>` no longer carries a change or a PR. It carries only markers, empty commits on the scanned commit, as today, with the reason the unit was left out or held. Nothing runs on a push to it.

**Alternatives:**
- **A PR per unit, stacked where units overlap** (this change's first draft). Rejected by the maintainer: each PR would still reach `main` before the whole is releasable.
- **Rebuild the branch from scratch every run.** Simpler, but the agent would redo every breaking unit on every run, at its cost. Decision 7 keeps what holds.
- **Let the agent order or choose the units.** That breaks ADR-0002.

### 4. A unit that fails gets one repair; then it is left out and recorded

A unit's change gets at most one repair, before it joins the branch.

**When a repair runs.** The change's check definitely failed on a reason a repair can address (a target not reached, a derived target behind), or its verification definitely failed, and the change carries no repair yet. The agent gets the `repair` prompt with the failed check or the failed commands (name, command, exit code and excerpt). What it leaves is taken back, committed as a repair step (`Sdlc-Repair: true`), checked and verified again.

**When the repair fails**, or no repair can run because something was refused that no repair may change (a workflow edit beyond the rule, a dependency outside the unit, a path outside the agent's footprint or a protected path, decision 15), the unit is left out:
- an empty marker is pushed to `sdlc/<unit>`, on the scanned commit, with the outcome (`apply_failed`, `check_failed` or `verify_failed`) and `Sdlc-Repair: true` when a repair was spent;
- a later run for the same scanned commit, targets and reasons records the unit as `already_attempted`, without spending anything;
- the next candidate builds on the state without the unit.

A failure that may be transient (the container didn't start, a time limit, an unreadable result) leaves no marker, as today. A change that adds a declaration its base doesn't have, or that met a refused host, isn't left out but held (decision 11).

**Deferred and unknown.** When the run can't give the agent the repair, the unit is left out of this run as `deferred`, without a marker. When verification is unknown, the unit is left out of this run without a marker too, and starts no repair, since nothing definitely failed. Unknown is reported as unknown (ADR-0002): the unit is recorded as `verify_unknown`, with its verification's state `unknown` and the reason, never as `verify_failed`. The next run tries it again. A repaired change whose verification is unknown is recorded the same way, its repair not remembered. When the sandbox proxy's log can't be read after an agent step, the unit stops there, with no further step, and is left out of this run as `refusals_unknown`, without a marker, even when the step's change was refused (decisions 6 and 11).

For a breaking unit, the agent's apply and its repair count as two of the run's agent units.

**Why a unit is the only suspect.** The state below it passed its check and verification already. The same commands on the same tree give the same answer, so a new failure belongs to the unit that was added.

### 5. Derived toolchain targets follow a Go directive raise made by the applier

A pure function works out the derived targets. Its inputs are the inventory of the commit the change was built on, and the Go directive raises that the check accepts (the applier's first step, in Go's version order).

For each raise of a module's `go` from A to B, the function looks at every declaration that the scan's "Go toolchain" alias matches, apart from `go.mod` files. A declaration whose line (major.minor) is A's, and isn't B's, gets a derived target:
- its version becomes B at the declaration's own precision, so `1.25` becomes `1.26`, and `1.25.3` becomes `1.26.0`;
- its prefix and suffix stay, so `1.25-alpine` becomes `1.26-alpine`, and `1.25.x` becomes `1.26.x`.

A declaration on another line is left alone. The scan reports it as inconsistent already.

**The applier** calls the function right after `go mod tidy` and edits each derived target's recorded line in the same step, by the same exact replacement it uses for targets. The step lists the derived targets. Two cases stop the unit:
- **A derived declaration pinned by digest** (`@sha256:`): the new digest would need a registry lookup, so the unit stops as `no_applier_yet`, naming that declaration.
- **Two raises in one change to different lines:** the unit stops as `apply_failed`.

So does anything else the function can't decide: a raise to a pre-release, a precision the new version can't be written in, two raises that would move one declaration apart, or a declaration of the Go toolchain whose value it can't read. A stop names the declaration in its detail, file and line; the record names the unit's target in the raised module as what stopped it, since a stop names a target. The applier reads the declarations of the commit the change was built on: the scan's while every unit is built on the scanned commit, and, once units build on one another, with what the earlier units moved.

**The check doesn't trust the step's list.** It calls the same function with its own base inventory and the raises it accepted, and requires every derived target to be at its derived version. A derived declaration counts as a target for "no other dependency changed". The record and the release PR's body list each derived target with the raise that caused it. The content-exact rule for Dockerfiles and MSBuild inputs treats a derived target's line as a target's line. While the derived targets can't be decided, because who raised the directive is unknown or the function can't decide, a moved declaration of the Go toolchain is unknown, not another dependency changed, so it is never left out for certain.

**The check, the diff policy and the Go directive's cause all compare with the commit the change was built on,** not with the scanned commit. The earlier units' targets and raises belong to them.

**Only the applier's raise derives targets.** In a lifecycle unit, the directive and the toolchain declarations are targets already. An agent's raise of a directive that isn't its target still fails.

**Alternatives:** let the agent move the Dockerfile in a repair (the agent choosing a version, against ADR-0002); accept any `golang` tag change alongside a raise (not a check at all).

### 6. Verification builds each change in the sandbox, without a credential

**When it runs.** After a change passes its check, before it joins the branch: a newly built unit, a repaired one, a carried one (decision 7) and the integration repair. A kept prefix isn't verified again.

**Where.** In the agent's image, on the sandbox's internal network behind the same proxy and allowlist. The container gets no credential at all, not even the Claude token, and works on a disposable copy of the tree.

**What**, for the paths the change touches compared with the commit it was built on:
- **Go:** for each module with a changed `go.mod`, `go.sum`, `go.work`, `go.work.sum`, `.go` file or vendored file, in the module's directory: `go version`, `go mod tidy -diff`, `go build ./...` and `go vet ./...`. A file's module is the nearest `go.mod` at or above it, else every module below its directory. A `go.work` or `go.work.sum` belongs to every module at or below its directory, and a vendored file counts only inside a module.
- **.NET:** for each solution that holds a changed MSBuild input (a project, `.props`, `.targets`, `.rsp`, a solution), lock file, `nuget.config`, `global.json` or source file (`.cs`, `.fs`, `.vb`), found as `apply.py` finds it, else every solution below the file's directory: `dotnet restore --locked-mode`, then `dotnet build --no-restore`.
- **The subject's declared checks:** each check in the verification policy whose `paths` globs match a changed path.

A changed file that should run a command but belongs to no module or solution leaves the verification unknown. Commands run as argument lists, never through a shell, each in a container of its own, at the tree's root unless the policy names a directory. Each has a 10-minute timeout, and a change's verification 30 minutes in all, counted from when the sandbox started.

**A declared check runs on what the scanned commit says.** The Go and .NET commands share one copy of the tree and one home volume. Each declared check gets a fresh copy of the tree and a fresh home volume, so nothing an earlier command ran, such as an MSBuild target of the change, can change what the check runs. Before it runs, each argument of its `run`, or the value after an argument's `=`, that names a path is made what the scanned commit has there: a regular file is written from the scanned commit, and a file or directory the scanned commit doesn't have is removed. A directory of the scanned commit is left as the change has it, if the change has a directory there, and a link or a submodule at the scanned commit leaves the check unknown. The policy refuses an argument with a `..` component or a path in the container's `/work`. Every Go command runs before any .NET command, which can run the change's MSBuild targets in the shared home. What the script itself reads, such as a module it imports, is the change's: the agent's footprint and protected paths keep the agent away from it (decision 15).

**The verification policy** is a JSON5 file with `checks`, a list of `name`, `run` (an argument list), `paths` (globs, required) and, optionally, `directory`. An unknown key or a wrong type fails the run before anything is applied. It is read from the subject at the scanned commit, as `.github/update-verify.json5`, never from the branch, so a change can't rewrite its own checks. `--trial-verify <file>` stands in for it, as `--trial-policy` does. The trial, `policies/azure-egress-proxy.verify.json5`, declares `python3 scripts/ci/check-go-toolchain.py` for `proxy/go.mod`, `**/Dockerfile*` and `.github/workflows/**`.

**The result** of each command is its name, command, exit code, duration and state: passed (exit 0), failed (another exit code) or unknown (the container didn't run, a time limit, the runtime failed, or a `go version` that doesn't name the release set). A container that couldn't be removed stops the verification: the commands after it are unknown. A failed command keeps an excerpt: escape and control characters stripped, token values redacted, the last 8,000 characters and 32,000 for all together. It goes to the record and a repair prompt, never to a PR. Verification is failed when a command failed, whatever else went wrong; unknown when none failed but one is unknown, a module's Go release was refused, the proxy's log couldn't be read, or verification couldn't run or plan its commands; and passed otherwise. A sandbox that didn't start has no image in the record, only the reason.

**What the proxy refused** is read from its log, for each agent step and each verification. An empty list means the log was read and the proxy refused nothing; `null` means the log couldn't be read, so what it refused is unknown, never taken as nothing. A unit with an unknown list doesn't join the integration in this run. After an agent step, the unit is recorded as `refusals_unknown`, without a marker, whatever else the step's change failed: a marker would stop the next run from finding out whether the agent stayed within the allowlist. A verification with it is unknown, unless a command failed.

**The Go toolchain** (maintainer's decision 2 below). Each Go command runs with `GOTOOLCHAIN` set by the code: `local` when the module asks for a Go the image has, else the exact release the module asks for (the higher of its `toolchain` and `go` directives, as Go takes them, a version without a patch read as its first release: `go 1.27` asks for go1.27.0), when the directive that asks for it holds a value the check accepted for this change or its base. Any other release isn't fetched, and the result names it. The go command fetches that release as the `golang.org/toolchain` module through `proxy.golang.org`, verified against `sum.golang.org`, both on the allowlist already. `auto`, which would follow whatever a `go.mod` says, is never set. The record names the `go version` each module was verified with. The agent's sandbox gets the same setting for its unit: one setting for the whole sandbox, the highest release any of the unit's modules would get with the targets applied, else `local`.

**The image** adds `python3`, the distribution's package pinned to its exact version with the interpreter's own packages, for the subject's scripts, and the record names the image's digest and the versions of `python3` and its interpreter's package (maintainer's decision 3 below). The image's distribution is Ubuntu 24.04, the base of the .NET SDK image, and the packages come from a fixed snapshot of its archive (`snapshot.ubuntu.com`), each one the layer adds at its exact version. The allowlist doesn't change.

**The agent gets the same commands.** The `apply` and `repair` prompts list the unit's verification commands, tell the agent to run them before it stops, and say that the system runs them again after it. The code runs them itself, in a container of its own after the copy-back, whatever the agent ran (decision 15).

**The wider surface (#54).** Verification and the agent run the subject's code and code an agent or a package wrote, with egress only to the registry hosts. Verification holds no secret. The maintainer accepted this surface for the agent's builds, and #54 records it.

**Alternatives:** run the checks on the host (agent-written code outside the sandbox); rely on the agent running them (on #142 it didn't, and its word is no gate).

### 7. When `main` moves, the branch keeps what holds and carries the rest

Each run compares the integration branch it finds with this run's candidates:
- **Same scanned commit:** going up from the bottom, a candidate keeps the next group as it is, without checking or verifying it again, when the group is the candidate's, with the same targets and reasons, sits on the state so far, and was judged by this version of the gate rules (decision 15). A candidate left out this run doesn't stop the groups above it being kept, since they never held it. Once a candidate is built, nothing above it is kept (decision 3). A kept group's derived targets and review reasons come from its trailers, with the reasons the run knows itself (breaking, the agent's steps, pseudo-versions) added.
- **`main` moved:** the branch is rebuilt on the new scanned commit. For each candidate in order, a group with the same unit, targets and reasons on the old branch is *carried*: its commits are cherry-picked onto the state so far, then checked and verified as a new change, and its agent steps judged again by the copy-back's rules on the commit each is now built on (decision 15). A candidate that can't be carried (no such group, a group judged by another version of the gate rules, a conflict, a definitely failed check or verification, or an agent step those rules refuse) is built from scratch, with the applier or the agent. An unknown check or verification leaves it out of this run, as for a change built this run.

A carried unit keeps its repair and doesn't get another. A unit built from scratch on a new scanned commit gets a fresh repair, as any rebuild does. The integration repair (decision 9) is carried, last, only when every unit below it was carried or kept.

The branch is force-pushed only when its tree or commits differ from the fork's. A push that doesn't change the tip starts nothing. The fork's branch is left as it is when no unit joined, and when it holds the group of a unit this run left out for a reason that may pass (deferred, unknown, an error, a marker that wasn't pushed), so that the next run keeps or carries that group instead of building it again.

A kept or carried group is trusted on its trailers for who made each step, as the branch reader already trusts it: the fork is the machine account's, and only the system pushes to it.

**Why carry.** Rebuilding a breaking unit means another agent run. Cherry-picking costs nothing, and the check and verification judge the result as they would a new change. Routine units could simply be re-applied, but one rule for every unit is simpler.

### 8. The subject's CI and a release dry run run on the fork

**CI.** The run keeps `sdlc/base` on the fork at the scanned commit, and one PR inside the fork, from `sdlc/integration` into `sdlc/base`. The subject's `ci.yml` runs on it through its own `pull_request` trigger, with its paths filtered against the scanned commit, as a PR to `main` would. No subject workflow changes for this. A run never writes the fork's `main`, so no run fires `ci.yml`'s `push` trigger there. A second PR inside the fork, from `sdlc/trial` into `sdlc/base`, runs CI on a prefix during the search (decision 9).

**The release dry run.** Once CI is green on the integration's tip, the run dispatches `release.yml` on `sdlc/integration` with `snapshot: true` and no tag, unless a dry run for that commit exists. It builds the Linux binaries and uploads them as an artifact on the fork. GitHub requires a dispatched workflow to exist on the default branch; the fork's `main` has `release.yml`, and the run checks that.

**The subject change this needs.** A snapshot build of `release.yml` builds no image today, so the dry run doesn't cover the images. The factory opens a PR on the subject for the maintainer to review: in a snapshot, run the `images` job with `push: false` instead of skipping it. Until it merges, the dry run covers the binaries, the images are covered by CI's `Proxy image` and `App images` jobs where their paths changed, and the record and the release PR say which outputs the dry run built.

**Reading results.** The CI of a commit is read from the fork's check runs on that commit, with the scan's read-only token (a fine-grained token reads any public repository). The latest run of each check name counts. The dry run is the latest `workflow_dispatch` run of `release.yml` whose head commit is the tip. Each is passed, failed, pending or unknown, as CI results are today.

**The guard** (maintainer's decision 1 below). GitHub can't enable Actions for one branch: it is on or off per repository, and each workflow can be disabled on its own. So the guard is a set of fork settings, applied once and again after each sync of the fork's `main`, and checked by every run before it pushes:
- Actions enabled, with only `ci.yml` and `release.yml` active: `deploy.yml`, `allowlist.yml` and `images.yml` are disabled through the API, and any other active workflow fails the guard. A disabled workflow can still be called: `ci.yml` was seen calling the disabled `images.yml` (run 49165783441 on `alanta-factory/azure-egress-proxy`), and `release.yml` calls it the same way;
- the default workflow token is read-only, and Actions may not create or approve PRs;
- the fork has no Actions or Dependabot secrets, variables or environments, and belongs to the machine account, a user, so that no organization's secrets or variables reach it;
- actions must be pinned to a full commit SHA wherever Actions is enabled;
- the machine token, a classic token, has `repo` or `public_repo`, and at most `workflow` besides, as GitHub's `X-OAuth-Scopes` header says.

With Actions off nothing runs, so pinning isn't asked for, but every other setting still is. A run reads the guard before its first push, and again right before it pushes the integration. Each time it also checks the workflow files of the commit it pushes, the scanned commit first, whose tree the markers carry, then the integration's tip: each but `ci.yml` and `release.yml` must be listed on the fork as disabled, since one GitHub hasn't seen yet, or lists as `deleted`, would start active. A marker's `[skip ci]` stops only `push` and `pull_request` triggers. A run whose guard check fails, or can't read a setting, pushes nothing to the fork from then on, and raises a `permissions` escalation naming the setting (decision 11). When the second reading fails, the record's guard says so (`rechecked`): the markers pushed before it were pushed with the guard met.

**What the guard can't do.** A workflow's own `permissions:` can raise the fork's token above the read-only default: `release.yml` gets `contents: write` and `packages: write` on the fork. What runs is the subject's own workflow text, though: the agent may change a workflow only on a target's version line and its comments, and the check refuses anything else. The fork's token reaches only the fork and its packages, and the fork holds nothing else. Azure's federated credentials name the subject, not the fork, so `id-token: write` would gain nothing there even if `deploy.yml` ran. Only these branches start a workflow: `sdlc/integration` and `sdlc/trial` through their PRs, and the dispatch. `sdlc/release`, `sdlc/base` and the marker branches start nothing.

**Alternatives:**
- **Add `workflow_dispatch` to `ci.yml` in the subject.** Its path filter would then compare with the fork's stale default branch. A subject change for less.
- **Keep Actions off and rely on the release PR's CI on the subject.** Then the PR to `main` is the first place CI runs, which the maintainer ruled out.
- **Keep the fork's `main` in step with the subject and target it.** Every sync would run `ci.yml` on the fork's `main`, and register any new workflow as active until the guard is applied again.

### 9. A failed CI on the integration gets one repair, then a search for the unit that broke it

**Classifying failures.** Each failed check on the integration's tip is classified against the CI of the scanned commit on the subject, read with the read-only token, the latest run of each name counting:
- **`pre_existing`:** the same-named check failed on the base;
- **`new`:** it passed there;
- **`base_unknown`:** otherwise, such as a path-gated job skipped on the base.

And as **readable** (a GitHub Actions check run, whose log can be read) or **unreadable** (any other app, such as Aikido on the subject). A base whose CI can't be read makes every check `base_unknown`. Pending or unknown CI is never acted on.

**The integration repair.** When at least one failed check is readable and not `pre_existing`, and the branch carries no integration repair, the agent gets one repair of the whole integration, with those checks' output (bounded, cleaned, as data) and the others by name and group only. Its result is a group of its own, `Sdlc-Unit: integration` with `Sdlc-Repair: true`, on top of the units. It is checked against the commit below it (no dependency may change, workflows only by the rule; its go.sum and transitive lock-file entries may move, as mechanical consequences, and a module it adds among them is listed for review as a unit's is, decision 11) and verified, then pushed, and CI runs again. A repair that fails leaves nothing on the branch; the run goes on to the search.

**The search.** When the integration's CI still fails on checks that aren't `pre_existing` (call them the failing set), the run looks for the first prefix that fails them:
- the scanned commit counts as passing the failing set, since none of it is `pre_existing`;
- a prefix fails when one of the failing set failed on it, and passes when each of them passed or was skipped;
- the CI of every prefix is read from its commit; the run takes the lowest known failing prefix and the highest known passing one below it, tests the prefix halfway between them by moving `sdlc/trial` to it, and stops for this run. A later run reads the result and goes on;
- when the two are adjacent, the unit at the top of the failing prefix is the culprit. When the units all pass and only the tip with the integration repair fails, the repair is the culprit.

The culprit is left out with outcome `ci_failed` and a marker on `sdlc/<unit>` naming the failing checks. The branch is rebuilt without it (decision 7 keeps the groups below), the integration repair is dropped, and CI runs again. With n units, finding a culprit takes about log₂ n CI rounds, one per run.

**Pre-existing failures.** A failure that the base already has, and that no unit fixes, blocks the release: the maintainer ruled that a PR to `main` must pass its validations. It starts no repair and no search. The record and the report list it as blocking, and it goes on the maintainer's list as "main fails a check the factory can't fix".

**Why this way.** Code decides who is left out, from CI results on fixed commits (ADR-0002). The search needs no state of its own: GitHub keeps each commit's check runs, so every run can work out where the search stands. A flaky check can make the search blame the wrong unit; that unit is retried as soon as `main` moves, and the record shows the checks it was blamed for.

### 10. The release PR opens only for a releasable branch

**Releasable** means all of:
- the integration has at least one unit;
- every check on its tip is complete and none failed, on the fork;
- the release dry run on its tip succeeded;
- no unit in it is held or closed by the maintainer (they never join, by decision 3).

**Opening and updating.** When the tip is releasable and differs from `sdlc/release`, the run force-pushes the tip to `sdlc/release` and opens one PR from it into the subject's `main`, or updates the open one. The PR is opened ready for review, not as a draft: what it holds has already passed. The run never approves or merges it.

**Title.** `⬆️ ` (the subject's history uses gitmoji; the title becomes the squash commit's subject, so it never says "needs review"), then `Update <package> to <version>`, with `and <n> more` when it moves more packages. The package is the first package among all its units' targets in order of package name; derived targets don't count, a package's name is its scan name without the file, and the Go directive is `Go`. Names and versions are cut to 80 characters with any character outside `[A-Za-z0-9._/@:+-]` replaced by `_`, and the title to 200. For example: `⬆️ Update Go to 1.27.5 and 3 more`.

**Body**, rendered from the record through the existing sanitising: first a "Needs review" heading with each reason, when any applies; then each unit with its reasons, evidence, targets and derived targets, who made the change; the modules added transitively, under "Review: supply chain", one line per unit with the count and the names (decision 11); the validation (each unit's local verification, the fork's CI run, the dry run and the outputs it built); what was left out, with its outcome; and what is held for the maintainer, by category and unit, pointing to the run's prepare report until the status issue exists. A refused host isn't named there: it is what the agent or the build asked for.

**Breaking and functional changes** stay in the release and are marked: a breaking unit, an agent's change, a Go directive raise, a pseudo-version target and any path the diff policy flags each give a "needs review" reason, listed per unit in the body.

**While the branch isn't releasable**, the open release PR is left as it is, at the last releasable commit. Only a releasable commit ever reaches `sdlc/release`.

**Closing.** The run closes the open release PR, with a comment giving the reason, when the integration isn't releasable and none of the units on its head is still selected, such as after its updates reached `main` another way. A batch unit's absence outside its window doesn't count as gone, as today. The units on its head are read from the PR's head commit, fetched from the subject; when they can't be read, the PR stays open. A scan gap that could hide a unit doesn't keep the PR open yet ([#76](https://github.com/alanta/azure-egress-proxy-sdlc/issues/76)).

**The maintainer's close.** When the most recent release PR was closed without merging, by anyone but the machine account with its closing comment, the run opens no new release PR, and doesn't push `sdlc/release`, while the releasable tip holds the same units for the same targets as that PR's head. When who closed it, or the units on its head, can't be read, the close is respected and the record says why. The maintainer can reopen the PR to take it back; an open release PR is handled as usual. The closed PR is never reopened by the run. The units still join the integration: declining each unit for its targets, so that a later release PR holds only the others, waits for a run that needs it ([#76](https://github.com/alanta/azure-egress-proxy-sdlc/issues/76)).

**The release PR's CI on the subject** is read for the open PR's head with the read-only token, as the integration's CI is on the fork, and recorded in the release PR with each failed check classified against the scanned commit's CI (decision 9). It is read before the integration is judged, on the PR's head and, when the tip could be delivered, on the tip too, since check runs belong to a commit: a readable failure on the tip makes it not releasable, so the PR is left as it is, and an unreadable one is listed apart. Pending, awaiting the maintainer's approval while the machine account is a first-time contributor, and unknown are recorded as such. After the run opens or moves the PR, the new head's CI is read again; it has usually not started. Nothing repairs or closes the release PR for its CI yet.

**Alternatives:**
- **A draft release PR.** It would say "not ready" about a commit that has passed everything the factory can run.
- **Freeze the release PR while it's open.** A new security fix would then wait for the maintainer. Updating it to the next releasable commit keeps it current, and its body says what changed.

### 11. Escalations follow ADR-0003

[ADR-0003](../../../docs/adr/ADR-0003-escalation-policy.md) sets the policy: the maintainer is involved only for new tools and supply chain, permissions and tokens, breaking or functional changes, and agent spending above a cap. Everything else the factory decides and records.

**How an escalation is raised.** A pure function over the run's record gives the list. Each item has its category, what it concerns (a unit or a setting), the reason and the evidence. Items come only from enumerated facts the code observed, never from agent or upstream text:

| Category | Raised when | What is held |
|---|---|---|
| `supply_chain` | the sandbox proxy refused a host during the unit's agent step or verification | the unit |
| `permissions` | the fork's guard check fails or can't be read (decision 8), the machine token's scopes among its settings | every push this run |
| `review` | a unit or change with a "needs review" reason (decision 10), a module added transitively among them | nothing: listed on the release PR |

**Not raised yet** ([#76](https://github.com/alanta/azure-egress-proxy-sdlc/issues/76), until a run needs them): a change that adds a declaration fails its check and is left out as `check_failed` with a marker, not held; a module that asks for a Go release the check didn't accept leaves verification unknown; a unit deferred for spending raises no `spending` escalation.

**Modules added transitively are for review, not held** (maintainer's decision 5 below). A change may add a module that `go mod tidy` or NuGet's restore pulls in: a new `// indirect` requirement, a new go.sum module, a new transitive lock-file package. The check accepts it as a transitive change and lists it with no `from` (decision 5). It is not an added declaration: the unit isn't held and stays in the release. Each unit that adds such modules gets a `transitive_modules` "needs review" reason, with the distinct modules (by ecosystem and name, so a module in `go.mod` and `go.sum` counts once), and its `review` item gives one line of evidence, "review: supply chain", with their count and names. The integration repair's modules aren't listed yet ([#76](https://github.com/alanta/azure-egress-proxy-sdlc/issues/76)). The release PR's body lists them under "Review: supply chain", one line per unit with its count and names, so a long list stays short and the dashboard can count it.

A refused host is known only when the proxy's log was read: a log that couldn't be read leaves the refused hosts unknown (decision 6), and the unit doesn't join in this run, without a marker or an escalation. After an agent step, that can't show the agent stayed within the allowlist: the unit is recorded as `refusals_unknown`, with the reason, and the next run tries it again; after verification, verification is unknown (decision 4). A unit held for `supply_chain` leaves a marker with `held` and the category, like a failed attempt, so later runs with the same scanned commit, targets and reasons don't redo the work and keep listing it. A unit deferred for spending leaves no marker, since the next run has a fresh cap. The release goes on without either.

**Where the list goes.** The prepare record and its report carry it, in a "Needs the maintainer" section, and the release PR's body names the held units. The status issue that `factory-visibility` designs is the channel to the maintainer: its "What needs you" list reads this one. This change designs no notification.

**How the maintainer resolves an item.** Outside the factory: by a change to the subject or its policy, or to this repository's configuration (the allowlist, the image, the expected token scopes, the cap), or by fixing the fork's settings. The next run sees the changed inputs. The factory never resolves an escalation itself.

**The spending limits** are decided by the maintainer: $5 of agent cost per prepare run, and at most $1.50 per agent step within it (maintainer's decision 4 below). The run's spending is the sum of the `cost_usd` of its agent steps so far, and what is left is the cap minus that. An agent step starts only when at least $0.50 is left, and its budget, Claude Code's `--max-budget-usd`, is the smaller of $1.50 and what is left. A step with less would most likely stop at its budget before it finishes, which spends the money and gives nothing. So with nothing spent a step gets $1.50, after three such steps the fourth gets $0.50, and then no step starts. Once no step can start, every unit that still needs the agent (a breaking apply, a unit repair, the integration repair) is deferred for this run, without a marker, saying why, and the run goes on with the units that don't. A step whose cost can't be read makes spending unknown, and no further agent step starts. The record names the cap, the step budget and the $0.50 minimum. The limits are fixed: a `spending` escalation for the deferred units, and options to change the limits, wait for a run that needs them ([#76](https://github.com/alanta/azure-egress-proxy-sdlc/issues/76)). `--max-agent-units` stays. The cap limits what the run gives out; the record shows what each step reports it spent.

### 12. The agent keeps nearby comments current

The `apply` and `repair` prompts ask the agent to update comments next to a version it changes when they name the old version. On #142, the comment "the 1.25 line" sat above `go-version: '1.27'`.

The workflow rule in "Contain the agent" gains one allowance. In a workflow the unit's footprint holds (decision 15), a line that isn't a target's recorded line may change when it is a comment line before and after (its first character after spaces and tabs is `#`, and in the base it isn't inside a multi-line scalar, such as a `run: |` block, where a `#` line is the script's), and equals its base line with occurrences of a target's current version replaced by that target's version, for any target of the unit, derived targets included. Occurrences are matched as whole versions: not preceded or followed by a digit, or by a `.` followed by a digit. Any of a line's occurrences may be replaced, and at each place the longest current version that occurs whole counts. A current version that two targets would move to different versions allows nothing where it occurs. Lines are still never added or removed. A version that isn't plain, as the applier takes one (letters, digits and `._+~-`), allows nothing. Which lines are inside a multi-line scalar is worked out from the base's text, failing closed. An agent's apply has no derived targets, since only the applier's raise derives them (decision 5); a repair's are those of the change it repairs, as its check worked them out. A comment can still name a version that a pinned digest beside it doesn't hold; the change needs review in any case.

The deterministic applier leaves comments alone. A version in a comment is too loose a match to change without judgement.

### 13. NuGet packages only in lock files wait for the next change

The five NuGet security fixes on the subject, Aspire.\*, MessagePack and Microsoft.Bcl.Cryptography, are transitive. They appear only in `packages.lock.json`, so the applier has no line to edit (#57). Every way to fix them (CPM transitive pinning, a direct `PackageReference`, raising the parent package) adds a declaration the base doesn't have, which the check refuses and decision 11 would escalate. Changing that needs its own design and review, in a separate change, `nuget-transitive-fixes`, right after this one. Until then, `nuget-root` is a single `no_applier_yet` unit that names its lock-only targets.

### 14. Records, report and moving from the unit PRs

**`scan-record.v4`** adds each unit's scopes, `pseudo_version` on targets, and the order.

**The next prepare record version** (`prepare-record.v2`, or `v3` when `factory-visibility`'s v2 lands first) has:
- per unit: its position, its outcome (`integrated`, `apply_failed`, `check_failed`, `verify_failed`, `verify_unknown`, `refusals_unknown`, `ci_failed`, `no_applier_yet`, `already_attempted`, `deferred`, `held` or `closed_by_maintainer`), how it joined (`kept`, `carried` or `built`), the commit it was built on, its check with derived targets, its verification, its repair, and its marker;
- the integration: scanned commit, tip, groups, its CI with each failed check's class and readability, the integration repair, the search (each tested prefix and its result, the culprit), the dry run and the outputs it built, and whether it is releasable with the reasons when it isn't;
- the release PR: its number and what the run did (opened, updated, kept, closed, or none, with the reason);
- the escalations;
- the run's agent spending, the cap, the step budget and the minimum.

The validator rejects a `held` unit without its escalation, a `verify_failed` unit without a failed verification, a `verify_unknown` or `refusals_unknown` unit with a marker, a `refusals_unknown` unit without an agent step of this run whose refused hosts are unknown, a `ci_failed` unit without the search that found it, and a releasable integration without a passed CI and dry run. Earlier versions stay readable.

**Moving from the unit PRs.** The open PRs from the `sdlc/<unit>` branches are left as they are, and the record says they weren't closed; closing them with a comment that names the release PR waits for a run that needs it ([#76](https://github.com/alanta/azure-egress-proxy-sdlc/issues/76)). #139 to #142 are already closed. `sdlc prepare` gains `--date <YYYY-MM-DD>`, standing in for the scan's date in selection, so a run on the scratch repository can be inside the batch window; the record names the date used. Release ages are still measured against the earlier of the two dates, so the option never makes a release old enough sooner.

### 15. Evidence comes from code, not from the agent

The maintainer asked whether an agent could fake the evidence a release rests on. These rules make sure it can't, each in its simplest real form.

**Every gate result is produced or read by code.**
- The check is the code's own re-scan of the taken-back tree (decision 5).
- Local verification is run by the code, in a container of its own, on the tree after the copy-back, even when the agent ran the same commands in its sandbox (decision 6).
- CI and the dry run are read by the code from GitHub's check runs and workflow runs for the commit, with the read-only token (decision 8).

The agent's result text, its log, and any file it writes that claims a result are never evidence, and no decision parses them. From Claude Code's result the code reads only what Claude Code itself writes: the step's stop reason and its cost. A stop can only fail the attempt, and a cost can only lower what is left of the cap, so neither can pass a gate.

**The agent can't reach the records.** Its container mounts only the workspace, a copy of the checkout without its remotes, plus a fresh home volume, a memory `/tmp` and a read-only hosts file. The run folder, the scan and prepare records, the report, the host's checkout and every credential stay outside it. Nothing under `.git` is taken back, and only the host writes the `Sdlc-*` trailers.

**What judges a change runs from the scanned commit.** The code builds the verification commands itself, and reads the verification policy from the scanned commit or the trial file (decision 6). Each file that a declared check's `run` names is copied from the scanned commit into the verification's disposable tree before the check runs. A change can't weaken the scripts that judge it locally.

**Protected paths are refused, not marked for review.** CI on the fork has to run the branch's own copies of its tests, check scripts and workflows; nothing can make it run the scanned commit's. So an agent's change to any of these refuses the attempt:
- a path that a declared check's `run` names, such as `scripts/ci/check-go-toolchain.py`: an argument, or the value after an argument's `=`, relative to the check's directory, as verification takes it from the scanned commit, with everything below it when it is a directory;
- the verification policy, `.github/update-verify.json5`;
- a test file: a `*_test.go` file, anything under a `testdata` directory, and anything under a directory named `test` or `tests` or ending in `Tests`, in any case, such as `src/ControlPlane.Tests/`. Only a lock file, and a file that declares one of the unit's targets or derived targets, may change there; the check still judges what changes in them;
- a workflow beyond the rule of "Contain the agent", as today.

*Why refuse.* Marking such a change for review and escalating it would still let a weakened test or script turn CI green, and the release would be called releasable on evidence only a careful reader could see through. Telling a test fixed for a renamed API from a test whose assertion was weakened takes judgement, which the code can't give. The cost: a breaking upgrade that also needs a test changed can't be made by the agent. Its unit is left out with `apply_failed`, naming the path, and the release PR lists it as left out; the maintainer makes that change by hand. Fixes to the code under test still go through, by the footprint below.

**The agent's footprint.** The copy-back compares what the agent left with the commit the change was built on, and refuses the attempt when a path outside the unit's footprint was added, changed or removed. The footprint is:
- the files that declare the unit's targets and derived targets, in the base inventory;
- the ecosystem's lock and sum files in the unit's scopes: `go.sum`, `packages.lock.json`;
- for a unit with a Go scope, the files that declare the Go toolchain, which the scan's "Go toolchain" alias matches; the check still decides which of their versions may move, and the workflow rule which lines;
- the source files in the unit's scopes, by the ecosystem's extension: `.go` under a Go scope, `.cs` under a NuGet scope;
- for the integration repair, the union of the footprints of the units on the branch below it.

Within a scope, another module's directory, a nested central package file's and a Go scope's `vendor` directory are apart: none of their files is the scope's. A derived target's file joins the footprint of the change it was derived for, and of its repair. Protected paths are never in it. A unit without a scope, such as a batch unit of images or actions, gets only its declarations.

**Some files are held to their targets' lines, and project files to their references.** Within the footprint, the copy-back judges how a file changed, not only that it may (decisions 8 and 9 of "Decisions on the earlier open questions"):
- A file in a test directory (but a lock file), an MSBuild file that projects import (`.props`, `.targets`, `.rsp`), a Dockerfile, `global.json` and a test project, by its content, may change only on the recorded lines of the unit's targets and derived targets, by their versions.
- Another MSBuild project file (`.csproj`, `.fsproj`, `.vbproj`) may change beyond those lines only by adding, removing or changing references and plain properties in the `ItemGroup` and `PropertyGroup` elements directly under `Project` that have no attributes; such a group may also be added or removed. A reference is a `PackageReference` or `ProjectReference` that says only which package or project (`Include`, `Update` or `Remove`, without `$`, `@`, `%` or a wildcard) and which version (`Version` or `VersionOverride`, without `$`). A plain property is one of a listed few that a breaking upgrade needs, such as `TargetFramework`, `LangVersion` or `Nullable`, without attributes, children or a property function (`$([`): a list of what is allowed, since MSBuild has many properties that remove sources, switch imports off or move restore to another feed. A target, a task, an import, an SDK (but a target's version), any other item or property, anything in a group with a `Condition`, and the `Condition` itself stay exactly as the base has them. Both sides are parsed by the standard library as untrusted text: text that isn't UTF-8, a DTD or an entity declaration, a file that doesn't parse, or one nested too deeply to compare refuses the change.
- A Go file that isn't a `_test.go` file may not start importing `testing`: code could otherwise branch on `testing.Testing()` and behave in a test otherwise than in the build.
- Every file the agent leaves is committed regular, and executable only where the base has it so.

Any other change to these refuses the attempt. Another declaring file, such as a `go.mod`, may change beyond its lines, which needs review.

**A name the agent chose is its text.** A refusal of the copy-back names a path as it is only when the commit the change was built on has it. A path the agent added is named by the base's directory it is in, as "a file the agent added under proxy/", or as "a file the agent added", so a file named after a claim and refused reaches no record, report or marker. The paths of a change taken back are listed as git names them, as its commit and its PR's diff show them, and so are those the check's failure details name; they decide nothing beyond these rules. A failed verification command keeps its excerpt, the build's output, which can print what the agent's code prints: it is bounded, cleaned and redacted, goes to the record, the report and a repair prompt, never to a PR, and decides nothing, since a command's state comes from its exit code.

**What was judged once is judged again.** A carried agent step is judged again, on the commit it is now built on, by every rule above: the footprint and the protected paths, the held files, project files, the `testing` import, the workflow rule, the files that steer git and the file modes; one refused is built again instead of carried (decision 7). Every commit on `sdlc/integration` names the version of the gate rules it was judged by in `Sdlc-Rules`; the version is bumped whenever a rule of the copy-back, the check or the footprint changes. A kept or carried group whose commits name another version, or none, is built again, so a rule made stricter reaches it.

*Why the module's source is in it.* A breaking upgrade, such as a lifecycle move or a major version, often needs the code that calls the dependency changed. Declarations and lock files alone would send every such unit to the maintainer. Source outside the unit's scopes, build files that don't declare a target, Dockerfiles that declare no target and everything else stay out.

A refused attempt is a failure no repair may address, as a workflow changed beyond the rule is: the unit is left out with a marker. A repair that writes outside the footprint fails, and an integration repair that does leaves nothing on the branch.

This is #50's path allowlist for the agent: it limits where the agent writes. The "needs review" rule for paths stays as it is, and a change with an agent step is still marked "needs review": an agent's code change is a functional change under ADR-0003.

**Alternatives:**
- **Mark protected changes `[needs review]` and escalate them.** Lets real test fixes through, but a green CI on the fork would no longer be evidence on its own.
- **Run CI with the scanned commit's tests.** It would need a subject workflow that checks out two commits, and a change to the subject for each kind of check.
- **Only declarations and lock files.** Every breaking upgrade that needs a code change would go to the maintainer.

## Decisions on the earlier open questions

The first draft left seven questions open, the review of the footprint an eighth, and the review of the evidence path a ninth. Under ADR-0003, the factory decides those outside its categories, and they are recorded here with the reason.

1. **A failed check whose base result is unknown counts as possibly new.** The subject's path-gated jobs are skipped on `main`'s scheduled runs, so otherwise a broken image build would never be repaired. The cost is at most one wasted repair per integration. (Decision 9.)
2. **NuGet security units merge per central package file now.** It is generic and pure, and one `no_applier_yet` entry is clearer than five. (Decision 1.)
3. **#57 waits for the next change.** It changes the check's "no new declaration" rule, which is also an escalation trigger, and needs its own review. (Decision 13.)
4. **The Go toolchain in the sandbox** is in ADR-0003's supply chain category, so the maintainer decided it: decision 2 of the next section.
5. **The subject declares its checks in its own file,** `.github/update-verify.json5`, with a trial copy here. Renovate rejects keys it doesn't know, and running every `scripts/ci/*` would guess what is cheap and safe. Adopting the file in the subject is a PR the maintainer reviews. (Decision 6.)
6. **How fine a footprint is** no longer applies: units don't stack, they land one by one on the integration branch.
7. **A planned lower without a change** no longer applies. Its successor here: a unit left out makes the next one build on the state without it. (Decision 4.)
8. **Some declaring files are held to their targets' lines** (decided by the coordinator on 14-Dec-2026; it extends the maintainer's rule that tests and check scripts are refused, and is outside ADR-0003's categories). The footprint let the agent change a file that declares a target in any way, and the check compares only declarations: for an MSBuild file or a Dockerfile, a change beyond its targets' lines only adds "needs review", which every agent change has. So a unit with a target in a test project could add `<Compile Remove="**/*.cs" />`, one with a target in `Directory.Packages.props` could empty every test project with a condition on `IsTestProject`, and a Dockerfile could lose its test stage, all without a protected path changed. Now three kinds of file may change only on the recorded lines of the unit's targets and derived targets, by their versions, as the workflow rule holds a workflow; anything else refuses the attempt as a failure no repair may address:
   - every file in a test directory that the footprint allows, but a lock file: a test project's `.csproj`, for example;
   - MSBuild files that projects import rather than build: every `.props`, `.targets` and `.rsp` file, such as `Directory.Build.props` and `Directory.Packages.props`, which MSBuild imports by convention into every project below them, or an `eng/Versions.props` imported by name;
   - Dockerfiles and Containerfiles, by any name the scan reads as one (`Dockerfile*`, `Containerfile*`, `*.dockerfile`);
   - a test project wherever it is: a project file whose content at the commit the change was built on names the test SDK, a test framework or `IsTestProject`.

   Any other declaring file, such as a `go.mod` that the tools rewrite, may change beyond its targets' lines, and the change needs review, since a breaking upgrade can need another setting there. A project's own `.csproj` is limited further by decision 9. What remains is accepted and left to that review: a `go.mod` can gain an `ignore` directive, which drops packages from `./...`, a build-time change of the same kind as the source the agent may change.
   - Set aside: holding every declaring file to its lines, which sends a breaking upgrade that needs a project setting to the maintainer; and only naming such a change in the release PR, which still lets CI turn green on tests that didn't run. (Decision 15; task 5.6.)
9. **The gaps the review of the evidence path found are closed** (decided by the coordinator on 16-Dec-2026, after the read-only review of task 6.10; outside ADR-0003's categories). Each is closed in its simplest real form (decision 15):
   - **An ordinary project file changes only by its references and plain properties.** Under decision 8, an ordinary project such as `src/AppHost/AppHost.csproj`, which declares `Aspire.AppHost.Sdk`, could gain a `<Target>` with an `<Exec>` hooked into the build, override `CoreCompile`, or remove its sources with `<Compile Remove>`, and verification and CI on the fork would turn green without judging the change. The middle ground keeps breaking upgrades possible: references and plain properties may change, nothing else may, but for a target's version replaced on its recorded line where a version is written: an SDK's (`Sdk`, the `Version` next to it, an `<Sdk>` element), a reference's, or a property's value, never a condition or an import. `global.json`, which picks the SDK for every project, is held to its targets' lines. The review of these fixes found that a list of forbidden properties leaks (`DefaultItemExcludes`, `ImportDirectoryBuildTargets`, `RestoreSources` and more), so plain properties are a list of allowed ones, and a reference may say only which package or project and which version. That list is the factory's, and grows when a run shows it needs to.
     - Set aside: holding every project file to its lines, which sends every upgrade that needs a new reference to the maintainer; and leaving it to review, which lets a green CI rest on a build the agent rewrote.
   - **Go code may not start importing `testing`** outside a test file: a cheap, deterministic guard against code that branches on `testing.Testing()`. Code that branches on `os.Args[0]` isn't caught; it is left to the review every agent change gets.
   - **A name the agent chose isn't named.** A refusal of the copy-back names a path as it is only when the base has it; an added path is described by the base's directory it is in. The check's failure details, dependency ids and files describe a path the change added the same way, such as a lock file or a vendored `.go` file the agent added under a scope. A failed command's excerpt may still hold the agent's text: it is the build's output, decides nothing, and stays out of PRs.
   - **Carried agent steps are judged by every rule of the copy-back again**, not only the footprint, on the commit they are now built on, before the check runs, with the derived targets the group's trailers hold, and once more after it when the check derives others; one refused is built again.
   - **Groups judged by older rules are built again.** The gate rules carry a version in each commit's trailers, bumped with every change to them; a kept or carried group with another version is built again.

## Open Questions

None.

## Risks / Trade-offs

- [One release PR puts every update behind the slowest one] → A unit that fails is left out instead of holding the rest, and a held one is listed, not waited for. The release PR is updated as soon as a new releasable commit exists.
- [A release takes several runs: push, CI, dry run, then the PR] → Runs are started by hand today. Each run advances what it can, and the record says what it waits for.
- [A lifecycle reason makes the whole merged unit breaking, so the agent also does its routine security bumps] → More agent work, and always needs review. Runs will show whether the applier should do the routine part first.
- [Cherry-picking a carried unit onto a new `main` can give a change that passes the check for the wrong reason] → It is checked and verified as a new change, and CI runs on the result.
- [A flaky check can make the search blame an innocent unit] → It is retried as soon as `main` moves, and the record names the checks it was blamed for.
- [The scanned commit is assumed to pass the failing set] → Only checks that aren't `pre_existing` are in it. A `base_unknown` check that actually fails on `main` can make the search blame the first unit; the record shows it, and it is retried on the next `main`.
- [A failure `main` already has blocks every release] → It is listed as needing the maintainer. That is the maintainer's rule: a PR to `main` passes its validations.
- [Workflows run on the fork with a token that `release.yml` raises to write] → The guard of decision 8, the workflow rule, and a fork that holds nothing else. The maintainer accepted it (maintainer's decision 1).
- [The dry run doesn't build images until the subject adopts the `release.yml` change] → CI's image jobs build them where their paths changed, and the record says which outputs the dry run covered.
- [Verification runs subject and upstream code with egress to the registries (#54)] → No credential in it, and the agent's exposure is as it was.
- [An external app's check on the release PR, such as Aikido, can turn it red] → It is listed as unreadable and left to the maintainer, never repaired blind.

## Migration Plan

1. Archive `end-to-end-update` first. This change modifies `update-application` and `update-delivery`, which that archive creates.
2. The maintainer re-enables Actions on both forks with the guard of decision 8, by the commands documented in `docs/running-a-prepare.md`. Until then, every run finds the guard unmet and pushes nothing.
3. The factory opens the subject PR for `release.yml`'s snapshot images. The dry run covers the binaries until it merges.
4. Records move to `scan-record.v4` and the next prepare record version. Older records stay readable.
5. The first run builds `sdlc/integration` and leaves the factory's open unit PRs as they are (decision 14). Old unit branches stay on the fork; their next marker replaces their content.
6. The maintainer can adopt the trial verification policy as `.github/update-verify.json5`. Until then, `--trial-verify` supplies it.
7. **Rollback:** disable Actions on the fork again and run the previous version. It closes the release PR's units as unknown branches by its own rules; `sdlc/integration`, `sdlc/base`, `sdlc/trial` and `sdlc/release` stay on the fork unused.

## Decisions the maintainer took

These fall in ADR-0003's categories, so the maintainer decided them: the first four on 13-Dec-2026, each as the design recommended, and the fifth on 14-Dec-2026. The options set aside are kept with the reason.

1. **Actions is re-enabled on both forks, with the guard of decision 8** (permissions, repository settings, workflow permissions). Only `ci.yml` and `release.yml` are active; the default token is read-only; Actions can't create or approve PRs; the forks hold no secrets, variables or environments; actions are SHA-pinned where GitHub offers it. Every run checks the guard before it pushes, and pushes nothing when it isn't met.
   - Set aside: keeping Actions off, so that CI first runs on the PR to `main`, which the maintainer ruled out; and the guard without `release.yml`, which leaves "releasable" resting on CI alone.
   - GitHub can't limit Actions to one branch; the guard limits which workflows run, what they can reach, and which branches start them. (`update-delivery` "Push only to the fork"; task 1.3.)
2. **The code sets the exact Go release; never `GOTOOLCHAIN=auto`** (supply chain). Once the check accepted a module's `toolchain` or `go` directive for a change or its base, the code sets `GOTOOLCHAIN` to that exact release. The go command fetches it through `proxy.golang.org`, verifies it against `sum.golang.org`, and the record names the version per module.
   - Set aside: `auto`, which lets an agent's `go.mod` pick the download; rebuilding the image for every Go patch release, which lags behind every lifecycle target; and keeping `local` with verification unknown when the image's Go is too old, which leaves a lifecycle unit out of every release until the image moves.
   - (`update-verification` "Run the ecosystem's cheap checks for what changed"; task 5.1.)
3. **`python3` is the distribution's package in the agent image, pinned to its exact version, with the image digest recorded** (new build tool), to run the subject's `scripts/ci/check-go-toolchain.py`. The image's distribution is Ubuntu 24.04, the base of the .NET SDK image; the packages come from a fixed snapshot of its archive, so they stay installable.
   - Set aside: a separate pinned Python image for declared checks, a second image to pin and record; and no Python locally, which finds the #56 failure a CI round later.
   - (Task 5.1.)
4. **Agent spending: $5 per prepare run, and at most $1.50 per agent step within it** (spending). A step's budget is the smaller of $1.50 and what is left of the cap, and a step starts only when at least $0.50 is left (decision 11).
   - A step of $5 could spend the whole run's cap on one unit. $1.50 lets a run give the agent at least three full steps, such as one breaking apply, its repair and the integration repair.
   - (`update-escalation` "Defer agent work above the spending cap"; task 7.2.)
5. **A module added transitively is listed for review, not held** (supply chain). A new `// indirect` requirement, a new go.sum module or a new transitive lock-file package counts as an addition for review: the unit stays in the release, and the release PR lists the new modules under "Review: supply chain", grouped per unit with a count, since the maintainer expects it often (decision 11).
   - Set aside: holding the unit as an added declaration, which would hold most updates that bring a new dependency along; and accepting it silently, which leaves a new module in the release without anyone being told.
   - (`update-escalation` "Show breaking and functional changes for review"; `update-application` "Check every change deterministically"; tasks 7.1 and 8.2.)
