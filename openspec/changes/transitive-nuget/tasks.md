# Tasks

Every task that changes logic gets a read-only review round, and the fixes that review finds, before it is ticked (AGENTS.md). Each task names its model: **opus high** for parsing lock files and tool output, applying, and the check (implement and review with the strongest model at high effort). **opus medium** is for the record and its rendering, and **sonnet** for runs. Each task extends the home `docs/code-map.md` names, adds each new module to the code map, and grows an entry of `scripts/ci/code-size-baseline.json` only with a `why`. Each also runs the pyright command of AGENTS.md on the files it changed. Fixtures come from the subject at `33eb4ad`: `src/AppHost/AppHost.csproj`, `Directory.Packages.props`, and the lock files of AppHost, ControlPlane and ControlPlane.Tests, trimmed to the entries a test needs. The NU1109 log entry is the one quoted in design.md.

## 1. The decisions

- [x] 1.1 Add `msbuild.versioned_sdks(text)`, which returns the `(name, version)` of each versioned SDK a project file declares: `Sdk="Name/Version"` on `Project` and `<Sdk Name Version>` elements, read with `msbuild.py`'s existing hardened parser. Add `nuget_transitive.py`, which is pure and has no I/O (design decisions 1 and 2):
  - `plan(targets, inventory, locks, projects)`: per project, the SDK-set targets, the SDK raise as a derived target with `sets`, the lock-drift targets whose package a declaration governs (reached by restore, never pinned), and the targets left for pinning. It raises `Undecidable` with the reason when the SDK or its version can't be told, or when a lock file has no single project file beside it.
  - `required_minimum(lock, package)`: the highest minimum the lock file's `dependencies` record for a package, and which package records it.

  Requirement: "Reach a locked-only NuGet target through its MSBuild SDK", and the scenario "A locked-only package whose SDK can't be told" of "Report units without an applier". Verify with unit tests on the subject's fixtures. Aspire.Hosting.AppHost and Aspire.Dashboard.Sdk.linux-x64 are implicit. Aspire.Hosting is SDK-set by the dependents rule. MessagePack and Microsoft.Bcl.Cryptography are left for pinning. The raise is `Aspire.AppHost.Sdk` from 13.5.4 to 13.6.5 on line 1. Each of these is `Undecidable`: no versioned SDK, two of them, an implicit target at 13.5.3 with the SDK at 13.5.4, implicit targets with different versions, a lowering, an SDK only in `global.json`, and two project files beside a lock file. `required_minimum` gives 10.0.14 for Microsoft.Extensions.Http and 2.5.307 for MessagePack in the post-raise AppHost lock. A project file with a DTD is refused. **opus high**.

## 2. The record

