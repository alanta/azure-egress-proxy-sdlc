# Running a prepare

How to run `sdlc prepare` on the subject and read what it writes. A prepare runs the scan ([running-a-scan.md](running-a-scan.md); read it first, as this document doesn't repeat it), then takes each selected unit through apply, check and delivery: its branch `sdlc/<unit>` goes to the machine account's fork, and a draft PR is opened or updated on the subject. It then reads the CI results of its PRs and closes PRs whose unit is no longer selected.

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
| Machine account token | `SDLC_MACHINE_TOKEN` | A classic personal access token of `alanta-factory` with the scopes `repo` and `workflow`. `workflow` is needed to push changes under `.github/workflows/`; GitHub makes `repo` come with it. It pushes to the fork and opens, updates and closes the PRs. |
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

What runs there is the workflow text of the commit it runs on: `release.yml` still raises its token to `contents: write` and `packages: write` on the fork, which reach the fork alone, and the fork holds nothing else. The triggers of the active workflows on the fork are:
- `ci.yml`: a PR into any of the fork's branches, a push to its `main`, and a weekly schedule, which runs CI on the fork's `main`, the subject's code as forked, with the read-only token. A PR into the fork from someone else's fork runs CI with the PR's own workflow text, read-only and without secrets; the fork's "Approval for running fork pull request workflows from contributors" is GitHub's default, first-time contributors.
- `release.yml`: a `v*` tag pushed to the fork, and a dispatch.

Apply it per fork in three steps. First, the token settings and SHA pinning, with Actions enabled:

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
  echo "default branch, owner: $(gh api "repos/$fork" --jq "[.default_branch, .owner.type] | @tsv")"
  gh api "repos/$fork/actions/permissions"; echo
  gh api "repos/$fork/actions/permissions/workflow"; echo
  gh api "repos/$fork/actions/permissions/fork-pr-contributor-approval"; echo
  gh api "repos/$fork/actions/workflows" --paginate --jq ".workflows[] | [.path, .state] | @tsv"
  for what in actions/secrets actions/variables environments dependabot/secrets; do
    echo "$what: $(gh api "repos/$fork/$what" --jq .total_count)"
  done
  gh run list -R "$fork" -L 5'
```

The guard holds when the default branch is `main` and the owner a `User`; the first answer has `"enabled":true` and `"sha_pinning_required":true`; the second `"default_workflow_permissions":"read"` and `"can_approve_pull_request_reviews":false`; the list has `ci.yml` and `release.yml` (where the fork's `main` has it) as `active`, and every other workflow, `images.yml` included, as not active (`disabled_manually` after the third step). Any other workflow still `active` means the guard doesn't hold: run the third step again, and check the run list for a run of it; and each count is 0. An empty list means the workflows aren't registered yet (the second step). The third answer, `"approval_policy":"first_time_contributors"`, is GitHub's default for PRs from other forks; it is read back to see that it is unchanged, and a run doesn't check it. The run list shows whether anything ran. A secret, variable or environment that shows up was put there by hand: find out why before removing it.

A workflow the subject adds reaches the fork in the integration before it reaches the fork's `main`, so GitHub doesn't list it, and the run pushes nothing (a `permissions` escalation names the file). Check what the workflow does, sync the fork's `main` as above, and run the third step and the read-back.

## Running it

```bash
SDLC_CONTAINER_RUNTIME=podman scripts/with-github-token.py --with machine,claude \
  uv run sdlc prepare --repo alanta/azure-egress-proxy --ref main \
  --trial-policy policies/azure-egress-proxy.renovate.json5 \
  --fork-account alanta-factory --out runs
```

The options are those of the scan (`--repo`, `--ref`, `--trial-policy`, `--out`; see [running-a-scan.md](running-a-scan.md#inputs)), and `--fork-account`, the machine account that owns the fork (default `$SDLC_FORK_ACCOUNT`, else `alanta-factory`). A run takes minutes per unit, more with the agent, and the first run pulls and builds images.

### Trying it on the scratch repository

```bash
SDLC_CONTAINER_RUNTIME=podman scripts/with-github-token.py --with machine,claude \
  uv run sdlc prepare --repo alanta/azure-egress-proxy-scratch --ref main \
  --trial-policy policies/azure-egress-proxy.renovate.json5 \
  --fork-account alanta-factory --max-agent-units 0 --out runs
```

The scratch repository is a copy of the subject, so the subject's trial policy applies to it as it is. `--max-agent-units 0` keeps the agent out: units that need it are recorded as `deferred`, and the run costs nothing beyond the machine. Drop it to try the agent too.

The scratch repository and its fork are not clean: earlier runs may have left PRs, `sdlc/<unit>` branches and markers there, and a run reuses them. It updates an open PR, honours a marker, and respects a PR that was closed. To start over, close the PRs and delete the branches on the fork.

### What the terminal shows

The scan's output first (its record and report paths, and a summary). Then one line per unit, `<unit>: <outcome>`, as each is done; then a line for each PR closed or left open, `PR #<n> of <unit>: closed, <reason>`; and last the two paths:

```
prepare record: runs/<owner>/<name>/<commit>/<UTC time>/prepare.json
prepare report: runs/<owner>/<name>/<commit>/<UTC time>/prepare.md
```

The run directory is `<out>/<owner>/<name>/<commit>/<UTC time>/`, with the time as `YYYYMMDDTHHMMSSZ`. To find the newest run of the subject:

```bash
ls -d runs/alanta/azure-egress-proxy/*/* | sort -t/ -k5 | tail -1
```

(`sort` on the time, as the commits differ.) Runs without a prepare (a scan alone) are there too: check that the directory holds `prepare.json`.

Exit codes: 0 when both files were written and no unit was stopped by an unexpected error. 1 for everything else, each with an `error:` line on stderr: a missing token or a bad `--fork-account` (nothing scanned), a scan that failed, an error before the first unit was reached (nothing written), a record that fails its schema (`prepare.invalid.json`), files that couldn't be written, and a run where an unexpected error stopped a unit or the run (the files are written, and the error line names the units). Usage errors in the options exit 2, with argparse's message.

### Bounding the agent

The agent does the work of breaking units (and repairs, below); it costs money and time, so a run bounds it:

| Option | Meaning |
|---|---|
| `--max-agent-units N` | Give the agent at most N units this run, in the selection's order. Default 2. `0` keeps the agent out: every unit that needs it, and every repair, is recorded as `deferred`. |
| `--agent-unit NAME` | Give the agent only this unit; repeat for more. Without it, the agent gets every unit that needs it, up to the maximum. |

A unit that needs the agent and doesn't get it is **deferred**: nothing is attempted, and the record says why (the cap, or `--agent-unit`). Run again to give it to the agent. Each agent run is also bounded: a budget of $5, and 45 minutes, per unit. An agent that stops at either has failed the attempt, and its marker is pushed (see below). Routine units use no agent, and a unit the agent's cap defers doesn't stop the others.

## The first-run approval

GitHub holds the CI of a PR from a fork until the subject's owner approves it, for an account that hasn't contributed before. Until then none of its workflows runs, and the record shows the unit's CI as `pending` (outcome `checks_pending`), with `awaiting_approval` and a *CI* line whose reason starts "CI awaits approval". Another app's check, such as a code scanner's, doesn't make it passed, nor failed: one that failed isn't repaired while the CI awaits approval (a failed run of GitHub Actions, or of an app GitHub doesn't name, still makes it failed), so the one repair isn't spent before the subject's own CI has run, and the *Repair* line says it is deferred. Approve the runs on each PR's page ("Approve and run"), and run the prepare again: it reads the results then. How much needs approval is set under the subject's Settings, Actions, General, "Approval for running fork pull request workflows from contributors". After the approval, later PRs may run without one, depending on that setting.

