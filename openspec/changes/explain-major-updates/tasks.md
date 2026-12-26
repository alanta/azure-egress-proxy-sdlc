# Tasks

## 1. Notes, answer and comment

- [x] 1.1 Name the source repository ("Name a dependency's source repository"): `renovate.normalize` reads `sourceUrl` into an optional `source_repository` (`owner/name`, github.com only, validated), with `schemas/scan-record.json`. **sonnet medium**, review **opus medium**.
- [x] 1.2 Collect the notes ("Collect the release notes of a major update") in a new module `release_notes`: for a NuGet package the `releaseNotes` of its nuspec on nuget.org, and the changelog file it links when that is in `source_repository`, cut to the versions' sections; else the repository's releases between the two versions, by tag with or without `v`. Bounded, with each one's link. Test every scenario, the bound, a link to another repository or site, and a source that can't be read. **opus medium**, review **opus high**.
- [x] 1.3 Read them with the agent ("Let an agent say what a major update changes"): `prompts/notes.md`, and in `agent` a read-only variant of `command` (Read, Grep and Glob only) that runs in the sandbox on a copy of the release PR's commit and returns points checked against a schema, or why not. Its step counts in `Run.spend`. Test that the command line allows no other tool, and answers with a wrong form, an unknown version and hostile text. **opus high**, review **opus high**.
- [ ] 1.4 Post the comment ("Post the points as one comment on the release PR", "Keep the comment out of every decision"): find, write or replace it by its marker after `release.deliver_release` leaves a release PR open, from `prepare/__init__`. Record it, its steps and its spending in `schemas/prepare-record.json`, `prepare_record` and `prepare_report`. Update ADR-0002's reading step, `docs/running-a-prepare.md`, `docs/code-map.md` and the README's slice 2. Test every scenario of both requirements. **opus high**, review **opus high**.

## 2. End to end

- [ ] 2.1 Run the January batch on scratch with the agent. Verify: the release PR has one comment; smokescreen's, Aspire's and Scalar's sections name something their notes say; every link works; a second run starts no agent. Report the cost per update, and ask the maintainer whether the comment helps them decide. **sonnet medium**.
