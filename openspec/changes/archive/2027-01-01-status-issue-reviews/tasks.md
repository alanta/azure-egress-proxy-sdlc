# Tasks

## 1. One line for the updates to review

- [x] 1.1 Render the review escalations as one line ("Show the last run, the release PR and what needs the maintainer"). In `status_issue._need_lines`, count the review needs and link the release PR when `prepare_record.holds_tip` says it holds the integration's tip. Update "The status issue" in `docs/running-a-prepare.md`. Test both new scenarios, and that the other needs keep their own lines. Made by the coordinator, review **opus medium**.

## 2. On a real record

- [x] 2.1 Render the status issue from the record of the run of 1 January 2027 (53141717108), without writing it. Verify: one review line that says 16 and links #165.
