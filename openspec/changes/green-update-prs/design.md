# Design

## Context

See proposal.md, "Why", for the runs this change answers. The system as `end-to-end-update` built it:

- **Selection is pure.** It works from the scan record, the policy and the date only. One dependency is in at most one unit, and the unit's name is stable across scans.
- **Each unit is one branch and one PR.** The branch is `sdlc/<unit>` on the machine account's fork, and the draft PR goes into `main`.
  - **Trailers.** The branch's commits carry `Sdlc-Base`, `Sdlc-Targets`, `Sdlc-Reasons`, `Sdlc-Repair` and `Sdlc-Step`. A branch with the same base, targets and reasons is kept and checked again; anything else is rebuilt.
  - **Marker commits.** These remember a failed agent attempt or a failed repair.
  - **Closed PRs.** A PR the maintainer closed stays closed for the same targets. A PR whose unit is gone is closed with a comment.
  - **Repairs.** A change whose CI definitely failed gets one repair.
- **The check gates every change.** It re-runs the scan's inventory on the branch, without lookups. Every target must be reached and nothing else may change.
  - The applier may raise the Go directive through `go mod tidy`.
  - A diff policy marks changes `[needs review]`.
- **The agent works in a sandbox.**
  - The sandbox is Claude Code in the agent image: Go 1.27.4 with `GOTOOLCHAIN=local`, and the .NET 10 SDK.
  - It sits on an internal network whose only way out is tinyproxy with an allowlist: the model API, `api.nuget.org`, `proxy.golang.org`, `sum.golang.org` and `storage.googleapis.com`.
  - Its files come back through a strict copy-back.
- **The subject's CI runs on `pull_request`, on `push` to `main` and on a weekly schedule.**
  - Most jobs are path-gated, and they are skipped on the schedule run.
  - `scripts/ci/check-go-toolchain.py` fails when `proxy/go.mod`, any `golang:` image in a Dockerfile and any `go-version:` in a workflow are on different Go lines (major.minor).
  - govulncheck scans the whole `proxy` module and fails on any reachable finding. On `e93d706` it fails.

The planning rule in AGENTS.md applies: each part is the simplest version that is still real.

## Goals / Non-Goals

**Goals:**
- A run on the subject's current `main` gives one Go PR that goes green, apart from checks of other apps that the system can't read, which are reported as such.
- Deterministic code decides the order of the units, the stacks, the derived targets and the verification commands (ADR-0002). The agent only does the work.
- Nothing changes in the state model: the state stays on the fork's branches and the subject's PRs, with no database.

**Non-Goals:**
- Running tests locally, or a local copy of the subject's whole CI. The local checks are the cheap ones, and CI stays the validation of record ([ADR-0001](../../../docs/adr/ADR-0001-how-updates-are-applied.md)).
- Stacking at line granularity, or predicting the files an agent will change.
- NuGet packages that only appear in lock files (decision 10).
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

**The merged unit's name** is `<ecosystem>-<scope>`, with the repository root as `root`: `go-proxy`, or `nuget-root`. A unit that merges more than one scope takes the first scope in sorted order. A security or lifecycle unit with a scope always takes the scope's name, even when nothing merges with it. That way, its name doesn't change when a second reason arrives, which would close the old PR and open a new one.

A lifecycle unit's targets without a scope, such as `go-version` in the workflows and the `golang` image, come along with it. That's how `lifecycle-go-1.25` already holds them.

**Batch units keep their policy groups.** They change monthly. Folding them into the security PR would rewrite it every window, and it would mix their closing rule (left open outside the window) with the security rule. They are sequenced instead (decision 3).

On the subject at `e93d706`, the four Go units become one, `go-proxy`, with reasons `lifecycle` and `security`. It is breaking because of the lifecycle reason, so the agent applies it. Its targets are:
- Go 1.27.5;
- the `golang` image and the three `go-version` lines at 1.27;
- `klauspost/compress`, `x/crypto` and `x/net` at their fixes.

The five NuGet units become `nuget-root`.

**Why in selection, not in delivery.** Every rule downstream works per unit: the trailers, markers, closed-by-maintainer, closing gone units and the one repair. Merging units leaves all of them as they are.

