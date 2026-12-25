# Design

## Context

See proposal.md for why. The issues below are the main thing to review: they are what the maintainer will receive. [The last table](#what-each-text-promises-and-where-the-code-does-it) checks each promise against the code, with the line numbers of `9b380aa`, or by function.

- **The advisories aren't in the prepare record.** They are in the scan record (`selection.units[].evidence.advisories`), which the release PR's body also reads.
- **The reason is known only to the pass that made the attempt.** Run 51049905377 records "the agent changed nothing". Run 51563183370, which opened issue #18 on the scratch fork, only found the marker of an earlier attempt, with its outcome `apply_failed`.
- **A followed run loses it too.** Issues are kept once, from the last pass's record (`prepare/records.py:230-247`). When pass 1 fails a unit and pass 2 waits for CI, the last pass only finds the marker.
- **The run's page shows nothing of this.** The report and the logs are in the artifact, a zip file.

## Goals / Non-Goals

**Goals:**
- The maintainer can decide and act from the issue and its links alone, without a download.
- Every sentence is true of the code, also when the run knows little.

**Non-Goals:**
- Changing what a marker remembers, what releases a held unit, or what identifies the needs that runs raise today.
- Changing the spending limits.
- Updating an open issue when a later attempt fails for another reason.

## The issues

Each body starts with the hidden comment the factory finds its issues by. The values come from real scans; the hold, the approval and the spending are examples.

### Stuck

Title: `5 security fixes for azure-egress-proxy are stuck (nuget-root)`

```markdown
<!-- sdlc-need: stuck bda9e705797b09ec7c39e557c36b36949ef3c4a44ef3b4c609799805566779a9 -->
@alanta, the factory couldn't deliver this update, so `main` still has these versions:

| Package | On `main` | Update to | Security advisories |
| --- | --- | --- | --- |
| Aspire.Dashboard.Sdk.linux-x64 | 13.5.4 | 13.6.5 | [GHSA-4g86-54fm-h9h8](https://osv.dev/vulnerability/GHSA-4g86-54fm-h9h8) |
| Aspire.Hosting | 13.5.4 | 13.6.5 | [GHSA-f7vh-h5g3-7jrh](https://osv.dev/vulnerability/GHSA-f7vh-h5g3-7jrh) |
| Aspire.Hosting.AppHost | 13.5.4 | 13.6.5 | [GHSA-f7vh-h5g3-7jrh](https://osv.dev/vulnerability/GHSA-f7vh-h5g3-7jrh) |
| MessagePack | 2.5.302 | 2.5.303 | [GHSA-qhrr-8q5h-9q3h](https://osv.dev/vulnerability/GHSA-qhrr-8q5h-9q3h) |
| Microsoft.Bcl.Cryptography | 10.0.2 | 10.0.16 | [GHSA-jhxf-6qff-p2jg](https://osv.dev/vulnerability/GHSA-jhxf-6qff-p2jg) |
| YamlDotNet | 16.3.0 | 18.1.2 | [GHSA-r5w3-c3gf-w53h](https://osv.dev/vulnerability/GHSA-r5w3-c3gf-w53h) |

**Why:** the agent changed nothing. [See what happened](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51049905377) or [download all files](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51049905377#artifacts).

**Your options**

- **Fix it yourself** in a PR. The first run after `main` has the new versions closes this issue.
- **Retry:** delete [the branch that marks the failure](https://github.com/alanta-factory/azure-egress-proxy/branches/all?query=sdlc%2Fnuget-root), then [start a run](https://github.com/alanta/azure-egress-proxy-sdlc/actions/workflows/factory.yml).
- **Ignore it:** close this issue. You won't be told again that these versions are stuck.
```

**Without advisories,** the title is `An update for azure-egress-proxy is stuck (nuget-minor-patch)`, and the table has no advisories column.

**The reasons.** A run that made the attempt itself uses the first row that fits; for an earlier run's attempt, only the last four can.

| What the record has | The issue says |
| --- | --- |
| the attempt stopped with "the agent changed nothing" | the agent changed nothing. |
| the agent's step failed as `agent_error` | the agent reached its limit of turns, money or time. |
| the agent's step failed as `refused`, and it wasn't a repair, which may have changed nothing | the factory couldn't accept what the agent left. |
| `apply_failed` | the agent didn't make the update. |
| `check_failed` | the update didn't pass the factory's check of what it may change. |
| `verify_failed` | the project didn't build or pass its checks with the update. |
| `ci_failed` | the project's CI fails with the update and passes without it. |

### Supply chain

Title: `26 security fixes for azure-egress-proxy are held over a blocked internet address (go-proxy)`

```markdown
<!-- sdlc-need: supply_chain 1416805d040ebf4cacd866fdb41e6d360fb81a6779bdeb36b54892bf1166b7ae -->
@alanta, the factory holds this update for you, so `main` still has these versions:

| Package | On `main` | Update to | Security advisories |
| --- | --- | --- | --- |
| github.com/klauspost/compress | v1.19.2 | v1.20.2 | [GO-2026-6865](https://osv.dev/vulnerability/GO-2026-6865) |
| Go | 1.25.14 | 1.27.5 | [GO-2026-6599](https://osv.dev/vulnerability/GO-2026-6599), [GO-2026-6600](https://osv.dev/vulnerability/GO-2026-6600), [GO-2026-6603](https://osv.dev/vulnerability/GO-2026-6603) and 17 more |
| golang.org/x/crypto | v0.55.0 | v0.58.1-0.20261009181718-2f1f834330b2 | [GO-2026-5932](https://osv.dev/vulnerability/GO-2026-5932), [GO-2026-6354](https://osv.dev/vulnerability/GO-2026-6354), [GO-2026-6355](https://osv.dev/vulnerability/GO-2026-6355) |
| golang.org/x/net | v0.58.0 | v0.64.0 | [GO-2026-6603](https://osv.dev/vulnerability/GO-2026-6603), [GO-2026-6610](https://osv.dev/vulnerability/GO-2026-6610), [GO-2026-6611](https://osv.dev/vulnerability/GO-2026-6611) and 6 more |
| docker.io/library/golang | 1.25-alpine | 1.27-alpine | |
| go | 1.25 | 1.27 | |

**Why:** the agent or a build asked for an internet address that isn't allowed. [See which one](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51671502402) or [download all files](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51671502402#artifacts).

**Your options**

- **Allow it:** add it to [the allowlist](https://github.com/alanta/azure-egress-proxy-sdlc/blob/main/src/sdlc/containers/proxy/allowlist) in a PR, merge that, then retry.
- **Retry:** delete [the branch that marks the hold](https://github.com/alanta-factory/azure-egress-proxy/branches/all?query=sdlc%2Fgo-proxy) if it exists, then [start a run](https://github.com/alanta/azure-egress-proxy-sdlc/actions/workflows/factory.yml).
- **Fix it yourself** in a PR. The first run after `main` has the new versions closes this issue.
- **Ignore it:** close this issue. Later blocked addresses for go-proxy are silenced too.
```

### Permissions

Title: `The factory can't deliver updates for azure-egress-proxy: check SHA pinning`

```markdown
<!-- sdlc-need: permissions ae8ad21432053da4c1591cd1951c454919df53b1c42dfc17ccc4a00505637fbb -->
@alanta, the factory delivers no updates, security fixes included, until a setting of [its fork](https://github.com/alanta-factory/azure-egress-proxy) is in order.

**SHA pinning:** GitHub Actions must require that actions are pinned to a full-length commit SHA.

**Why:** the setting is wrong, or the factory couldn't read it. [See which](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51671502402) or [download all files](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51671502402#artifacts).

**Your options**

- **Fix it:** sign in as alanta-factory and change [the setting](https://github.com/alanta-factory/azure-egress-proxy/settings/actions), or follow [the guide](https://github.com/alanta/azure-egress-proxy-sdlc/blob/main/docs/running-a-prepare.md#the-fork-guard). The next [run](https://github.com/alanta/azure-egress-proxy-sdlc/actions/workflows/factory.yml) closes this issue.
- **Ignore it:** close this issue. The factory stays blocked, and you're never told about this setting again, not even if it breaks after a fix.
```

**The settings.** A setting is shown by its name only when the guard uses that name. A workflow is shown as "a workflow on the fork", since its name is a path, and any other as "a setting the run's report names".

| Setting | What it must be | Link |
| --- | --- | --- |
| `owner` | The fork must belong to a user account, not an organization. | the fork's settings |
| `token scopes` | The factory's token must have the scopes `repo` and `workflow`, and no others. | `github.com/settings/tokens` |
| `SHA pinning` | GitHub Actions must require that actions are pinned to a full-length commit SHA. | `settings/actions` |
| `workflow token` | The workflow token's default permissions must be read-only. | `settings/actions` |
| `PR approval by Actions` | GitHub Actions must not be allowed to create and approve pull requests. | `settings/actions` |
| a workflow on the fork | Every workflow except `ci.yml` and `release.yml` must be disabled. | the fork's `actions` page |
| `secrets`, `Dependabot secrets`, `variables`, `environments` | The fork must have no Actions secrets (and so on). | the matching settings page |
| any other | The run's report says what is wrong. | the fork's settings |

### Approval

Title: `Release PR 158 for azure-egress-proxy waits for you to approve its CI`

```markdown
<!-- sdlc-need: approval b1fbc6bb0a74ffc5e2885181b8bc465a0bc82c8edbdd6fd21b86c850346a8dbd -->
@alanta, [release PR 158](https://github.com/alanta/azure-egress-proxy/pull/158) is ready for you, but its CI doesn't run until you approve it. The PR lists its updates.

**Why:** the PR comes from the factory's fork, and GitHub can hold the CI of such a PR.

**Your options**

- **Approve it:** check [the changed files](https://github.com/alanta/azure-egress-proxy/pull/158/files), above all `.github/workflows`, then approve the workflows at the bottom of [the PR](https://github.com/alanta/azure-egress-proxy/pull/158).
- **Turn it down:** close the PR. The factory opens no new one until its updates change.
- **Ignore it:** close this issue. You won't be told again that this PR waits for approval.
```

### Spending

Title: `31 security fixes for azure-egress-proxy wait for the agent's budget`

```markdown
<!-- sdlc-need: spending 160de0c2586b69920a99260825d011fb9a1c0e696a80e750b24dfc7e8e2b4e91 -->
@alanta, these updates wait for the factory's agent:

| Update | Packages | Security fixes |
| --- | --- | --- |
| go-proxy | github.com/klauspost/compress, Go, golang.org/x/crypto and 3 more | 26 |
| nuget-root | Aspire.Dashboard.Sdk.linux-x64, Aspire.Hosting, Aspire.Hosting.AppHost and 3 more | 5 |

**Why:** the agent spent $4.62 of the $5.00 it may spend in a run. [See what happened](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51671502402) or [download all files](https://github.com/alanta/azure-egress-proxy-sdlc/actions/runs/51671502402#artifacts).

**Your options**

- **Wait:** the next run has a full budget and tries again. Other work may use it up first.
- **Don't wait:** [start a run](https://github.com/alanta/azure-egress-proxy-sdlc/actions/workflows/factory.yml) now.
- **Raise the limit:** change `CAP_USD` in [reasons.py](https://github.com/alanta/azure-egress-proxy-sdlc/blob/main/src/sdlc/prepare/reasons.py) in a PR.
- **Ignore it:** close this issue. You won't be told again about exactly these updates.
```

- **When one update waits,** the opening is "this update waits for the factory's agent:".
- **When a cost couldn't be read,** the reason is "what the agent spent couldn't be read, so it was stopped." The option to raise the limit is left out, since it doesn't help then.
- **Without advisories,** the title is `2 updates for azure-egress-proxy wait for the agent's budget`, and the table has no column for security fixes.
- **When the repair of the combined updates waits,** the table has the row "repair of the next release", without packages. When nothing else waits, the title is `The next release of azure-egress-proxy waits for the agent's budget`, and the opening "the next release waits for the factory's agent:".

### Variants

- **An earlier run made the attempt.** The links after "Why" are replaced by one sentence: `An earlier run found this and its details aren't known here; look in [the factory's runs](https://github.com/alanta/azure-egress-proxy-sdlc/actions/workflows/factory.yml) around the date of the latest commit on [the branch](https://github.com/alanta-factory/azure-egress-proxy/commits/sdlc/nuget-root).`
- **The run wasn't on GitHub Actions.** They are replaced by: `The run wasn't on GitHub Actions, so its report is only on the machine it ran on.`

## Decisions

### 1. The run's page shows the reports and the logs

A step in `factory.yml` runs `scripts/ci/write-run-summary.py`, beside the token search. The script writes to the file GitHub shows on the run's page (`GITHUB_STEP_SUMMARY`):

- **First the last report,** then, folded, the report of each earlier pass and each agent log. The last pass repeats the last report, so it is left out.
- **Only after the token search succeeded,** as for the upload, and also after a failed prepare. The page shows nothing the public artifact doesn't.
- **Reports are rendered.** They are the factory's own Markdown, which already escapes what comes from elsewhere.
- **Logs are untrusted.** Each is in a code fence longer than the longest run of backticks in it, so nothing in the log can end the fence. GitHub counts a fence only up to 255 backticks, so a longer run in a log goes on on a new line. The script never prints a report or log: the job log would read workflow commands in it.
- **Cut to fit.** GitHub refuses a summary over 1 MiB. When the reports and logs don't fit, the reports get what the logs don't need and the logs what the reports don't need, each at least half, in equal shares. An agent log keeps its end and a report its start, since the end of a log explains a failure. Every report and log keeps a part, and each that was cut says so.

The issue is written moments before this step runs, so the page is empty until the run has ended. The text leaves that out.

*Alternatives:* link each file directly: GitHub has no address for a file inside an artifact. Put the log in the issue: that is the agent's text.

### 2. The texts get what the prepare record lacks in one value

`need_issue_text.Background` has the scan record, the attempts of this run by unit, and the run's address or None. `cli.prepare` has the scan record and the address, and `Records` the attempts. *Alternative:* add these to the prepare record. The scan record next to it has the advisories, and the run knows its address.

### 3. `Records` remembers the attempts of a followed run

When a pass ends, `Records` keeps the entry of each unit that pass attempted: one with a marker in any state but `found`. A push that is recorded as `failed` may still have reached the fork, and then the next pass finds the marker. A later attempt in the same run replaces the entry. All passes have the same scan, so an entry stays true until the run ends.

The kept entry is used only when the unit in the last record has a marker that was `found`. With a kept entry, an earlier pass of this run made the attempt; without one, an earlier run did. When the marker has another state, the last record's own entry is this run's attempt.

*Alternative:* put the reason or the run's address in the marker. That changes a format the factory parses strictly, for a rare case: an issue is normally opened by the run that fails.

### 4. Versions and advisories, as the release PR shows them

- **The package's name** comes from `release.package`, which moves to `report.py`: `release` already imports `need_issues`, through the report.
- **Every value goes through `report.text`,** which escapes Markdown, mentions, references and links. It is cut to 100 characters first.
- **An advisory is linked** to `https://osv.dev/vulnerability/<id>`, which serves GHSA and Go ids, but only when the id is letters, digits and hyphens.
- **Bounds:** 20 rows, and 3 advisories a row. The title counts all distinct advisories.

### 5. The refused address isn't shown in the issue

The agent can choose an address, and a host name can carry a message, so showing it would put the agent's text in an issue. The run's page names it, one click away.

### 6. The run's address comes from GitHub's own variables

`GITHUB_REPOSITORY` and `GITHUB_RUN_ID`, when `GITHUB_ACTIONS` is `true`, and only when the result matches the pattern `fork_ci` already uses. The links to the factory's own files use a fixed repository name, like the maintainer's mention.

### 7. Updates that wait for the budget are one need of the run

Today `Run.withheld` puts the work off, and only the text of `stopped.detail` says why. ADR-0003 has such units escalated, while `update-escalation` says they are not. Now:

- **The record says it.** A deferred unit, and a deferred repair of the integration, get `waits_for_budget: true` when the budget kept the agent from them: too little left, or a cost that couldn't be read. `withheld` looks at `--agent-unit` and `--max-agent-units` first, so work that those put off doesn't get it. Raising the budget wouldn't help that work. The validator refuses the field when enough was left for a step.
- **`needs_of` derives one need from it,** as it does for a stuck unit. A run in which everything was finished has none, however much it spent.
- **It is a notice, not an escalation.** Nothing is held for a decision: the next run tries again. The maintainer wants to know all the same, so it gets an issue.
- **The per-unit escalation goes.** The schema, the validator and `need_issues` have a `spending` escalation that holds one unit, or the integration's repair, and a repair state `held` for it. No run ever made them.

*Alternative:* raise that escalation. It holds one unit each, so it gives one issue per update for one cause. It also makes the unit `held`, which elsewhere means that it waits for a decision and has a marker.

**The key** is made from every waiting unit with its targets, in the order of their names. For the repair, it is the units on the integration with their targets. So:

- **The same updates waiting again** find their issue: open, it is left alone; closed by the maintainer, it stays closed.
- **Another set** opens a new issue, and the factory closes the old one. That includes a smaller set after a run made some of them: the maintainer is told what is left.
- **When none waits,** the factory closes the issue. When the same set waits again after that, it opens a new one.
- **When this run can't tell,** the issue stays open: no work waits for the budget, but a unit was left out without a result, or the repair is deferred for another reason, or whether the integration needs a repair isn't known: its CI is neither passed nor failed, or it failed on a check a repair may fix, yet the run recorded no repair and no search it knows the state of, as when `sdlc/trial` couldn't be read. A run with `max-agent-units=0` thus closes nothing it knows nothing about. The key is a hash, so the issue doesn't say which units it concerned, and this rule looks at all of them.

**A followed run** tells the maintainer from its last pass's record. The spending and the number of agent units count over the whole run, and no agent starts once the budget is used up. So what waits in one pass is normally put off for the same reason in the next. But a later pass may not get that far, as when a unit's marker can't be read.

- **A unit that waited still waits when a later pass left it out without a result:** `deferred`, `verify_unknown`, `refusals_unknown`, or `closed_by_maintainer` when who closed the PR, or its targets, couldn't be read. `prepare_record.without_result` is the one rule. `Records` copies `waits_for_budget` from the pass before, so that the report, the status issue and the need issue say the same. The validator refuses the field on any other unit.
- **Any other outcome is that pass's answer,** also a failure without a marker, and the unit no longer waits.
- **The integration's repair needs no copy.** It waits only after the integration's CI failed, which normally stops the run (`follow.decide`). The run goes on when a kept release PR holds that tip and its CI is pending, and the next pass then puts the repair off again. The wait is lost only when that pass can't read the CI or `sdlc/trial`. That is accepted: the next run that finds the repair due tells the maintainer.

**The amounts** come from the record's `follow` in a followed run, since `spending` is then the last pass's own, and else from `spending`. They are shown in the issue only; the status issue lists the waiting updates without amounts.

### 8. Only the `permissions` issue is judged end to end

A setting of the scratch fork can be put wrong and right again for free. A real `stuck` issue would need a failing update on scratch: two PRs there, and an agent's repair. So the maintainer judges the `stuck` issue when a real one occurs, and #110 stays open until then. The `spending` issue would cost a budget; a test of a whole run with a fake agent shows that it is raised.

### 9. What closing silences stays as it is

What a need concerns decides what closing covers: for `stuck` the update with its versions, for `supply_chain` the update's name, for `permissions` the setting, for `approval` the PR, and for `spending` the exact set of waiting updates. "Ignore it" says so in each issue.

## What each text promises, and where the code does it

| Promise | Where |
| --- | --- |
| Deleting the branch makes the next run try again | `marker.py:165-172`, `prepare/__init__.py:277-297`: no branch, no marker. The maintainer has write access to both forks |
| A held update may have no branch, and is then tried again anyway | `prepare/unit.py`, `_mark`: the marker isn't pushed while the guard isn't met, or its push fails |
| The branch only marks the failure or hold | `marker.py:1-18`: one empty commit |
| Its latest commit has the attempt's date | `marker.py:203-246`, `subject.py:113-131`: committed at that moment, with no date set |
| After an address is allowed, the update needs a retry | `prepare/__init__.py:284-291`: the marker doesn't know the allowlist |
| A retry uses the changed allowlist | `sandbox.py:298-316`: the image's tag is a hash of its directory |
| The first run after `main` has the new versions closes the issue | `selection.py:190`: only vulnerabilities of the scanned commit are selected; `need_issues.py`, `_plan` |
| What closing an issue silences | `need_issues.py`, `needs_of`, `_identified` and `_waiting`: what each need concerns; `_plan`: an issue the maintainer closed stays closed |
| Nothing is delivered while a setting is wrong or unread | `prepare/run.py:300-311` |
| The next run reads the settings again, and closes the issue | `prepare/run.py:225-249`, `need_issues.py`, `_plan` |
| After a closed release PR, no new one until its updates change | `release.py:260-263, 436-460` |
| The run's page names a refused address, and what is wrong with a setting | `prepare/unit.py:522-527`, `prepare/records.py:47-73`, `prepare_report.py:349-360`, decision 1 |
| The next run has a full budget and tries again | `prepare/run.py:87, 101`; a deferred unit has no marker, `prepare/unit.py:153-155` |
| Other work may use up the next run's budget first | `prepare/__init__.py:192`: units go in the selection's order, and each spends from the same budget |
| Raising the limit doesn't help when a cost couldn't be read | `prepare/run.py`, `withheld`: an unknown cost stops the agent whatever the limit is |
| `CAP_USD` is the limit of a run | `prepare/reasons.py:55`, `prepare/run.py:87` |
| `#artifacts` has all files | `factory.yml`, "Publish the run directory", under the same condition as decision 1 |

## Risks / Trade-offs

- [The texts don't say that the factory also tries again when `main` has a new commit (`marker.py:50-56`).] → It needs nothing from the maintainer, and an update that then joins closes its issue.
- [An open issue keeps the reason and link of the first failure.] → The status issue and the latest run's page are current. Editing the issue would notify no one.
- [When the token search fails, the page and the artifact are empty.] → The run is then red, and the job's log says why.
- [When the machine account or the fork can't be confirmed, no issue can be written (`issues.py:34-41`).] → As today; the job's log says so.
- [The factory's account has contributed to the subject since #158 was merged, so GitHub may never hold its CI again.] → The approval text is checked by tests and by reading it here. #98 stays open for a real one.
