# status-issue Specification

## Purpose
Gives the subject's maintainer one place on GitHub, kept current by the machine account each run, that says what the factory last did, where the release PR stands, and what needs them, and a notification for each new need of theirs.

## Requirements

### Requirement: Keep one status issue on the subject

At the end of each prepare whose record is valid, the machine account SHALL replace the body of the subject's status issue when it differs from this run's, or open the issue when there is none. A followed run SHALL do so once, after its last pass. The status issue is an issue on the subject opened by the machine account whose body starts with the system's hidden marker; pull requests and issues of other authors SHALL never count, whatever their body. When several status issues exist, the one with the highest number SHALL decide, and the others SHALL be left as they are.

#### Scenario: The first run

- **WHEN** a prepare finds no issue by the machine account with the marker, open or closed
- **THEN** it opens one, and the record says it opened it

#### Scenario: A later run

- **WHEN** a prepare finds the open status issue, and this run's body differs from its body
- **THEN** it replaces the body, and the record says it updated it

#### Scenario: Someone copies the marker

- **WHEN** an issue by another account has a body that starts with the marker
- **THEN** it is not the status issue, and is never edited

### Requirement: Find the status issue without guessing

The run SHALL read every page of the machine account's issues on the subject before deciding. When they can't all be read, the run SHALL NOT open or edit an issue, and SHALL record why.

#### Scenario: The listing fails part-way

- **WHEN** a page of the machine account's issues can't be read
- **THEN** no issue is opened or edited, and the record says the status issue wasn't done, with the reason

### Requirement: Leave a closed status issue closed

When the status issue with the highest number is closed, the run SHALL NOT edit it, reopen it or open another, and SHALL record that it is closed. Reopening it SHALL make the next run update it again.

#### Scenario: The maintainer closes it

- **WHEN** the maintainer closes the status issue, and a later run finds it closed
- **THEN** the run leaves it as it is and opens no new one, and the record and the terminal say it is closed and that reopening it resumes the updates

### Requirement: Show the last run, the release PR and what needs the maintainer

The body SHALL show the run's time and scanned commit, the release PR's state (opened, updated, kept or none, with what the integration waits for when there is none), what needs the maintainer, which is the record's escalations, the release PR's CI awaiting approval, each stuck unit and the updates that wait for the agent's budget, by category and what they concern, each linked to its issue on the fork when there is one, and each unit with its outcome. The review escalations SHALL be one line together, which says how many updates there are to review and links the release PR when that holds this run's integration; otherwise it SHALL say that no release PR holds them yet. That line SHALL come after the other needs. It SHALL say that the machine account keeps it, that its body is replaced each run, and that closing it stops the updates.

#### Scenario: A release PR is open

- **WHEN** the run kept the release PR #154
- **THEN** the body links #154 and says it is open

#### Scenario: The integration waits for the dry run

- **WHEN** the run has no release PR and the release dry run is pending
- **THEN** the body says there is no release PR yet and that the integration waits for the release dry run

#### Scenario: The fork's guard isn't met

- **WHEN** the record has a permissions escalation for a guard setting
- **THEN** "needs the maintainer" names the permissions category and the setting

#### Scenario: Updates wait for the agent's budget

- **WHEN** `go-proxy` and `nuget-root` wait for the agent's budget
- **THEN** "needs the maintainer" has one line that names both, linked to their one issue, without an amount

#### Scenario: Updates to review on the release PR

- **WHEN** 16 units need review and the run opened the release PR #165 with them
- **THEN** "needs the maintainer" has one line for them, which says 16 and links #165

#### Scenario: Updates to review without a release PR that holds them

- **WHEN** 2 units need review, and the open release PR was kept with an older integration
- **THEN** "needs the maintainer" has one line that says 2, doesn't link that PR, and says that no release PR holds them yet

### Requirement: Render only enumerated, sanitised fields

The body SHALL be built only from enumerated fields of the prepare record: the time, the scanned commit, unit names and outcomes, the release PR's action and number, the integration's stage states, and what needs the maintainer, by category and what it concerns: the escalations, the release PR's CI awaiting approval, the stuck units and the updates that wait for the agent's budget; with fixed text for each value. The line about the waiting updates SHALL name at most five, and say how many more there are. The body SHALL NOT hold a free-text detail, reason, evidence or error, an agent's text, hosts, costs, session ids, file paths, or anything from the scan record beyond the scanned commit. Every name SHALL go through the same sanitising as a PR body, so the body mentions no one and references no issue. The body SHALL stay under GitHub's limit for an issue body: when it would not, the unit rows SHALL be cut and the body SHALL say how many were left out, and "needs the maintainer" SHALL be kept whole.

#### Scenario: A unit name with a mention

