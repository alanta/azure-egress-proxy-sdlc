# Design

## Context

`release.title` sorts all packages by name and names the first. The comment is written only for a release PR that holds the integration's tip, which passed the subject's CI on the fork. The integration's CI, with each check's name and conclusion, is in the prepare record.

## Goals / Non-Goals

**Goals:** a title that works as a line in the release notes and as the squash commit's subject, and test steps that are all worth doing.

**Non-Goals:** writing release notes for the subject's users, and knowing which project of the subject is shipped.

## Decisions

1. **The title names one package per important unit, at most four.** A unit is important when its reason is security or end of life, or when it is breaking. Naming every package of such a unit would fill the title with one group. Four keeps the January title at 157 characters.
2. **Infrastructure and tooling aren't important for the title.** These are Azure resource types in Bicep, and everything declared below a directory whose name starts with a dot, such as `.github` and `.devcontainer`. January had four major Bicep API versions, which would have pushed smokescreen out of the title. A security update counts wherever it is.
3. **Aspire's AppHost is named like any package.** Nothing in the scan says that the project is only for development, and a list of such projects would be configuration for one subject (#126). With four names it no longer hides the others.
4. **Without an important unit, the title stays as it is today:** the first package and how many more.
5. **The agent gets the names of the checks that passed, as data.** It can read the workflows, but not see which jobs ran: a job that was skipped, or that runs only on a schedule, covers nothing. The names come from the subject, so they go in the prompt's data, not its instructions.
6. **When in doubt, the step stays.** A step too many costs the maintainer a minute; one that is missing wrongly can cost a release. The comment says that CI passed and that an agent left out what it covers, so the maintainer knows why `go test` isn't listed.

January's title becomes:

> ⬆️ Update Aspire.AppHost.Sdk to 17.0.2, github.com/stripe/smokescreen to v1.0.1, Microsoft.Bcl.Cryptography to 11.0.1, Scalar.AspNetCore to 3.6.0 and 50 more

## Risks

- **The agent leaves out a step that CI doesn't cover.** The point itself, what changed and where it matters, stays in the comment, and nothing the agent says changes a gate.
