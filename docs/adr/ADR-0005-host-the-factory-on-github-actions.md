# Host the factory on GitHub Actions

## Status
Accepted

## Created / Updated
20-Dec-2026

## Deciders
Marnix van Valen

## Work Item
[#69](https://github.com/alanta/azure-egress-proxy-sdlc/issues/69)

## Context
The factory runs on a maintainer's laptop, so updates are prepared only when someone starts a run. Updates should run whenever they're needed: in the update window, when an advisory appears, or when main moves. The agent's sandbox also runs under rootless podman on a workstation.

Where to host it fixes which identity runs it and where its tokens live. The maintainer wants to get to production, so that updated software is shipped, with the leanest hosting that is safe enough. The subject is public, and so is this repository.

## Decision drivers
* **Time to production.** The least to build and to operate.
* **Credential scope.** The runner can change a security product, so what holds the tokens matters.
* **Sandbox strength.** The agent runs code from upstream text and packages.
* **Cost.** Little at one subject and one run a day.

## Considered options

### Option 1: A small VM

A machine of our own, started by a timer.

**Pro:**
* Full control of the container runtime and of what is stored.

**Con:**
* Patching, access and monitoring are ours to build and run.
* One VM serves every run, so a run can see what an earlier one left.

### Option 2: A container platform with per-run sandboxes

A service that starts an isolated sandbox for each run.

**Pro:**
* The strongest isolation of the agent.

**Con:**
* The most to build before the first run: an account, a scheduler, networking and a way to carry the tokens.

### Option 3: GitHub Actions runners

A scheduled workflow in this repository, on GitHub-hosted runners.

**Pro:**
* Nothing to build or run: a scheduler, a fresh VM for each run, secrets and an artifact store exist.
* Environment secrets can be limited to the `main` branch.

**Con:**
* Logs and artifacts are public, and storage is a 90-day artifact.
* A run is limited by GitHub's job time and runner.

## Decision
The decision has been made to host the factory on GitHub Actions, as a workflow that runs daily and on demand, because it is the leanest way to production. Public logs are accepted because the subject is public and nothing non-public is logged; a search for the literal values of the tokens runs before anything is published.

### Consequences
* Every run gets a fresh VM, so nothing carries over between runs.
* The three tokens are secrets of the environment `factory`, which only `main` may deploy to, so a workflow on a branch an agent pushed here can't read them.
* The workflow's concurrency group per subject allows one run per subject at a time, which settles [#97](https://github.com/alanta/azure-egress-proxy-sdlc/issues/97) for hosted runs. A laptop run isn't covered, so the laptop runs against the scratch repository only.
* There is no durable evidence store yet. The records are artifacts kept for 90 days, until a need for more shows.
* The Claude OAuth token is the maintainer's, so the hosted agent shares the limits of the maintainer's subscription.
* The search for token values finds a token written out in full, not an encoded or split one.

### Potential next steps
* Durable, append-only evidence storage, when comparing runs over months pays off.
* Another host, if a run needs a stronger sandbox than a runner gives.

## Links
* [Running it on GitHub Actions](../running-a-prepare.md#running-it-on-github-actions)
* [ADR-0002](ADR-0002-deterministic-decisions-agent-work.md)