- **WHEN** a unit's name holds `@azure` and `#12`
- **THEN** the body shows the name without mentioning anyone or referencing an issue

#### Scenario: A unit stopped with a detail

- **WHEN** a unit's record entry has a stopped detail
- **THEN** the body shows the unit's outcome in fixed text, without the detail

#### Scenario: Many units

- **WHEN** a run has more units than fit in the body
- **THEN** "needs the maintainer" is whole, the unit rows are cut, and the body says how many were left out

#### Scenario: Many updates wait for the agent's budget

- **WHEN** seven updates wait for the agent's budget
- **THEN** their one line names five and says that there are 2 more

### Requirement: Record the status issue's result

The prepare record SHALL say what the run did with the status issue: opened, updated, unchanged, left closed, skipped, not done (and why), or failed (with the error, tokens redacted), with the issue's number when there is one. A failure SHALL NOT change any unit's outcome or the run's exit code. A record that fails its schema SHALL write no issue. With `--no-status-issue`, the run SHALL read and write no issue, status or need, and SHALL record that it skipped them.

#### Scenario: GitHub refuses the edit

- **WHEN** GitHub refuses to edit the status issue
- **THEN** the record says the status issue failed, with GitHub's answer redacted, every unit keeps its outcome, and the run's exit code is unchanged

#### Scenario: An invalid record

- **WHEN** the prepare record fails its schema
- **THEN** no issue is read or written

#### Scenario: Told to skip

- **WHEN** a prepare runs with `--no-status-issue`
- **THEN** no issue is read or written, and the record says the issues were skipped

### Requirement: Tell the maintainer about each new blocking need with an issue on the fork

For each need of the run that holds up updates, a unit held for supply chain, a guard setting that stops every push, the release PR's CI awaiting approval, a stuck unit, or the updates that wait for the agent's budget, the machine account SHALL keep one issue on its fork that mentions the maintainer, identified by a hidden marker with a stable key built from the need's category and what it concerns. It SHALL open one when no issue with that key exists, or when the last one with that key was closed by the machine account. It SHALL NOT open, reopen or edit one while an issue with that key is open, or after the maintainer closed the issue with that key. It SHALL close its own open need issue whose need is gone or doesn't block, and SHALL leave it open when this run couldn't establish its need: one of a unit that is deferred or whose verification or proxy refusals are unknown, one of a stuck unit that failed this run without a marker or was left alone for a closed PR whose closer or targets couldn't be read, one of approval when the release PR's CI wasn't read, or one of updates waiting for the agent's budget when no work waits for it, but a unit was left out without a result (deferred, with its verification or proxy refusals unknown, or left alone for a closed PR whose closer or targets couldn't be read), or the integration's repair is deferred for another reason, or the run couldn't establish whether the integration needs a repair: its CI is neither passed nor failed, or it failed on a check a repair may fix, yet no repair was recorded and whether a search is under way isn't known. Unknown is not gone. A review escalation SHALL get no need issue: the release PR lists it and the status issue counts it. The title and body SHALL be built only from fixed text and these values of the run's records, sanitised as for a PR body: the names of units, packages and guard settings, versions, advisory ids, PR and issue numbers, what the run's agent spent and may spend, and the run's address. The maintainer's mention SHALL be a fixed string from the system's configuration; no other text from the record, the agent, a tool or upstream SHALL reach them. The status issue SHALL link each need's issue. When the fork's issues can't all be read, the run SHALL open and close none, and SHALL record why. The fork guard SHALL accept issues enabled on the fork and SHALL still refuse every setting it refused before.

#### Scenario: A new escalation

- **WHEN** a run raises a permissions escalation for a guard setting that no earlier run raised
- **THEN** one issue is opened on the fork that mentions the maintainer and names the category and the setting, and the status issue links it

#### Scenario: A review escalation

- **WHEN** a run raises a review escalation for an integrated unit
- **THEN** no need issue is opened for it, the status issue counts it, and an open need issue an earlier run opened for it is closed

#### Scenario: The same need in the next run

- **WHEN** the next run raises the same escalation while its issue is open
- **THEN** nothing is written to that issue, and no other is opened

#### Scenario: The need is gone

- **WHEN** a run no longer raises the escalation of an open need issue
- **THEN** the factory closes that issue

#### Scenario: The need is unknown

- **WHEN** an open need issue concerns a unit held for supply chain, and this run defers that unit, so it doesn't raise the escalation
- **THEN** the issue is left open, and nothing is written to it

#### Scenario: The maintainer closed it

- **WHEN** the maintainer closed a need issue, and a later run raises the same need
- **THEN** no issue is opened or reopened, and the status issue still lists the need

#### Scenario: A unit name in the title

