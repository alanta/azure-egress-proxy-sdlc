# Design

## Context

- ADR-0002 already decides that release notes come from the package's own source repository, and that the agent that reads them isn't the one that acts.
- Renovate's report has a `sourceUrl` per dependency, which the scan drops. For the January batch's majors it gives a repository for smokescreen, Aspire and Scalar, and none for the Bicep resource types or the dev container images.
- Checked on 26 December 2026, for the January batch's majors and a few other packages the subject uses:
  - nuget.org's release notes field rarely holds the notes. For Scalar and Azure.Core it links a changelog file in the source repository, for Microsoft.Bcl.Cryptography another site, and for Aspire it is empty.
  - smokescreen and Aspire tag their GitHub releases by version. Scalar tags by date, so only its changelog says which version a note belongs to.

## Goals / Non-Goals

**Goals:** the maintainer sees, on the release PR, what a major update changes for this subject and what to test.

**Non-Goals:**
- Minor and patch updates.
- Notes on other websites, migration guides, and changelogs nothing links. The comment says when it found nothing. A source is added when a real release PR shows it is missed.
- Changing the subject's code because of what the notes say.

## Decisions

1. **A comment, not a part of the PR's body.** The body is rendered again from the record on every daily run. An agent's text in it would have to be paid for again each day, or stored somewhere. A comment with a hidden marker, as the need issues have, is written once and is its own memory. It also can't delay the PR.
2. **What the publisher says on nuget.org comes first, then GitHub releases.** The publisher's link is the only reliable way to the right changelog in a repository with many packages. The system follows it only to a file in the package's own source repository, so a package can't make the factory fetch any address.
3. **The factory fetches; the agent only reads.** The agent gets the notes in its prompt and has the tools to read and search files, nothing else. Without a shell or a fetch tool, text in the notes can at worst make its own section wrong. This refines ADR-0002's "without tools": to say what a change means for the subject, the agent must see the code.
4. **One step per unit.** With all majors in one step, one package's notes could influence what is said about another.
5. **It runs last, within the existing cap.** Updates and repairs come before explanations.
6. **No retry.** A section that failed says so and links the notes. Deleting the comment asks for a new one. A retry rule would need its own state.

## Risks / Trade-offs

- **The agent can miss something, or notes can mislead it.** The comment says so and links the notes. Every breaking unit stays marked "needs review".
- **Runs with majors now cost money,** where the rehearsal cost nothing. One step can't cost more than $1.50, and the run no more than $5. The end-to-end task measures it.
