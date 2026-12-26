# When the factory involves the maintainer

## Status
Accepted

## Created / Updated
13-Dec-2026

## Deciders
Marnix van Valen

## Context
Slice 2 opened a draft PR per unit, and each one waited for the maintainer: to approve its CI, to read its failures, to decide on a repair. The first runs on the subject (#139 to #142) showed that this costs the maintainer more than the updates save. The maintainer wants the factory to work on its fork on its own and to bring them one releasable PR (the `integrated-release` change).

Working on its own means the factory makes many decisions that used to wait for a person: which units to integrate, in which order, what to leave out when CI fails, when a release is ready. [ADR-0002](ADR-0002-deterministic-decisions-agent-work.md) already says how those decisions are made: by deterministic code, with an agent doing the work. What it doesn't say is which decisions stay with the maintainer, and how the factory asks.

Some decisions can't be delegated, whatever the code checks:
- what new code, tools and hosts the subject and the factory trust;
- what the factory and the subject's workflows may do, and with which credentials;
- whether a change in behaviour is acceptable for the subject's users;
- how much the factory may spend on an agent.

## Decision drivers
* **Maintainer time.** Involve the maintainer only where their judgement is needed.
* **Trust boundaries.** The supply chain and credentials of a security product stay under the maintainer's control.
* **Determinism.** Whether an item needs the maintainer is decided by code from observed facts, never by an agent or by upstream text (ADR-0002).
* **No silent stall.** An item that waits for the maintainer must not hold back the rest, and must be visible until it is resolved.

## Considered options

### Option 1: The maintainer reviews every change

Every unit or change waits for the maintainer, as the draft PRs per unit did.

**Pro:**
* No decision is made without a person.

**Con:**
* The maintainer's time goes into routine updates, which is what the factory is for.
* The first runs showed the cost: four red PRs, each needing a look.

### Option 2: A fixed list of escalation categories; the factory decides the rest

The maintainer is involved only for:
1. **New tools and supply chain:** new dependencies, new build tools or images, new hosts on the sandbox's allowlist, and toolchain downloads.
2. **Permissions and tokens:** token scopes, repository settings, workflow permissions and secrets.
3. **Breaking or functional changes:** shown as "needs review" on the release PR.
4. **Agent spending above a cap.**

Everything else the factory decides and records with its reason.

**Pro:**
* The maintainer's attention goes where only they can decide.
* Each category can be detected by code from facts the run observes.
* Routine work and its failures are handled without waiting.

**Con:**
* A decision outside the categories that the maintainer would have made differently is only seen in the record. The record and the release PR make it reviewable after the fact.

### Option 3: The agent judges what needs the maintainer

An agent reads each change and decides whether to escalate.

**Con:**
* An agent's judgement, steerable by upstream text, would decide what the maintainer sees. That breaks ADR-0002. Rejected without further weighing.

## Decision
The decision has been made to adopt option 2: the factory involves the maintainer only for the four categories above, and decides everything else itself, because that spends the maintainer's time only on trust, permissions, behaviour and cost, and keeps every other decision deterministic and recorded.

**How an escalation is raised.** Deterministic code derives the escalations from the run's record, from enumerated facts only:
- **Supply chain:** a change adds a declaration that its base doesn't have; the sandbox proxy refused a host; a module asks for a toolchain the code didn't accept.
- **Permissions:** the fork's settings differ from the guard, a setting can't be read, or the machine token's scopes differ from the expected ones.
- **Review:** a unit is breaking, the agent changed code, a Go directive was raised, a target is a pseudo-version, the diff policy flags a path, or modules were added transitively.

Agent spending raises no escalation: it gives a notice (see The channel).

**What happens to the item.** A supply chain item is held out of the release, and a marker keeps it from being redone while its inputs are unchanged. A permissions item stops every push in the run. A review item stays in the release, and the release PR's body opens with the reasons under "Needs review". Work that waits for the agent's budget is put off to the next run, without a marker, and nothing is held. In every case, the rest of the work goes on.

**The channel.** The run's record and report list the items in "Needs the maintainer", and the release PR names the held ones. The status issue on the subject, designed in the `factory-visibility` change, carries the list to the maintainer. A stuck unit, left out by a failure that its marker keeps later runs from repeating, is listed there too and notifies the maintainer. That is a notice, not an escalation: it holds nothing, as the unit is already out, and the factory needs no decision to go on. Work that waits for the agent's budget is a notice too, one per run for all of it: the next run tries again, and the maintainer wants to know all the same.

**Resolving an item.** Only the maintainer resolves an escalation, outside the factory: by a change to the subject or its policy, to this repository's configuration, or to the fork's settings. The factory picks up the changed inputs on its next run. A held unit's marker doesn't see a changed allowlist, so it also needs its branch `sdlc/<unit>` on the fork deleted, or a new commit on `main`. The factory never resolves an escalation itself.

**The spending limits** are $5 of agent cost per prepare run, and at most $1.50 per agent step within it. A step's budget is the smaller of $1.50 and what is left of the run's cap, and a step starts only when at least $0.50 is left. Once no step can start, the factory starts no further agent work in that run, defers the work that needed it and tells the maintainer. A step of $1.50 keeps one unit from spending the whole run's cap, and leaves room for at least three full steps.

**Decisions about the factory itself** follow the same categories. When a design needs a new tool, host, toolchain download or permission, that item is put to the maintainer as an open question with options and a recommendation, and the factory decides the rest of the design.

### Consequences
* The factory works without the maintainer on routine updates, failures and the order of work, and records each decision with its reason.
* Every escalation needs a detector in code. A category without one can't be escalated, so a new risk means a new detector, not an agent's judgement.
* A held item doesn't block the release. The maintainer sees it in the status issue and the release PR.
* Runs started by hand still need someone to start them. That is outside this policy.

### Potential next steps
* Show the "Needs the maintainer" list in the status issue (`factory-visibility`).
* Revisit the cap and the step budget once the run history shows what agent work costs.

## Links
* [ADR-0002: Deterministic decisions, agent work](ADR-0002-deterministic-decisions-agent-work.md)
* [ADR-0001: How updates are applied](ADR-0001-how-updates-are-applied.md)
* [`integrated-release` design](../../openspec/changes/integrated-release/design.md): decision 11
* [README](../../README.md): division of responsibilities