- **WHEN** a held unit's name holds `@someone`
- **THEN** the title and body mention no one but the configured maintainer

#### Scenario: Issues are off on the fork

- **WHEN** the fork's issues can't be listed
- **THEN** no need issue is opened or closed, and the record says the needs weren't done, with the reason

### Requirement: Tell the maintainer about a stuck unit

A unit that was left out by a failure, and whose marker, found or pushed this run, stops later runs from trying it again, SHALL be a need that blocks, in the category stuck, identified by the unit's name and its targets. A held unit SHALL NOT be one: its escalation is its need. The need SHALL be worked out from the record's outcome and marker alone. It isn't an escalation, and it holds nothing.

#### Scenario: An attempt fails

- **WHEN** the agent's attempt at `nuget-root` fails, and the run pushes its marker
- **THEN** one issue is opened on the fork that mentions the maintainer and names `nuget-root` as stuck, and "needs the maintainer" lists it with a link

#### Scenario: Later runs find the marker

- **WHEN** the next runs record `nuget-root` as already attempted, and its issue is open
- **THEN** no issue is opened or edited

#### Scenario: The unit joins

- **WHEN** the marker is gone, and `nuget-root` joins the integration
- **THEN** the factory closes the issue

#### Scenario: A failure that isn't remembered

- **WHEN** a stuck unit's issue is open, `main` moves, and the unit's next attempt with the same targets is deferred or fails without a marker
- **THEN** the issue is left open

#### Scenario: New targets fail too

- **WHEN** the maintainer closed a stuck unit's issue, and the unit later fails with other targets and gets a marker
- **THEN** a new issue is opened

#### Scenario: The marker couldn't be pushed

- **WHEN** a unit fails, and its marker isn't pushed because the fork's guard isn't met
- **THEN** the unit isn't stuck, since the next run tries it again

### Requirement: Say what is at stake, why, and what the maintainer can do

A need issue SHALL say what is at stake, why it happened and what the maintainer can do about it, in words that need no knowledge of the system's internals. Outside its table and hidden marker it SHALL be at most 125 words, with one item per option. Its title SHALL say what is at stake. Each option SHALL work in the system as it is, with a link to the place where it is done, and the option to close the issue SHALL say what that silences.

#### Scenario: A stuck unit with security fixes

- **WHEN** an issue is opened for `nuget-root`, stuck with fixes for five advisories
- **THEN** its title says that 5 security fixes for the subject are stuck, and its options are to fix it in a PR, to retry by deleting the linked branch and starting a run, and to ignore it by closing the issue

#### Scenario: A refused host

- **WHEN** an issue is opened for a unit held because the sandbox's proxy refused a host
- **THEN** it links the allowlist and the unit's branch, and says to retry after the host is allowed, by deleting that branch if it exists and starting a run

#### Scenario: A guard setting

- **WHEN** an issue is opened for the guard setting `SHA pinning`
- **THEN** it says that no update is delivered, what the setting must be, where it is set and with which account, and that closing the issue silences this setting for good

#### Scenario: CI awaiting approval

- **WHEN** an issue is opened for release PR #158, whose CI awaits approval
- **THEN** it links the PR and its changed files, and says how to approve the CI

### Requirement: Show an update's versions and advisories in a bounded table

A need issue about a selected unit SHALL list the unit's packages with the version on the scanned commit, the version to go to and the advisories the update fixes, each linked. A package with the same versions in several files SHALL be listed once. The table SHALL be bounded in rows, in advisories per row and in the length of a value, packages with advisories first, and SHALL say how many it leaves out. A version the scan doesn't know SHALL be shown as unknown.

#### Scenario: Two files with the same package

- **WHEN** a unit updates one package from 10.0.2 to 10.0.16 in two lock files, for one advisory
- **THEN** the table has one row for it, and the title counts one security fix

#### Scenario: A large unit

- **WHEN** a unit has more packages than the table may hold
- **THEN** the packages with advisories come first, the table says how many are left out, the title counts every advisory, and the options below the table are whole

#### Scenario: No advisories

- **WHEN** a stuck unit was selected for the routine batch only
- **THEN** the title says that an update is stuck, without naming security fixes, and the table has no advisories

#### Scenario: A hostile value

- **WHEN** a package name, version or advisory id holds a mention, an issue reference, a link or a table delimiter
- **THEN** the issue shows it as plain text, and mentions no one but the configured maintainer

### Requirement: Give the reason from a fixed list, and say when it isn't known

A need issue SHALL give its reason in fixed text, chosen by enumerated values of the run's records. When a pass of this run made the attempt, a later pass of the same run SHALL still give that attempt's reason. When an earlier run made it, the issue SHALL give only the outcome its marker remembers, and SHALL say that the details aren't known.

