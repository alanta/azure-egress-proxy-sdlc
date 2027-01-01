# Tasks

## 1. The title

- [ ] 1.1 Name the updates that matter most ("Title and describe the release PR from the record"). In `release.title`, pick the important units in the requirement's order, one package each, at most four, and count the other distinct packages; drop names from the end until it fits `TITLE_LIMIT`. Test the requirement's title scenarios, and that a title never exceeds the limit. Verify: the record of run 53141717108 gives the title in the design. **sonnet medium**, review **opus medium**.

## 2. The test steps

- [ ] 2.1 Ask only for tests that CI doesn't cover ("Let an agent say what a major update changes", "Post the points as one comment on the release PR"). `notes_comment` passes the names of the checks that succeeded in the integration's CI to `notes_agent.explain`, which adds them to the prompt's data; `prompts/notes.md` says what they mean and to keep a step when in doubt; the comment's introduction says that CI passed and that covered steps are left out. Update "the comment" in `docs/running-a-prepare.md`. Test that skipped checks aren't passed on, and that a check's name can't leave the data block. **opus medium**, review **opus high**.

## 3. On real data

- [ ] 3.1 Run the agent on January's four units with release notes, on the commit of #165 and with its checks, without posting anything (about $0.40). Verify: no step only repeats a check that passed; rebuilding the dev container and starting the AppHost are still there. Done by the coordinator.
