# Design

## Context

What a run needs today, on `main` at `34df54f`:
- **One command.** `sdlc prepare` starts with the scan, so a hosted run is one `sdlc prepare --follow` per subject; a separate `sdlc scan` would scan twice. The command a maintainer runs is in `docs/running-a-prepare.md` ("Running it"): `--trial-policy policies/azure-egress-proxy.renovate.json5 --trial-verify policies/azure-egress-proxy.verify.json5 --fork-account alanta-factory --max-agent-units 20 --out runs`. The subject has neither `.github/renovate.json5` nor `.github/update-verify.json5`, so both trial files are needed; the scratch repository uses the same ones.
- **Tokens come from the environment.** The CLI reads `SDLC_GITHUB_TOKEN`, `SDLC_MACHINE_TOKEN` and `SDLC_CLAUDE_TOKEN` and fails before scanning when one isn't set. `scripts/with-github-token.py` only fills a variable that isn't set yet, from the GNOME keyring; it needs the system Python with `gi`, which a runner doesn't have and doesn't need.
- **The Claude token is a Claude Code OAuth token.** The sandbox passes it as `CLAUDE_CODE_OAUTH_TOKEN` and deliberately passes no `ANTHROPIC_API_KEY` (`sandbox.py`). The agent's spending cap ($5 per run, $1.50 per step) is in the code and is unchanged.
- **When work is selected.** The update policy has no schedule. Selection picks security and lifecycle units on every run, and batch units only on days 1 to 7 of a month, for releases at least 7 days old (`selection.py`). A run that finds nothing to change pushes nothing and spends nothing.
- **Time.** `--follow` waits at most `--follow-timeout` minutes (default 90), counted from its first pass, after the scan, and checked only between passes. One agent step may take up to 45 minutes (`agent.TIMEOUT`).
- **Containers.** Runtime `docker` unless `SDLC_CONTAINER_RUNTIME` says otherwise; under docker the scan's tools and the sandbox run as `--user uid:gid`. The sandbox has run only under podman: its live tests need `SDLC_CLAUDE_TOKEN`, which CI doesn't have, so CI skips them.
- **Publishing.** Progress lines and agent logs have every token value redacted, but `docs/running-a-prepare.md` says never to publish an agent log, because an agent can encode or split a token. [#69](https://github.com/alanta/azure-egress-proxy-sdlc/issues/69) decided that logs and artifacts, agent logs included, may be public.
- **State lives on GitHub.** Branches and markers on the fork, the release PR, the status issue and the need issues carry everything a later run reads. Nothing in `runs/` is read back, so a runner that starts empty loses nothing.

## Goals / Non-Goals

**Goals:**
- The factory runs every day without the maintainer, and the maintainer can start a run by hand.
- No secret reaches code from a fork or an unmerged branch, the agent's sandbox gets no more than it gets today, and no token value is published.
- Each run's records and logs can be read afterwards, from the workflow run.

**Non-Goals:**
- Code changes to the prepare. Whatever a real run shows about docker or the runner becomes a task or an issue then.
- Durable evidence storage, image caching, advisory or push triggers, a lock for laptop runs (see the proposal).
- Alerting beyond what exists: the status issue, the need issues, and GitHub's mail about a failed scheduled run.

## Decisions

### 1. One job runs the maintainer's command

The workflow `.github/workflows/factory.yml` has one job on `ubuntu-latest`: check out this repository (`persist-credentials: false`), install with `uv sync --locked` (setup-uv pinned as in `ci.yml`), run the prepare, search the run directory for token values (decision 7), upload it (decision 6). Every action is pinned by commit SHA, as in `ci.yml`, and actionlint in CI checks the new file.

The prepare step runs `uv run sdlc prepare --repo "$REPO" --ref main --trial-policy ... --trial-verify ... --fork-account alanta-factory --max-agent-units "$MAX_AGENT_UNITS" --follow --follow-timeout 90 --out runs`. Inputs reach the shell through `env:`, never by `${{ }}` inside `run:`, so a value can't become shell code.

Alternative: a scan job, then a prepare job. Rejected: the prepare scans again, and two jobs would need the record passed between them for nothing.

### 2. Daily at 04:23 UTC, and on dispatch

Neither the trial policy nor the subject states an update window; selection decides what is due on a given day. Daily is the cadence that fits it:
- a security fix or a line nearing its end is prepared within a day of the scan seeing it, which the README promises as "right away";
- the batch window (days 1 to 7) gets seven chances, so one failed or timed-out run doesn't skip a month;
- a run lasts at most a few hours, so daily runs don't queue up behind each other;
- a run with nothing to do costs a few runner minutes, free on a public repository, and nothing on the agent.

Hourly was rejected: GitHub's rate limits and the maintainer's attention gain nothing, as advisories don't arrive that fast and each run would re-read the same state. Weekly was rejected: a security fix could wait a week.

The minute is off the hour because GitHub delays and drops scheduled runs at the top of the hour. 04:23 UTC is outside working hours in Europe, so a release PR and its CI are known by the start of the day.

`workflow_dispatch` takes two inputs: `repository`, a choice of `alanta/azure-egress-proxy` (default) and `alanta/azure-egress-proxy-scratch`, and `max-agent-units`, a string defaulting to `20`, which argparse validates (a bad value exits 2). A scheduled run has no inputs, so the expressions must give the defaults without `||` turning a dispatched `0` into `20`. There is no `--date` input: the scratch repository runs on the real date, and a batch window test is dispatched in days 1 to 7 or run on a laptop.

`20` agent units is what the maintainer runs today; the $5 cap, not the unit count, bounds spending, and the code's default of 2 would defer most breaking units.

### 3. Concurrency group per subject, never cancelled

`concurrency: { group: factory-<repository>, cancel-in-progress: false }`, with the repository from the input or the subject for a schedule. A followed run waiting on CI is not killed by the next run; the next one waits. GitHub keeps at most one pending run per group, and a newer pending run replaces an older pending one. That is harmless: both would do the same work on the newest state.

This settles [#97](https://github.com/alanta/azure-egress-proxy-sdlc/issues/97) for hosted runs. A lock file in code, as #97 proposed, wouldn't help here: each run has its own runner and disk. Laptop runs aren't covered, so once the workflow runs, the subject is prepared only by the workflow, and the laptop runs against the scratch repository, which the docs say.

### 4. Secrets in an environment that only `main` can use

The three tokens are secrets of a GitHub environment `factory`, whose deployment branches are `main` only, and the job names that environment. They are set in `env:` of the prepare step and of the search step (decision 7), and of no other step.

- **Why an environment, not repository secrets:** a repository secret reaches any workflow run in this repository, including one a pushed branch adds or changes. Agents push branches here. An environment limited to `main` gives a secret only to the workflow as it is on `main`; a dispatch on another branch gets none.
- **No required reviewers** on the environment: each daily run would wait for an approval, which is what hosting removes.
- **No triggers that run foreign code:** there is no `pull_request`, `pull_request_target` or `push` trigger.
- **Only the environment, never argv or disk:** the CLI already reads the variables, the containers get the scan token and Claude token by name (`renovate.py`, `sandbox.py`), and `with-github-token.py` isn't used. GitHub also masks each secret's value in the job's log, a second line behind the factory's own redaction.
- **The workflow's own token** has `permissions: contents: read`. Everything that writes to GitHub uses the machine token; uploading an artifact needs no permission.

The secrets, named as the variables (GitHub forbids names starting with `GITHUB_`, which these don't):

| Secret | What it is | Permissions |
|---|---|---|
| `SDLC_GITHUB_TOKEN` | Fine-grained PAT, repository access: `alanta/azure-egress-proxy` and `alanta/azure-egress-proxy-scratch` only | Metadata: read; Contents: read; Dependabot alerts: read; Actions: read (failed jobs' logs for a repair; still to be confirmed, see `docs/running-a-prepare.md`). Read-only, nothing else. |
| `SDLC_MACHINE_TOKEN` | Classic PAT of `alanta-factory` | `repo` and `workflow`, nothing else (the fork guard checks `X-OAuth-Scopes` on every run) |
| `SDLC_CLAUDE_TOKEN` | Claude Code OAuth token (`claude setup-token`) | Model access only; the agent's sandbox gets it as its one credential |

The scan token's repository list must include the scratch repository for dispatched scratch runs; the laptop's token may differ, so the maintainer checks it when creating the secret.

### 5. Time: `--follow-timeout 90`, job limit 240 minutes

The prepare's own limit ends a run in an orderly way: records written, status issue updated. The job's `timeout-minutes: 240` is only the backstop for what `--follow-timeout` doesn't count: the scan with images pulled and built from nothing on every run, and a pass in which agent steps run (up to 45 minutes each, checked only between passes). GitHub's limit for a hosted job is 360 minutes. The real runs measure the durations, and the limit is tuned from them. When the backstop fires, the run directory is still searched and uploaded (`if: always()`), and the status issue's "last ran" shows the run didn't finish.

### 6. Upload `runs/` after every run

`actions/upload-artifact` uploads `runs/` with `if: always()` and the search's success (decision 7), `if-no-files-found: ignore`, named after the subject and the workflow run's id and attempt. It includes the agent logs, as the maintainer decided. Retention is GitHub's default; the artifact is for reading a run, not evidence storage, which #69 deferred.

### 7. Search the run directory for token values before uploading

`scripts/ci/check-no-secrets.py <dir> <VARIABLE>...` reads each named variable's value from its environment, stripped of surrounding whitespace, and searches every regular file under `<dir>` for it as bytes. It prints each hit as the file's path and the variable's name, never the value, and exits 1 on a hit or on anything that leaves a token unsearched ("not searched"), since an unsearched token is unknown, not absent: a variable that is unset or empty, a file or directory that can't be read, a link or other entry that isn't a regular file or directory, and a `<dir>` that isn't a directory. A link fails rather than being skipped because the upload may follow it, and nothing a run writes is a link. A missing directory has nothing to search. It uses only the standard library and runs with the runner's `python3`, like `check-code-size.py`.

The search runs `if: always()` after the prepare, and the upload only when it passed. On a hit, nothing is uploaded: a hit means redaction failed somewhere, and the same value may be elsewhere in a form the search doesn't match.

Why a gate: publishing turns any redaction miss into a leak, and task 5.1 of `factory-visibility` did this search by hand. Done in the workflow, it runs every time and is deterministic.

Alternatives: leave `logs/` out of the artifact (rejected: the maintainer wants them, and they are the record of the agent's work); upload with the offending files removed (rejected, as above).

### 8. Docker on the runner, verified by the first runs

`SDLC_CONTAINER_RUNTIME` is unset, so docker runs everything, as the code already supports. The runner is a fresh VM per job, discarded after it: a stronger host boundary than a workstation, with the sandbox's proxy unchanged inside it. What may behave differently from podman on the laptop is listed in task 4.1 and checked on a real run, not coded ahead:
- the sandbox's internal network has no route out, and with `--dns 127.0.0.1` names don't resolve (docker's embedded DNS on user networks behaves differently from podman's aardvark);
- the proxy's `json-file` log is readable for readiness and refusals;
- files the containers write as `--user uid:gid` (the runner's user) can be read, copied back and deleted;
- the fixed `/etc/hosts` mount is what the agent sees;
- the image builds fit the runner's disk and time;
- the docker daemon's own settings or the runner's proxy variables don't reach the containers.

## Risks / Trade-offs

- [An agent encodes or splits the Claude token into its log, and the public artifact publishes it] → The search catches literal values only. The sandbox holds only the Claude token, and redaction still runs. The maintainer accepted public agent logs in #69; if this residual risk is not acceptable, leaving `logs/` out of the artifact is a one-line change. If it happens, revoke the token with `claude setup-token` and replace the secret.
- [Every run starts with no images, so each pulls and builds them] → Measured by the first runs; caching is a later change if the time matters.
- [GitHub disables scheduled workflows in a public repository after 60 days without activity] → The status issue's "last ran" shows a stopped schedule; re-enabling is one click.
- [A scheduled run is dropped or delayed under GitHub's load] → The next day's run catches up: a run depends only on `main`, the date and the policy.
- [A followed run killed by the job limit leaves the status issue stale] → The job fails, GitHub mails the maintainer, and the artifact holds what was written.
- [A laptop run on the subject overlaps a hosted one] → The docs say the subject is prepared only by the workflow once it runs.

## Migration Plan

1. Merge the change. Until the secrets exist, a scheduled run fails at the token check and writes nothing.
2. The maintainer creates the environment and the three secrets (task 3.1).
3. A dispatched run against the scratch repository (task 4.1). If it fails in a way that needs code, disable the workflow (`gh workflow disable factory.yml`) until a fix merges.
4. The first scheduled run against the subject, read with the maintainer (task 4.2). From then on the laptop runs against the scratch repository only.

Rollback: disable the workflow; laptop runs work as before.

## Open Questions

- The job limit of 240 minutes and whether image caching is worth it: answered by the first runs' durations, without changing the approach.
