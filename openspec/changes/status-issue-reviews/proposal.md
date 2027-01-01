# Proposal

## Why

After the batch of 1 January 2027, the status issue listed 16 nearly identical lines, "Review: … needs review before it is released", one per update. The release PR already lists the same updates with what to look at in each. The lines hide the needs that only the status issue shows, such as a stuck update or a setting of the fork.

## What Changes

- The status issue shows all updates to review as one line: how many there are, with a link to the release PR.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `status-issue`: the updates to review are one line instead of one each.

## Impact

- Code: `status_issue`, and the review text in `need_issue_text`.
- The prepare record, its report, the release PR and the need issues stay as they are.
