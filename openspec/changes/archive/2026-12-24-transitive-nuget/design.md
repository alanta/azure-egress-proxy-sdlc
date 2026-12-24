# Design

## Context

See proposal.md for why. What the subject looks like (`alanta/azure-egress-proxy` at `33eb4ad`). The scratch repository (`4969323`) matches it except for transitive pinning, which it doesn't turn on:

- **Central package management with transitive pinning.** `Directory.Packages.props` sets `ManagePackageVersionsCentrally` and `CentralPackageTransitivePinningEnabled`. Projects reference packages without a version. `Directory.Build.props` turns on lock files, and CI restores in locked mode. There is no `global.json`.
- **The Aspire SDK is declared on the project's first line**, `<Project Sdk="Aspire.AppHost.Sdk/13.5.4">`. The scan already has it as a declaration: `nuget:src/AppHost/AppHost.csproj:Aspire.AppHost.Sdk`, current 13.5.4, line 1, with candidates 13.6.5 and 17.0.2. Its `Sdk.targets` adds `PackageReference`s with `IsImplicitlyDefined` at its own version: Aspire.Hosting.AppHost, Aspire.Dashboard.Sdk.linux-x64 and Aspire.Hosting.Orchestration.linux-x64. The lock file records these as `Direct`, at `[13.5.4, )`, although nothing in the repository declares them. Aspire.Hosting is `Transitive`, at 13.5.4, under Aspire.Hosting.AppHost. A comment in `Directory.Packages.props` says that Aspire packages are left out of it on purpose.
- **Raising the SDK to 13.6.5 and restoring** on the subject (tried in the pinned .NET SDK image) fails with NU1109: Aspire.Hosting.AppHost 13.6.5 needs Microsoft.Extensions.Http 10.0.14 or later, and the central version is 10.0.12. `project.assets.json` records the error as `{"code": "NU1109", "libraryId": "Microsoft.Extensions.Http", "message": "Detected package downgrade: Microsoft.Extensions.Http from 10.0.14 to centrally defined 10.0.12. ..."}`. With the central version at 10.0.14 or later, restore succeeds. Aspire then resolves to 13.6.5 throughout, and MessagePack resolves to 2.5.307, above its target 2.5.303, with no pin. On the scratch repository at `4969323`, with no transitive pinning, the same raise restores at once: Microsoft.Extensions.Http resolves to 10.0.14 as a transitive package. The scratch repository is refreshed from the subject's `main` before the end-to-end run, so that run meets NU1109 too.
- **`dotnet add src/ControlPlane/ControlPlane.csproj package Microsoft.Bcl.Cryptography --version 10.0.16`** (tried in the same image) adds `<PackageReference Include="Microsoft.Bcl.Cryptography" />` to the project. It also adds `<PackageVersion Include="Microsoft.Bcl.Cryptography" Version="10.0.16" />` to `Directory.Packages.props`, in alphabetical order, and leaves every other line alone. It restores that one project, whose lock entry becomes `Direct`, `[10.0.16, )`. The same command for ControlPlane.Tests adds only the reference, since the central version is already there. `dotnet restore AzureEgressProxy.slnx --force-evaluate` then succeeds.
- **What stops these units today.** The applier (`apply._locate`) stops every `locked:` target as "has no declaration line". The check (`check.compare`) holds a locked target to exactly its version. It fails a lock entry that changes how it is locked, a `Direct` lock entry that moves without a target, and any added declaration.

## Goals / Non-Goals

**Goals:**
- Reach the six targets of `nuget-root` on the subject with deterministic edits that the check accepts and the fork's CI passes.
- Keep every decision in deterministic code that the check can repeat, or verify from data it reads itself.

**Non-Goals:**
- Pins for projects without central package management. The subject has none, so such a target stays "no applier yet". Supporting them is a check rule that no run would exercise.
- SDKs declared outside the project file (`global.json` `msbuild-sdks`, `<Import Sdk>`): "no applier yet".
- Choosing between a pin and a parent raise, and removing pins later: deferred, as the proposal says.

## Decisions

### 1. A pure module decides; the applier and the check each call it

`nuget_transitive.py` holds the decisions in pure functions, as `derive.py` does for the Go toolchain. They are which locked-only targets an SDK sets, which SDK that is, and its new version. They also cover whether a forced central raise is the one a lock file requires, and which targets are pinned. The applier calls it to make the edits. The check calls it from its own base inventory and the base's project files, and never takes the applier's list. `msbuild.py` gains the reading of a project's versioned SDKs (`Sdk="Name/Version"` on `Project`, and `<Sdk Name="" Version="">` elements), using the same hardened parser it already has. The scan record has no `depType`, so this reading is the one way both sides find an SDK.

