# Running a prepare

How to run `sdlc prepare` on the subject and read what it writes. A prepare runs the scan ([running-a-scan.md](running-a-scan.md); read it first, as this document doesn't repeat it), then integrates the selected units, one by one, on a branch of the machine account's fork, runs the subject's CI and a release dry run there, and opens one release PR on the subject once the branch is releasable.

It changes GitHub, unlike the scan. Try it first on the scratch repository, `alanta/azure-egress-proxy-scratch`, which has its own fork ([the command is below](#trying-it-on-the-scratch-repository)).

## Before you start

Everything in "Before you start" of [running-a-scan.md](running-a-scan.md) applies. Run every command from the root of this repository. Besides that:

- **A container runtime.** The scan's tools, the update tools and the agent's sandbox all run in containers. For podman, set `SDLC_CONTAINER_RUNTIME=podman`.
- **The machine account.** `alanta-factory` owns the forks and opens the PRs. It is not a collaborator on the subject and owns nothing but its forks. Another account can be used with `--fork-account` or `SDLC_FORK_ACCOUNT`.
- **A fork with the Actions guard.** The fork of the subject (`alanta-factory/azure-egress-proxy`; for the scratch repository `alanta-factory/azure-egress-proxy-scratch`) receives code an agent wrote. The guard lets the subject's CI and release dry run run there on that code. GitHub can't limit Actions to some branches, so the fork limits what can run and what it can reach ([the fork guard](#the-fork-guard), below).
- **Every run checks the guard.** Before its first push, a run reads the fork's settings with the machine token and pushes nothing, not even a marker, unless every one meets [the fork guard](#the-fork-guard): the fork belongs to the machine account, a user; no active workflow but `ci.yml` and `release.yml`; SHA pinning required where Actions is enabled; a read-only default workflow token that can't create or approve PRs; no Actions or Dependabot secrets, no variables and no environments; and a machine token with the `repo` or `public_repo` scope and nothing beyond those and `workflow`, as GitHub's `X-OAuth-Scopes` header gives them. The run also reads the machine token's account (`GET /user`): every commit it makes is authored and committed as that account, with its login and GitHub noreply address `<id>+<login>@users.noreply.github.com`, so that GitHub attributes the commits to it and a ruleset that asks for an extra approval for unattributed changes doesn't block the release PR. An account other than the fork's, or an answer without the login or id, is a guard problem (`commit identity`), and the record's `fork.commit_identity` names what was used. Each workflow file of the scanned commit but `ci.yml` and `release.yml` must be listed on the fork as disabled too: a marker is that commit's tree, and `[skip ci]` stops only `push` and `pull_request` triggers. With Actions off nothing runs, so SHA pinning isn't asked for, but every other setting is. Right before it pushes the integration, the run reads the settings again, and checks the workflow files of the commit it pushes the same way: one GitHub hasn't seen yet, or lists as `deleted`, would start active. A setting that differs, or that GitHub's answer doesn't give, is listed in the record's `integration.guard` (with `rechecked` when it was found the second time, after the markers were pushed) and raises a `permissions` escalation naming it.
- **Three tokens**, all checked before anything runs. A missing one fails with `error: ... not set; nothing was scanned or written.`

| Token | Variable | What it is |
|---|---|---|
| Scan token | `SDLC_GITHUB_TOKEN` | The read-only fine-grained token of the scan; permissions in [running-a-scan.md](running-a-scan.md#the-token). A prepare also uses it to list PRs and read CI results (the check runs and check suites of each PR's change), and, for a repair, to read the failed jobs' logs. Reading those logs needs the repository permission **Actions: read**. GitHub's REST page for "Download job logs for a workflow run" names no fine-grained permission, so this is to be confirmed; without it the repair is given the failed checks' names and conclusions only, and the record says so (`unavailable`). |
| Machine account token | `SDLC_MACHINE_TOKEN` | A classic personal access token of `alanta-factory` with the scopes `repo` and `workflow`. `workflow` is needed to push changes under `.github/workflows/`; GitHub makes `repo` come with it. It pushes to the fork, opens, updates and closes the PRs, comments on the release PR, keeps [the status issue](#the-status-issue) on the subject, and opens and closes [the need issues](#the-need-issues) on the fork. |
| Claude token | `SDLC_CLAUDE_TOKEN` | A Claude Code OAuth token, which goes to the agent's sandbox as its only credential. |

The tokens are only ever in the environment of the process, never on disk or in a command line.

## Providing the tokens

Set the three variables yourself, or let `scripts/with-github-token.py --with machine,claude` set them for one command from the GNOME keyring. It reads one Login item per token, by label, and leaves alone a variable that is already set:

| Token | Keyring label | Override |
|---|---|---|
| Scan | `azure-egress-proxy-sdlc read-only token` | `SDLC_GITHUB_TOKEN_LABEL` |
| Machine account | `azure-egress-proxy-sdlc machine account token` | `SDLC_MACHINE_TOKEN_LABEL` |
| Claude | `azure-egress-proxy-sdlc claude token` | `SDLC_CLAUDE_TOKEN_LABEL` |

The script needs the system Python (`/usr/bin/python3`, with `python3-gi` and `gir1.2-secret-1`) for the `gi` module: run it directly, not through `uv run` or another Python. It takes no `--` separator: the command follows `--with machine,claude`. Its errors are the ones in [running-a-scan.md](running-a-scan.md#the-token).

## The fork guard

Each fork is set up once, as the machine account, so that:

- Actions is enabled, and only `ci.yml` and `release.yml` are active workflows. Every other workflow is disabled: `deploy.yml`, `allowlist.yml` and `images.yml` in the subject. `images.yml` has only a `workflow_call` trigger, and a disabled workflow can still be called, so `ci.yml` and `release.yml` still build the images with it. A PR's `ci.yml` was seen calling the disabled `images.yml` on the fork (run 49165783441).
- The default workflow token is read-only, and Actions can't create or approve PRs.
- Actions must be pinned to a full commit SHA (`sha_pinning_required`). The subject pins every action it uses, so this breaks none of them.
- The fork has no Actions or Dependabot secrets, variables or environments. It belongs to the machine account, a user, so no organization's secrets or variables reach it.
- Issues are enabled, for [the need issues](#the-need-issues). GitHub turns them off on a new fork. The guard allows them: an issue isn't Actions, and neither `ci.yml` nor `release.yml` runs on an `issues` event (checked by hand; the guard doesn't read triggers), while every other workflow stays disabled.

What runs there is the workflow text of the commit it runs on: `release.yml` still raises its token to `contents: write` and `packages: write` on the fork, which reach the fork alone, and the fork holds nothing else. The triggers of the active workflows on the fork are:
- `ci.yml`: a PR into any of the fork's branches, a push to its `main`, and a weekly schedule, which runs CI on the fork's `main`, the subject's code as forked, with the read-only token. A PR into the fork from someone else's fork runs CI with the PR's own workflow text, read-only and without secrets; the fork's "Approval for running fork pull request workflows from contributors" is GitHub's default, first-time contributors.
- `release.yml`: a `v*` tag pushed to the fork, and a dispatch.

Apply it per fork in four steps. First, the token settings and SHA pinning, with Actions enabled:

```bash
scripts/with-github-token.py --with machine bash -c '
  export GH_TOKEN="$SDLC_MACHINE_TOKEN"
  fork=alanta-factory/azure-egress-proxy
  gh api -X PUT "repos/$fork/actions/permissions/workflow" \
    -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false
  gh api -X PUT "repos/$fork/actions/permissions" -F enabled=true -F sha_pinning_required=true'
```

Second, register the fork's workflows. Until they are registered, the fork lists no workflows, none can be disabled, and none runs. Enabling Actions again or pushing another branch doesn't register them. GitHub registers them on a push to the default branch, when the default branch changes, or when the owner accepts them in the browser ("I understand my workflows, go ahead and enable them" on the Actions tab). A fork whose Actions were enabled through the API doesn't show that banner. This step makes a branch at `main`'s commit the default branch for a moment, which registers them without writing `main`. It is for a fork that lists no workflows yet:

```bash
scripts/with-github-token.py --with machine bash -c '
  export GH_TOKEN="$SDLC_MACHINE_TOKEN"
  fork=alanta-factory/azure-egress-proxy
  set -euo pipefail
  main=$(gh api "repos/$fork/commits/main" --jq .sha)
  trap "gh api -X PATCH \"repos/\$fork\" -f default_branch=main --jq .default_branch; gh api -X DELETE \"repos/\$fork/git/refs/heads/register-workflows\" || true" EXIT
  gh api -X POST "repos/$fork/git/refs" -f ref=refs/heads/register-workflows -f sha="$main" --jq .ref
  gh api -X PATCH "repos/$fork" -f default_branch=register-workflows --jq .default_branch
  for i in $(seq 1 30); do
    n=$(gh api "repos/$fork/actions/workflows" --jq .total_count)
    [ "${n:-0}" -gt 0 ] && break
    sleep 5
  done
  gh api "repos/$fork/actions/workflows" --paginate --jq ".workflows[] | [.path, .state] | @tsv"
  [ "${n:-0}" -gt 0 ] || { echo "workflows not registered; run this step again" >&2; exit 1; }'
```

On exit it switches the default branch back to `main` and deletes the branch. Registering makes every workflow active, so do the third step straight after.

Fourth, enable issues, which the machine account may do on its own fork with the scope it has (`repo`):

```bash
scripts/with-github-token.py --with machine bash -c '
  export GH_TOKEN="$SDLC_MACHINE_TOKEN"
  for fork in alanta-factory/azure-egress-proxy alanta-factory/azure-egress-proxy-scratch; do
    gh api -X PATCH "repos/$fork" -F has_issues=true --jq .has_issues
  done'
```

It prints `true` for each. A run doesn't change the setting: with issues off, listing the fork's issues fails, and the record says the need issues weren't done.

A workflow that reaches the fork's `main` later, such as when the maintainer syncs it, registers as active too, and a `push` trigger it has can run on that same push, in the seconds before the third step can disable it. So check what a sync brings in before it, and run the third step and the read-back straight after.

To tell whether an active workflow such as `ci.yml` is registered, dispatch it on a ref that doesn't exist. GitHub answers 404 `Not Found` when the workflow isn't registered, and 422 `No ref found for: ...` when it is. The ref must not exist: on a ref that does, a dispatch of `release.yml` would start a run.

```bash
scripts/with-github-token.py --with machine bash -c '
  export GH_TOKEN="$SDLC_MACHINE_TOKEN"
  fork=alanta-factory/azure-egress-proxy
  gh api -X POST "repos/$fork/actions/workflows/ci.yml/dispatches" -f ref=no-such-ref'
```

Third, disable every workflow but `ci.yml` and `release.yml`. GitHub registers a workflow some seconds after it reaches the fork's `main`, so a disable straight after a sync can miss one that isn't listed yet. This was seen on the scratch fork: right after a sync, the step disabled nothing and `images.yml` was listed as active; run again a minute later, it disabled it. So the step first waits until every workflow file on the fork's `main` is listed, and fails if one isn't within two and a half minutes:

```bash
scripts/with-github-token.py --with machine bash -c '
  export GH_TOKEN="$SDLC_MACHINE_TOKEN"
  fork=alanta-factory/azure-egress-proxy
  set -euo pipefail
  files=$(gh api "repos/$fork/contents/.github/workflows?ref=main" \
    --jq ".[] | select(.type == \"file\") | .path | select(test(\"\\\\.ya?ml$\"))")
  for i in $(seq 1 30); do
    listed=$(gh api "repos/$fork/actions/workflows" --paginate --jq ".workflows[].path")
    missing=$(comm -23 <(sort <<<"$files") <(sort <<<"$listed"))
    [ -z "$missing" ] && break
    sleep 5
  done
  [ -z "$missing" ] || { echo "not registered yet: $missing; run this step again" >&2; exit 1; }
  paths=$(gh api "repos/$fork/actions/workflows" --paginate \
    --jq ".workflows[] | select(.state == \"active\") | .path")
  for path in $paths; do
    case "$path" in
      .github/workflows/ci.yml|.github/workflows/release.yml) ;;
      *) echo "disabling $path"; gh api -X PUT "repos/$fork/actions/workflows/${path##*/}/disable" ;;
    esac
  done'
```

For the scratch repository, set `fork=alanta-factory/azure-egress-proxy-scratch` in each step. The scratch repository has `ci.yml` from the subject; [alanta/azure-egress-proxy-scratch#29](https://github.com/alanta/azure-egress-proxy-scratch/pull/29) adds `release.yml` and `images.yml`, and it has none of the others. A dry run there needs `release.yml` on the fork's `main`. Once #29 has merged, sync the fork's `main` as the machine account, then run the third step and the read-back:

```bash
scripts/with-github-token.py --with machine bash -c '
  export GH_TOKEN="$SDLC_MACHINE_TOKEN"
  gh api -X POST repos/alanta-factory/azure-egress-proxy-scratch/merge-upstream -f branch=main'
```

Then read every setting back:

```bash
scripts/with-github-token.py --with machine bash -c '
  export GH_TOKEN="$SDLC_MACHINE_TOKEN"
  fork=alanta-factory/azure-egress-proxy
  echo "default branch, owner, issues: $(gh api "repos/$fork" --jq "[.default_branch, .owner.type, .has_issues] | @tsv")"
  gh api "repos/$fork/actions/permissions"; echo
  gh api "repos/$fork/actions/permissions/workflow"; echo
  gh api "repos/$fork/actions/permissions/fork-pr-contributor-approval"; echo
  gh api "repos/$fork/actions/workflows" --paginate --jq ".workflows[] | [.path, .state] | @tsv"
  for what in actions/secrets actions/variables environments dependabot/secrets; do
    echo "$what: $(gh api "repos/$fork/$what" --jq .total_count)"
  done
  gh run list -R "$fork" -L 5'
```

The guard holds when the default branch is `main` and the owner a `User` (issues `true` for the need issues); the first answer has `"enabled":true` and `"sha_pinning_required":true`; the second `"default_workflow_permissions":"read"` and `"can_approve_pull_request_reviews":false`; the list has `ci.yml` and `release.yml` (where the fork's `main` has it) as `active`, and every other workflow, `images.yml` included, as not active (`disabled_manually` after the third step). Any other workflow still `active` means the guard doesn't hold: run the third step again, and check the run list for a run of it; and each count is 0. An empty list means the workflows aren't registered yet (the second step). The third answer, `"approval_policy":"first_time_contributors"`, is GitHub's default for PRs from other forks; it is read back to see that it is unchanged, and a run doesn't check it. The run list shows whether anything ran. A secret, variable or environment that shows up was put there by hand: find out why before removing it.

A workflow the subject adds reaches the fork in the integration before it reaches the fork's `main`, so GitHub doesn't list it, and the run pushes nothing (a `permissions` escalation names the file). Check what the workflow does, sync the fork's `main` as above, and run the third step and the read-back.

## Running it

```bash
SDLC_CONTAINER_RUNTIME=podman scripts/with-github-token.py --with machine,claude \
  uv run sdlc prepare --repo alanta/azure-egress-proxy --ref main \
  --trial-policy policies/azure-egress-proxy.renovate.json5 \
  --trial-verify policies/azure-egress-proxy.verify.json5 \
  --fork-account alanta-factory --max-agent-units 20 --out runs
```

The options are those of the scan (`--repo`, `--ref`, `--trial-policy`, `--out`; see [running-a-scan.md](running-a-scan.md#inputs)), and:

| Option | Meaning |
|---|---|
| `--fork-account` | The machine account that owns the fork (default `$SDLC_FORK_ACCOUNT`, else `alanta-factory`). |
| `--trial-verify FILE` | The verification policy to use instead of the subject's `.github/update-verify.json5` at the scanned commit. See [the verification policy](#verification). |
| `--max-agent-units N` | Give the agent at most N units this run, in the selection's order (default 2). `0` keeps the agent out of the run, also for [the comment on breaking updates](#the-stages-of-a-release). See [the agent and its cap](#the-agent-and-its-cap). |
| `--agent-unit NAME` | Give the agent only this unit; repeat for more. |
| `--date YYYY-MM-DD` | Select as on this date instead of the scan's. The record names the date used. See [the scratch repository](#trying-it-on-the-scratch-repository). |
| `--follow` | Wait on each stage GitHub runs and carry on, until the release PR's CI on the subject is known. See [the stages of a release](#the-stages-of-a-release). |
| `--follow-timeout MINUTES` | How long `--follow` waits in all (default 90). |
| `--no-status-issue` | Read and write no issue: neither [the status issue](#the-status-issue) nor [the need issues](#the-need-issues). The record says they were skipped. |

A run takes minutes per unit, more with the agent, and the first run pulls and builds images. **Without `--follow`, a run does one stage and stops**: it doesn't wait for CI. Run it again when the stage it started has finished, until the report says what you wait for no longer (see [the stages of a release](#the-stages-of-a-release)).

### Trying it on the scratch repository

```bash
SDLC_CONTAINER_RUNTIME=podman scripts/with-github-token.py --with machine,claude \
  uv run sdlc prepare --repo alanta/azure-egress-proxy-scratch --ref main \
  --trial-policy policies/azure-egress-proxy.renovate.json5 \
  --trial-verify policies/azure-egress-proxy.verify.json5 \
  --fork-account alanta-factory --max-agent-units 0 --out runs
```

The scratch repository is a copy of the subject, so the subject's trial policies apply to it as they are. `--max-agent-units 0` keeps the agent out: units that need it are recorded as `deferred`, the comment on breaking updates only links the release notes, and the run costs nothing beyond the machine. Drop it to try the agent too.

`--date` is for the scratch repository: batch units (the policy's groups of routine updates) are selected only in days 1 to 7 of a month, so add `--date YYYY-MM-DD` with a date inside that window to see them selected. Release ages are still measured against the earlier of the two dates, so the option never makes a release old enough sooner. On the subject, don't pass it.

The scratch repository and its fork are not clean: earlier runs may have left `sdlc/*` branches, markers and release PRs there, and a run reuses them. To start over, delete the `sdlc/*` branches on the fork and give the scratch repository a new commit, such as a refresh from the subject. Closing the release PR alone doesn't start over: a release PR closed without merging counts as the maintainer's no, and no new one opens while the tip holds the same units for the same targets.

## Running it on GitHub Actions

The workflow [`.github/workflows/factory.yml`](../.github/workflows/factory.yml) in this repository runs the prepare of [Running it](#running-it) on a GitHub-hosted runner, with `--follow`, the agent capped at 20 units and the output in `runs/`. A runner is a fresh VM for each run, and the run's tokens are the three secrets of the environment `factory`.

### When it runs

Daily at 04:23 UTC, on `alanta/azure-egress-proxy`. It runs daily because neither the trial policy nor the subject states an update window. Selection picks security and lifecycle work on every run and batch work only on days 1 to 7 of the month, so a daily prepare prepares a security fix within a day and gives the batch window seven tries. The minute is off the hour because GitHub delays schedules at the top of the hour.

Start one by hand with the inputs `repository` (the subject or the scratch repository) and `max-agent-units` (`0` keeps the agent out; the default is 20):

```bash
gh workflow run factory.yml --repo alanta/azure-egress-proxy-sdlc \
  -f repository=alanta/azure-egress-proxy-scratch -f max-agent-units=0
```

Only one run per subject works at a time: the workflow's concurrency group is named after the subject, and a second run waits. A run that waits on the subject's CI is never cancelled, so a new run waits for it to finish. At most one run waits: a newer one replaces it, so a dispatched run that is still waiting gives way to the next scheduled run. This holds for the workflow only. From now on, run a prepare from the laptop against the scratch repository alone, so that the subject is prepared by one place.

GitHub disables a scheduled workflow in a public repository after 60 days without activity in it; enable it again under Actions, Factory.

### Setting it up

Once, as an administrator of this repository.

The tokens are in the environment `factory` and not in plain repository secrets. A repository secret reaches every workflow in the repository, including one on a branch that an agent pushed here. An environment limited to `main` reaches only workflows on `main`, which changes only through a reviewed PR. It has no required reviewers, because the daily run has to start without anyone.

```bash
gh api -X PUT repos/alanta/azure-egress-proxy-sdlc/environments/factory \
  -F 'deployment_branch_policy[protected_branches]=false' \
  -F 'deployment_branch_policy[custom_branch_policies]=true'
gh api -X POST repos/alanta/azure-egress-proxy-sdlc/environments/factory/deployment-branch-policies \
  -f name=main -f type=branch
```

Without the CLI: Settings, Environments, New environment `factory`, then Deployment branches and tags, Selected branches and tags, add the branch rule `main`. Leave Required reviewers off.

The secrets, with the tokens of [Before you start](#before-you-start):

| Secret | Value |
|---|---|
| `SDLC_GITHUB_TOKEN` | A fine-grained personal access token, read-only, limited to `alanta/azure-egress-proxy` and `alanta/azure-egress-proxy-scratch`, with the permissions Metadata, Contents, Dependabot alerts and Actions, all read. |
| `SDLC_MACHINE_TOKEN` | The classic personal access token of `alanta-factory` with the scopes `repo` and `workflow`. |
| `SDLC_CLAUDE_TOKEN` | A Claude Code OAuth token from `claude setup-token`. |

Set each one with the value read from standard input, so that it is neither in the shell history nor in a command line. `gh` prompts for the value when it isn't piped in; paste it and end with Ctrl-D:

```bash
for name in SDLC_GITHUB_TOKEN SDLC_MACHINE_TOKEN SDLC_CLAUDE_TOKEN; do
  gh secret set --env factory "$name" --repo alanta/azure-egress-proxy-sdlc
done
gh secret list --env factory --repo alanta/azure-egress-proxy-sdlc
```

### Finding a run and its output

```bash
gh run list -w factory.yml --repo alanta/azure-egress-proxy-sdlc
gh run view <id> --web --repo alanta/azure-egress-proxy-sdlc
gh run download <id> --repo alanta/azure-egress-proxy-sdlc
```

The run's page shows the last `prepare.md`, and folded below it the report of each earlier pass and each agent log, also when the prepare failed. It is filled in when the run ends. GitHub allows 1 MiB there, so a long report can lose its end and a long log its start; the page says so, and the artifact has all of it. A run that stopped before it wrote a report or an agent log shows nothing.

The artifact is the run directory, named `<owner>-<repository>-<run id>-<attempt>`, and is kept for 90 days. Its files are those of [What a run writes](#what-a-run-writes). The job's log shows the progress lines of [What the terminal shows](#what-the-terminal-shows).

### A failed search for token values

Before anything is uploaded or shown on the run's page, the step "Search the run directory for token values" runs `scripts/ci/check-no-secrets.py` over `runs/` with the three secrets. It fails when a file held the value of a token, and also when something could not be searched. Either way **nothing was uploaded or shown on the run's page**, and the job's log names the file and the token, never the value.

If a file held a token value, revoke the token it names and replace it as in [Setting it up](#setting-it-up). The runner is gone after the run, so the file can't be looked at afterwards. To find out how the value got there, run the same prepare locally, against the scratch repository where that is enough. If something could not be searched, the log says what; fix that and run again.

## How a run works

**Order.** Selection orders the units by their most urgent reason (security, then lifecycle, then batch), then by name. Security and lifecycle updates of one module are one unit, named after the module (such as `go-proxy`). The scan's "would prepare" shows each unit's position.

**Merged units.** A unit whose update reached the subject's `main` is no longer selected, since the scan sees the new `main`. A run after a merge therefore starts from the new `main`: the integration is rebuilt on it, and the merged units are gone from it.

**The integration branch.** The machine account's fork holds `sdlc/integration`: the scanned commit with each unit's change on top, in order. Each unit is made on the state below it, checked against that state, and verified. The deterministic applier tries every unit first. A breaking unit goes to the agent when the applier has no plan for it or its attempt failed. One exception: after a failed attempt, a unit with a target that only a NuGet lock file names stops there, since the agent can't reach that target either; it leaves no marker, so the next run tries again. A unit that passes joins; one that doesn't is [left out](#leaving-a-unit-out) and the next unit builds without it. The branch's commits carry trailers, and a *group* is the consecutive commits of one unit. When `main` has not moved, a group that still matches the unit's targets is *kept* as it is; when `main` moved, the groups are *carried* (cherry-picked and checked again) rather than redone by the agent. A branch that can't be read is rebuilt from the scanned commit. The report's "Integration" section lists the groups from the scanned commit up, and says whether the branch was found `absent`, built on the same scanned commit, built on an earlier one, or unreadable.

**The check** re-reads the dependencies of the changed tree: every target must be reached and nothing else may change, except what the targets derive. When the applier raises a module's `go` directive, the other declarations of that Go line (the `golang` image, `go-version` in workflows) move too, as *derived targets*, which the check works out on its own.

### Verification

Each change is built in the sandbox, with no credential, before it joins: for Go `go mod tidy -diff`, `go build` and `go vet` per changed module; for .NET `dotnet restore --locked-mode` and `dotnet build` per changed solution; and the subject's own fast checks. The subject declares those in `.github/update-verify.json5` (JSON5: `checks`, each with `name`, `run` as an argument list, `paths` as globs and optionally `directory`), read from the scanned commit, never from the branch. `--trial-verify` supplies a copy until the subject adopts one: [`policies/azure-egress-proxy.verify.json5`](../policies/azure-egress-proxy.verify.json5) declares `scripts/ci/check-go-toolchain.py`. The report names the result of each command; a failed one shows the end of its output (untrusted, never in a PR). The record names the `go version` each module was verified with: the code sets the exact Go release the check accepted, and never `GOTOOLCHAIN=auto`.

### Leaving a unit out

A unit whose check or verification definitely fails gets one repair by the agent, before it joins. If that fails too, the unit is left out with its outcome, an empty marker commit is pushed to `sdlc/<unit>` with the reason, and later runs for the same scanned commit, targets and reasons record it as `already_attempted` without spending anything. A new scanned commit or new targets clear it. A failure that may be transient leaves no marker, so the next run tries again.

### The stages of a release

Everything below runs on the fork, under [the guard](#the-fork-guard).

1. **CI.** A PR inside the fork, from `sdlc/integration` into `sdlc/base` (the scanned commit), runs the subject's `ci.yml` on it. The run reads the check runs of the tip. Failed checks are compared with the CI of the scanned commit on the subject: `pre_existing` (also failed there), `new`, or `base_unknown` (such as a job skipped there), and *readable* (a GitHub Actions check) or *unreadable* (another app's).
2. **The integration repair.** If a readable failed check isn't `pre_existing`, the agent gets one repair of the whole integration, as a group of its own (`integration`).
3. **The search.** If CI still fails on new checks, the run finds the first unit whose addition fails them by moving `sdlc/trial` to a prefix of the branch and reading its CI, halving the range each run (about log2 n runs). That unit is left out as `ci_failed`, with a marker naming the checks, and the branch is rebuilt without it. A flaky check can blame the wrong unit; it is tried again once `main` moves. A failure `main` already has and no unit fixes blocks the release and is listed under "Needs the maintainer".
4. **The release dry run.** With CI green, the run dispatches the subject's `release.yml` on `sdlc/integration` as a snapshot build, which publishes nothing outside the fork. The report says which outputs it built.
5. **Releasable.** The branch is releasable when it has at least one unit, every check on its tip is complete and none failed, the dry run succeeded, and no unit in it is held or closed by the maintainer. "Releasable" in the report lists what it waits for when it isn't.
6. **The release PR.** A releasable tip is pushed to `sdlc/release`, and one PR is opened (ready for review, not a draft) or updated from it into the subject's `main`. The run never approves or merges it. It is titled `⬆️ Update <package> to <version>`, with `and <n> more`; its body opens with "Needs review" reasons (breaking changes, the agent's changes, Go directive raises, pseudo-version targets and paths the diff policy flags), then each unit with its evidence, "Review: supply chain" for modules added transitively, the validation, what was left out and what is held. While the branch isn't releasable the open release PR stays as it was, at the last releasable commit. The run reads the PR's own CI on the subject and records it, with failed checks compared against `main`'s CI.

Each stage waits for GitHub. Without `--follow` that takes several runs: the first builds the branch and opens the PR inside the fork; a later one reads CI and dispatches the dry run; a later one opens the release PR; the next ones keep it. A run that finds nothing to change pushes nothing and, once the release PR has its comment, spends nothing.

**One followed run replaces those runs.** With `--follow`, the run makes its pass again every 2 minutes, on the same checkout and scan, while a stage waits: a pass that finds the integration on the fork keeps its groups, so waiting builds nothing again and spends nothing. Each pass confirms the fork's guard again; the agent's cap and `--max-agent-units` count over the whole run. It stops when:

- the release PR is opened, updated or kept holding the integration's tip, and its CI on the subject passed, failed or can't be read, or awaits [approval](#the-first-run-approval) (`release_pr`);
- a stage failed or can't be read (`failed`, `unknown`), such as CI that failed on the fork after its repair; CI with no check runs 10 minutes after a pass first saw it, on the fork or on the release PR, counts as unknown;
- an unexpected error stopped a unit or the release PR (`unexpected`, and the run fails);
- nothing waits and there is no release PR (`nothing_to_release`);
- `--follow-timeout` passes with a stage still waiting (`time_limit`): run it again later to read it.

Each pass writes its own record as it ends, `prepare.pass-<n>.json` and `.md`, as a run without `--follow` writes its one: that pass's units, agent steps and spending. The last is also `prepare.json` and `prepare.md`, whose report names the earlier passes' records. Each record's `follow` says which pass it is, what the next pass waits for or why the run stopped and on which stage, how long the run had taken, and what it had spent on the agent so far against its cap.

**The comment on breaking updates.** When the release PR holds breaking updates, the run keeps one comment on it that says what they change. For each, it collects the release notes from nuget.org and GitHub, and an agent that can only read files says what matters to the subject and what to test. Each section links the notes, and says when there are none, when they couldn't be read or when some were left out.

- The agent wrote the points, so they may be incomplete or wrong. They change nothing else: the update still needs your review.
- The comment is written once for the same updates and targets, and replaced when those change. A section without points, because a read failed, the budget was spent or the run kept the agent out, isn't tried again either. **Delete the comment to get a new one** from the next run.
- It is written last, from what the repairs left of [the agent's budget](#the-agent-and-its-cap), and a run reads the notes of an update at most once.
- Posting it takes the same permission as opening the PR ("Pull requests: write" for a fine-grained token), which the machine token's `repo` scope includes.
- When it can't be written, the release PR stays as it is and the run doesn't fail. "Release PR" in the report says why. The next run tries again: it reads the notes and pays for the agent again.

**Declining.** Close the release PR without merging to decline its units for their targets: while the releasable tip holds the same units for the same targets, no new release PR is opened. Reopen it to take it back. The run closes a release PR itself, with a comment, only when the integration isn't releasable and none of its units is still selected (for instance because their updates reached `main` another way).

**GitHub may hold the subject's CI of a first-time contributor** until the owner approves it ([the first-run approval](#the-first-run-approval)).

### The agent and its cap

The agent applies breaking units that the applier didn't make, repairs a unit whose change fails its check or verification, repairs the integration, and reads the release notes for [the comment on breaking updates](#the-stages-of-a-release); each costs money. Agent spending is capped at **$5 per run**, with at most **$1.50 per agent step** within it. A step starts only when at least $0.50 is left, and its budget is the smaller of $1.50 and what is left. Once no step can start, units that need the agent are `deferred` (without a marker), as is a repair of the integration, and the run goes on with the rest; a step whose cost can't be read makes spending unknown and stops further steps. You are told in [one issue](#the-need-issues). `--max-agent-units` and `--agent-unit` bound it by units, and count only when the agent starts, so a unit the applier makes uses none; the agent's apply and repair of a unit count as two. Above 0 they don't bound the reading of release notes, one step per breaking update in the release PR: only the budget does. `--max-agent-units 0` starts no agent for that either. The report's "Agent spending" shows what was spent.

### Following the agent

Each agent run writes a readable log in the run directory, `logs/<unit>-<role>.log` (`apply`, `repair`, `integration-repair` for the integration's repair, or `notes` for reading release notes; a numeric suffix when one exists already). The progress line that starts the agent names it:

```
12:04:34Z lifecycle-go-1.25: agent applying golang 1.25-alpine to 1.27-alpine; log logs/lifecycle-go-1.25-apply.log
```

Follow it from another terminal while the agent works:

```bash
tail -f runs/alanta/azure-egress-proxy/<commit>/<UTC time>/logs/lifecycle-go-1.25-apply.log
```

It shows the session's start and model, the agent's text, each tool call with a short form of its input (the command for `Bash`, the path for `Read`, `Edit` and `Write`), the first 2,000 characters of each tool result and how many were left out (and every line cut at 300 characters), thinking as its length only, the container's standard error, and the result's subtype, turns and cost. Each token's value is `[redacted]` and escapes and invisible characters are removed; the file stops at 20 MB with a `[cut at 20 MB]` line. The record names the log with the agent's step (`log`) and counts its tool calls by name (`tool_calls`); the count decides nothing.

**Publish an agent log only through the hosted run.** The log holds the agent's own text and the subject's files and CI output. The hosted run publishes it in its artifact and on [the run's page](#finding-a-run-and-its-output), which are public like this repository, by the maintainer's decision ([ADR-0005](adr/ADR-0005-host-the-factory-on-github-actions.md)), and only after [the search for token values](#a-failed-search-for-token-values). That search finds a token value written out in full; it can't catch an encoded or split token. So don't put a log from a local run in an issue, a PR, a gist or a chat. Nothing of the factory reads it back.

### Escalations

Four things need the maintainer ([ADR-0003](adr/ADR-0003-escalation-policy.md)): three escalations, and the agent's budget, which is only [a notice](#the-need-issues). The factory decides the rest and records why. Deterministic code raises escalations from facts, never from agent or upstream text, and the report lists them under "Needs the maintainer":

| Category | Raised when | What happens | To resolve |
|---|---|---|---|
| `supply_chain` | the sandbox's proxy refused a host during a unit's agent step or verification | The unit is held out of the release, with a marker. | To allow the host, add it to [the allowlist](../src/sdlc/containers/proxy/allowlist) in this repository through a PR. Then retry as for [a stuck unit](#the-need-issues): the marker doesn't see the allowlist. |
| `permissions` | the fork's guard isn't met, or a setting or the token's scopes can't be read | Nothing more is pushed this run. | Fix the fork's setting or the token's scopes. |
| `review` | a unit is breaking, the agent changed code, a Go directive was raised, a target is a pseudo-version, the diff policy flags a path, or modules were added transitively | The unit stays in the release; the release PR's body opens with the reasons. | Review the release PR, then merge or close it. |

You resolve an item outside the factory, and the next run sees it.

### What the terminal shows

Standard output has the run's result. The scan's output first (its record and report paths, and a summary). Then, when the run ends, one line per unit, `<unit>: <outcome>`, what came of [the status issue](#the-status-issue) and [the need issues](#the-need-issues), and the two paths:

```
status issue: updated: https://github.com/alanta/azure-egress-proxy/issues/<n>
need issues: 1 opened, 2 open
prepare record: runs/<owner>/<name>/<commit>/<UTC time>/prepare.json
prepare report: runs/<owner>/<name>/<commit>/<UTC time>/prepare.md
```

A followed run prints these once, for its last pass. A run that an error stops prints neither: its units' outcomes are among the progress lines below.

Standard error shows what the run is doing, a line per step as it starts, with the time in UTC and the unit when there is one:

```
12:04:31Z confirming the fork and its guard
12:04:33Z lifecycle-go-1.25: deciding from the branch
12:04:34Z lifecycle-go-1.25: applying golang 1.25-alpine to 1.27-alpine
12:04:34Z lifecycle-go-1.25: the applier didn't make the change: no_applier_yet: dockerfile:proxy/Dockerfile:golang is pinned by digest on its line
12:04:34Z lifecycle-go-1.25: agent applying golang 1.25-alpine to 1.27-alpine; log logs/lifecycle-go-1.25-apply.log
12:09:52Z lifecycle-go-1.25: checking
12:09:55Z lifecycle-go-1.25: verifying
12:11:20Z lifecycle-go-1.25: integrated
12:11:21Z pushing sdlc/base
12:11:22Z pushing sdlc/integration
12:11:24Z reading CI on the fork
12:11:25Z reading the release PR and its CI on the subject
12:11:26Z waiting 120s for ci (pending); pass 2
```

The applier's lines say `applying`. When it doesn't make a breaking unit's change, `the applier didn't make the change` gives its outcome and why, before the agent starts or the unit is deferred. A repair's lines say `agent repairing`, a group carried onto a new scanned commit `carrying its group onto the state so far`, and the dry run's dispatch `dispatching the release dry run`; a unit with several targets is named by their count and the first two. With `--follow`, each pass starts with `pass <n>`, each wait says what it waits for and which pass comes next, and the last line says why the run stopped and on which stage (`stopped: release_pr on release_ci`). Each pass's record paths are among these lines.

The same lines go to `progress.log` in the run directory as they are printed, so a run can be followed from another terminal:

```bash
tail -f "$(ls -d runs/alanta/azure-egress-proxy/*/* | sort -t/ -k5 | tail -1)/progress.log"
```

Every line has each token's value replaced by `[redacted]`, escape sequences and invisible characters removed and control characters made a space, since names and versions come from upstream; a line is cut at 300 characters.

The run directory is `<out>/<owner>/<name>/<commit>/<UTC time>/`, with the time as `YYYYMMDDTHHMMSSZ`. To find the newest run of the subject:

```bash
ls -d runs/alanta/azure-egress-proxy/*/* | sort -t/ -k5 | tail -1   # for the scratch repository, use azure-egress-proxy-scratch
```

(`sort` on the time, as the commits differ.) Runs without a prepare (a scan alone) are there too: check that the directory holds `prepare.json`.

Exit codes: 0 when both files were written and no unit was stopped by an unexpected error. 1 for everything else, each with an `error:` line on stderr: a missing token or a bad `--fork-account` (nothing scanned), a scan that failed, an error before the first unit was reached (nothing written), a record that fails its schema (`prepare.invalid.json`), files that couldn't be written, and a run where an unexpected error stopped a unit or the run. Usage errors in the options exit 2, with argparse's message.

### The status issue

At the end of each run, once, after the last pass of a followed run, the machine account keeps one issue on the subject current: the status issue, titled "Factory status". It says when the factory last ran and on which commit, where the release PR stands (its link, what the run did with it and its CI, or what the integration waits for when there is none), what needs the maintainer, and each unit's outcome. A scratch run keeps the scratch repository's own status issue.

- **The account.** A run writes the issue only once it has confirmed that the machine token is the fork account's (`fork.commit_identity` in the record), as an issue opened by another account wouldn't be found again; otherwise it is `not_done`.
- **Which issue.** The issue on the subject that the machine account opened and whose body starts with the hidden marker `<!-- sdlc-status-issue -->`. An issue by anyone else, or a PR, never counts, whatever it holds. Every page of the account's issues is read first; when one can't be, nothing is written (`not_done`), as "none found" might not be true and would make a duplicate. With several, the highest number decides.
- **What a run does.** None found: it opens one (`opened`). Open: it replaces the body when it differs (`updated`), else `unchanged`. Closed: it leaves it closed and opens none (`left_closed`); reopen it to resume the updates.
- **What it shows.** What needs the maintainer lists the escalations, the release PR's CI awaiting approval, each stuck unit and the updates waiting for the agent's budget; each links its [need issue](#the-need-issues) on the fork when it has one. The units to review are one line at the end with their number, which links the release PR once that holds this run's integration. Only enumerated fields of the prepare record, each as fixed text, with names neutralised as in a PR body, so that no name mentions anyone or references anything; the release PR is linked. A guard setting is named only when the guard uses that name, and a workflow's as "a workflow on the fork", since its name is a path. No detail, reason, evidence or error, no cost, host or path. Past GitHub's size limit, unit rows are cut from the end, and the body says how many; the needs stay whole.
- **The record and the terminal.** `status_issue` in `prepare.json` says what was done, with the issue's number, and why for `not_done` and `failed`; standard output prints it. A failure changes no unit's outcome and not the exit code. A record that fails its schema writes no issue. `--no-status-issue` reads and writes none (`skipped`).

### The need issues

Editing the status issue notifies no one. So an issue on the machine account's fork (`alanta-factory/azure-egress-proxy`, or the scratch fork for the scratch repository) mentions the maintainer, `@alanta`, and GitHub notifies them: one for each need that blocks until you act, and one for updates waiting for the agent's budget. A held unit isn't also stuck: its escalation is its need. A review escalation gets no issue: the release PR lists it under "Needs review", and the status issue counts it. Issues must be enabled on the fork ([the fork guard](#the-fork-guard), fourth step).

| Category | Opened for | Closing it yourself silences |
|---|---|---|
| `stuck` | a unit left out by a failure whose marker, pushed by this run or found, stops later runs from trying it again | that unit with those versions |
| `supply_chain` | a unit held for a refused host | the unit's name, also for later refused hosts |
| `permissions` | a guard setting that stops every push | that setting, also if it breaks again after a fix |
| `approval` | the release PR's CI [awaiting approval](#the-first-run-approval) | that PR |
| `spending` | the updates, and the integration's repair, that wait because [the agent's budget](#the-agent-and-its-cap) kept the agent from them: too little left, or a cost that couldn't be read. One issue per run for all of them; `--agent-unit` and `--max-agent-units` don't raise it. It isn't an escalation and holds nothing: the next run tries again. | exactly that set of updates with their targets |

- **Which need.** An issue's body starts with the hidden marker `<!-- sdlc-need: <category> <key> -->`. The key is a hash of the category and what the need concerns: a unit, a guard setting, the release PR's number, a stuck unit with its targets, or the waiting updates with their targets. So a failure with other targets is a new need. Only the machine account's issues count.
- **What a run does**, going by the last issue with a need's key:
  - Opens one when there is none, or the factory closed it (`opened`).
  - Leaves an open one as it is (`open`).
  - Respects a close by anyone else: none is opened again, though the status issue still lists the need (`closed_by_maintainer`).
  - Closes an open one whose need is gone or is only a review (`closed`), and the older of two with one key.
  - Leaves an issue `open` when it can't tell whether the need is gone:
    - a held unit that is now `deferred`, `verify_unknown` or `refusals_unknown`;
    - a stuck unit with one of those outcomes, that failed again for the same targets without its marker being pushed, or that was left alone for a closed PR whose closer or targets couldn't be read;
    - approval, when the release PR's CI wasn't read;
    - the budget, when no work waits for it, but a unit has one of those three outcomes or was left alone for such a closed PR, or the integration's repair is deferred for another reason, or whether the integration needs a repair isn't known: its CI is neither passed nor failed, or it failed, no repair was tried, and whether a search is under way couldn't be read.
- **Closing one yourself.** On the fork, only the machine account and its collaborators can close an issue. The maintainer has write access on both forks (a personal account can't grant triage). To grant it, the machine account invites them in the fork's Settings, Collaborators, "Add people", and they accept.
- **What it says.** What is at stake, why and what you can do, with links to [the run's page](#finding-a-run-and-its-output), the run's files and where to act. Only fixed text and a few values of the run's records reach it, neutralised: names, versions, advisory ids, guard settings, PR numbers, amounts and addresses. No evidence, and no text of the agent, a tool or upstream.
- **What it can't tell.** It doesn't name a refused host (the run's page does), or say whether a setting is wrong or couldn't be read. For an earlier run's attempt it has no link to that run, and outside GitHub Actions there is no page to link. An open issue isn't updated, so it keeps its first reason and link; the status issue and the latest run are current.
- **A stuck unit.** To retry before `main` changes, delete the branch `sdlc/<unit>` on the fork, then [start a run](#when-it-runs). The factory closes the issue when the unit joins, is no longer selected, has other targets, or is left alone because the maintainer closed its PR.
- **When it can't.** Every page of the fork's issues, and who closed a need's last issue, are read before anything is written. When one can't be read, such as with issues off on the fork, nothing is opened or closed (`not_done`). A write that fails stops the rest (`failed`), and the needs done so far are recorded. `needs` in `prepare.json` lists each need's key, category, issue and action.

## The first-run approval

GitHub holds the CI of a PR from a fork until the subject's owner approves it, for an account that hasn't contributed before. For the release PR, its CI on the subject then shows as pending, with a reason that starts "CI awaits approval". Approve the runs on the PR's page ("Approve and run"), and run the prepare again: it reads the results then. How much needs approval is set under the subject's Settings, Actions, General, "Approval for running fork pull request workflows from contributors". The CI on the fork needs no approval.

## What a run writes

Beside the scan's record, in its run directory:

```
prepare.json   the data, validated against `src/sdlc/schemas/prepare-record.json`
prepare.md     the report, rendered from prepare.json
prepare.pass-<n>.json, .md
               with --follow, each pass's record and report; the last is also prepare.json
progress.log   each step as it started, the lines standard error showed
```

Nothing is written when an error stops the run before the first unit is reached; a scan that selected no unit does write a record, with no units. When an error stops the run part-way, the units not reached are recorded as stopped. When an error stops a followed run in a later pass, the earlier passes' records stay, and `prepare.json` isn't written.

## Reading `prepare.md`

- **Summary:** how many units were selected, and a count per outcome, in the words of the table under "What to do with each outcome" (for example "left out, verification failed" is `verify_failed`, "left out, CI failed" is `ci_failed`). The header names the verification policy used (the trial file or the subject's) and the date used; the agent's steps under the units show whether it was given any, so `--max-agent-units 0` can be told from the report.
- **Integration:** where the run stands. Read it first.
  - *Branch*, *Tip* and the scanned commit; how the branch was found (`built on an earlier scanned commit` means `main` moved and the branch was rebuilt);
  - *Guard*: passed, or the settings that differ;
  - *Push*: whether the integration was pushed or left as it was;
  - *Groups*: each unit on the branch, from the scanned commit up, with its commit count and whether it carries its repair;
  - *CI* of the tip with each check run, *Failed checks* grouped against the scanned commit's CI, the *Integration repair* and the *Search* (each tested prefix and its result, the culprit);
  - *Dry run*: its state and the outputs it built;
  - *Releasable*: yes or no, and what it *waits for*.
- **Needs the maintainer:** the escalations, each with its category, what it concerns and its evidence, the [stuck units](#the-need-issues), the updates waiting for the agent's budget, and failures of `main` that block the release. "Nothing." when none.
- **Units**, in order, one section each, with its name, whether it is breaking, and its outcome:
  - *Joined* (kept, carried or built), *Built on* (the commit below it) and its *Target* lines;
  - *Stopped* with the reason, *Marker*, *Needs review*, *Repair*, *Steps* (the agent's role, model, cost, session and refused hosts), *Check* with its derived targets, and *Verification* with each command.
- **Agent spending**, **Tools** (each with its version and image digest) and **Release PR**: what the run did (opened, updated, kept, closed or none, with the reason), its CI on the subject, and what came of its comment on breaking updates, with the agent's steps for it.

An unknown is reported as unknown: a CI state, a PR list or a proxy log that couldn't be read says so, and is never read as success or as "nothing found".

## What to do with each outcome

| Outcome | Meaning | What to do |
|---|---|---|
| `integrated` | The unit is on the integration branch (*Joined* says how). | Nothing. It reaches the release PR once the branch is releasable. |
| `apply_failed` | The change couldn't be made, or the agent failed or its files were refused. *Stopped* says why. | Read the reason. For an agent attempt that failed, a marker is pushed and the unit isn't attempted again for the same scanned commit and targets. A failed attempt of the applier that doesn't go to the agent leaves no marker, so the next run tries again. |
| `check_failed` | The change failed its check, after its one repair if one could run. | Read the *Check* failures. The unit is left out. |
| `verify_failed` | A verification command failed, after its repair. | Read the command and its output in *Verification*. |
| `verify_unknown` | Verification couldn't tell (a container, a time limit, a Go release the code didn't accept). Nothing is remembered. | Run again. |
| `refusals_unknown` | The agent's step ran but the proxy's log couldn't be read, so what it refused is unknown. Nothing is remembered. | Run again. |
| `ci_failed` | The search found this unit to be the first whose addition fails the new checks. A marker names them. | Read the checks. It is tried again when `main` moves; fix it by hand if it doesn't pass. |
| `no_applier_yet` | The unit has a target the generic applier doesn't handle: an image pinned by digest; an action pinned by commit SHA when the scan has no SHA for its new version or its line has no version comment; a package only in a lock file that has no declaration line, such as a `go.sum` entry; or a package only in a `packages.lock.json` where what governs it can't be told (its MSBuild SDK, its project, a declaration in another `.props` or `.targets` file, or a lock file that can't be read or has a runtime section). Or it can't be pinned: the project isn't under central package management or sets `ManagePackageVersionsCentrally` itself, the central file already versions the package, the project may already reference it, or the unit's pins ask for different versions. *Stopped* names it and says why. A breaking unit goes to the agent instead. | Update it by hand: add a `PackageVersion` to `Directory.Packages.props` and a `PackageReference` without a version to the project, or update the package that pulls it in, regenerate the lock file with the ecosystem's tool, and open the PR yourself. For a digest pin, change the pin and its comment together. |
| `already_attempted` | A marker from an earlier attempt for the same scanned commit, targets and reasons is on the fork. | Wait for a new scanned commit or new targets. To retry sooner, delete the fork's branch `sdlc/<unit>`. |
| `deferred` | The unit needs the agent, to apply a breaking change the applier didn't make or to repair one, and the cap, `--max-agent-units` or `--agent-unit` kept it out. | Run again with room for it. When the budget kept it out, [an issue](#the-need-issues) tells you. |
| `held` | An escalation holds it out of the release (see [Escalations](#escalations)). | Resolve the escalation outside the factory. Then, unless `main` gets a new commit, delete the fork's branch `sdlc/<unit>`. |
| `closed_by_maintainer` | The release PR was closed without merging for the same units and targets. | Nothing: the system respects it. Reopen the PR to take it back. |

A unit with *Needs review* reasons stays in the release. The reasons: `agent` (the agent made part of the change), breaking, a Go directive raise, a pseudo-version target (no tagged release reaches the fix), a path the diff policy flags (such as workflows or scripts), and modules added transitively ("review: supply chain"). Read such a unit as you would a change from a stranger.

A report of a large run is long: find the sections with `grep -n '^## \|^### ' prepare.md`. CI of the tip that is `unknown` with no check runs means GitHub hasn't started it yet (or the fork's workflows aren't active, see the guard); run again after a few minutes, and check the fork's Actions tab if it stays so.

## Undoing and unblocking

- **Take back a declined release.** Reopen the closed release PR.
- **A marker blocks retries** until the scanned commit or the targets change. To retry sooner, delete the branch `sdlc/<unit>` on the fork.
- **Start the integration over.** Delete `sdlc/integration` on the fork; the next run rebuilds it from the scanned commit.
- **Unit PRs of earlier versions.** Open PRs from `sdlc/<unit>` branches, made by the previous version, are left as they are, and the record says they weren't closed. Close them by hand, naming the release PR.
- **`prepare.invalid.json`.** Written beside the scan's record instead of `prepare.json` when the record fails its schema; the errors are printed, the exit code is 1 and no report is written. It is a bug in the system, not in the subject. Branches and PRs may already have been pushed and opened. Check them on GitHub, and report it with the file.

## Safety rules

- The system never pushes to the subject. It pushes only to the machine account's fork, and only after confirming the fork's guard.
- The release PR is opened ready for review, because everything the factory can run has passed on it. The system never approves or merges it.
- Tokens are never written to disk or put in a command line, and the agent's sandbox holds only the Claude token, with no route out except an allowlisting proxy. Verification holds no token at all.
- This repository is public: nothing non-public may be logged, and the agent's output is recorded only in the system's own words. Its points about release notes go only into the release PR's comment, as plain text without a working link or mention.