- [x] 2.1 Extend `schemas/prepare-record.json` and `prepare_record.py` (design decision 6):
  - a derived target's cause is one of `raise`, `sets` (target ids) and `required_by` (`file`, `package`, `version`);
  - the check gains `pins` (`dependency`, `projects`, `central`);
  - a `raised_targets` item takes either a `required_by` that names a lock-file package, or a `superseded_by` with the declaration and its new version (#37);
  - the review reasons gain `sdk_raise`, `forced_raise` and `pin`.

  Then update `integration_branch.canonical_derived` and `canonical_review` for the new shapes and move `RULES` to 6. Update `release.review_text` and `prepare_report` to say each new reason and cause; `raised_target` names Go's version selection or NuGet's resolution by the target's ecosystem. Update `apply._derived_stop` to name a derived target by any of its causes. Requirement: "Flag changes that need review" (naming each), and the record listings of "Check every change deterministically". Verify with schema tests:
  - a record with each new shape validates;
  - a derived target with two causes, or none, is refused;
  - an `Sdlc-Derived` trailer with `sets` and `required_by` round-trips through `canonical_derived`;
  - the release PR body and `prepare.md` show "raises the MSBuild SDK Aspire.AppHost.Sdk to 13.6.5", the forced raise with the package that requires it, and the pin with its projects.

  **opus medium**.

## 3. The check

- [x] 3.1 In `check.py`, accept the SDK raise and forced central raises (design decisions 3 and 5):
  - `derived_targets` also works out the SDK raise with `nuget_transitive.plan`, from the base inventory and the base's project files read with git, and never from the applier's list;
  - `compare` lets an implicit `Direct` lock entry at the SDK's base version follow it to the new version, and lets lock entries follow NuGet derived targets as they follow targets (`follows`);
  - a moved central `PackageVersion` with no target behind it is accepted as a forced raise only when the commit that moves it is the applier's step (as `raised_by_tooling` reads it), the change makes an SDK raise, and its new version is exactly `required_minimum` in the SDK project's changed lock file and above its base.

  Requirement: "Raise a central version that an SDK raise forces", and "Check every change deterministically" (the SDK raise worked out by the check, implicit packages following it). Verify with `tests/test_check.py` on inventories built from the fixtures:
  - "An SDK raise reaches the packages it sets" passes;
  - "A central raise beyond the minimum" fails, naming Microsoft.Extensions.Http;
  - the same forced raise in an agent step fails;
  - an implicit entry that moves without an SDK raise fails;
  - an SDK raised to a version other than the targets' fails as a derived target not reached.

  **opus high**.
- [x] 3.2 In `check.py`, accept pins and locked targets above their plan (design decision 5):
  - `compare` accepts, for each target `nuget_transitive.plan` leaves for pinning, one added `PackageReference` without a version in each project its lock files name, and one added `PackageVersion` at the target version in the central file that governs them;
  - the target's lock entry may go from `Transitive` or `CentralTransitive` to `Direct` at its version;
  - `_target` takes a locked target as reached above its plan in the same major, from the applier's step, for one of two causes. *Required*: the version is exactly `required_minimum` of its lock file. *Superseded* (#37): the unit moves the declaration that governs the package in that lock file, as a target or a derived target, and the lock resolves it at exactly that declaration's new version. It lists the target in `raised_targets` with its cause; only *required* adds a review reason;
  - `check()` returns `pins`, and `prepare/unit.review` adds `sdk_raise`, `forced_raise` and `pin`.

  Requirement: "Pin a locked-only NuGet target with the .NET CLI", "Check every change deterministically" (pins as the one exception to added declarations, locked targets above their plan) and "Flag changes that need review". Verify with tests for the scenarios:
  - "A pin adds a reference and a central version" passes and lists the pin;
  - "A pin in a project whose lock file doesn't name the target" fails as added;
  - a second `PackageVersion`, a reference with a `Version`, and a pin at another version each fail;
  - "A locked target resolves above its plan" passes with MessagePack listed and the change marked "needs review";
  - "A lock-drift target superseded by its declaration's move" passes with the target listed as superseded and no review reason of its own, and "A lock-drift target left behind its declaration" fails as not reached;
  - MessagePack at 2.5.307 in an agent step fails, as does MessagePack at 3.0.0;
  - "An SDK raised on its line" is marked "needs review".

  **opus high**.

## 4. The applier

- [x] 4.1 Add `nuget_apply.py` (design decision 7), which owns the .NET commands. Move `dotnet restore --force-evaluate` there from `apply._refresh`, with no change for line targets, and add the SDK raise:
  - `apply._plan` sends locked-only targets to `nuget_transitive.plan`, and `Undecidable` stops the unit as `no_applier_yet` with its reason before anything is touched;
  - the SDK raise is edited by `apply._edit` as a derived target, then restore runs;
  - on failure, `nuget_apply` reads each project's `obj/project.assets.json` logs. When every error is NU1109 on a centrally declared package, it raises each to the version the message names (validated, above the central version, same major) on its line, and restores once more. Anything else is `apply_failed` with restore's message;
  - restore runs with `DOTNET_CLI_UI_LANGUAGE=en`;
  - `Applied.derived` holds the SDK raise and the forced raises with their causes.

  Requirement: "Reach a locked-only NuGet target through its MSBuild SDK" and "Raise a central version that an SDK raise forces". Verify with `tests/test_apply.py`, with `container` faked so that a call writes fixture lock and assets files:
  - "The Aspire SDK sets the Aspire packages" edits line 1 and records the derived target;
  - "Aspire needs a newer Microsoft.Extensions.Http" raises it to 10.0.14 and restores twice;
  - "Restore fails for another reason" (NU1101; NU1109 twice; a message without a version; a version in another major) resets the checkout and commits nothing;
  - an undecidable unit is `no_applier_yet` with the reason, and nothing is touched;
  - line-target units restore exactly as before.

  Add `nuget_apply` to the code map. **opus high**.
- [x] 4.2 Add the pins in `nuget_apply.py` (design decision 4):
  - after the SDK step, read the lock files with `check.lock_entries`. A target resolved at or above its version, in the same major, needs nothing;
  - pin each target still short with `dotnet add <project> package <id> --version <v>`, once for each project whose lock file the target ids name, in `DOTNET_IMAGE` with the restore environment, then restore the solution;
  - a project with no governing `Directory.Packages.props` that sets `ManagePackageVersionsCentrally` makes the unit `no_applier_yet` before anything is touched (plan time). A target whose package a declaration already governs (lock drift) is never pinned: the restore reaches it, so the applier no longer stops it as "has no declaration line".

  Requirement: "Pin a locked-only NuGet target with the .NET CLI". Verify:
  - unit tests with a faked container: "A transitive package with a fix" runs `dotnet add` for both projects, then one restore;
  - "The SDK raise already fixed it" runs no `dotnet add` for MessagePack;
  - non-CPM and already-declared projects are `no_applier_yet`.

  Add one `image`-marked test that runs the real `dotnet add package` and restore on a copy of the fixture ControlPlane and ControlPlane.Tests under the fixture `Directory.Packages.props`. It shows one `PackageVersion` added in order and a versionless reference in each project. Update the `no_applier_yet` row of `docs/running-a-prepare.md` to the cases that remain: a digest pin, or a locked-only package whose SDK or project can't be told, or whose project isn't under central package management. **opus high**.

## 5. End to end

- [x] 5.1 Run a real prepare on the scratch repository, `alanta/azure-egress-proxy-scratch`, once it has been refreshed from the subject's `main`. The refresh brings in `CentralPackageTransitivePinningEnabled`, so the SDK raise meets NU1109 there as it does on the subject. Run it as `docs/running-a-prepare.md` describes (`--follow`). Verify that unit `nuget-root` is applied by the applier and its check passes. The record must show:
  - `Aspire.AppHost.Sdk` raised to 13.6.5 as a derived target that sets the Aspire targets;
  - Microsoft.Extensions.Http raised in `Directory.Packages.props` to 10.0.14, the minimum Aspire.Hosting.AppHost 13.6.5 records, as a derived target required by it;
  - Microsoft.Bcl.Cryptography pinned in ControlPlane and ControlPlane.Tests;
  - MessagePack listed as raised past its target, or pinned if the SDK raise left it short;
  - the change marked "needs review", with each reason.

  The fork's CI on the integration must pass, and the release PR body must say the same. Record each surprise as a task or an issue, not a silent fix. **sonnet**.

  Evidence: run 51563726205, on GitHub Actions instead of a laptop.
- [x] 5.2 Once the PR has merged (the `factory` environment admits only `main`), run the factory on GitHub Actions on the scratch repository: `gh workflow run factory.yml -f repository=alanta/azure-egress-proxy-scratch`. Verify in the run's artifact and on the scratch fork that `nuget-root` is applied, its check passed, and the fork's CI passed. Verify that the scratch status issue no longer lists the unit as "no applier yet". **sonnet**.

  Evidence: run 51563726205.
- [x] 5.3 Check the next daily factory run on the subject. Verify that `nuget-root` is applied with Microsoft.Extensions.Http raised in `Directory.Packages.props` to 10.0.14, the minimum Aspire.Hosting.AppHost 13.6.5 records, as a derived target required by it. Verify also that its check passed, the fork's CI passed, and the release PR on the subject says why it needs review. **sonnet**.

  Evidence: run 51577828316, release PR alanta/azure-egress-proxy#158.