*Alternative:* take the SDK from Renovate's `depType: msbuild-sdk`. The check has that field, but the applier only has the scan record. Two ways of finding the SDK could disagree.

### 2. Which targets an SDK sets: implicit references, and what only they bring in

In the base, a locked-only target of project P is **SDK-set** when its lock file:

- locks it as `Direct` in every framework, and no NuGet declaration in P's file or in a central versions file names it (an implicit reference); or
- locks it at the SDK's current version, and every package of that lock file that depends on it is SDK-set.

The SDK is the one versioned SDK in P's file, from decision 1, that the inventory also declares on a line. Its current version must equal the current version of every implicit target. That equality is the evidence, read from data, that the SDK sets the package at its own version, as `Sdk.targets` shows for Aspire. The new SDK version is the target version of those targets. They must all agree, and it must be a raise. On the subject, Aspire.Hosting.AppHost and Aspire.Dashboard.Sdk.linux-x64 are implicit, and Aspire.Hosting is SDK-set by the second rule. MessagePack is not, since StreamJsonRpc, at 2.25.29, also depends on it.

The SDK raise is a **derived target** of the unit: the SDK's declaration, from its current version to the new one, citing the targets it reaches. It is edited on its recorded line by the applier's existing exact replacement.

**What can't be decided stays "no applier yet", with the reason.** This covers an SDK-set target in a project with no versioned SDK or more than one. It also covers implicit targets that are not at the SDK's version, implicit targets of one project with different target versions, an SDK declared only outside the project file, and a lock file with no single project file beside it. The unit is not applied in part. *Alternative:* hand these to the agent. The check would then have to accept an SDK raise or pin that no rule chose, which ADR-0002 rules out, and it costs a sandbox run for a case the subject doesn't have.

*Alternative:* read the SDK's `Sdk.targets` from the package to see which references it adds. That means parsing upstream MSBuild logic. Restore already evaluates it, and the lock file records the result.

### 3. A forced central raise: the minimum restore names, which the check verifies from the lock file

When restore after the SDK raise fails, the applier reads each restored project's `obj/project.assets.json` logs. Every error must be NU1109 whose `libraryId` has a central `PackageVersion` that the inventory declares on a line. For each one, the new version is the version the error says the graph needs: the `from X` of "Detected package downgrade: P from X to centrally defined Y". It must look like a version, be above the central version, and be in the same major. Each such package becomes a derived target of the SDK raise, edited on its line, and restore runs once more. Any other error, or a second failure, fails the unit (`apply_failed`) with restore's message. The container runs with `DOTNET_CLI_UI_LANGUAGE=en`, so the message reads the same from run to run. The image is pinned by digest.

The check doesn't parse messages. It accepts a moved central `PackageVersion` of P, with no target behind it, only when all of these hold:
- the commit that moves it is the applier's step, read from the trailers as for a Go directive raise;
- the unit's change makes an SDK raise;
- the new version is exactly the highest minimum on P that any package of that project's changed lock file records under `dependencies`;
- that minimum is above P's base version.

Lock entries for P in other projects then follow it, as they follow a target.

*Alternatives:* raise P to the scan's in-scope candidate. This needs candidates passed to the applier and the check, and moves further than the graph needs: 10.0.16 where 10.0.14 suffices. Leaving NU1109 as `apply_failed` would leave the Aspire targets on the subject unfixed until a routine "microsoft" batch happens to raise Microsoft.Extensions.Http in the same window.

### 4. Pins: `dotnet add package` for what restore left short, in each project that locks it

After the SDK raise and its restore, the applier reads the lock files. A target whose project already resolves it at or above its version, in the same major, needs nothing, like MessagePack at 2.5.307. Each target still short, and not SDK-set, is pinned. The applier runs `dotnet add <project> package <id> --version <v>` once for each project whose lock file the target ids name, in the pinned .NET image. Then `dotnet restore --force-evaluate` runs for the solution, as for any MSBuild change.

The project is the single project file in the lock file's directory. A pin applies only where a `Directory.Packages.props` with `ManagePackageVersionsCentrally` governs the project; elsewhere it is "no applier yet". A target whose package a declaration already governs, a lock-drift target, is never pinned: the lock refresh reaches it, at the declared version or at that declaration's new version when the same unit moves it (decision 5). An SDK-set target is never pinned: a central `PackageVersion` for an Aspire package would hold it back at the next SDK raise.

