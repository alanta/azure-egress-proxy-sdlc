## Why

The architecture review on #83 found that a typical fix in prepare means reading about 5k lines: `prepare.py` alone is 2.5k lines, about 600 lines of per-unit PR code that integrated-release replaced still sit in `src`, and whether a found group is reused is decided inline in four places. This change makes the code smaller and easier to orient in before factory-visibility builds on it. Behaviour stays the same.

## What Changes

- Remove the per-unit PR code no run reaches any more: `closing.py`, and the per-unit parts of `deliver`, `ci`, `branch`, `agent` and `prepare`, with their tests.
- New prepare records leave out the `closing`, `closed_prs` and `prs_not_closed` sections, which were always "not done" and empty. Version 2 keeps them as optional, so earlier records stay valid and render as before.
- Split `prepare.py` into a `prepare/` package along its existing seams, and move the bisection search into `search.py`. The moves are mechanical.
- Decide in one function, `integration_branch.reusable`, whether a found group is reused, with the reason when it isn't; and make every commit through one helper that takes the identity.
- Add a short code map, `docs/code-map.md`, linked from `AGENTS.md`, and point the code's "decision N" citations at the archived integrated-release design.
- #85: a failed image build keeps the tail of its output in `SandboxError`, and the tests that build images run behind a pytest marker, in their own CI step.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `update-delivery`: the record no longer says that the unit PRs from before the integration weren't closed.

## Impact

- Code: `src/sdlc/prepare.py` becomes `src/sdlc/prepare/`; `closing.py` goes; `deliver`, `ci`, `branch`, `agent`, `integration_branch`, `marker`, `search`, `sandbox` change.
- Record: `prepare-record.v2.json` no longer requires `closing`, `closed_prs` or `prs_not_closed`.
- CI: the image-building tests run in a step of their own.
- Docs: `docs/code-map.md`, `AGENTS.md`.
