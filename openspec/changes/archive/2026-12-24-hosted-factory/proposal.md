# Proposal

## Why

The factory runs only when the maintainer starts it on a laptop, so a security fix waits until someone remembers to run it. The maintainer decided in [#69](https://github.com/alanta/azure-egress-proxy-sdlc/issues/69) to host it as a scheduled GitHub Actions workflow in this repository, as the leanest way to production: get the whole chain running unattended now, and let real runs show what to improve.

## What Changes

- A workflow, `.github/workflows/factory.yml`, runs the prepare a maintainer runs today (`sdlc prepare --follow`, which starts with the scan) against the subject once a day, and on demand against the subject or the scratch repository. It has no `pull_request` or `push` trigger, so no code from a fork or an unmerged branch runs with its secrets.
- One run per subject at a time, through the workflow's concurrency group. A run that starts while another is going waits for it and is never cancelled. This settles [#97](https://github.com/alanta/azure-egress-proxy-sdlc/issues/97) for hosted runs.
- The three tokens the prepare already reads from its environment become secrets of a GitHub environment that only `main` can use, and reach only the prepare step, through its environment. The workflow's own `GITHUB_TOKEN` is read-only. No code change is needed to read them: `scripts/with-github-token.py` is a laptop tool, and the CLI reads the same variables.
- The run directory is uploaded as an artifact after every run, also when it failed, unless a token's value is found in one of its files. Then nothing is uploaded and the job fails, naming the files.
- The spend cap stays $5 per run. The job's time limit is above `--follow-timeout`, so a followed run ends on its own terms.
- The documentation that says an agent log is never published is rewritten: the maintainer decided that the logs and artifacts, agent logs included, may be public.

Out of scope, each its own change when a run shows the need: durable, append-only evidence storage; caching images between runs; triggers on an advisory or on a push to the subject; a lock for runs started on a laptop.

## Capabilities

### New Capabilities

- `factory-hosting`: where and when the factory runs unattended: its triggers, one run per subject at a time, how tokens reach the run, its time limit, and what a run publishes.

### Modified Capabilities

None. The prepare itself behaves as before; the workflow runs it as a maintainer does.

## Impact

- New: `.github/workflows/factory.yml`; `scripts/ci/check-no-secrets.py` with its tests in `tests/`.
- Docs: `docs/running-a-prepare.md` (a section on the hosted run, the secrets and their permissions; the agent log paragraph), `README.md` (where the system runs), an ADR for the hosting decision.
- GitHub settings the maintainer makes once: an environment `factory` in this repository, limited to `main`, holding three secrets.
- Runs move from podman on the laptop to docker on GitHub's ubuntu runners. The sandbox has run under podman only so far; the first hosted runs verify it under docker.