*Alternative:* with transitive pinning on, a `PackageVersion` alone would pin the package. `dotnet add package` writes the reference as well. That keeps the tool's own output, shows the pin in the project that needs it, and works without transitive pinning. The subject already pins Microsoft.OpenApi this way, with a comment.

*Alternative:* decide every pin up front. Aspire.Hosting would then be pinned centrally, and MessagePack pinned when the raise already fixes it.

### 5. What the check accepts, exactly

On top of today's rules, for a unit with locked-only targets:
- the SDK raise and the forced raises as derived targets (decisions 2 and 3);
- in the SDK project's lock file, an implicit `Direct` entry at the SDK's base version may move to the SDK's new version, its `requested` with it;
- for each pinned target: one added `PackageReference` of that id, without a version, in each of its projects. It also accepts one added `PackageVersion` at the target version in the central file governing them, and the target's lock entry in those projects going from `Transitive`/`CentralTransitive` to `Direct` at the target version. Any other added declaration still fails as added;
- a locked target is reached at its version, or above it in the same major, from the applier's step, for one of two causes, each listed under `raised_targets` with its cause:
  - *required*: NuGet's resolution put it there. The resolved version must be exactly the highest minimum that a package of the same lock file records for it, as for Go. This marks the change "needs review".
  - *superseded* ([#37](https://github.com/alanta/azure-egress-proxy-sdlc/issues/37)): the unit moves the declaration that governs the package in that lock file, as a target or a derived target, and the lock file resolves it at exactly that declaration's new version. A lock-drift target selected beside its declaration's move is stale once restore runs: it lands on the declaration's new version, not on the drift target's. The declaration's own move is what the maintainer reviews, so this cause adds no review reason. Evidence: the scan of the scratch repository at `5b53cc3` locks Microsoft.Extensions.Http at 10.0.11 in `src/AppHost/packages.lock.json` (lock drift, candidate 10.0.12). The same scan also has `Directory.Packages.props` Microsoft.Extensions.Http 10.0.12 with candidate 10.0.16, both in the "microsoft" group. A scan of the subject at `33eb4ad` today has no lock drift.

  *Alternative:* have selection leave the drift target out when its declaration moves. #37 keeps selection as it is, and the check has to accept the outcome anyway.

Each of these marks the change "needs review". The edits in MSBuild files beyond target lines already do, through `review_paths`. An SDK raise alone stays on its line, so it is listed as a review reason of its own. `integration_branch.RULES` moves to its next version, so groups judged by the old rules are rebuilt.

### 6. Recording the causes

A derived target now has one of three causes:
- `raise`: the Go directive raise, unchanged;
- `sets`: for the SDK raise, the target ids it reaches;
- `required_by`: for a forced raise, the lock file, package and minimum.

The check record gains `pins`, each with the target, its projects and the central file. `raised_targets` takes NuGet items with either `required_by`, naming a lock-file package, or `superseded_by`, naming the declaration and its new version. The schema, `prepare_record.py`, `integration_branch.canonical_derived` (which writes `Sdlc-Derived`), `apply._derived_stop` and the report and release PR body read the new causes.

### 7. Where the running code lives

`apply.py` is at 525 lines. Running the .NET commands for locked targets goes into a new `nuget_apply.py`, with `dotnet restore`, which moves there from `apply._refresh`. That covers restore, reading NU1109, forced raises, reading the lock files, `dotnet add package`, and the final restore. `apply.py` keeps planning, line edits, Go and the commit. One module owns the .NET commands.

## Risks / Trade-offs

- [NU1109's message text is parsed] → The image is pinned, the language fixed and the version validated. The check verifies the result from the lock file, not from the message. A message that doesn't parse fails the unit, never guesses.
- [The SDK-equals-package-version rule is a convention of Aspire] → It is checked against data before it is used: the implicit references in the base lock file must sit at the SDK's version. An SDK that doesn't follow it is "no applier yet".
- [The forced raise and the raised-past-plan rule read the change's own lock file] → They are accepted only from the applier's step, whose lock files restore wrote. The agent's steps can't use them.
- [A pin stays after its parent catches up] → Deferred (proposal). The pin's `PackageVersion` is visible in the release PR, and the change is marked "needs review".
- [`dotnet add package` reaches nuget.org] → Restore already does, in the same image, with the same environment.

## Migration Plan

Nothing to migrate. `RULES` moves to its next version, so integration groups built under the old rules are rebuilt on the next run.