## What a run writes

Beside the scan's record, in its run directory (`<out>/<owner>/<name>/<commit>/<UTC time>/`):

```
prepare.json   the data, validated against `src/sdlc/schemas/prepare-record.v1.json`
prepare.md     the report, rendered from prepare.json
```

The terminal ends with their paths (see "What the terminal shows"). Nothing is written when an error stops the run before the first unit is reached; a scan that selected no unit does write a record, with no units. When an error stops the run part-way, the units not reached are recorded as stopped, with outcome `apply_failed` and the reason in *Stopped*: PRs may already have been opened, and the record says which. A unit that an unexpected error stopped while its fork branch may have been pushed to is `delivery_failed` instead, whose push state is unknown; check the fork.

## Reading `prepare.md`

- **Summary:** how many units were selected, a count per outcome, and the counts of PRs closed, batch PRs left open and PRs not closed. If closing wasn't done, it says why and that nothing was closed.
- **Units:** one section per unit, with its name and whether it is breaking. In it:
  - *Outcome* and the PR link;
  - *Delivery*: whether the push and the PR were made, and the error when one failed. When the fork already had the change and the run pushed a failed repair's marker on top of it, it says so;
  - *Target*: each dependency, from and to;
  - *Branch*: the fork's branch, whether it was pushed, rebuilt, repaired or left as it was, its base commit and whether a repair is done;
  - *Marker of the failed attempt*, *Repair* and *Stopped*, when they apply;
  - *Steps*: the applier, or the agent with its role, model, Claude Code version, image, prompt hash, turns, cost and session, and the hosts the proxy refused;
  - *Check*: the result, what was compared, failures, changed paths, transitive changes, Go directive raises and why it needs review;
  - *CI*: the state and each check run.
