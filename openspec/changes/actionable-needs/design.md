# Design

## Context

See proposal.md for why. The issues below are the main thing to review: they are what the maintainer will receive. [The last table](#what-each-text-promises-and-where-the-code-does-it) checks each promise against the code, with the line numbers of `9b380aa`.

- **The advisories aren't in the prepare record.** They are in the scan record (`selection.units[].evidence.advisories`), which the release PR's body also reads.
- **The reason is known only to the pass that made the attempt.** Run 51049905377 records "the agent changed nothing". Run 51563183370, which opened issue #18 on the scratch fork, only found the marker of an earlier attempt, with its outcome `apply_failed`.
- **A followed run loses it too.** Issues are kept once, from the last pass's record (`prepare/records.py:230-247`). When pass 1 fails a unit and pass 2 waits for CI, the last pass only finds the marker.
- **The run's page shows nothing of this.** The report and the logs are in the artifact, a zip file.

## Goals / Non-Goals

**Goals:**
- The maintainer can decide and act from the issue and its links alone, without a download.
- Every sentence is true of the code, also when the run knows little.

**Non-Goals:**
- Changing what a marker remembers, what releases a held unit, or what identifies a need.
- Updating an open issue when a later attempt fails for another reason.

## The issues

Each body starts with the hidden comment the factory finds its issues by. The values come from real scans; the hold and the approval are examples.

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
| the agent's step failed as `refused` | the factory couldn't accept what the agent left. |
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

- **Allow it:** add it to [the allowlist](https://github.com/alanta/azure-egress-proxy-sdlc/blob/main/src/sdlc/containers/proxy/allowlist) in a PR, merge that, then retry. Merging alone doesn't release the update.
- **Retry:** delete [the branch that marks the hold](https://github.com/alanta-factory/azure-egress-proxy/branches/all?query=sdlc%2Fgo-proxy), then [start a run](https://github.com/alanta/azure-egress-proxy-sdlc/actions/workflows/factory.yml).
- **Fix it yourself** in a PR. The first run after `main` has the new versions closes this.
- **Ignore it:** close this issue. You won't be told about later blocked addresses for go-proxy either.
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

**The settings.** The name is shown as today, a workflow as "a workflow on the fork", since its name is a path.

| Setting | What it must be | Link |
| --- | --- | --- |
| `owner` | The fork must belong to a user account, not an organization. | the fork's settings |
| `token scopes` | The factory's token must have the scopes `repo` and `workflow`, and no others. | `github.com/settings/tokens` |
| `SHA pinning` | GitHub Actions must require that actions are pinned to a full-length commit SHA. | `settings/actions` |
| `workflow token` | The workflow token's default permissions must be read-only. | `settings/actions` |
| `PR approval by Actions` | GitHub Actions must not be allowed to create and approve pull requests. | `settings/actions` |
| a workflow on the fork | Every workflow except `ci.yml` and `release.yml` must be disabled. | the fork's `actions` page |
| `secrets`, `Dependabot secrets`, `variables`, `environments` | The fork must have no Actions secrets (and so on). | the matching settings page |
| any other | The run's page says what is wrong. | the fork's settings |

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

### Variants

- **An earlier run made the attempt.** The links after "Why" are replaced by one sentence: `An earlier run found this and its details aren't known here; look in [the factory's runs](https://github.com/alanta/azure-egress-proxy-sdlc/actions/workflows/factory.yml) around the date of the latest commit on [the branch](https://github.com/alanta-factory/azure-egress-proxy/commits/sdlc/nuget-root).`
- **The run wasn't on GitHub Actions.** They are replaced by: `The run wasn't on GitHub Actions, so its report is only on the machine it ran on.`

## Decisions

### 1. The run's page shows the reports and the logs

A step in `factory.yml` runs `scripts/ci/write-run-summary.py`, beside the token search. The script writes to the file GitHub shows on the run's page (`GITHUB_STEP_SUMMARY`):

- **First the last report,** then, folded, the report of each earlier pass and each agent log. The last pass repeats the last report, so it is left out.
- **Only after the token search succeeded,** as for the upload, and also after a failed prepare. The page shows nothing the public artifact doesn't.
- **Reports are rendered.** They are the factory's own Markdown, which already escapes what comes from elsewhere.
- **Logs are untrusted.** Each is in a code fence longer than the longest run of backticks in it, so nothing in the log can end the fence. The script never prints a report or log: the job log would read workflow commands in it.
- **Cut to fit.** GitHub refuses a summary over 1 MiB. The reports get at most half and the logs the rest, each in equal shares. A report loses its end, and a log its start, since the end of a log explains a failure. The page says what was cut.

The issue is written moments before this step runs, so the page is empty until the run has ended. The text leaves that out.

*Alternatives:* link each file directly: GitHub has no address for a file inside an artifact. Put the log in the issue: that is the agent's text.

### 2. The texts get what the prepare record lacks in one value

`need_issues.Background` has the scan record, the attempts of this run by unit, and the run's address or None. `cli.prepare` has the scan record and the address, and `Records` the attempts. *Alternative:* add these to the prepare record. The scan record next to it has the advisories, and the run knows its address.

### 3. `Records` remembers the attempts of a followed run

When a pass ends, `Records` keeps the entry of each unit whose marker that pass pushed. All passes have the same scan, so an entry stays true until the run ends. With an entry, this run made the attempt; without one, an earlier run did.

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

### 7. Proposal, not confirmed by the maintainer: no need issue for `spending`

No run raises this need. If one did, the next run would try again by itself, with a new limit, so it wouldn't wait for the maintainer. Its texts, and the code and tests only they use, go. `keep` then opens issues for a fixed list of categories: `supply_chain`, `permissions`, `approval` and `stuck`.

The record's schema, the spending limits and ADR-0003, which has spending as an escalation but promises no issue for it, don't change. Its one line in `CATEGORIES` stays, as `review`'s does: the status issue uses it for every category the schema allows.

*To revert:* drop task 2.3 and the words on spending in the first requirement of the `status-issue` delta, and give the category a text in task 2.2.

### 8. Proposal, not confirmed by the maintainer: judge only the `permissions` issue end to end

A setting of the scratch fork can be put wrong and right again for free. A real `stuck` issue would need a failing update on scratch: two PRs there, and an agent's repair. So the maintainer judges the `stuck` issue when a real one occurs, and #110 stays open until then.

*To revert:* add to task 3.1 a change on scratch that makes an update's build fail.

### 9. What closing silences stays as it is

What a need concerns decides what closing covers: for `stuck` the update with its versions, for `supply_chain` the update's name, for `permissions` the setting, and for `approval` the PR. "Ignore it" says so in each issue.

## What each text promises, and where the code does it

| Promise | Where |
| --- | --- |
| Deleting the branch makes the next run try again | `marker.py:165-172`, `prepare/__init__.py:277-297`: no branch, no marker. The maintainer has write access to both forks |
| The branch only marks the failure or hold | `marker.py:1-18`: one empty commit |
| Its latest commit has the attempt's date | `marker.py:203-246`, `subject.py:113-131`: committed at that moment, with no date set |
| Allowing an address doesn't release the update | `prepare/__init__.py:284-291`: the marker doesn't know the allowlist |
| A retry uses the changed allowlist | `sandbox.py:298-316`: the image's tag is a hash of its directory |
| The first run after `main` has the new versions closes the issue | `selection.py:190`: only vulnerabilities of the scanned commit are selected; `need_issues.py:315-319` |
| What closing an issue silences | `need_issues.py:95-104, 111, 114, 308-314` |
| Nothing is delivered while a setting is wrong or unread | `prepare/run.py:300-311` |
| The next run reads the settings again, and closes the issue | `prepare/run.py:225-249`, `need_issues.py:315-319` |
| After a closed release PR, no new one until its updates change | `release.py:260-263, 436-460` |
| The run's page names a refused address, and what is wrong with a setting | `prepare/unit.py:522-527`, `prepare/records.py:47-73`, `prepare_report.py:349-360`, decision 1 |
| `#artifacts` has all files | `factory.yml`, "Publish the run directory", under the same condition as decision 1 |

## Risks / Trade-offs

- [The texts don't say that the factory also tries again when `main` has a new commit (`marker.py:50-56`).] → It needs nothing from the maintainer, and an update that then joins closes its issue.
- [An open issue keeps the reason and link of the first failure.] → The status issue and the latest run's page are current. Editing the issue would notify no one.
- [When the token search fails, the page and the artifact are empty.] → The run is then red, and the job's log says why.
- [When the machine account or the fork can't be confirmed, no issue can be written (`issues.py:34-41`).] → As today; the job's log says so.
- [The factory's account has contributed to the subject since #158 was merged, so GitHub may never hold its CI again.] → The approval text is checked by tests and by reading it here. #98 stays open for a real one.
