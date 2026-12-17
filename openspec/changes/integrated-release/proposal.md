# Proposal

## Why

The first end-to-end runs on the subject (scan of `main` at `e93d706`, runs `20261213T071159Z` and `20261213T072347Z`) opened four draft PRs, #139 to #142, and every one failed CI. The pipeline works, but a PR per unit can't be green, and it isn't what the maintainer wants to review:

- **Units fight over one Go module.** govulncheck reports every reachable vulnerability in the module, so each single-package PR fails on the findings the other PRs fix, and `main` already fails it. #140 and #141 raised the `go` directive to 1.26.0 while #142 moved it to 1.27.5, so merging one conflicts the others ([#59](https://github.com/alanta/azure-egress-proxy-sdlc/issues/59)).
- **A Go directive raise left the build image behind.** The toolchain consistency check and the proxy image build failed. The repair moved the Dockerfile, and the check refused that as a change outside the unit ([#56](https://github.com/alanta/azure-egress-proxy-sdlc/issues/56)).
- **Nothing ran before the push.** The agent never built, and a cheap local build plus the subject's consistency script would have caught the failures before a PR existed ([#62](https://github.com/alanta/azure-egress-proxy-sdlc/issues/62)).
- **The one repair was spent on failures `main` already has,** or on an external app's check whose output can't be read ([#60](https://github.com/alanta/azure-egress-proxy-sdlc/issues/60), [#63](https://github.com/alanta/azure-egress-proxy-sdlc/issues/63)).
- **Smaller defects:** a security target that was a pseudo-version ([#58](https://github.com/alanta/azure-egress-proxy-sdlc/issues/58)), titles that name the unit instead of what moves ([#64](https://github.com/alanta/azure-egress-proxy-sdlc/issues/64)), and comments next to changed versions that still name the old one.

The maintainer set the direction: a PR to the subject's `main` must not fail its validations, which must already have run, and must be releasable software. No partial work goes into `main`. The factory works on its fork on its own, integrates updates on one branch until a release is ready, and only then opens one PR. The maintainer is involved only for what [ADR-0003](../../../docs/adr/ADR-0003-escalation-policy.md) names: new tools and supply chain, permissions and tokens, breaking or functional changes, and agent spending above a cap.

It builds on `end-to-end-update`, which hasn't been archived yet.

## What Changes

- **One unit per module for security and lifecycle.** Selection merges the security and lifecycle units whose targets share a module into one unit, named after the module (`go-proxy`): for Go, the `go.mod` directory; for NuGet, the central package file's directory. Batch units keep their policy groups.
- **Tagged releases before pseudo-versions.** A security target is the smallest tagged release that reaches the fix. A pseudo-version is chosen only when no tagged release reaches it, and the release PR then lists it under "Needs review" with the reason.
- **An integration branch on the fork replaces the PR per unit.** Selection orders the units. The run applies them one after another on `sdlc/integration`, built on the scanned commit. Each unit is checked and verified locally on top of the units before it. A unit that fails gets one repair; if that fails too, it is left out and recorded, and the next unit goes on from the state without it. When `main` moves, the branch keeps what still holds and carries the rest over.
- **Derived toolchain targets.** When Go's tooling raises a module's `go` directive, the applier moves the other declarations of that Go line (the `golang` build image and `go-version` in the workflows) to the new line. The check works out the same derived targets independently, and accepts exactly those.
- **Local verification gates every unit.** After its check, each unit's change is built in the sandbox with no credential:
  - Go: `go build`, `go vet` and `go mod tidy -diff`;
  - .NET: `dotnet restore --locked-mode` and `dotnet build`;
  - plus the subject's own fast checks, declared in a verification policy.

  The agent gets the same commands and may run them itself. The registries they need stay on the sandbox's allowlist.
- **The subject's CI and a release dry run run on the fork.** Actions is enabled on the fork under a guard, as the maintainer decided. The subject's `ci.yml` runs through a PR inside the fork, from `sdlc/integration` into `sdlc/base`, which holds the scanned commit. `release.yml` runs as a snapshot build, dispatched on the integration branch, which builds and publishes nothing outside the fork.
- **CI failures are handled deterministically.** Failed checks are compared with the CI of `main`. A readable failure that `main` doesn't have gets one repair of the integration. If CI still fails, the run searches the unit prefixes of the branch for the first unit whose addition makes those checks fail, and leaves that unit out.
- **One release PR.** When the integration branch has at least one unit, the subject's CI on the fork is green and the release dry run succeeded, the run puts that commit on `sdlc/release` and opens or updates one PR into the subject's `main`. It is titled from its targets, starting with a gitmoji and never saying "needs review" (the title becomes the squash commit's subject), lists each unit with its evidence, opens its body with the "Needs review" reasons of breaking and functional changes, and names what was left out or held. A release PR the maintainer closes isn't opened again while the releasable tip holds the same units for the same targets.
- **Escalations are raised deterministically.** An item in one of ADR-0003's categories is held out of the release, or for a breaking or functional change marked on the release PR, and listed as needing the maintainer in the record and the report. The status issue that `factory-visibility` designs carries it to the maintainer. Agent spending is capped at $5 per run and $1.50 per agent step, as the maintainer decided; once too little is left, no further agent work starts in that run.
- **Evidence comes from code.** Every gate result, the check, local verification, CI and the dry run, is produced or read by deterministic code; what the agent says is never evidence. The scripts that judge a change run from the scanned commit, the agent may not change tests, check scripts or the verification policy, and it may write only within its unit's footprint: the declarations, lock files and the source of the unit's modules. The run folder and records aren't in its sandbox.
- **Agent comments.** The agent's prompt asks it to update comments next to the versions it changes, and the workflow rule allows those comment lines.
- **Out of scope:** NuGet packages that only appear in lock files ([#57](https://github.com/alanta/azure-egress-proxy-sdlc/issues/57)), which the next change takes on (design decision 13). Also out: running tests locally, a path allowlist for the "needs review" rule (#50 for the applier; the agent's footprint is #50 for the agent), and how the maintainer is notified, which `factory-visibility` designs.

## Capabilities

### New Capabilities
- `update-integration`: orders the units and integrates them one by one on the fork's integration branch, runs the subject's CI and a release dry run on it, handles CI failures, and decides when the branch is releasable.
- `update-verification`: builds a checked change in the sandbox with the ecosystem's own cheap checks and the subject's declared checks, before it joins the integration branch.
- `update-escalation`: decides which items need the maintainer, holds them out of the release, and lists them.

### Modified Capabilities
- `update-selection`: merges security and lifecycle units per module, prefers tagged releases over pseudo-versions, names merged units by module, and shows the order.
- `update-application`: each unit starts from the integration state below it; derived toolchain targets in the applier and the check; the one repair runs locally after a failed verification; the agent may update version comments in workflows; the agent writes only within its unit's footprint and never to tests, check scripts or the verification policy; pseudo-version targets are marked for review.
- `update-delivery`: one release PR replaces the draft PR per unit; Actions runs on the fork under a guard; CI is read from the fork and from the release PR; failed checks are compared with `main`'s CI and split into readable and unreadable; a release PR the maintainer closed isn't opened again for the same units and targets; new outcomes.

`update-application` and `update-delivery` come from `end-to-end-update`. That change must be archived before this one can be.

## Impact

- **Code:**
  - selection: module scopes, merging, pseudo-versions and the order;
  - the applier and the check: derived targets, and the commit a change was built on;
  - a new verification step and its policy loader;
  - a new integration step: the branch, carrying units over, the fork's CI and dry run, the integration repair, the search for the unit that breaks CI, and the releasable decision;
  - escalations and the agent spending cap;
  - `deliver`: the release PR, its title and body, and closing it when its units are gone;
  - `ci` and `repair`: base comparison and readability;
  - the agent's prompts;
  - `scan-record.v4` and the next prepare record version.
- **Fork settings:** Actions enabled on both forks with the guard of design decision 8, applied once and checked by every run. No new token scope: the machine account's classic token already covers pushing, PRs inside its fork and dispatching a workflow there.
- **Sandbox image:** `python3` for the subject's scripts, pinned to its exact package version, and the exact Go release the check accepted for a module, set by the code and fetched through the module proxy (the maintainer's decisions in design.md). The allowlist doesn't change.
- **Policy:** a trial verification policy, `policies/azure-egress-proxy.verify.json5`, which declares `scripts/ci/check-go-toolchain.py`. It stands in for `.github/update-verify.json5` in the subject until the maintainer adopts one.
- **Subject:**
  - one release PR from `sdlc/release` replaces the draft PRs per unit; the factory's open unit PRs are left as they are, and closing them waits for [#76](https://github.com/alanta/azure-egress-proxy-sdlc/issues/76);
  - a subject PR for the maintainer to review: `release.yml` builds the images, without pushing them, in a snapshot build, so the dry run covers every output (design decision 8).
- **Docs:** `running-a-prepare.md` (the integration branch, verification, the release PR, escalations); the README's decisions; [ADR-0003](../../../docs/adr/ADR-0003-escalation-policy.md) on the escalation policy, written with this design; ADR-0004 on integrating on the fork and delivering one release PR, which partly supersedes ADR-0001.