**Alternative:** a delivery layer that groups units into PRs. The trailers would then name several units, and closed-by-maintainer, closing and repair would each need rules per member. Rejected as more state for the same result.

### 2. A security target is a tagged release when one reaches the fix

Among the in-scope candidates that reach every fix on a declaration, selection orders tagged releases before pseudo-versions. It then takes the smallest update, as today: the key is (pseudo-version, update type, version).

A pseudo-version is recognised by Go's own syntax, `module.IsPseudoVersion`:

```
vX.0.0-yyyymmddhhmmss-abcdef123456
vX.Y.Z-pre.0.yyyymmddhhmmss-abcdef123456
vX.Y.(Z+1)-0.yyyymmddhhmmss-abcdef123456
```

Each form may end in `+incompatible`. Only Go module versions can be pseudo-versions.

When only a pseudo-version reaches the fix, it is still the target. The target then carries `pseudo_version: true`, and the diff policy marks the change `[needs review]`, with "no tagged release reaches the fix" as the reason. A security fix shouldn't wait for a tag, and a reviewer should see that it pins a commit.

### 3. Order, footprint and stacks are decided from the selection

**Footprint.** Each unit has a footprint: the set of files its change may write. It is worked out before anything is applied:
- each target's file;
- for a Go target: its module's `go.mod` and `go.sum`, and every file that declares the Go toolchain. The scan's "Go toolchain" alias in `consistency.py` lists those: `go.mod`, `golang` images and `setup-go` lines. A tidy can raise the directive, and then the derived targets follow (decision 5).
- for a NuGet target: every `packages.lock.json` the scan read under its scope, since a restore may rewrite any of them.

The footprint is per file. Two units that change different lines of one file usually merge cleanly, but not always: `uses: actions/setup-go@…` and its `go-version:` are two lines apart. Lock files, `go.sum` and a raised directive also conflict in ways a line view can't see. Files are the simple, conservative choice (open question 6).

**Order.** Units are ordered by their most urgent reason (security, then lifecycle, then batch), then by name.

**Stack.** For each unit in that order, its *lowers* are the earlier units whose footprints overlap its own:
- **no lowers:** it is built on the scanned commit, as today;
- **the lowers form one chain** (the latest is stacked on the next, and so on down): it is stacked on the latest;
- **otherwise:** it waits. It isn't attempted this run, and its outcome is `waiting`, naming the units it waits for.

Selection records this plan in the scan record: each unit's position, footprint, and the unit it would stack on or wait for. The plan assumes that every unit delivers a change, and the "Would prepare" section shows it.

**The prepare run decides again, with the outcomes it has.** It takes units in plan order. A lower counts only when it leaves a checked change on the fork for the scanned commit this run: kept or pushed, with an outcome of checks passed, failed, pending or unknown. Its PR must not be closed by the maintainer.

A lower that has no change drops out, and the unit stacks on the next lower down the chain, or on the scanned commit. So a lower the maintainer closed, or one that failed or was deferred, doesn't hold the units above it back (open question 7). The record keeps both the plan and what the run did.

On the subject in the batch window, the `gomod-minor-patch` batch unit stacks on `go-proxy`, so govulncheck passes on it as well. `actions-minor-patch` touches `ci.yml`, which declares Go, so it stacks on `gomod-minor-patch`. Every other unit is built on `main`.

**Alternatives:**
- **Hold every overlapping unit until the unit below it merges.** That's simpler, but a batch PR would wait a whole cycle behind a security PR. The maintainer accepted stacked PRs.
- **Let the agent order the units.** That breaks ADR-0002.

### 4. A stacked unit is built on the change below it, and is delivered into `main`

**The commit a change is built on** is the scanned commit, or the lower's change: the lower PR's head, or the commit below the marker of its failed repair. That's the commit whose CI is the lower PR's CI.

**The `Sdlc-Stack` trailer.** Every commit of a stacked unit's own change carries `Sdlc-Stack: {"commit":"<built-on commit>","unit":"<lower unit>"}`, in canonical ASCII JSON. A branch without the trailer is unstacked, as branches from before this change are. A trailer that is there but can't be read makes the branch unreadable, and it is rebuilt.