- **Closed PRs**, **Batch PRs left open** and **PRs not closed**: what happened to PRs of units that are no longer selected.

An unknown is reported as unknown: a PR list, a CI state or a closer that couldn't be read says so, and is never read as success.

## What to do with each outcome

| Outcome | Meaning | What to do |
|---|---|---|
| `checks_passed` | The change passed its check, the draft PR exists and its CI passed. | Review the PR, then mark it ready and merge it. A `[needs review]` PR needs a real review (below). |
| `checks_failed` | The PR's CI failed. If it hasn't been repaired, the next run repairs it once (below); a failure after a repair stays. | Read the failed checks in the PR and the record. Fix the PR by hand, or close it. |
| `checks_pending` | CI hasn't finished, or it awaits approval (the *CI* line then says "CI awaits approval"; when another app's check failed meanwhile, the *Repair* line says the repair is deferred). | Approve the runs if they await approval (see the first-run approval); run again later. |
| `checks_unknown` | CI state couldn't be established: no check has run yet, the checks say nothing about the change, or they couldn't be read. | See the reason in the CI line; run again. Read together with the repair state (below). |
| `apply_failed` | The change couldn't be made: the applier found the current value not on its recorded line, or the agent failed or its files were refused. *Stopped* says why. | Read the reason. For an agent that stopped, a marker is pushed and the unit isn't attempted again for the same base and targets. |
| `check_failed` | The change was made but failed its check (a target not reached, another dependency changed, lock drift), or the check couldn't tell. | Read the *Check* failures. Nothing unchecked is pushed. An open PR keeps its earlier checked change. |
| `no_applier_yet` | The unit has a target the generic applier doesn't handle: a digest pin, or a dependency with no declaration line. The usual cause of the second is a transitive package that appears only in a lock file, such as NuGet's `packages.lock.json`: there is no line to edit. *Stopped* names the dependency and the reason. | Update it by hand: for a transitive package, add a direct reference to the wanted version, or update the package that pulls it in, then regenerate the lock file with the ecosystem's tool, and open the PR yourself. For a digest pin, change the pin and its comment together. |
| `delivery_failed` | The change was checked but not delivered: the push or the PR failed, the fork's branch moved or couldn't be read, or the fork's guard isn't met. *Delivery* gives the error. | Fix the cause (the token, or the fork's settings: see "Every run checks the guard" above) and run again. |
| `already_attempted` | The agent already failed on this base and these targets, and its marker is on the fork. The agent isn't called again. | Wait for a new base commit or new targets, or do the unit by hand. To retry anyway, delete the fork's branch `sdlc/<unit>`. |
| `deferred` | The unit needs the agent, and the cap or `--agent-unit` kept it out (also a repair). | Run again with room for it. |
| `closed_by_maintainer` | The unit's most recent PR was closed unmerged by someone else, or by someone this run couldn't tell, for the same targets. Nothing runs for it. | Nothing: the system respects it. See "Undoing" to let it handle the unit again. |

### Marks and extras

- **`[needs review]`** is in the PR title and body when the change touches `.github/`, `infra/`, `CODEOWNERS`, build or resolution files (`nuget.config`, `global.json`, Dockerfiles, MSBuild inputs and the like) beyond a version replaced on its recorded line, `scripts/`, or raises a Go directive, or when the agent made any part of it. Read those PRs as you would a change from a stranger.
- **Marker commits.** After a failed agent attempt, an empty commit on the scanned commit is pushed to `sdlc/<unit>`, so that no PR is opened for it and the next run doesn't call the agent again for the same base and targets. It only ever follows a failure of the agent's own (its turns, budget or timeout, a refusal, a failed check). An error that may be transient (a container that couldn't run, an API error) leaves no marker, and the next run tries again. A marker's subject line ends in `[skip ci]`, so a marker pushed on top of a PR's change doesn't start the subject's CI, nor ask for its approval again; the PR's CI is read on the change below the marker. The PR's page shows only its head's checks, so with a marker on top it shows no workflow results (required checks wait as "Expected"), though other apps may still check the marker. The failed CI is on the commit below the marker: open it from the PR's commit list, or find its runs in the Actions tab, then fix the PR by hand or close it.
- **One repair.** For a delivered unit whose CI failed (`failure`, `timed_out`, `cancelled` or `startup_failure`), the next run gives the agent the diff and the failed checks' output, once. The repair goes through the same check, and the PR's CI is read on the run after. A failed repair leaves a marker on top of the change; the unit is then `checks_failed` for good. A repair counts toward `--max-agent-units`.
- **Repair state.** The outcome says what CI said of the PR's change (its head, or the commit below a marker); the *Repair* line and the branch's `repair done` say what the repair did about it. The two combine:

  | *Repair* | Meaning | What to do |
  |---|---|---|
  | `passed` | The agent's repair passed its check and was pushed. The PR's CI hasn't been read on it yet (the outcome is usually `checks_pending` or `checks_unknown`). | Run again later; the next run reads the repaired change's CI. |
  | `failed` | The attempt failed by the agent's own stop, a refusal or a definite check failure. The marker line says whether its marker was pushed on top of the change. | With the marker pushed, the repair is used up: the PR keeps its change, and the unit stays `checks_failed` once CI reads failed. Fix the PR by hand, or close it. Without the marker (the push failed), the next run repairs again. |
  | `not_remembered` | It failed in a way that may be transient (a container or API error, a check that couldn't tell). Nothing was pushed. | Run again; it repairs again. |
  | `deferred` | The agent wasn't given the unit: `--max-agent-units` or `--agent-unit` kept it out (always so with `--max-agent-units 0`). Or the subject's CI awaits approval while another app's check failed: the outcome is then `checks_pending`. | Run again with room for it; approve the CI first if it awaits approval. |
  | `not_run` | The repair couldn't be made before the agent ran: no Claude token, the failed CI isn't of the branch's head, git couldn't read the change, or the change was pushed this run. *Repair* gives the reason. | Fix the cause, or wait for the next run; a change pushed this run is repaired, if its CI fails, by the run after. |

  No *Repair* line at all, with `repair done` on the branch, means the branch already carries a repair or the marker of a failed one. For example, `checks_failed` with "repair done" and a marker on the branch, after an attempt that failed, means:
  - the one repair is used up;
  - the CI read is that of the change below the marker, which failed;
  - no further repair is made: fix the PR by hand, or close it.

- **Closed and gone PRs.** *Closed PRs* lists PRs of units the scan no longer selects (for instance the dependency is already at the target on `main`), closed with a comment giving the reason. The fork's branch stays.
- **Batch PRs left open.** Outside the batch window (days 1 to 7) no batch unit is selected, so a batch PR is left as it is rather than closed.
- **`prs_not_closed`.** A PR that stays open, with the reason: its branch doesn't say what its unit was, the scan couldn't evaluate or look up part of the unit, the PRs couldn't all be listed, or it was built on a newer commit than the run's. It means "not known to be gone". Look at it yourself.

## Undoing and unblocking

- **Let the system handle a unit again.** Reopen the closed PR. Its unit is then handled as usual: a PR that is open is updated, or rebuilt when the base or targets changed. A newer target version gets a new PR by itself.
- **A closed PR that blocks.** When the head of a closed PR can't be read (for example someone pushed a commit to it), the unit counts as unchanged and stays blocked. Deleting its branch doesn't help. Reopen or merge that PR, or let a newer PR for the branch exist.
- **A marker blocks retries** until the scanned commit or the targets change. To retry sooner, delete the branch `sdlc/<unit>` on the fork.
- **`prepare.invalid.json`.** Written beside the scan's record instead of `prepare.json` when the record fails its schema; the errors are printed, the exit code is 1 and no report is written. It is a bug in the system, not in the subject. PRs may already have been pushed and opened, as the file shows. Don't rely on it for outcomes; check the PRs on GitHub, and report it with the file.

## Safety rules

- The system never pushes to the subject. It pushes only to the machine account's fork, and only after confirming the fork's guard.
- PRs are drafts. Nothing is merged by the system.
- Tokens are never written to disk or put in a command line, and the agent's sandbox holds only the Claude token, with no route out except an allowlisting proxy.
- This repository is public: nothing non-public may be logged, and the agent's output is recorded only in the system's own words.
