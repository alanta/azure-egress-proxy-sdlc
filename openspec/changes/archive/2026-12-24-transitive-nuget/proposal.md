# Proposal

## Why

Security fixes for NuGet packages that only a `packages.lock.json` names never reach the subject ([#57](https://github.com/alanta/azure-egress-proxy-sdlc/issues/57)). The applier edits a declaration line, and a transitive package has none, so the unit stops as "no applier yet". The hosted run on the scratch repository (`5b53cc3`, 2026-12-20) shows this for unit `nuget-root`, which has six targets: Aspire.Hosting, Aspire.Hosting.AppHost and Aspire.Dashboard.Sdk.linux-x64 from 13.5.4 to 13.6.5 and MessagePack from 2.5.302 to 2.5.303 in `src/AppHost`, and Microsoft.Bcl.Cryptography from 10.0.2 to 10.0.16 in `src/ControlPlane` and `src/ControlPlane.Tests`. Every week they stay, the release PR goes without fixes for known advisories.

## What Changes

- **A package an MSBuild SDK brings in is fixed by raising that SDK.** When a locked-only target is a package the project references implicitly, through the versioned SDK it declares (`<Project Sdk="Aspire.AppHost.Sdk/13.5.4">`), the applier raises the SDK on its declaration line to the target's version. The raise is a derived target, which applier and check each work out with one shared pure function. When the data doesn't settle which SDK it is, or to what version, the unit stays "no applier yet" with that reason.
- **A version the SDK raise forces on a central version is raised too.** Aspire 13.6.5 asks for Microsoft.Extensions.Http 10.0.14 or later, and the subject pins it centrally at 10.0.12 with transitive pinning on, so restore fails with NU1109 (seen on the subject at `33eb4ad`). The applier raises such a central `PackageVersion` to the minimum that restore names. The check accepts the raise only from the applier's step, and only at the minimum that the change's own lock file records for a package the SDK brought in.
- **Any other locked-only package is pinned with the .NET CLI.** Once the SDK raise and restore are done, each target still below its version is pinned with `dotnet add <project> package <id> --version <v>` in each project whose lock file names it. Under the subject's central package management, this adds a versionless `PackageReference` to the project and one `PackageVersion` to `Directory.Packages.props` (verified on the subject). Then `dotnet restore --force-evaluate` refreshes every lock file.
- **The check accepts exactly these edits and nothing more:** one `PackageReference` per pinned project and one `PackageVersion` per pinned package, the SDK version on its line, the forced central raises, and the lock entries that follow them. A locked target may end above its version, in the same major, when restore puts it there. Such a target is listed. Every other added or changed declaration still fails. A change with any of these edits is marked "needs review".

### Deferred

- **Raising the direct parent package that brings a transitive package in**, instead of pinning it.
- **Removing a pin once its parent catches up.**
- **SDKs declared in `global.json`'s `msbuild-sdks`, or in an `<Import Sdk>`.** The subject has none, so these stay "no applier yet".
- **Handing an undecidable unit to the agent.** It would need the check to accept an SDK raise or pin that no deterministic rule chose.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `update-application`: the applier reaches locked-only NuGet targets with an SDK raise, forced central raises and pins. The check accepts exactly those edits, and they mark the change "needs review". A locked-only target is "no applier yet" only when the data can't decide how to reach it.

## Impact

- **Code:** a new pure module, `nuget_transitive.py`, decides which targets an SDK sets, the SDK raise, and which central raises a change forces. The applier and the check both call it. `msbuild.py` reads a project's versioned SDKs. `apply.py` plans and runs the SDK raise, the forced raises and the pins. `check.py` accepts what they edit. Derived targets in `schemas/prepare-record.json` gain a second cause besides a Go directive raise. `prepare_record.py`, `integration_branch.canonical_derived` and the report read it. `docs/code-map.md` names the new module.
- **Containers:** `dotnet add package` runs in the pinned .NET SDK image `native.py` already uses. Like restore, it reaches nuget.org. No new image or credential.
- **Subject:** release PRs can now add a `PackageReference` and a `PackageVersion`, or raise an MSBuild SDK. Each such change is marked "needs review".
