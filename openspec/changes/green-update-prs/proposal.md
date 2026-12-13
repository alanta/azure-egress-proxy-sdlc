# Proposal

## Why

The first end-to-end runs on the subject (scan of `main` at `e93d706`, runs `20261213T071159Z` and `20261213T072347Z`) opened four draft PRs, #139 to #142, and every one failed CI. The pipeline works; its PRs don't go green, for reasons the factory can avoid:

- **Units fight over one Go module.** govulncheck reports every reachable vulnerability in the module, so each single-package PR fails on the findings the other PRs fix, and `main` already fails it. #140 and #141 raised the `go` directive to 1.26.0 while #142 moved it to 1.27.5, so merging one conflicts the others ([#59](https://github.com/alanta/azure-egress-proxy-sdlc/issues/59)).
- **A Go directive raise left the build image behind.** The toolchain consistency check and the proxy image build failed. The repair moved the Dockerfile, and the check refused that as a change outside the unit ([#56](https://github.com/alanta/azure-egress-proxy-sdlc/issues/56)).
- **Nothing ran before the push.** The agent never built, and a cheap local build plus the subject's consistency script would have caught the failures before a PR existed ([#62](https://github.com/alanta/azure-egress-proxy-sdlc/issues/62)).
- **The one repair was spent on failures `main` already has,** or on an external app's check whose output can't be read ([#60](https://github.com/alanta/azure-egress-proxy-sdlc/issues/60), [#63](https://github.com/alanta/azure-egress-proxy-sdlc/issues/63)).
- **Smaller defects:** a security target that was a pseudo-version ([#58](https://github.com/alanta/azure-egress-proxy-sdlc/issues/58)), titles that name the unit instead of what moves ([#64](https://github.com/alanta/azure-egress-proxy-sdlc/issues/64)), and comments next to changed versions that still name the old one.

This change makes the factory's PRs go green and has it sequence them itself, so that a PR doesn't fail on what another PR fixes.

It builds on `end-to-end-update`, which hasn't been archived yet.

## What Changes

- **One unit per module for security and lifecycle.** Selection merges the security and lifecycle units whose targets share a module into one unit, named after the module (`go-proxy`): for Go, the `go.mod` directory; for NuGet, the central package file's directory. Batch units keep their policy groups.
- **Tagged releases before pseudo-versions.** A security target is the smallest tagged release that reaches the fix. A pseudo-version is chosen only when no tagged release reaches it, and then the PR is marked `[needs review]` with the reason.
- **Sequencing and stacks.** Selection works out an order for the units, and which files each may write. A unit whose files overlap an earlier unit's is stacked: its branch is built on the earlier unit's checked change, its PR still goes into `main`, and its body names the PR below. When that PR merges or closes, the next run rebuilds the upper unit from `main`. Deterministic code makes every one of these decisions.
- **Derived toolchain targets.** When Go's tooling raises a module's `go` directive, the applier moves the other declarations of that Go line (the `golang` build image and `go-version` in the workflows) to the new line. The check works out the same derived targets independently, and accepts exactly those.
- **Verify locally before pushing.** After the check passes, the change is built in the sandbox, with no credential:
  - Go: `go build`, `go vet` and `go mod tidy -diff`;
  - .NET: `dotnet restore --locked-mode` and `dotnet build`;
  - plus the subject's own fast checks, declared in a verification policy.
  
  If the build fails, nothing is pushed, and the unit's one repair runs locally. The agent gets the same commands, and the registries it needs stay on its egress allowlist.
- **Repair only what the change broke.** The PR's failed checks are compared with the CI of the commit the change was built on. A failure that the base already has is listed as pre-existing. A check whose output can't be read, such as one from another app, is listed separately. Neither starts a repair on its own.
- **PR titles name what moves,** such as `Update golang.org/x/net to v0.64.0 and 3 more`. The agent's prompt asks it to update comments next to the versions it changes, and the workflow rule allows those comment lines.
- **PRs replaced by a merged unit are closed,** with a comment that names the unit that replaces them.
- **Out of scope:** NuGet packages that only appear in lock files ([#57](https://github.com/alanta/azure-egress-proxy-sdlc/issues/57)). The next change takes them on (design decision 10). Also out: running tests locally, and the path allowlist of #50.

## Capabilities

### New Capabilities
- `update-sequencing`: decides the order of a run's units and which unit stacks on which, and builds, delivers and rebuilds stacked units as the units below them change, merge or close.
- `update-verification`: builds a checked change in the sandbox with the ecosystem's own cheap checks and the subject's declared checks, before anything is pushed.

### Modified Capabilities
- `update-selection`: merges security and lifecycle units per module, prefers tagged releases over pseudo-versions, names merged units by module, and shows the order and the stacks.
- `update-application`: derived toolchain targets in the applier and the check; the local repair; repairs only for new, readable CI failures; the agent may update version comments in workflows; pseudo-version targets are marked for review.
- `update-delivery`: PR titles from the targets; CI failures read against the base's CI and split into readable and unreadable; new outcomes `verify_failed` and `waiting`; closing PRs whose unit was merged into another.

`update-application` and `update-delivery` come from `end-to-end-update`. That change must be archived before this one can be.

## Impact

- **Code:**
  - selection: module scopes, merging, pseudo-versions, footprints and the plan;
  - the applier and the check: derived targets;
  - a new verification step and its policy loader;
  - `branch`: the `Sdlc-Stack` trailer;
  - `prepare`: stacking, the local repair and base CI;
  - `ci` and `repair`: base comparison and readability;
  - `deliver`: titles, stacked bodies and superseded closing;
  - the agent's prompts;
  - `scan-record.v4` and `prepare-record.v2`.
- **Sandbox image:** adds `python3` for the subject's scripts, and sets `GOTOOLCHAIN=auto`, so that Go fetches the toolchain a `go.mod` asks for through the module proxy, which is already on the allowlist. The allowlist itself doesn't change. The wider surface the maintainer accepted, with the agent and the verification running builds, is recorded against #54.
- **Policy:** a trial verification policy, `policies/azure-egress-proxy.verify.json5`, which declares `scripts/ci/check-go-toolchain.py`. It stands in for `.github/update-verify.json5` in the subject until the maintainer adopts one.
- **Subject:** #139 to #142 are closed as replaced by `go-proxy`, and one Go PR replaces them. Stacked PRs show the change below them in their diff until it merges.
- **Docs:** `running-a-prepare.md` (stacks, verification, new outcomes); the README's decisions; ADR-0003 on how updates are grouped and sequenced.