#### Scenario: The agent changed nothing

- **WHEN** this run's agent changed nothing for `nuget-root`, and its marker was pushed
- **THEN** the issue says that the agent changed nothing

#### Scenario: A followed run

- **WHEN** the first pass of a followed run fails `nuget-root` and pushes its marker, and the last pass finds that marker
- **THEN** the issue gives the first pass's reason and links the run

#### Scenario: An earlier run's failure

- **WHEN** an issue is opened by a run that only found the marker of an earlier run
- **THEN** it says what the marker remembers and that the details aren't known, links the branch whose latest commit has the attempt's date, and doesn't link this run as the one that tried

#### Scenario: The refused host stays out

- **WHEN** a unit is held for a host the proxy refused
- **THEN** the issue doesn't show the host, and links the run's page, which names it, when this run was refused it

### Requirement: Link what happened when there is a run to link

A need issue whose cause this run observed SHALL link the run's page on GitHub Actions, and that page's artifacts for all files. When the run wasn't made on GitHub Actions, or its address isn't a valid one, the issue SHALL say in one sentence that the report is only on the machine the run was on.

#### Scenario: A run on GitHub Actions

- **WHEN** a run on GitHub Actions opens an issue for a failure of its own
- **THEN** the issue links that run's page and its artifacts

#### Scenario: A run on a laptop

- **WHEN** a run outside GitHub Actions opens an issue for a failure of its own
- **THEN** the issue has no link to a run, and says where the report is

### Requirement: Tell the maintainer when updates wait for the agent's budget

When the agent's budget keeps it from at least one unit or from the integration's repair, because too little is left or a cost couldn't be read, the run SHALL have one need in the category spending for all of them together, identified by the waiting units and their targets, and for the repair by the units on the integration and their targets. It SHALL be worked out from enumerated values of the record alone. Work put off by a limit on agent units SHALL NOT raise it. It isn't an escalation, and it holds nothing. Its issue SHALL list the waiting updates in a bounded table, and say what the run's agent spent of its limit, or that this isn't known. It SHALL offer to raise the limit only when what the agent spent is known. In a followed run, a unit that waited in the pass before SHALL still wait when a later pass left it out without a result: deferred, with its verification or proxy refusals unknown, or left alone for a closed PR whose closer or targets couldn't be read. Any other outcome is the later pass's answer, and the unit SHALL no longer wait.

#### Scenario: The budget runs out

- **WHEN** the agent's steps of a run cost $4.62 of $5, and `go-proxy` and `nuget-root` still need the agent
- **THEN** one issue is opened that lists both, says that $4.62 of $5.00 was spent, and offers to wait, to start a run, to raise the limit and to ignore it

#### Scenario: A cost that can't be read

- **WHEN** the cost of an agent step can't be read, and a later unit needs the agent
- **THEN** the issue says that what the agent spent couldn't be read, without an amount, and doesn't offer to raise the limit

#### Scenario: Everything was finished

- **WHEN** the agent's steps cost $4.62 of $5, and no unit or repair needs the agent after them
- **THEN** the run has no need in the category spending

#### Scenario: Another limit put the work off

- **WHEN** a unit is deferred because the run may give the agent no more units
- **THEN** the run has no need in the category spending for it, and an open issue of that category stays open when nothing else waits for the budget

#### Scenario: The same updates wait again

- **WHEN** the next run leaves the same units with the same targets waiting for the budget
- **THEN** no issue is opened while theirs is open, nor after the maintainer closed it

#### Scenario: Other updates wait

- **WHEN** the maintainer closed the issue about `go-proxy` and `nuget-root`, and a later run leaves `docker-major` waiting for the budget
- **THEN** a new issue is opened

#### Scenario: A followed run

- **WHEN** the first pass of a followed run uses up the budget and leaves a unit waiting, and the last pass builds nothing new
- **THEN** the run has that need, with what the whole run spent

#### Scenario: A later pass can't tell

- **WHEN** a unit waits for the budget in the first pass of a followed run, and its marker can't be read in the last
- **THEN** the run has that need, and the report, the status issue and the need issue name the unit

#### Scenario: A later pass has an answer

- **WHEN** a unit waits for the budget in the first pass of a followed run, and in the last it joins, fails, or has no applier
- **THEN** the run has no need in the category spending for it

#### Scenario: Whether a repair is due isn't known

- **WHEN** an open issue concerns the integration's repair, and in the next run the integration's CI failed, but whether a search is under way can't be read, so no repair is tried
- **THEN** the issue is left open

#### Scenario: The updates got their turn

- **WHEN** a run leaves nothing waiting or deferred, and the integration's CI passed
- **THEN** the factory closes the open issue