The reader walks from the tip down to the commit it was built on, and requires that:
- the commit it was built on is the recorded one, and the scanned commit (`Sdlc-Base`) is among its ancestors;
- the commits between are the unit's own steps, by the existing rules.

The lower's commits are judged on the lower's own branch, not here.

**When a branch is kept.** `decide` keeps a branch only when the base, the targets, the reasons and the stack (the lower's name and commit) are all the same. When the lower's change moves (it was rebuilt, or a repair was pushed on it), the upper is rebuilt on top of the new change. Like any rebuild, that gives the upper a fresh repair budget. A failed repair's marker on the lower doesn't move the lower's change, so it doesn't rebuild the upper.

**The check, the diff policy and the Go directive's cause** all compare with the commit the change was built on, not with the scanned commit. The base inventory is the inventory stage run on that commit. "The change" means the commits above it. So the lower's targets and its Go raise belong to the lower, and the upper's check sees only its own.

**A marker** of a failed apply, or of a local repair, is an empty commit on the commit the change was built on.

**Verification** (decision 6) runs on the whole tree, the lower's change included, because that is what CI builds.

**The PR goes into `main`.** The machine account can't push a branch to the subject, so a fork PR can't target the lower's branch: a PR's base has to be a branch of the subject. The upper's diff therefore shows the lower's change too, until the lower merges. The body says so: "Stacked on #N (`go-proxy`). Until #N merges, this PR's diff also shows its change. Merge #N first." The lower's PR number comes from this run's delivery of the lower.

**When the lower merges or closes.** Nothing is retargeted on GitHub, because the base is always `main`. Instead, the next run rebuilds the upper:
- **the lower merges:** `main` moves and the scanned commit changes, so the upper is rebuilt from the new `main`. Its overlap with the merged unit is gone, and its PR is force-pushed with only its own change, without the stacked note.
- **the maintainer closes the lower:** the lower is `closed_by_maintainer`, which leaves no change, so the upper drops down to the next lower or to `main` (decision 3). Its `Sdlc-Stack` differs, so it is rebuilt.
- **the system closes the lower** because its unit is gone: the same as above.
- **the lower is rebuilt or repaired:** its change commit moves, and the upper is rebuilt on it.

**Other rules apply to a stacked unit as to any other:**
- **Closed by the maintainer:** decided by the upper's own targets, unchanged.
- **Closing a gone unit:** unchanged, since `Sdlc-Base` is still the scanned commit.
- **The one repair:** unchanged. Its base CI (decision 8) is the CI of the commit it was built on, which is the lower PR's CI.

Units are processed in plan order, so the lower is pushed before the upper. The upper's branch holds the lower's commits anyway.

### 5. Derived toolchain targets follow a Go directive raise made by the applier

A pure function works out the derived targets. Its inputs are the base inventory and the Go directive raises that the check accepts (the applier's first step, in Go's version order).

For each raise of a module's `go` from A to B, the function looks at every declaration that the Go toolchain alias matches, apart from `go.mod` files. A declaration whose line (major.minor) is A's, and isn't B's, gets a derived target:
- its version becomes B at the declaration's own precision, so `1.25` becomes `1.26`, and `1.25.3` becomes `1.26.0`;
- its prefix and suffix stay, so `1.25-alpine` becomes `1.26-alpine`, and `1.25.x` becomes `1.26.x`.

A declaration on another line is left alone. The scan reports it as inconsistent already.

**The applier** calls the function right after `go mod tidy` and edits each derived target's recorded line in the same step, by the same exact replacement it uses for targets. The step lists the derived targets. Two cases stop the unit:
- **A derived declaration that is pinned by digest** (`@sha256:`): the new digest would need a registry lookup, so the unit stops as `no_applier_yet`, naming that declaration. No part of the unit is applied.
- **Two raises in one change to different lines:** the unit stops as `apply_failed`.

**The check doesn't trust the step's list.** It calls the same function with its own base inventory and the raises it accepted, and requires every derived target to be at its derived version. A derived declaration counts as a target for "no other dependency changed". The record and the PR body list each derived target with the raise that caused it.

The content-exact rule for Dockerfiles and MSBuild inputs treats a derived target's line as a target's line. A raise marks the change `[needs review]` in any case, and so does `.github/`.

**Only the applier's raise derives targets.** In a lifecycle unit, the directive and the toolchain declarations are targets already. An agent's raise of a directive that isn't its target still fails.

**Alternatives:**
- **Let the agent move the Dockerfile in a repair.** That's the agent choosing a version, against ADR-0002, and it costs a CI round trip.
- **Accept any `golang` tag change alongside a raise.** That's not a check at all.

### 6. Verification builds the change in the sandbox, without a credential, before any push

**When it runs.** After a change passes its check, and before it is pushed: a new or rebuilt change, and the result of a repair. A kept branch isn't verified again: it was verified when it was pushed, or it predates this change and is rebuilt once its unit's name or targets change.

**Where it runs.** In the agent's image, on the sandbox's internal network behind the same proxy and allowlist. The container gets no credential at all, not even the Claude token. It works on a disposable copy of the change's tree, so nothing it writes is taken back.

**What it runs**, for the paths the change touches compared with the commit it was built on:
- **Go:** for each module whose `go.mod`, `go.sum` or `.go` files changed, in the module's directory: `go mod tidy -diff`, `go build ./...` and `go vet ./...`.
- **.NET:** when a NuGet declaration, a lock file, an MSBuild input or a `.cs` file changed, for each solution that contains a changed file, found the same way as `apply.py` finds it: `dotnet restore --locked-mode`, then `dotnet build --no-restore`.
- **The subject's declared checks:** each check in the verification policy whose `paths` globs match a changed path.

Commands run as argument lists, never through a shell, at the checkout's root unless the policy names a directory. Each has a 10-minute timeout, and verification has 30 minutes in all.

**The verification policy** is a JSON5 file. Its keys:
- `checks`: a list;
- each check's `name`, `run` (an argument list), `paths` (globs, required) and, optionally, `directory`.

An unknown key or a wrong type fails the run before anything is applied, as an invalid update policy does.

The file is read from the subject at the scanned commit, as `.github/update-verify.json5`, never from the branch, so a change can't rewrite its own checks. With `--trial-verify <file>`, the trial file is used instead, as `--trial-policy` works. The trial for the subject, `policies/azure-egress-proxy.verify.json5`, declares `python3 scripts/ci/check-go-toolchain.py` for `proxy/go.mod`, `**/Dockerfile*` and `.github/workflows/**`.

**The result** for each command is its name, its command, its exit code, how long it took and its state. The state is:
- **passed:** exit 0;
- **failed:** another exit code;
- **unknown:** the container didn't run, the timeout was reached, or the runtime failed.

Each failed command keeps an excerpt of its output: escape and control characters stripped, every token value redacted, the last 8,000 characters, and 32,000 for all commands together. That's the same treatment CI logs get. The excerpt goes to the record and to a repair prompt, but never to a PR.

Verification as a whole is:
- **failed** when a command failed;
- **unknown** when no command failed but one is unknown;
- **passed** otherwise.

Unknown is never passed. Nothing is pushed, no marker is pushed, and the next run tries again.

**The Go toolchain.** The image sets `GOTOOLCHAIN=auto` instead of `local`. When a `go.mod` asks for a newer Go than the image's 1.27.4, such as the lifecycle target 1.27.5, the go command fetches that exact toolchain as the `golang.org/toolchain` module through `proxy.golang.org`, checked against `sum.golang.org`. Both hosts are on the allowlist already. With `local`, `go build` refuses such a module, and that's one reason a lifecycle move couldn't be built in the sandbox. The record names the `go version` each Go module was verified with.

**The image** adds `python3`, a Debian package pinned to its exact version, for the subject's scripts. The allowlist doesn't change: the registries the checks need are already on it.

**The agent gets the same commands.** The `apply` and `repair` prompts list the verification commands for the unit. They tell the agent to run them before it stops, and that the system runs them again after it.

**The wider surface (#54).** The verification and the agent both run the subject's code, and code an agent or a package wrote: MSBuild tasks, analyzers, the subject's scripts and downloaded toolchains. Their only route out is the registry hosts. The verification holds no secret, so it adds no way out for the Claude token. The agent already could build. The maintainer accepted this surface, and #54 records it. Its mitigation, a module cache filled outside the sandbox and `GOPROXY=off`, stays open there.

**Alternatives:**
- **Run the checks on the host, in the native images.** That runs agent-written code outside the sandbox.
- **Rely on the agent running them.** On #142 it didn't, and its word is no gate.

### 7. A failed verification is repaired locally, with the change's one repair

**The flow.** A change is applied, checked and verified:
- **Verification passes:** the change is delivered as today.
- **Verification definitely fails, the change carries no repair, and the run can give the agent a unit:** the agent gets the `repair` prompt. In place of failed CI checks, it gets the failed commands: name, command, exit code and excerpt. What it leaves is taken back, committed as a repair step (`Sdlc-Repair: true`), checked and verified.
  - **That passes:** both commits are pushed and the PR is opened or updated.
  - **That fails** (the agent stops itself, its files are refused, the check definitely fails, or verification definitely fails): an empty marker is pushed on the commit the change was built on. Its role is `repair`, `failed` is set to `verify_failed` or the existing value, and `Sdlc-Repair` is `true`. Nothing of the change is pushed, and no PR is opened.
- **A later run with the same base, targets and stack** finds that marker and records the unit as `already_attempted`. A changed base, targets or stack rebuild the unit as usual.

**The one repair is shared.** A change gets one repair, whichever comes first: a local verification failure, or a CI failure after the push. A repair spent locally leaves none for CI, so a unit repaired locally whose CI then fails gets no second repair, as today. After a CI repair, the repaired change is verified before it is pushed. A failure there is a failed repair, with its marker on top of the delivered change, as today.

**Exceptions:**
- **The run can't give the agent the repair** (`--max-agent-units`, `--agent-unit`): the unit is `verify_failed` with the repair deferred. Nothing is pushed and no marker is written, so the next run rebuilds and tries again.
- **Verification is unknown:** the same, without any repair.
- **The unit has an open PR from an earlier change:** no marker is pushed, as for a failed apply. The PR keeps its checked change.

For a breaking unit, the agent's apply and its local repair count as two of the run's agent units.

### 8. Only readable failures the base doesn't have start a repair

**The base CI** is the CI of the commit the change was built on: the scanned commit, or the lower's change. It is read with the scan's read-only token through the same reader. A commit can have several runs of one check, from the push, the schedule and re-runs, so the latest run of each name (the highest id) counts.

Each base check is:
- **passed:** `success`;
- **failed:** the failure conclusions that count today;
- **unknown:** anything else, such as skipped, neutral, still running or missing.

A base whose CI can't be read is unknown for every check.

**Each failed check of the PR is classified twice.**

By its base:
- **`pre_existing`:** the same-named base check failed;
- **`new`:** it passed;
- **`base_unknown`:** otherwise.

By whether it can be read:
- **readable:** a GitHub Actions check run, whose job log the repair can read;
- **unreadable:** a check from any other app, such as Aikido. Its output can't be read.

**A repair starts** only when at least one failed check is readable and not `pre_existing`. `base_unknown` counts, because the subject's path-gated jobs are skipped on `main`'s scheduled runs (open question 1). Otherwise no repair runs, and the record and report say why:
- "every failed check also fails on the base";
- "only checks the system can't read failed";
- or both.

The CI state is still `failed`, and the outcome `checks_failed`. The report lists the failed checks in three groups: new or base unknown, pre-existing, and unreadable.

**The repair prompt** gets the output of the readable failed checks that aren't pre-existing. The others are listed by name, conclusion and group only, so the agent knows they aren't its job.

On #139 at `e93d706`, the failed checks were "CI result" and govulncheck, both failed on the base, so no repair would have run. On #140, "Proxy image" and "Check Go toolchain consistency" were skipped on the base, so they're `base_unknown` and readable. Aikido is unreadable.

### 9. Titles name what moves, and the agent keeps nearby comments current

**The title** is `[needs review] ` where it applies, then `Update <package> to <version>`. The package is the first package among the unit's targets, in order of package name (derived targets don't count). When the unit has more, the title ends with `and <n> more`, counting distinct packages. A package's name is its scan name without the file, and the Go directive is `Go`.

For example: `[needs review] Update Go to 1.27.5 and 3 more`, or `Update golang.org/x/net to v0.64.0`.

Names and versions come from registries. Each is cut to 80 characters, and any character outside `[A-Za-z0-9._/@:+-]` is replaced by `_`, as unit names are. The title is cut to 200 characters. The unit's name moves into the body.

**Comments.** The `apply` and `repair` prompts ask the agent to update comments next to a version it changes when they name the old version. On #142, the comment "the 1.25 line" sat above `go-version: '1.27'`.

**The workflow rule** in `Contain the agent` gains one allowance. A line under `.github/workflows/` that isn't a target's recorded line may change when:
- it is a comment line before and after (its first non-blank character is `#`);
- it equals its base line with occurrences of a target's current version text replaced by that target's version, for any target of the unit, derived targets included.

Occurrences are matched as whole versions: not preceded or followed by a digit or a `.` that is followed by a digit. Lines are still never added or removed. Any other workflow change refuses the unit, as before.

The deterministic applier leaves comments alone. A version text in a comment is too loose a match to change without judgement.

### 10. NuGet packages only in lock files wait for the next change

The five NuGet security fixes on the subject, Aspire.\*, MessagePack and Microsoft.Bcl.Cryptography, are transitive. They appear only in `packages.lock.json`, so the applier has no line to edit (#57). The ways to fix them are:
- CPM transitive pinning (`CentralPackageTransitivePinningEnabled` and a `PackageVersion` line);
- a direct `PackageReference`;
- raising the parent package.

All three add a declaration that the base doesn't have. The check refuses exactly that today, so changing it needs its own design and review. None of this makes a PR less green: these units have no PR at all.

**Recommendation:** a separate change, `nuget-transitive-fixes`, right after this one. Until then, `nuget-root` is a single `no_applier_yet` unit that names its lock-only targets, which is clearer than five.

### 11. Records, report and moving from the first runs' PRs

**`scan-record.v4`** adds:
- each unit's scopes;
- `pseudo_version` on targets;
- the selection's `plan`: for each unit, its position, footprint, and the unit it stacks on or waits for.

**`prepare-record.v2`** adds:
- the outcomes `verify_failed` and `waiting`;
- the failed-attempt value `verify_failed`;
- each unit's `stack`: planned and actual, the lower's name, commit and PR;
- `verify`: each command and its result;
- the check's `derived_targets`;
- in `ci`, the base (its commit and state) and each failed check's base class and readability;
- for a repair that didn't run, the reason.

The validator rejects:
- a `waiting` unit without the units it waits for;
- a `verify_failed` unit without a verification.

**The report** shows the plan, the stack and the verification, and the failed checks in their groups. Both records stay paired and versioned, as today.

**Superseded PRs.** After this change, `security-go-*` and `lifecycle-go-1.25` aren't selected, because `go-proxy` holds their dependencies. Closing them as gone would give a wrong reason, such as the dependency having reached its target. A gone unit whose recorded targets are all dependencies of one selected unit is closed with a comment that names that unit, and its PR when it has one this run: "Replaced by `go-proxy` (#N), which holds these updates." The rules about what keeps a PR open are unchanged. #139 to #142 close this way on the first run.

**For trying it on the scratch repository,** `sdlc prepare` gains `--date <YYYY-MM-DD>`. It stands in for the scan's date in selection, so a run can be inside the batch window and show a stack. The record names the date used. It defaults to today.

## Risks / Trade-offs

- [One PR per module puts every security fix of the module behind its slowest part] → That's what govulncheck demands, since it judges the module as a whole. The repair, the record and the maintainer's review handle the slow part. The record still lists each fix.
- [A lifecycle reason makes the whole merged unit breaking, so the agent also does its routine security bumps] → More agent work, and always `[needs review]`. Later, the applier could make the routine part first and the agent take over from there. Runs will show whether that's needed.
- [A stacked PR's diff includes the change below it] → The body says so and names the PR to merge first. All PRs are drafts, and the next run after a merge shrinks the diff.
- [The footprint can't foresee code an agent changes] → A conflict it misses shows up only after a merge, and the next run rebuilds every unit from the new `main` anyway.
- [Per-file footprints stack more than needed, in chains such as actions on gomod on `go-proxy`] → A chain collapses as soon as a lower has no change or merges. Open question 6 keeps the finer option open.
- [A stacked unit whose target the lower already moved fails to apply until the lower merges] → It is recorded as `apply_failed`, saying the value isn't on its line. With module merging this is rare, as the Go line's declarations sit in one unit.
- [`GOTOOLCHAIN=auto` runs a downloaded toolchain] → The checksum database verifies it, it comes through an allowlisted host, and it runs in a sandbox without secrets. The record names the version.
- [Verification runs subject and upstream code with egress to the registries (#54)] → The verification has no credential. The agent's exposure is as it was. The maintainer accepted the surface, and #54 tracks the mitigation.
- [The base's latest run of a check may be a scheduled run that skips path-gated jobs] → Those are `base_unknown`, and they still start a repair (open question 1). `pre_existing` is claimed only for a definite failure.
- [An external app's check, such as Aikido, can keep a PR red] → It is listed as unreadable, never repaired blind, and the report says so.
- [A waiting unit can wait several runs] → Only when it overlaps two units that aren't stacked on each other. The record names them, and it moves on as soon as either one merges or has no change.

## Migration Plan

1. Archive `end-to-end-update` first. This change modifies `update-application` and `update-delivery`, which that archive creates.
2. Records move to `scan-record.v4` and `prepare-record.v2`. Older records keep their schemas and stay readable for the report. Branches without `Sdlc-Stack` read as unstacked.
3. The first run on the subject closes #139 to #142 as replaced by `go-proxy`, and opens its PR. Old branches stay on the fork, as for any closed PR.
4. The maintainer can adopt the trial verification policy as `.github/update-verify.json5` in the subject. Until then, `--trial-verify` supplies it.
5. **Rollback:** run the previous version. Every PR and branch on GitHub stays readable to it, and units it doesn't know are closed as gone by its own rules.

## Open Questions

Each question has a recommendation. The specs and tasks follow the recommendations, so a different answer changes the named requirement or task.

1. **Does a failed check whose base result is unknown start a repair?**
   - (a) Yes: it may be new. The record lists it as `base_unknown`.
   - (b) No: only a check that passed on the base counts.

   The subject's path-gated jobs are skipped on `main`'s scheduled runs, so with (b), "Proxy image" or "Check Go toolchain consistency" would never be repaired. **Recommended: (a).** The cost is at most one wasted repair per change. (Decision 8; `update-delivery` "Compare failed checks with the base's CI".)
2. **Merge NuGet security units per central package file now, or only with #57?**
   - (a) Now. It's generic and pure, and units that share lock files conflict anyway.
   - (b) Go only for now.

   **Recommended: (a).** The NuGet units have no applier until #57 either way, and one `no_applier_yet` entry is clearer than five.
3. **#57, NuGet packages only in lock files: this change or the next?** **Recommended: the next change** (decision 10). It changes the check's "no new declaration" rule and needs its own review. It also makes no PR less green.
4. **The Go toolchain in the sandbox:**
   - (a) `GOTOOLCHAIN=auto`, fetched through the module proxy.
   - (b) Rebuild the image for every Go patch release.
   - (c) Keep `local`, and record verification as unknown when the image's Go is too old.

   **Recommended: (a).** The lifecycle target is always the newest patch, so (b) lags behind, and (c) leaves the lifecycle PR unverified.
5. **Where the subject declares its checks:**
   - (a) Its own file, `.github/update-verify.json5`.
   - (b) A key in `renovate.json5`. Renovate rejects options it doesn't know.
   - (c) Run every `scripts/ci/*` the subject has.

   **Recommended: (a),** with a trial copy here. Option (c) guesses what is cheap and safe.
6. **How fine a footprint is:**
   - (a) Per file.
   - (b) Per line, with the lock files and `go.sum` as whole files.

   **Recommended: (a)** for now. (b) is more stacking logic for fewer stacks, and runs haven't shown the need yet.
7. **When the lower a unit was planned on has no change this run:**
   - (a) Stack on the next lower down, or build on `main`.
   - (b) Hold the unit until the lower has a change.

   **Recommended: (a).** With (b), a PR the maintainer closed would hold every unit above it back for good.
